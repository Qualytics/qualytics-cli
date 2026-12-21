"""Tests for the flows API layer, service layer, and CLI commands."""

import json
from unittest.mock import MagicMock, patch

import pytest

from qualytics.api.client import (
    NotFoundError,
    QualyticsAPIError,
    QualyticsClient,
    ServerError,
)
from qualytics.api.flows import (
    abort_flow_execution,
    execute_flow,
    get_flow,
    get_flow_execution,
    list_all_flows,
    list_flow_executions,
    list_flows,
    set_flow_deactivated,
)
from qualytics.qualytics import app
from qualytics.services.flows import finish_flow_execution, wait_for_flow_execution


def _mock_response(json_data):
    resp = MagicMock()
    resp.json.return_value = json_data
    return resp


def _client(**responses):
    client = MagicMock()
    for method, data in responses.items():
        getattr(client, method).return_value = _mock_response(data)
    return client


FLOW = {"id": 7, "name": "Nightly", "deactivated": False, "trigger_type": "Manual"}
RUNNING = {"id": 90, "flow": {"id": 7}, "result": "running"}
SUCCESS = {"id": 90, "flow": {"id": 7}, "result": "success"}


# ═══════════════════════════════════════════════════════════════════════
# API layer
# ═══════════════════════════════════════════════════════════════════════


class TestListFlows:
    def test_defaults_send_only_pagination(self):
        client = _client(get={"items": [], "total": 0})
        list_flows(client)
        client.get.assert_called_once_with("flows", params={"page": 1, "size": 100})

    def test_filters_are_sent(self):
        client = _client(get={"items": [], "total": 0})
        list_flows(
            client,
            name="Nightly",
            search="night",
            datastore=[1, 2],
            trigger_type=["Manual"],
            tag=["prod"],
            only_deactivated=False,
            system_managed=True,
            sort_created="desc",
        )
        client.get.assert_called_once_with(
            "flows",
            params={
                "page": 1,
                "size": 100,
                "name": "Nightly",
                "search": "night",
                "datastore": [1, 2],
                "trigger_type": ["Manual"],
                "tag": ["prod"],
                "only_deactivated": "false",
                "system_managed": "true",
                "sort_created": "desc",
            },
        )

    def test_list_all_walks_every_page(self):
        client = MagicMock()
        client.get.side_effect = [
            _mock_response({"items": [{"id": i} for i in range(100)], "total": 101}),
            _mock_response({"items": [{"id": 100}], "total": 101}),
        ]
        flows = list_all_flows(client, name="x")
        assert len(flows) == 101
        assert client.get.call_args_list[1].kwargs["params"]["page"] == 2

    def test_list_all_stops_on_an_empty_page(self):
        client = _client(get={"items": [], "total": 5})
        assert list_all_flows(client) == []
        assert client.get.call_count == 1


class TestFlowCalls:
    def test_get_flow(self):
        client = _client(get=FLOW)
        assert get_flow(client, 7) == FLOW
        client.get.assert_called_once_with("flows/7")

    @pytest.mark.parametrize("deactivated", [True, False])
    def test_set_deactivated(self, deactivated):
        client = _client(patch=FLOW)
        set_flow_deactivated(client, 7, deactivated)
        client.patch.assert_called_once_with(
            "flows/7/deactivated", json={"deactivated": deactivated}
        )

    def test_execute(self):
        client = _client(post=RUNNING)
        assert execute_flow(client, 7) == RUNNING
        client.post.assert_called_once_with("flows/7/execute")

    def test_list_executions(self):
        client = _client(get={"items": [], "total": 0})
        list_flow_executions(
            client,
            flow=[7],
            result=["failure"],
            trigger_type=["Manual"],
            created="2026-12-16",
            sort_created="desc",
            page=2,
            size=10,
        )
        client.get.assert_called_once_with(
            "flows/executions",
            params={
                "page": 2,
                "size": 10,
                "flow": [7],
                "result": ["failure"],
                "trigger_type": ["Manual"],
                "created": "2026-12-16",
                "sort_created": "desc",
            },
        )

    def test_get_execution(self):
        client = _client(get=SUCCESS)
        get_flow_execution(client, 90)
        client.get.assert_called_once_with("flows/executions/90")

    def test_abort_execution(self):
        client = _client(post={**RUNNING, "result": "aborted"})
        abort_flow_execution(client, 90)
        client.post.assert_called_once_with("flows/executions/90/abort")


# ═══════════════════════════════════════════════════════════════════════
# Service layer
# ═══════════════════════════════════════════════════════════════════════


