"""CLI commands for datastore operations (sync, profile, scan, materialize, export)."""

from datetime import datetime

import typer
from rich import print

from ..api.client import get_client
from ..api.operations import abort_operation, get_operation, list_all_operations
from ..services.operations import (
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TIMEOUT,
    run_sync,
    run_export,
    run_materialize,
    run_profile,
    run_scan,
)
from ..utils import OutputFormat, format_for_display

from . import add_suggestion_callback
from .output import err_console
from . import progress

operations_app = typer.Typer(
    name="operations",
    help="Trigger and monitor operations",
)
add_suggestion_callback(operations_app, "operations")

_VALID_REMEDIATION = {"append", "overwrite", "none"}
_VALID_ASSET_TYPES = {"anomalies", "checks", "profiles"}
_VALID_AI_EFFORT = {
    "off",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "0",
    "1",
    "2",
    "3",
    "4",
    "5",
}


# ── helpers ──────────────────────────────────────────────────────────────


def _parse_comma_list(value: str) -> list[str]:
    """Parse '1,2,3' or '[1,2,3]' into a list of stripped strings."""
    return [x.strip() for x in value.strip("[]").split(",") if x.strip()]


def _parse_check_variables(values: list[str] | None) -> dict[str, str] | None:
    """Turn repeated NAME=VALUE options into the scan's check_variables."""
    if not values:
        return None
    variables: dict[str, str] = {}
    for item in values:
        name, sep, value = item.partition("=")
        name = name.strip()
        if not sep or not name:
            raise ValueError(f"--check-variable expects NAME=VALUE, got '{item}'.")
        variables[name] = value
    return variables


def _parse_int_list(value: str) -> list[int]:
    """Parse '1,2,3' or '[1,2,3]' into a list of ints."""
    return [int(x) for x in _parse_comma_list(value)]


# ── sync ────────────────────────────────────────────────────────────────


@operations_app.command("sync")
def sync_operation(
    datastore_id: str = typer.Option(
        ...,
        "--datastore-id",
        help="Comma-separated list of Datastore IDs",
    ),
    include: str | None = typer.Option(
        None,
        "--include",
        help='Comma-separated include types. Example: "table,view"',
    ),
    prune: bool = typer.Option(
        False,
        "--prune",
        help="Prune containers not found during sync",
    ),
    recreate: bool = typer.Option(
        False,
        "--recreate",
        help="Drop and recreate all containers",
    ),
    background: bool = typer.Option(
        False,
        "--background",
        help="Start operation without waiting for completion",
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        help="Seconds between status checks when waiting for completion",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait for completion (default: 1800 = 30 min)",
    ),
):
    """Trigger a sync operation for the specified datastores."""
    datastore_ids = _parse_int_list(datastore_id)
    client = get_client()
    include_list = _parse_comma_list(include) if include else None
    run_sync(
        client,
        datastore_ids,
        include_list,
        prune,
        recreate,
        background,
        poll_interval=poll_interval,
        timeout=timeout,
    )


# ── profile ──────────────────────────────────────────────────────────────


