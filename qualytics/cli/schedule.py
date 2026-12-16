"""CLI commands for scheduling operations."""

import hashlib
import os
import platform
import shlex
import subprocess
import typer
from datetime import datetime
from urllib.parse import urlencode
from croniter import croniter
from rich import print

from ..config import (
    BASE_PATH,
    CRONTAB_ERROR_PATH,
    CRONTAB_COMMANDS_PATH,
    load_config,
    is_token_valid,
    write_private_file,
)
from ..utils import validate_and_format_url


from . import add_suggestion_callback

# Create Typer instance for schedule
schedule_app = typer.Typer(name="schedule", help="Manage scheduled operations")
add_suggestion_callback(schedule_app, "schedule")


def _schedule_dir() -> str:
    """The config folder as an absolute path: cron runs from $HOME and expands no ``~``."""
    return os.path.abspath(os.path.expanduser(BASE_PATH))


def _server_key(base_url: str) -> str:
    return hashlib.sha1(base_url.encode("utf-8")).hexdigest()[:12]


# The token lives in owner-only files that the scheduled job reads at run time,
# never in the crontab, the command line (visible in `ps`) or the scripts. There
# is one file per server, so scheduling against a second deployment does not
# swap the token the first one's jobs send.
def _header_path(base_url: str) -> str:
    return os.path.join(
        _schedule_dir(), f"schedule-auth-header-{_server_key(base_url)}"
    )


def _token_path(base_url: str) -> str:
    return os.path.join(_schedule_dir(), f"schedule-token-{_server_key(base_url)}")


def _cron_escape(text: str) -> str:
    """Cron turns an unescaped ``%`` in a command into a newline."""
    return text.replace("%", "\\%")


def _url_markers(export_url: str) -> list[str]:
    """How an entry for *export_url* reads in a crontab, escaped or (older CLIs) not."""
    marker = f"--url {shlex.quote(export_url)}"
    return [_cron_escape(marker), marker]


def _build_export_url(
    base_url: str, option: str, datastore: str, containers: list[int] | None
) -> str:
    query: list[tuple[str, str | int]] = [("datastore", datastore)]
    query.extend(("containers", container) for container in containers or [])
    return f"{base_url}export/{option}?{urlencode(query)}"


def _cron_line(
    crontab_expression: str, export_url: str, header_path: str, log_file_path: str
) -> str:
    """One crontab entry that POSTs to *export_url* with the token read from a file."""
    command = (
        "/usr/bin/curl --silent --show-error --request POST "
        f"--url {shlex.quote(export_url)} "
        f"--header @{shlex.quote(header_path)} "
        f">> {shlex.quote(log_file_path)} 2>&1"
    )
    return f"{crontab_expression} {_cron_escape(command)}"


def _merge_crontab(existing: str, new_lines: list[str], export_urls: list[str]) -> str:
    """Return *existing* with *new_lines* added.

    Every other entry is kept. An earlier entry for the same export URL is
    replaced, so re-scheduling an export moves it instead of running it twice,
    and entries from older CLI versions, which carried the token inline, go away.
    """
    markers = [marker for url in export_urls for marker in _url_markers(url)]
    kept = [
        line
        for line in existing.splitlines()
        if not any(marker in line for marker in markers)
    ]
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept + new_lines) + "\n"


def _read_crontab() -> str:
    """Current user's crontab, or "" when there is none yet."""
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout
    error = result.stderr.lower()
    # Vixie/cronie: "no crontab for <user>"; BusyBox: "can't open '<user>': No such file".
    if "no crontab" in error or ("can't open" in error and "no such file" in error):
        return ""
    raise subprocess.CalledProcessError(
        result.returncode, ["crontab", "-l"], result.stdout, result.stderr
    )


def _powershell_script(export_url: str, token_path: str) -> str:
    token_path = token_path.replace("'", "''")
    url = export_url.replace("'", "''")
    return (
        f"$token = (Get-Content -Raw -LiteralPath '{token_path}').Trim()\n"
        f"Invoke-RestMethod -Method 'Post' -Uri '{url}' "
        "-Headers @{'Authorization' = \"Bearer $token\"; "
        "'Content-Type' = 'application/json'}\n"
    )