class TestWaitForFlowExecution:
    def test_polls_until_finished(self):
        client = MagicMock()
        client.get.side_effect = [_mock_response(RUNNING), _mock_response(SUCCESS)]
        sleeps = []
        result = wait_for_flow_execution(
            client, 90, poll_interval=3, sleep=sleeps.append, clock=lambda: 0
        )
        assert result == SUCCESS
        assert sleeps == [3]

    def test_returns_none_on_timeout(self):
        client = _client(get=RUNNING)
        ticks = iter([0, 5, 11])
        result = wait_for_flow_execution(
            client,
            90,
            poll_interval=1,
            timeout=10,
            sleep=lambda _: None,
            clock=lambda: next(ticks),
        )
        assert result is None

    def test_never_sleeps_past_the_timeout(self):
        client = _client(get=RUNNING)
        now = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        result = wait_for_flow_execution(
            client,
            90,
            poll_interval=300,
            timeout=10,
            sleep=sleep,
            clock=lambda: now[0],
        )
        assert result is None
        assert sleeps == [10]
        assert client.get.call_count == 2


class TestFinishFlowExecution:
    def test_a_finished_run_is_returned_as_is(self):
        client = MagicMock()
        assert finish_flow_execution(client, SUCCESS) == (SUCCESS, False)
        client.get.assert_not_called()

    def test_waits_for_a_running_run(self):
        client = _client(get=SUCCESS)
        assert finish_flow_execution(client, RUNNING) == (SUCCESS, False)

    def test_timeout_is_reported(self):
        client = _client(get=RUNNING)
        with patch(
            "qualytics.services.flows.wait_for_flow_execution", return_value=None
        ):
            assert finish_flow_execution(client, RUNNING, timeout=1) == (RUNNING, True)

    def test_run_that_finishes_after_the_last_poll_is_not_a_timeout(self):
        client = _client(get=SUCCESS)
        with patch(
            "qualytics.services.flows.wait_for_flow_execution", return_value=None
        ):
            assert finish_flow_execution(client, RUNNING, timeout=1) == (
                SUCCESS,
                False,
            )


# ═══════════════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════════════


@pytest.fixture
def client():
    client = MagicMock()
    with patch("qualytics.cli.flows.get_client", return_value=client):
        yield client