@operations_app.command("profile")
def profile_operation(
    datastore_id: str = typer.Option(
        ...,
        "--datastore-id",
        help="Comma-separated list of Datastore IDs",
    ),
    container_names: str | None = typer.Option(
        None,
        "--container-names",
        help='Comma-separated container names. Example: "orders,customers"',
    ),
    container_tags: str | None = typer.Option(
        None,
        "--container-tags",
        help='Comma-separated container tags. Example: "production,finance"',
    ),
    ai_effort: str | None = typer.Option(
        None,
        "--ai-effort",
        help="AI Effort level: off, low, medium, high, xhigh, max",
    ),
    inference_threshold: str | None = typer.Option(
        None,
        "--inference-threshold",
        help="Deprecated: use --ai-effort",
        hidden=True,
    ),
    infer_as_draft: bool = typer.Option(
        False,
        "--infer-as-draft",
        help="Create AI managed checks as draft",
    ),
    max_records_analyzed_per_partition: int | None = typer.Option(
        None,
        "--max-records-analyzed-per-partition",
        help="Max records analyzed per partition (-1 for unlimited)",
    ),
    max_count_testing_sample: int | None = typer.Option(
        None,
        "--max-count-testing-sample",
        help="Records accumulated for validation of AI managed checks (max 100000)",
    ),
    percent_testing_threshold: float | None = typer.Option(
        None, "--percent-testing-threshold", help="Percent of testing threshold"
    ),
    high_correlation_threshold: float | None = typer.Option(
        None, "--high-correlation-threshold", help="Correlation threshold"
    ),
    greater_than_time: datetime | None = typer.Option(
        None,
        "--greater-than-time",
        help="Incremental: only rows with field value greater than this time (YYYY-MM-DDTHH:MM:SS)",
    ),
    greater_than_batch: float | None = typer.Option(
        None,
        "--greater-than-batch",
        help="Incremental: only rows with field value greater than this number",
    ),
    histogram_max_distinct_values: int | None = typer.Option(
        None,
        "--histogram-max-distinct-values",
        help="Max distinct values for histogram",
    ),
    background: bool = typer.Option(
        False,
        "--background",
        help="Start operation without waiting for completion",
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        help="Seconds between status checks when waiting for completion",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait for completion (default: 1800 = 30 min)",
    ),
):
    """Trigger a profile operation for the specified datastores."""
    datastore_ids = _parse_int_list(datastore_id)
    client = get_client()

    if inference_threshold is not None:
        print(
            "[bold yellow]--inference-threshold is deprecated, use --ai-effort instead.[/bold yellow]"
        )
        if ai_effort is None:
            ai_effort = inference_threshold

    if ai_effort is not None:
        ai_effort = ai_effort.lower()
        if ai_effort not in _VALID_AI_EFFORT:
            print(
                "[bold red]--ai-effort must be one of: off, low, medium, high, xhigh, max[/bold red]"
            )
            raise typer.Exit(code=1)

    if (
        max_records_analyzed_per_partition is not None
        and max_records_analyzed_per_partition < -1
    ):
        print(
            "[bold red]--max-records-analyzed-per-partition must be >= -1.[/bold red]"
        )
        raise typer.Exit(code=1)

    names_list = _parse_comma_list(container_names) if container_names else None
    tags_list = _parse_comma_list(container_tags) if container_tags else None
    gt_time = (
        greater_than_time.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if greater_than_time
        else None
    )

    run_profile(
        client=client,
        datastore_ids=datastore_ids,
        container_names=names_list,
        container_tags=tags_list,
        ai_effort=ai_effort,
        infer_as_draft=infer_as_draft if infer_as_draft else None,
        max_records_analyzed_per_partition=max_records_analyzed_per_partition,
        max_count_testing_sample=max_count_testing_sample,
        percent_testing_threshold=percent_testing_threshold,
        high_correlation_threshold=high_correlation_threshold,
        greater_than_time=gt_time,
        greater_than_batch=greater_than_batch,
        histogram_max_distinct_values=histogram_max_distinct_values,
        background=background,
        poll_interval=poll_interval,
        timeout=timeout,
    )


# ── scan ─────────────────────────────────────────────────────────────────


