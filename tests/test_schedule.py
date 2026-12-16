"""Tests for the schedule export-metadata command."""

import os
import stat
import subprocess
import sys
from unittest.mock import patch

import pytest

from qualytics.cli import schedule as schedule_mod
from qualytics.qualytics import app

TOKEN = "header.payload.signature"
URL = "https://example.com/api/export/checks?datastore=42&containers=1"
BASE_URL = "https://example.com/api/"
KEY = schedule_mod._server_key(BASE_URL)


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_mod, "BASE_PATH", str(tmp_path))
    monkeypatch.setattr(
        schedule_mod, "CRONTAB_COMMANDS_PATH", str(tmp_path / "schedule-operation.txt")
    )
    monkeypatch.setattr(
        schedule_mod, "CRONTAB_ERROR_PATH", str(tmp_path / "schedule-errors.txt")
    )
    monkeypatch.setattr(
        schedule_mod,
        "load_config",
        lambda: {"url": "https://example.com", "token": TOKEN},
    )
    monkeypatch.setattr(schedule_mod, "is_token_valid", lambda t: t)
    return tmp_path


class FakeCrontab:
    """Stands in for the crontab binary: `-l` prints, `-` stores stdin."""

    def __init__(self, existing: str | None):
        self.existing = existing
        self.installed = None
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        assert isinstance(args, list), "never run crontab through a shell"
        if args == ["crontab", "-l"]:
            if self.existing is None:
                return subprocess.CompletedProcess(
                    args, 1, "", "crontab: no crontab for user\n"
                )
            return subprocess.CompletedProcess(args, 0, self.existing, "")
        if args == ["crontab", "-"]:
            self.installed = kwargs["input"]
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(args)


def _run(cli_runner, crontab, system="Linux", options="checks", datastore="42"):
    with (
        patch.object(schedule_mod.platform, "system", return_value=system),
        patch.object(schedule_mod.subprocess, "run", side_effect=crontab),
    ):
        return cli_runner.invoke(
            app,
            [
                "schedule",
                "export-metadata",
                "--crontab",
                "0 * * * *",
                "--datastore",
                datastore,
                "--containers",
                "1",
                "--options",
                options,
            ],
        )


class TestMergeCrontab:
    def test_keeps_other_entries(self):
        merged = schedule_mod._merge_crontab(
            "MAILTO=me\n0 1 * * * /usr/local/bin/backup\n", ["new-line"], [URL]
        )
        assert merged == "MAILTO=me\n0 1 * * * /usr/local/bin/backup\nnew-line\n"

    def test_replaces_an_older_entry_for_the_same_export(self):
        old = (
            f"0 * * * * /usr/bin/curl --request POST --url '{URL}' "
            f"--header 'Authorization: Bearer {TOKEN}' >> /x 2>&1"
        )
        merged = schedule_mod._merge_crontab(
            f"0 1 * * * backup\n{old}\n", ["new-line"], [URL]
        )
        assert TOKEN not in merged
        assert merged == "0 1 * * * backup\nnew-line\n"

    def test_starts_an_empty_crontab(self):
        assert schedule_mod._merge_crontab("", ["a", "b"], [URL]) == "a\nb\n"

    def test_keeps_blank_lines_between_entries(self):
        merged = schedule_mod._merge_crontab("a\n\nb\n\n", ["new"], [URL])
        assert merged == "a\n\nb\nnew\n"

    def test_replaces_an_entry_whose_url_has_an_escaped_percent(self):
        url = "https://example.com/api/export/checks?datastore=1%2C2"
        old = schedule_mod._cron_line("0 * * * *", url, "/h", "/log")
        merged = schedule_mod._merge_crontab(f"{old}\n", ["new"], [url])
        assert merged == "new\n"


class TestCronLine:
    def test_percent_signs_are_escaped_for_cron(self):
        line = schedule_mod._cron_line(
            "0 * * * *", "https://x/api/export/checks?datastore=1%2C2", "/h", "/log"
        )
        assert "1\\%2C2" in line
        assert "%" not in line.replace("\\%", "")


class TestReadCrontab:
    def test_busybox_without_a_crontab_reads_as_empty(self):
        missing = subprocess.CompletedProcess(
            ["crontab", "-l"],
            1,
            "",
            "crontab: can't open 'root': No such file or directory\n",
        )
        with patch.object(schedule_mod.subprocess, "run", return_value=missing):
            assert schedule_mod._read_crontab() == ""


