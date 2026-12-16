"""Tests for tags — API and CLI."""

from unittest.mock import MagicMock, patch

import pytest

from qualytics.api.client import NotFoundError
from qualytics.api.tags import (
    delete_tag,
    delete_tag_by_id,
    find_tags_by_name,
    get_tag,
    list_tags,
)
from qualytics.qualytics import app


def _mock_client():
    return MagicMock()


# ══════════════════════════════════════════════════════════════════════════
# 1. API LAYER
# ══════════════════════════════════════════════════════════════════════════


class TestTagApi:
    def test_name_routes_quote_the_name(self):
        client = _mock_client()
        client.delete.return_value.content = b""
        get_tag(client, "pii?#")
        delete_tag(client, "pii?#")
        client.get.assert_called_once_with("global-tags/pii%3F%23")
        client.delete.assert_called_once_with("global-tags/pii%3F%23")

    def test_list_passes_name_filter(self):
        client = _mock_client()
        client.get.return_value.json.return_value = {"items": [], "total": 0}
        list_tags(client, name="pii")
        assert client.get.call_args.kwargs["params"]["name"] == "pii"

    def test_find_by_name_keeps_exact_matches(self):
        client = _mock_client()
        client.get.return_value.json.return_value = {
            "items": [
                {"id": 1, "name": "pii"},
                {"id": 2, "name": "pii-strict"},
                {"id": 3, "name": "pii"},
            ],
            "total": 3,
        }
        assert [t["id"] for t in find_tags_by_name(client, "pii")] == [1, 3]

    def test_delete_by_id_uses_the_ui_route(self):
        """POST /global-tags/{id}/delete works for any name (QUA-2869)."""
        client = _mock_client()
        client.post.return_value.content = b""
        result = delete_tag_by_id(client, 7, fallback_name="a/b")
        client.post.assert_called_once_with("global-tags/7/delete")
        client.delete.assert_not_called()
        assert result["success"] is True

    def test_delete_by_id_falls_back_on_older_deployments(self):
        client = _mock_client()
        client.post.side_effect = NotFoundError(404, "Not Found")
        client.delete.return_value.content = b""
        delete_tag_by_id(client, 7, fallback_name="pii")
        client.delete.assert_called_once_with("global-tags/pii")

    def test_delete_by_id_without_fallback_reraises(self):
        client = _mock_client()
        client.post.side_effect = NotFoundError(404, "Not Found")
        with pytest.raises(NotFoundError):
            delete_tag_by_id(client, 7)


# ══════════════════════════════════════════════════════════════════════════
# 2. CLI LAYER
# ══════════════════════════════════════════════════════════════════════════


class TestTagsCreateCLI:
    @patch("qualytics.cli.tags.create_tag")
    @patch("qualytics.cli.tags.get_client")
    def test_team_tag(self, mock_gc, mock_create, cli_runner):
        """Team tags (QUA-2730) carry the owning team's id."""
        mock_gc.return_value = _mock_client()
        mock_create.return_value = {"id": 1, "name": "finance"}
        result = cli_runner.invoke(
            app, ["tags", "create", "--name", "finance", "--team-id", "4"]
        )
        assert result.exit_code == 0
        assert mock_create.call_args.args[1] == {
            "type": "global",
            "name": "finance",
            "team_id": 4,
        }

    @patch("qualytics.cli.tags.create_tag")
    @patch("qualytics.cli.tags.get_client")
    def test_global_tag_sends_no_team(self, mock_gc, mock_create, cli_runner):
        mock_gc.return_value = _mock_client()
        mock_create.return_value = {"id": 1, "name": "pii"}
        result = cli_runner.invoke(app, ["tags", "create", "--name", "pii"])
        assert result.exit_code == 0
        assert "team_id" not in mock_create.call_args.args[1]

    @patch("qualytics.cli.tags.create_tag")
    @patch("qualytics.cli.tags.get_client")
    def test_refused_name_shows_the_reason(self, mock_gc, mock_create, cli_runner):
        """A 422 prints the API's message, not a traceback (seen live on develop)."""
        from qualytics.api.client import QualyticsAPIError

        mock_gc.return_value = _mock_client()
        mock_create.side_effect = QualyticsAPIError(
            422,
            '{"detail":[{"loc":["body","global","name"],'
            '"msg":"Value error, Remove /, ?, #."}]}',
        )
        result = cli_runner.invoke(app, ["tags", "create", "--name", "a/b"])
        assert result.exit_code == 1
        assert "Failed to create tag 'a/b': Value error, Remove /, ?, #." in (
            result.output
        )
        assert result.exception is None or isinstance(result.exception, SystemExit)


