"""Operations service functions for sync, profile, scan, materialize, and export."""

import time
from datetime import datetime

from rich import print
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from ..api.client import QualyticsAPIError, QualyticsClient
from ..api.operations import get_operation, run_operation
from ..config import OPERATION_ERROR_PATH
from ..utils.file_ops import log_error

_INT_TO_AI_EFFORT = {
    "0": "off",
    "1": "low",
    "2": "medium",
    "3": "high",
    "4": "xhigh",
    "5": "max",
}


def _normalize_ai_effort(value: str | None) -> str | None:
    """Convert legacy numeric string (e.g. '3') to the label form ('high'). Labels pass through unchanged."""
    if value is None:
        return None
    return _INT_TO_AI_EFFORT.get(value, value)


# Default polling configuration
DEFAULT_POLL_INTERVAL = 10  # seconds between polls
DEFAULT_TIMEOUT = 1800  # 30 minutes max wait

# Valid operation types
VALID_OPERATION_TYPES = {"sync", "profile", "scan", "materialize", "export"}


def wait_for_operation(
    client: QualyticsClient,
    operation_id: int,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict | None:
    """Wait for an operation to finish executing.

    Uses elapsed-time based timeout instead of fixed retry count.
    Shows a progress bar based on containers_analyzed/total_containers
    when available, otherwise shows a spinner.

    Returns the operation response dict, or None on timeout.
    """
    start_time = time.monotonic()
    has_container_info = False

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        TextColumn("{task.fields[detail]}"),
    ) as progress:
        task = progress.add_task(
            f"Operation {operation_id}",
            total=None,
            detail="starting...",
        )

        while True:
            elapsed = time.monotonic() - start_time

            if elapsed >= timeout:
                progress.stop()
                print(
                    f"[bold red] Operation {operation_id} timed out after {int(elapsed)}s [/bold red]"
                )
                return None

            response = get_operation(client, operation_id)

            if response.get("end_time"):
                # Complete the bar before finishing
                if has_container_info:
                    progress.update(task, completed=progress.tasks[0].total)
                return response

            # Update progress from container info if available
            status_info = response.get("status", {})
            total = status_info.get("total_containers")
            analyzed = status_info.get("containers_analyzed")
            records = status_info.get("records_processed", 0)

            if total is not None and analyzed is not None and total > 0:
                if not has_container_info:
                    has_container_info = True
                    progress.update(task, total=total)
                else:
                    # total_containers can change during operation
                    progress.update(task, total=total)
                progress.update(
                    task,
                    completed=analyzed,
                    detail=f"{analyzed}/{total} containers, {records:,} records",
                )
            else:
                progress.update(
                    task,
                    detail=f"running... ({int(elapsed)}s elapsed)",
                )

            time.sleep(poll_interval)


# Keep legacy name as alias for backward compat within the codebase
wait_for_operation_finishes = wait_for_operation


def _handle_operation_result(response, op_type, op_id, datastore_id):
    """Handle the result of a completed operation."""
    if response is None:
        print(
            f"[bold red] {op_type} {op_id} for datastore: {datastore_id} timed out [/bold red]"
        )
    elif response["result"] == "success" and response["message"] is None:
        print(
            f"[bold green] Successfully Finished {op_type} operation {op_id} "
            f"for datastore: {datastore_id} [/bold green]"
        )
    elif response["result"] == "success" and response["message"] is not None:
        msg = response["message"]
        print(
            f"[bold yellow] Warning for {op_type.lower()} operation {op_id} on datastore {datastore_id}:"
            f" {msg}[/bold yellow]"
        )
    else:
        print(
            f"[bold red] Failed {op_type} {op_id} for datastore: {datastore_id}, Please check the path: "
            f"{OPERATION_ERROR_PATH}[/bold red]"
        )
        message = response.get("detail", response.get("message", "Unknown error"))
        current_datetime = datetime.now().strftime("[%m-%d-%Y %H:%M:%S]")
        log_error(
            f"{current_datetime}: Error executing {op_type.lower()} operation: {message}\n\n",
            OPERATION_ERROR_PATH,
        )