@operations_app.command("scan")
def scan_operation(
    datastore_id: str = typer.Option(
        ...,
        "--datastore-id",
        help="Comma-separated list of Datastore IDs",
    ),
    container_names: str | None = typer.Option(
        None,
        "--container-names",
        help='Comma-separated container names. Example: "orders,customers"',
    ),
    container_tags: str | None = typer.Option(
        None,
        "--container-tags",
        help='Comma-separated container tags. Example: "production,finance"',
    ),
    incremental: bool = typer.Option(
        False,
        "--incremental",
        help="Process only new or updated records since last scan",
    ),
    remediation: str | None = typer.Option(
        None,
        "--remediation",
        help="Deprecated: configure remediation on the datastore instead",
    ),
    max_records_analyzed_per_partition: int | None = typer.Option(
        None,
        "--max-records-analyzed-per-partition",
        help="Max records analyzed per partition (-1 for unlimited)",
    ),
    enrichment_source_record_limit: int | None = typer.Option(
        None,
        "--enrichment-source-record-limit",
        help="Limit of enrichment source records per run (>= 1)",
    ),
    auto_resolve_passed_anomalies: bool | None = typer.Option(
        None,
        "--auto-resolve-passed-anomalies/--no-auto-resolve-passed-anomalies",
        help=(
            "Auto-resolve open anomalies whose fingerprint no longer fails. "
            "Server default is on. Silently forced off for incremental scans "
            "and for scans with a starting threshold."
        ),
    ),
    greater_than_time: datetime | None = typer.Option(
        None,
        "--greater-than-time",
        help=(
            "Starting threshold: only rows whose incremental field is greater "
            "than this time (YYYY-MM-DDTHH:MM:SS). Applies to full and "
            "incremental scans. Not with --greater-than-batch"
        ),
    ),
    greater_than_batch: float | None = typer.Option(
        None,
        "--greater-than-batch",
        help=(
            "Starting threshold: only rows whose incremental field is greater "
            "than this number. Applies to full and incremental scans. "
            "Not with --greater-than-time"
        ),
    ),
    check_variable: list[str] | None = typer.Option(
        None,
        "--check-variable",
        help=(
            "NAME=VALUE for a {{ NAME }} placeholder in check filters and "
            "computed SQL; overrides the container's default. Repeatable"
        ),
    ),
    background: bool = typer.Option(
        False,
        "--background",
        help="Start operation without waiting for completion",
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        help="Seconds between status checks when waiting for completion",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait for completion (default: 1800 = 30 min)",
    ),
):
    """Trigger a scan operation for the specified datastores."""
    datastore_ids = _parse_int_list(datastore_id)
    client = get_client()

    if (
        enrichment_source_record_limit is not None
        and enrichment_source_record_limit < 1
    ):
        print("[bold red]--enrichment-source-record-limit must be >= 1.[/bold red]")
        raise typer.Exit(code=1)
    if (
        max_records_analyzed_per_partition is not None
        and max_records_analyzed_per_partition < -1
    ):
        print(
            "[bold red]--max-records-analyzed-per-partition must be >= -1.[/bold red]"
        )
        raise typer.Exit(code=1)
    if remediation is not None and remediation not in _VALID_REMEDIATION:
        print(
            f"[bold red]--remediation must be one of: {', '.join(sorted(_VALID_REMEDIATION))}.[/bold red]"
        )
        raise typer.Exit(code=1)
    if remediation not in (None, "none"):
        print(
            "[bold red]--remediation is no longer accepted for scan operations. "
            "Set it with 'qualytics datastores update --id <ID> "
            "--enrichment-remediation-strategy <VALUE>', then rerun the scan "
            "without --remediation.[/bold red]"
        )
        raise typer.Exit(code=1)
    if remediation == "none":
        print(
            "[yellow]--remediation none is deprecated and is no longer sent to "
            "the API.[/yellow]"
        )

    if greater_than_time is not None and greater_than_batch is not None:
        print(
            "[bold red]--greater-than-time and --greater-than-batch are mutually "
            "exclusive. Send one or the other.[/bold red]"
        )
        raise typer.Exit(code=1)
    try:
        variables = _parse_check_variables(check_variable)
    except ValueError as e:
        print(f"[bold red]{e}[/bold red]")
        raise typer.Exit(code=1)

    names_list = _parse_comma_list(container_names) if container_names else None
    tags_list = _parse_comma_list(container_tags) if container_tags else None
    gt_time = (
        greater_than_time.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        if greater_than_time
        else None
    )

    run_scan(
        client=client,
        datastore_ids=datastore_ids,
        container_names=names_list,
        container_tags=tags_list,
        incremental=incremental if incremental else None,
        remediation=None,
        max_records_analyzed_per_partition=max_records_analyzed_per_partition,
        enrichment_source_record_limit=enrichment_source_record_limit,
        auto_resolve_passed_anomalies=auto_resolve_passed_anomalies,
        greater_than_time=gt_time,
        greater_than_batch=greater_than_batch,
        background=background,
        poll_interval=poll_interval,
        timeout=timeout,
        check_variables=variables,
    )


# ── materialize ──────────────────────────────────────────────────────────


@operations_app.command("materialize")
def materialize_operation(
    datastore_id: str = typer.Option(
        ...,
        "--datastore-id",
        help="Comma-separated list of Datastore IDs",
    ),
    container_names: str | None = typer.Option(
        None,
        "--container-names",
        help='Comma-separated container names. Example: "orders,customers"',
    ),
    container_tags: str | None = typer.Option(
        None,
        "--container-tags",
        help='Comma-separated container tags. Example: "production,finance"',
    ),
    max_records_per_partition: int | None = typer.Option(
        None,
        "--max-records-per-partition",
        help="Max records per partition (-1 for unlimited)",
    ),
    background: bool = typer.Option(
        False,
        "--background",
        help="Start operation without waiting for completion",
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        help="Seconds between status checks when waiting for completion",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait for completion (default: 1800 = 30 min)",
    ),
):
    """Trigger a materialize operation for computed containers."""
    datastore_ids = _parse_int_list(datastore_id)
    client = get_client()
    names_list = _parse_comma_list(container_names) if container_names else None
    tags_list = _parse_comma_list(container_tags) if container_tags else None
    run_materialize(
        client,
        datastore_ids,
        names_list,
        tags_list,
        max_records_per_partition,
        background,
        poll_interval=poll_interval,
        timeout=timeout,
    )