class TestTagsDeleteCLI:
    @patch("qualytics.cli.tags.delete_tag_by_id")
    @patch("qualytics.cli.tags.find_tags_by_name")
    @patch("qualytics.cli.tags.get_client")
    def test_delete_by_name_resolves_the_id(
        self, mock_gc, mock_find, mock_delete, cli_runner
    ):
        mock_gc.return_value = _mock_client()
        mock_find.return_value = [{"id": 9, "name": "a/b"}]
        result = cli_runner.invoke(app, ["tags", "delete", "--name", "a/b"])
        assert result.exit_code == 0
        assert mock_delete.call_args.args[1] == 9
        assert mock_delete.call_args.kwargs["fallback_name"] == "a/b"

    @patch("qualytics.cli.tags.delete_tag_by_id")
    @patch("qualytics.cli.tags.find_tags_by_name")
    @patch("qualytics.cli.tags.get_client")
    def test_delete_by_id_skips_lookup(
        self, mock_gc, mock_find, mock_delete, cli_runner
    ):
        mock_gc.return_value = _mock_client()
        result = cli_runner.invoke(app, ["tags", "delete", "--id", "9"])
        assert result.exit_code == 0
        mock_find.assert_not_called()
        assert mock_delete.call_args.args[1] == 9
        assert mock_delete.call_args.kwargs["fallback_name"] is None

    @patch("qualytics.cli.tags.delete_tag_by_id")
    @patch("qualytics.cli.tags.find_tags_by_name")
    @patch("qualytics.cli.tags.get_client")
    def test_shared_name_asks_for_id(self, mock_gc, mock_find, mock_delete, cli_runner):
        mock_gc.return_value = _mock_client()
        mock_find.return_value = [{"id": 1, "name": "pii"}, {"id": 2, "name": "pii"}]
        result = cli_runner.invoke(app, ["tags", "delete", "--name", "pii"])
        assert result.exit_code == 1
        assert "IDs 1, 2" in result.output
        mock_delete.assert_not_called()

    @patch("qualytics.cli.tags.find_tags_by_name")
    @patch("qualytics.cli.tags.get_client")
    def test_unknown_name(self, mock_gc, mock_find, cli_runner):
        mock_gc.return_value = _mock_client()
        mock_find.return_value = []
        result = cli_runner.invoke(app, ["tags", "delete", "--name", "nope"])
        assert result.exit_code == 1
        assert "not found" in result.output

    def test_requires_exactly_one_selector(self, cli_runner):
        assert cli_runner.invoke(app, ["tags", "delete"]).exit_code == 1
        result = cli_runner.invoke(app, ["tags", "delete", "--name", "x", "--id", "1"])
        assert result.exit_code == 1

    @patch("qualytics.cli.tags.delete_tag_by_id")
    @patch("qualytics.cli.tags.find_tags_by_name")
    @patch("qualytics.cli.tags.get_client")
    def test_api_error_is_reported(self, mock_gc, mock_find, mock_delete, cli_runner):
        mock_gc.return_value = _mock_client()
        mock_find.return_value = [{"id": 9, "name": "pii"}]
        mock_delete.side_effect = NotFoundError(404, "Tag not found")
        result = cli_runner.invoke(app, ["tags", "delete", "--name", "pii"])
        assert result.exit_code == 1
        assert "Failed to delete tag 'pii'" in result.output
