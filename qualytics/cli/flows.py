"""CLI commands for flows and flow executions."""

from collections.abc import Iterator
from contextlib import contextmanager

import typer

from ..api.client import QualyticsAPIError, get_client
from ..api.flows import (
    abort_flow_execution,
    execute_flow,
    get_flow,
    get_flow_execution,
    list_all_flows,
    list_flow_executions,
    set_flow_deactivated,
)
from ..services.flows import (
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TIMEOUT,
    finish_flow_execution,
    is_finished,
)
from ..utils.serialization import OutputFormat, format_for_display

from . import add_suggestion_callback
from .output import err_console
from .progress import status

flows_app = typer.Typer(name="flows", help="List, run and manage flows")
add_suggestion_callback(flows_app, "flows")

executions_app = typer.Typer(
    name="executions", help="List, get and abort flow executions"
)
add_suggestion_callback(executions_app, "flows executions")
flows_app.add_typer(executions_app, name="executions")

_TRIGGER_TYPES = {
    "Anomaly",
    "AnomalyStatusChange",
    "Manual",
    "Operation",
    "PartitionScan",
    "Schedule",
}
_EXECUTION_RESULTS = {"success", "failure", "aborted", "running"}


# ── helpers ──────────────────────────────────────────────────────────────


def _parse_comma_list(value: str | None) -> list[str] | None:
    """Parse 'a,b' or '[a,b]' into a list of stripped strings; None stays None."""
    if value is None:
        return None
    return [x.strip() for x in value.strip("[]").split(",") if x.strip()]


def _parse_int_list(value: str | None, option: str) -> list[int] | None:
    items = _parse_comma_list(value)
    if items is None:
        return None
    try:
        return [int(x) for x in items]
    except ValueError:
        raise typer.BadParameter(f"{option} takes comma-separated integer IDs")


def _check_choices(values: list[str] | None, valid: set[str], option: str) -> None:
    unknown = sorted(set(values or []) - valid)
    if unknown:
        raise typer.BadParameter(
            f"{option}: unknown value(s) {', '.join(unknown)}. "
            f"Valid: {', '.join(sorted(valid))}"
        )


@contextmanager
def _api_errors(action: str, hint: str | None = None) -> Iterator[None]:
    """Turn an API or network error into a one-line message (plus an optional hint) and exit 1."""
    try:
        yield
    except (QualyticsAPIError, ConnectionError) as e:
        # The client raises the built-in ConnectionError (no .message) for
        # connection, SSL and timeout failures.
        message = e.message if isinstance(e, QualyticsAPIError) else str(e)
        err_console.print(f"[red]Failed to {action}: {message}[/red]")
        if hint:
            err_console.print(f"[yellow]{hint}[/yellow]")
        raise typer.Exit(code=1)


_FORMAT_OPTION = typer.Option(
    OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
)


# ── flows ────────────────────────────────────────────────────────────────