@schedule_app.command("export-metadata")
def schedule(
    crontab_expression: str = typer.Option(
        ...,
        "--crontab",
        help="Crontab expression inside quotes, specifying when the task should run. Example: '0 * * * *' ",
    ),
    datastore: str = typer.Option(..., "--datastore", help="The datastore ID"),
    containers: str | None = typer.Option(
        None,
        "--containers",
        help='Comma-separated list of containers IDs or array-like format. Example: "1, 2, 3" or "[1,2,3]"',
    ),
    options: str = typer.Option(
        ...,
        "--options",
        help="Comma-separated list of op to export or all for everything. Example: anomalies, checks, field-profiles or all",
    ),
):
    """Schedule recurring metadata exports.

    Linux and macOS add crontab entries (other entries are kept); Windows writes
    PowerShell scripts for Task Scheduler. The token is stored in an
    owner-only file in the config folder, which running this command again
    refreshes after a new login.
    """
    # Validate the crontab expression
    try:
        croniter(crontab_expression)
    except ValueError:
        print(
            "[bold red] WARNING: Invalid crontab expression. Please provide a valid expression. [/bold red]"
        )
        return
    if containers:
        containers = [int(x.strip()) for x in containers.strip("[]").split(",")]

    if "all" in options:
        # If "all" is specified, include all metadata types
        options = ["anomalies", "checks", "field-profiles"]
    elif "," in options:
        options = [str(x.strip()) for x in options.strip("[]").split(",")]
    else:
        options = [options]

    config = load_config()
    base_url = validate_and_format_url(config["url"])
    token = is_token_valid(config["token"])
    if not token:
        return

    operating_system = platform.system()
    export_urls = [
        _build_export_url(base_url, option, datastore, containers) for option in options
    ]

    if operating_system == "Windows":
        token_path = _token_path(base_url)
        write_private_file(token_path, token + "\n")
        for option, export_url in zip(options, export_urls):
            script_location = os.path.join(
                _schedule_dir(), f"task_scheduler_script_{option}_{datastore}.ps1"
            )
            write_private_file(
                script_location, _powershell_script(export_url, token_path)
            )
            print(
                f"[bold green]PowerShell script successfully created! Please check the script at: {script_location}[/bold green]"
            )
        return

    if operating_system not in ("Linux", "Darwin"):
        print(
            f"[bold red]Scheduling is supported on Linux and macOS (cron) and Windows; not on {operating_system}.[/bold red]"
        )
        raise typer.Exit(code=1)

    header_path = _header_path(base_url)
    write_private_file(header_path, f"Authorization: Bearer {token}\n")
    new_lines = [
        _cron_line(
            crontab_expression,
            export_url,
            header_path,
            os.path.join(_schedule_dir(), f"schedule_{option}.txt"),
        )
        for option, export_url in zip(options, export_urls)
    ]
    try:
        crontab = _merge_crontab(_read_crontab(), new_lines, export_urls)
        subprocess.run(["crontab", "-"], input=crontab, text=True, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(
            f"[bold red] WARNING: There was an error in the crontab command. Please check the path: {CRONTAB_ERROR_PATH} [/bold red]"
        )
        detail = getattr(e, "stderr", None) or e
        with open(CRONTAB_ERROR_PATH, "a") as error_file:
            current_datetime = datetime.now().strftime("[%m-%d-%Y %H:%M:%S]")
            error_file.write(
                f"{current_datetime} : Error executing crontab command: {detail}\n"
            )
        raise typer.Exit(code=1)

    # A record of what this CLI scheduled. It holds no token now, but entries
    # written by older versions did, so the file is kept owner-only.
    fd = os.open(CRONTAB_COMMANDS_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.chmod(CRONTAB_COMMANDS_PATH, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, "a") as file:
        file.write("\n".join(new_lines) + "\n")
    print(
        f"[bold green]Crontab successfully created! Please check the cronjobs in {CRONTAB_COMMANDS_PATH} or run `crontab -l` to list all cronjobs[/bold green]"
    )


# ========================================== RUN_OPERATION_APP COMMANDS =================================================================
