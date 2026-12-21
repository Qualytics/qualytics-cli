"""Tests for the users CLI commands."""

import json
from unittest.mock import MagicMock, patch

import pytest

from qualytics.api.client import QualyticsAPIError, QualyticsClient
from qualytics.qualytics import app


def _api_error(status_code: int, detail: str) -> QualyticsAPIError:
    """The exception the real client raises for this response."""
    resp = MagicMock(ok=False, status_code=status_code, url="https://x/api/users")
    resp.text = json.dumps({"detail": detail})
    try:
        QualyticsClient._raise_for_status(resp)
    except QualyticsAPIError as e:
        return e
    raise AssertionError("expected an API error")


@pytest.fixture
def client():
    client = MagicMock()
    with patch("qualytics.cli.users.get_client", return_value=client):
        yield client


class TestUsersCli:
    def test_list_refused_for_a_member_shows_the_server_reason(
        self, cli_runner, client
    ):
        client.get.side_effect = _api_error(
            403, "Required role(s): ['Manager', 'Admin']"
        )
        result = cli_runner.invoke(app, ["users", "list"])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert (
            "Failed to list users: Permission denied: "
            "Required role(s): ['Manager', 'Admin']" in result.stderr
        )
        assert "expired" not in result.stderr

    def test_get_refused_shows_the_server_reason(self, cli_runner, client):
        client.get.side_effect = _api_error(403, "Required role(s): ['Admin']")
        result = cli_runner.invoke(app, ["users", "get", "--id", "3"])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "Failed to get user 3: Permission denied" in result.stderr

    def test_list_with_an_expired_token_keeps_the_login_hint(self, cli_runner, client):
        client.get.side_effect = _api_error(401, "Token expired")
        result = cli_runner.invoke(app, ["users", "list"])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "qualytics auth login" in result.stderr

    def test_a_reason_with_square_brackets_is_printed_as_is(self, cli_runner, client):
        client.get.side_effect = _api_error(403, "Needs [bold]Admin[/bold] or [/red]")
        result = cli_runner.invoke(app, ["users", "list"])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "Needs [bold]Admin[/bold] or [/red]" in result.stderr