class TestFlowsCli:
    def test_list_passes_filters_and_prints_json(self, cli_runner, client):
        client.get.return_value = _mock_response({"items": [FLOW], "total": 1})
        result = cli_runner.invoke(
            app,
            [
                "flows",
                "list",
                "--active",
                "--trigger-type",
                "Manual,Schedule",
                "--datastore-id",
                "1,2",
                "--tag",
                "prod",
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0, result.output
        params = client.get.call_args.kwargs["params"]
        assert params["only_deactivated"] == "false"
        assert params["trigger_type"] == ["Manual", "Schedule"]
        assert params["datastore"] == [1, 2]
        assert params["tag"] == ["prod"]
        assert json.loads(result.stdout) == [FLOW]

    def test_list_rejects_an_unknown_trigger_type(self, cli_runner, client):
        result = cli_runner.invoke(app, ["flows", "list", "--trigger-type", "Cron"])
        assert result.exit_code != 0
        assert "Cron" in result.output
        client.get.assert_not_called()

    def test_list_rejects_a_non_integer_datastore(self, cli_runner, client):
        result = cli_runner.invoke(app, ["flows", "list", "--datastore-id", "a"])
        assert result.exit_code != 0
        client.get.assert_not_called()

    def test_empty_list_prints_an_empty_array(self, cli_runner, client):
        client.get.return_value = _mock_response({"items": [], "total": 0})
        result = cli_runner.invoke(app, ["flows", "list", "--format", "json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []

    def test_get(self, cli_runner, client):
        client.get.return_value = _mock_response(FLOW)
        result = cli_runner.invoke(app, ["flows", "get", "--id", "7", "-f", "json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["name"] == "Nightly"

    def test_get_missing_flow_exits_1(self, cli_runner, client):
        client.get.side_effect = NotFoundError(404, "Flow id: 7 not found")
        result = cli_runner.invoke(app, ["flows", "get", "--id", "7"])
        assert result.exit_code == 1
        assert "Flow id: 7 not found" in result.output

    @pytest.mark.parametrize(
        ("command", "deactivated"), [("activate", False), ("deactivate", True)]
    )
    def test_activate_and_deactivate(self, cli_runner, client, command, deactivated):
        client.patch.return_value = _mock_response({**FLOW, "deactivated": deactivated})
        result = cli_runner.invoke(app, ["flows", command, "--id", "7"])
        assert result.exit_code == 0, result.output
        client.patch.assert_called_once_with(
            "flows/7/deactivated", json={"deactivated": deactivated}
        )
        assert f"{command}d" in result.output

    def test_execute_without_wait(self, cli_runner, client):
        client.post.return_value = _mock_response(RUNNING)
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7", "-f", "json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["result"] == "running"
        client.get.assert_not_called()

    def test_execute_wait_success(self, cli_runner, client):
        client.post.return_value = _mock_response(RUNNING)
        client.get.return_value = _mock_response(SUCCESS)
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7", "--wait"])
        assert result.exit_code == 0

    def test_execute_wait_failure_exits_1(self, cli_runner, client):
        client.post.return_value = _mock_response(RUNNING)
        client.get.return_value = _mock_response({**SUCCESS, "result": "failure"})
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7", "--wait"])
        assert result.exit_code == 1

    def test_execute_wait_keeps_the_run_id_when_a_status_check_fails(
        self, cli_runner, client
    ):
        client.post.return_value = _mock_response(RUNNING)
        client.get.side_effect = ServerError(502, "Bad gateway")
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7", "--wait"])
        assert result.exit_code == 1
        assert "Started flow execution 90" in result.stderr
        assert "Failed to check flow execution 90" in result.stderr
        assert "qualytics flows executions get --id 90" in result.stderr

    def test_execute_wait_keeps_the_run_id_when_the_connection_drops(
        self, cli_runner, client
    ):
        client.post.return_value = _mock_response(RUNNING)
        client.get.side_effect = ConnectionError("Could not connect to the server.")
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7", "--wait"])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert (
            "Failed to check flow execution 90: Could not connect to the server."
            in result.stderr
        )
        assert "qualytics flows executions get --id 90" in result.stderr

    def test_get_reports_a_connection_failure(self, cli_runner, client):
        client.get.side_effect = ConnectionError("Request timed out after 30s.")
        result = cli_runner.invoke(app, ["flows", "get", "--id", "7"])
        assert result.exit_code == 1
        assert "Failed to get flow 7: Request timed out after 30s." in result.stderr

    def test_execute_shows_why_the_server_refused_it(self, cli_runner, client):
        resp = MagicMock(ok=False, status_code=403, url="https://x/api/flows/7/execute")
        resp.text = json.dumps({"detail": "Flow id: 7 is deactivated"})
        try:
            QualyticsClient._raise_for_status(resp)
        except QualyticsAPIError as e:
            client.post.side_effect = e
        result = cli_runner.invoke(app, ["flows", "execute", "--id", "7"])
        assert result.exit_code == 1
        assert "Flow id: 7 is deactivated" in result.stderr
        assert "expired" not in result.stderr
        assert "auth login" not in result.stderr

    def test_execute_rejects_a_zero_poll_interval(self, cli_runner, client):
        result = cli_runner.invoke(
            app, ["flows", "execute", "--id", "7", "--wait", "--poll-interval", "0"]
        )
        assert result.exit_code == 2
        client.post.assert_not_called()


class TestExecutionsCli:
    def test_list_sends_filters_and_one_page(self, cli_runner, client):
        client.get.return_value = _mock_response({"items": [SUCCESS], "total": 12})
        result = cli_runner.invoke(
            app,
            [
                "flows",
                "executions",
                "list",
                "--flow-id",
                "7",
                "--result",
                "success,failure",
                "--size",
                "5",
                "-f",
                "json",
            ],
        )
        assert result.exit_code == 0, result.output
        client.get.assert_called_once()
        params = client.get.call_args.kwargs["params"]
        assert params == {
            "page": 1,
            "size": 5,
            "flow": [7],
            "result": ["success", "failure"],
            "sort_created": "desc",
        }
        assert json.loads(result.stdout) == [SUCCESS]
        assert "1 of 12" in result.output

    def test_list_rejects_an_unknown_result(self, cli_runner, client):
        result = cli_runner.invoke(
            app, ["flows", "executions", "list", "--result", "ok"]
        )
        assert result.exit_code != 0
        client.get.assert_not_called()

    def test_get(self, cli_runner, client):
        client.get.return_value = _mock_response(SUCCESS)
        result = cli_runner.invoke(app, ["flows", "executions", "get", "--id", "90"])
        assert result.exit_code == 0
        client.get.assert_called_once_with("flows/executions/90")

    def test_abort(self, cli_runner, client):
        client.post.return_value = _mock_response({**RUNNING, "result": "aborted"})
        result = cli_runner.invoke(app, ["flows", "executions", "abort", "--id", "90"])
        assert result.exit_code == 0
        client.post.assert_called_once_with("flows/executions/90/abort")
        assert "aborted" in result.output