def _run_for_datastores(
    client: QualyticsClient,
    op_type: str,
    datastore_ids: list[int],
    build_payload,
    background: bool,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Shared runner that iterates over datastores, triggers an operation, and optionally waits."""
    for datastore_id in datastore_ids:
        try:
            payload = {
                k: v for k, v in build_payload(datastore_id).items() if v is not None
            }
            result = run_operation(client, payload)
            op_id = result["id"]
            print(
                f"[bold green] Started {op_type} operation {op_id} "
                f"for datastore: {datastore_id} [/bold green]"
            )
            if not background:
                op_result = wait_for_operation(
                    client,
                    op_id,
                    poll_interval=poll_interval,
                    timeout=timeout,
                )
                _handle_operation_result(op_result, op_type, op_id, datastore_id)
        except QualyticsAPIError as e:
            print(
                f"[bold red] Failed {op_type} for datastore: {datastore_id}, Please check the path: "
                f"{OPERATION_ERROR_PATH}[/bold red]"
            )
            current_datetime = datetime.now().strftime("[%m-%d-%Y %H:%M:%S]")
            log_error(
                f"{current_datetime}: Error executing {op_type.lower()} operation: {e.message}\n\n",
                OPERATION_ERROR_PATH,
            )


def run_sync(
    client: QualyticsClient,
    datastore_ids: list[int],
    include: list[str] | None,
    prune: bool,
    recreate: bool,
    background: bool,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Run sync operation for specified datastores."""

    def build_payload(datastore_id):
        return {
            "datastore_id": datastore_id,
            "type": "sync",
            "include": include,
            "prune": prune,
            "recreate": recreate,
        }

    _run_for_datastores(
        client,
        "Sync",
        datastore_ids,
        build_payload,
        background,
        poll_interval,
        timeout,
    )


def run_profile(
    client: QualyticsClient,
    datastore_ids: list[int],
    container_names: list[str] | None,
    container_tags: list[str] | None,
    ai_effort: str | None,
    infer_as_draft: bool | None,
    max_records_analyzed_per_partition: int | None,
    max_count_testing_sample: int | None,
    percent_testing_threshold: float | None,
    high_correlation_threshold: float | None,
    greater_than_time: str | None,
    greater_than_batch: float | None,
    histogram_max_distinct_values: int | None,
    background: bool,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Run profile operation for specified datastores."""
    ai_effort = _normalize_ai_effort(ai_effort)

    def build_payload(datastore_id):
        return {
            "datastore_id": datastore_id,
            "type": "profile",
            "container_names": container_names,
            "container_tags": container_tags,
            "ai_effort": ai_effort,
            "infer_as_draft": infer_as_draft,
            "max_records_analyzed_per_partition": max_records_analyzed_per_partition,
            "max_count_testing_sample": max_count_testing_sample,
            "percent_testing_threshold": percent_testing_threshold,
            "high_correlation_threshold": high_correlation_threshold,
            "greater_than_time": greater_than_time,
            "greater_than_batch": greater_than_batch,
            "histogram_max_distinct_values": histogram_max_distinct_values,
        }

    _run_for_datastores(
        client,
        "Profile",
        datastore_ids,
        build_payload,
        background,
        poll_interval,
        timeout,
    )


def run_scan(
    client: QualyticsClient,
    datastore_ids: list[int],
    container_names: list[str] | None,
    container_tags: list[str] | None,
    incremental: bool | None,
    remediation: str | None,
    max_records_analyzed_per_partition: int | None,
    enrichment_source_record_limit: int | None,
    greater_than_time: str | None,
    greater_than_batch: float | None,
    background: bool,
    auto_resolve_passed_anomalies: bool | None = None,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
    check_variables: dict[str, str] | None = None,
):
    """Run scan operation for specified datastores."""

    if remediation not in (None, "none"):
        raise ValueError(
            "Scan remediation is configured on the datastore, not the scan operation."
        )

    def build_payload(datastore_id):
        payload = {
            "datastore_id": datastore_id,
            "type": "scan",
            "incremental": incremental if incremental is not None else False,
            "auto_resolve_passed_anomalies": auto_resolve_passed_anomalies,
            "max_records_analyzed_per_partition": max_records_analyzed_per_partition,
            "enrichment_source_record_limit": enrichment_source_record_limit,
            "greater_than_time": greater_than_time,
            "greater_than_batch": greater_than_batch,
        }
        if container_names:
            payload["container_names"] = container_names
        if container_tags:
            payload["container_tags"] = container_tags
        if check_variables:
            payload["check_variables"] = check_variables
        return payload

    _run_for_datastores(
        client, "Scan", datastore_ids, build_payload, background, poll_interval, timeout
    )


def run_materialize(
    client: QualyticsClient,
    datastore_ids: list[int],
    container_names: list[str] | None,
    container_tags: list[str] | None,
    max_records_per_partition: int | None,
    background: bool,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Run materialize operation for specified datastores."""

    def build_payload(datastore_id):
        return {
            "datastore_id": datastore_id,
            "type": "materialize",
            "container_names": container_names,
            "container_tags": container_tags,
            "max_records_per_partition": max_records_per_partition,
        }

    _run_for_datastores(
        client,
        "Materialize",
        datastore_ids,
        build_payload,
        background,
        poll_interval,
        timeout,
    )


def run_export(
    client: QualyticsClient,
    datastore_ids: list[int],
    asset_type: str,
    container_ids: list[int] | None,
    container_tags: list[str] | None,
    include_deleted: bool,
    background: bool,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Run export operation for specified datastores."""

    def build_payload(datastore_id):
        return {
            "datastore_id": datastore_id,
            "type": "export",
            "asset_type": asset_type,
            "container_ids": container_ids,
            "container_tags": container_tags,
            "include_deleted": include_deleted,
        }

    _run_for_datastores(
        client,
        "Export",
        datastore_ids,
        build_payload,
        background,
        poll_interval,
        timeout,
    )