class TestScheduleLinux:
    def test_existing_jobs_survive_and_token_stays_out_of_crontab(
        self, cli_runner, paths
    ):
        crontab = FakeCrontab("0 1 * * * /usr/local/bin/backup\n")
        result = _run(cli_runner, crontab)
        assert result.exit_code == 0, result.output
        assert crontab.installed.startswith("0 1 * * * /usr/local/bin/backup\n")
        assert TOKEN not in crontab.installed
        assert f"--header @{paths / f'schedule-auth-header-{KEY}'}" in crontab.installed
        assert f"--url '{URL}'" in crontab.installed
        assert TOKEN not in (paths / "schedule-operation.txt").read_text()
        header = (paths / f"schedule-auth-header-{KEY}").read_text()
        assert header == f"Authorization: Bearer {TOKEN}\n"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
    def test_secret_and_record_files_are_owner_only(self, cli_runner, paths):
        record = paths / "schedule-operation.txt"
        record.write_text("old entry with a token\n")
        os.chmod(record, 0o644)
        assert _run(cli_runner, FakeCrontab(None)).exit_code == 0
        for name in (f"schedule-auth-header-{KEY}", "schedule-operation.txt"):
            assert stat.S_IMODE(os.stat(paths / name).st_mode) == 0o600, name

    def test_first_crontab_for_the_user(self, cli_runner, paths):
        crontab = FakeCrontab(None)
        result = _run(cli_runner, crontab, options="all")
        assert result.exit_code == 0, result.output
        assert crontab.installed.count("/usr/bin/curl") == 3

    def test_rescheduling_does_not_duplicate(self, cli_runner, paths):
        first = FakeCrontab(None)
        _run(cli_runner, first)
        second = FakeCrontab(first.installed)
        _run(cli_runner, second)
        assert second.installed.count("/usr/bin/curl") == 1

    def test_unreadable_crontab_is_an_error_and_installs_nothing(
        self, cli_runner, paths
    ):
        def broken(args, **kwargs):
            if args == ["crontab", "-l"]:
                return subprocess.CompletedProcess(args, 1, "", "permission denied")
            raise AssertionError("must not install after a failed read")

        result = _run(cli_runner, broken)
        assert result.exit_code == 1
        assert "permission denied" in (paths / "schedule-errors.txt").read_text()

    def test_each_server_keeps_its_own_token(self, cli_runner, paths, monkeypatch):
        prod = FakeCrontab(None)
        assert _run(cli_runner, prod).exit_code == 0
        monkeypatch.setattr(
            schedule_mod,
            "load_config",
            lambda: {"url": "https://staging.example.com", "token": "staging.token.x"},
        )
        staging = FakeCrontab(prod.installed)
        assert _run(cli_runner, staging).exit_code == 0
        assert staging.installed.count("/usr/bin/curl") == 2
        prod_header = (paths / f"schedule-auth-header-{KEY}").read_text()
        assert prod_header == f"Authorization: Bearer {TOKEN}\n"
        assert f"schedule-auth-header-{KEY}" in staging.installed.splitlines()[0]

    def test_relative_config_home_becomes_absolute(
        self, cli_runner, paths, monkeypatch
    ):
        monkeypatch.chdir(paths)
        monkeypatch.setattr(schedule_mod, "BASE_PATH", "rel-config")
        crontab = FakeCrontab(None)
        assert _run(cli_runner, crontab).exit_code == 0
        header = paths / "rel-config" / f"schedule-auth-header-{KEY}"
        assert f"--header @{header}" in crontab.installed
        assert header.exists()


class TestScheduleOtherSystems:
    def test_windows_script_reads_the_token_file(self, cli_runner, paths):
        result = _run(cli_runner, FakeCrontab(None), system="Windows")
        assert result.exit_code == 0, result.output
        script = (paths / "task_scheduler_script_checks_42.ps1").read_text()
        assert TOKEN not in script
        assert str(paths / f"schedule-token-{KEY}") in script
        assert (paths / f"schedule-token-{KEY}").read_text().strip() == TOKEN

    def test_macos_uses_cron(self, cli_runner, paths):
        crontab = FakeCrontab(None)
        result = _run(cli_runner, crontab, system="Darwin")
        assert result.exit_code == 0, result.output
        assert crontab.installed.count("/usr/bin/curl") == 1

    def test_other_systems_are_refused(self, cli_runner, paths):
        result = _run(cli_runner, FakeCrontab(None), system="FreeBSD")
        assert result.exit_code == 1
        assert "not on FreeBSD" in result.output