@flows_app.command("list")
def flows_list(
    name: str | None = typer.Option(None, "--name", help="Exact flow name"),
    search: str | None = typer.Option(
        None, "--search", help="Part of the flow name, or its ID"
    ),
    datastore_id: str | None = typer.Option(
        None,
        "--datastore-id",
        help="Comma-separated datastore IDs the flows touch",
    ),
    trigger_type: str | None = typer.Option(
        None,
        "--trigger-type",
        help="Comma-separated trigger types: Anomaly, AnomalyStatusChange, "
        "Manual, Operation, PartitionScan, Schedule",
    ),
    tag: str | None = typer.Option(
        None, "--tag", help="Comma-separated tag names the trigger filters on"
    ),
    deactivated: bool | None = typer.Option(
        None,
        "--deactivated/--active",
        help="Only deactivated flows, or only active ones (omit for both)",
    ),
    system_managed: bool | None = typer.Option(
        None,
        "--system-managed/--user-managed",
        help="Only flows Qualytics manages, or only the others (omit for both)",
    ),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """List flows, most recently created first."""
    trigger_types = _parse_comma_list(trigger_type)
    _check_choices(trigger_types, _TRIGGER_TYPES, "--trigger-type")
    datastores = _parse_int_list(datastore_id, "--datastore-id")
    client = get_client()

    with _api_errors("list flows"), status("[bold cyan]Fetching flows...[/bold cyan]"):
        flows = list_all_flows(
            client,
            name=name,
            search=search,
            datastore=datastores,
            trigger_type=trigger_types,
            tag=_parse_comma_list(tag),
            only_deactivated=deactivated,
            system_managed=system_managed,
        )

    # An empty result still prints [] so stdout stays parseable.
    if not flows:
        err_console.print("[yellow]No flows found.[/yellow]")
    else:
        err_console.print(f"[bold]Found {len(flows)} flow(s).[/bold]\n")
    typer.echo(format_for_display(flows, fmt))


@flows_app.command("get")
def flows_get(
    flow_id: int = typer.Option(..., "--id", help="Flow ID"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Get a flow by ID, with its trigger filters and actions."""
    client = get_client()
    with _api_errors(f"get flow {flow_id}"):
        result = get_flow(client, flow_id)
    typer.echo(format_for_display(result, fmt))


def _set_deactivated(flow_id: int, deactivated: bool, fmt: OutputFormat) -> None:
    verb = "deactivate" if deactivated else "activate"
    client = get_client()
    with _api_errors(f"{verb} flow {flow_id}"):
        result = set_flow_deactivated(client, flow_id, deactivated)
    err_console.print(
        f"[green]Flow {flow_id} ({result.get('name')}) {verb}d.[/green]\n"
    )
    typer.echo(format_for_display(result, fmt))


@flows_app.command("activate")
def flows_activate(
    flow_id: int = typer.Option(..., "--id", help="Flow ID"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Activate a flow so its trigger runs it again."""
    _set_deactivated(flow_id, False, fmt)


@flows_app.command("deactivate")
def flows_deactivate(
    flow_id: int = typer.Option(..., "--id", help="Flow ID"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Deactivate a flow so its trigger no longer runs it."""
    _set_deactivated(flow_id, True, fmt)


@flows_app.command("execute")
def flows_execute(
    flow_id: int = typer.Option(..., "--id", help="Flow ID"),
    wait: bool = typer.Option(
        False, "--wait", help="Wait for the run to finish and exit 1 unless it succeeds"
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        min=1,
        help="Seconds between status checks with --wait",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait with --wait (default: 1800 = 30 min)",
    ),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Run a flow now, whatever its trigger."""
    client = get_client()
    with _api_errors(f"execute flow {flow_id}"):
        execution = execute_flow(client, flow_id)
    timed_out = False
    if wait and not is_finished(execution):
        execution_id = execution.get("id")
        # Name the run before waiting, so a failed status check still leaves its ID.
        err_console.print(f"Started flow execution {execution_id}")
        with (
            _api_errors(
                f"check flow execution {execution_id}",
                hint=f"Check it with 'qualytics flows executions get --id {execution_id}'.",
            ),
            status(f"[bold cyan]Running flow {flow_id}...[/bold cyan]"),
        ):
            execution, timed_out = finish_flow_execution(
                client, execution, poll_interval=poll_interval, timeout=timeout
            )

    result = execution.get("result")
    err_console.print(f"[bold]Flow execution {execution.get('id')}: {result}[/bold]\n")
    typer.echo(format_for_display(execution, fmt))
    if timed_out:
        err_console.print(
            f"[yellow]Still running after {timeout}s. Check it with "
            f"'qualytics flows executions get --id {execution.get('id')}'.[/yellow]"
        )
        raise typer.Exit(code=1)
    if wait and result != "success":
        raise typer.Exit(code=1)


# ── executions ───────────────────────────────────────────────────────────


@executions_app.command("list")
def executions_list(
    flow_id: str | None = typer.Option(
        None, "--flow-id", help="Comma-separated flow IDs"
    ),
    result: str | None = typer.Option(
        None,
        "--result",
        help="Comma-separated results: success, failure, aborted, running",
    ),
    trigger_type: str | None = typer.Option(
        None,
        "--trigger-type",
        help="Comma-separated trigger types: Anomaly, AnomalyStatusChange, "
        "Manual, Operation, PartitionScan, Schedule",
    ),
    created: str | None = typer.Option(
        None, "--created", help="Only runs created on this date (YYYY-MM-DD)"
    ),
    page: int = typer.Option(1, "--page", min=1, help="Page number"),
    size: int = typer.Option(50, "--size", min=1, max=100, help="Runs per page"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """List flow executions, most recent first, one page at a time."""
    results = _parse_comma_list(result)
    _check_choices(results, _EXECUTION_RESULTS, "--result")
    trigger_types = _parse_comma_list(trigger_type)
    _check_choices(trigger_types, _TRIGGER_TYPES, "--trigger-type")
    flows = _parse_int_list(flow_id, "--flow-id")
    client = get_client()

    with (
        _api_errors("list flow executions"),
        status("[bold cyan]Fetching flow executions...[/bold cyan]"),
    ):
        data = list_flow_executions(
            client,
            flow=flows,
            result=results,
            trigger_type=trigger_types,
            created=created,
            sort_created="desc",
            page=page,
            size=size,
        )

    items = data.get("items", [])
    total = data.get("total", len(items))
    if not items:
        err_console.print("[yellow]No flow executions found.[/yellow]")
    else:
        err_console.print(
            f"[bold]Showing {len(items)} of {total} flow execution(s) "
            f"(page {page}).[/bold]\n"
        )
    typer.echo(format_for_display(items, fmt))


@executions_app.command("get")
def executions_get(
    execution_id: int = typer.Option(..., "--id", help="Flow execution ID"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Get a flow execution by ID, with its action executions."""
    client = get_client()
    with _api_errors(f"get flow execution {execution_id}"):
        result = get_flow_execution(client, execution_id)
    typer.echo(format_for_display(result, fmt))


@executions_app.command("abort")
def executions_abort(
    execution_id: int = typer.Option(..., "--id", help="Flow execution ID"),
    fmt: OutputFormat = _FORMAT_OPTION,
):
    """Abort a running flow execution and the operations its actions started."""
    client = get_client()
    with _api_errors(f"abort flow execution {execution_id}"):
        result = abort_flow_execution(client, execution_id)
    err_console.print(
        f"[green]Flow execution {execution_id}: {result.get('result')}[/green]\n"
    )
    typer.echo(format_for_display(result, fmt))