# ── export ───────────────────────────────────────────────────────────────


@operations_app.command("export")
def export_operation(
    datastore_id: str = typer.Option(
        ...,
        "--datastore-id",
        help="Comma-separated list of Datastore IDs",
    ),
    asset_type: str = typer.Option(
        ...,
        "--asset-type",
        help="Asset type to export: anomalies, checks, or profiles",
    ),
    container_ids: str | None = typer.Option(
        None,
        "--container-ids",
        help="Comma-separated container IDs to export",
    ),
    container_tags: str | None = typer.Option(
        None,
        "--container-tags",
        help="Comma-separated container tags to export",
    ),
    include_deleted: bool = typer.Option(
        False,
        "--include-deleted",
        help="Include deleted items in export",
    ),
    background: bool = typer.Option(
        False,
        "--background",
        help="Start operation without waiting for completion",
    ),
    poll_interval: int = typer.Option(
        DEFAULT_POLL_INTERVAL,
        "--poll-interval",
        help="Seconds between status checks when waiting for completion",
    ),
    timeout: int = typer.Option(
        DEFAULT_TIMEOUT,
        "--timeout",
        help="Maximum seconds to wait for completion (default: 1800 = 30 min)",
    ),
):
    """Trigger an export operation to the enrichment datastore."""
    if asset_type not in _VALID_ASSET_TYPES:
        print(
            f"[bold red]--asset-type must be one of: {', '.join(sorted(_VALID_ASSET_TYPES))}.[/bold red]"
        )
        raise typer.Exit(code=1)

    datastore_ids = _parse_int_list(datastore_id)
    client = get_client()
    cid_list = _parse_int_list(container_ids) if container_ids else None
    tags_list = _parse_comma_list(container_tags) if container_tags else None
    run_export(
        client,
        datastore_ids,
        asset_type,
        cid_list,
        tags_list,
        include_deleted,
        background,
        poll_interval=poll_interval,
        timeout=timeout,
    )


# ── get ──────────────────────────────────────────────────────────────────


@operations_app.command("get")
def operations_get(
    operation_id: int = typer.Option(..., "--id", help="Operation ID"),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", help="Output format: yaml or json"
    ),
):
    """Get full details for a single operation."""
    client = get_client()
    result = get_operation(client, operation_id)
    typer.echo(format_for_display(result, fmt))


# ── list ─────────────────────────────────────────────────────────────────


@operations_app.command("list")
def operations_list(
    datastore_id: str | None = typer.Option(
        None, "--datastore-id", help="Comma-separated Datastore IDs to filter by"
    ),
    operation_type: str | None = typer.Option(
        None,
        "--type",
        help="Operation type: sync, profile, scan, materialize, export",
    ),
    status: str | None = typer.Option(
        None,
        "--status",
        help="Comma-separated result statuses: running, success, failure, aborted",
    ),
    start_date: str | None = typer.Option(
        None, "--start-date", help="Start date filter (YYYY-MM-DD)"
    ),
    end_date: str | None = typer.Option(
        None, "--end-date", help="End date filter (YYYY-MM-DD)"
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", help="Output format: yaml or json"
    ),
):
    """List operations with optional filters."""
    client = get_client()
    ds_list = _parse_int_list(datastore_id) if datastore_id else None
    result_list = _parse_comma_list(status) if status else None

    with progress.status("[bold cyan]Fetching operations...[/bold cyan]"):
        all_ops = list_all_operations(
            client,
            datastore=ds_list,
            operation_type=operation_type,
            result=result_list,
            start_date=start_date,
            end_date=end_date,
            sort_created="desc",
        )
    err_console.print(f"[green]Found {len(all_ops)} operations.[/green]")
    typer.echo(format_for_display(all_ops, fmt))


# ── abort ────────────────────────────────────────────────────────────────


@operations_app.command("abort")
def operations_abort(
    operation_id: int = typer.Option(..., "--id", help="Operation ID to abort"),
):
    """Abort a running operation (best-effort)."""
    client = get_client()
    result = abort_operation(client, operation_id)
    op_result = result.get("result", "unknown")
    if op_result == "aborted":
        print(f"[green]Operation {operation_id} aborted.[/green]")
    elif op_result in ("success", "failure"):
        print(
            f"[yellow]Operation {operation_id} already finished with result: {op_result}.[/yellow]"
        )
    else:
        print(
            f"[green]Abort requested for operation {operation_id} (result: {op_result}).[/green]"
        )
