"""Flow service functions: wait for a flow execution to finish."""

import time

from ..api.client import QualyticsClient
from ..api.flows import get_flow_execution

DEFAULT_POLL_INTERVAL = 5  # seconds between polls
DEFAULT_TIMEOUT = 1800  # 30 minutes max wait

# A flow execution is finished once its result is one of these.
FINISHED_RESULTS = frozenset({"success", "failure", "aborted"})


def is_finished(execution: dict) -> bool:
    """Whether a flow execution has a final result."""
    return execution.get("result") in FINISHED_RESULTS


def wait_for_flow_execution(
    client: QualyticsClient,
    execution_id: int,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
    *,
    sleep=time.sleep,
    clock=time.monotonic,
) -> dict | None:
    """Poll a flow execution until it finishes.

    Returns the finished execution, or None when *timeout* seconds pass first.
    """
    deadline = clock() + timeout
    while True:
        execution = get_flow_execution(client, execution_id)
        if is_finished(execution):
            return execution
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        # Never sleep past the deadline: the last check happens when it is due.
        sleep(min(poll_interval, remaining))


def finish_flow_execution(
    client: QualyticsClient,
    execution: dict,
    *,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[dict, bool]:
    """Wait for a started flow execution to finish.

    Returns ``(execution, timed_out)``: the latest state of the run, and
    whether it was still running when *timeout* seconds passed.
    """
    if is_finished(execution):
        return execution, False
    finished = wait_for_flow_execution(
        client, execution["id"], poll_interval=poll_interval, timeout=timeout
    )
    if finished is None:
        # The run may have finished since the last poll: report what it is now.
        latest = get_flow_execution(client, execution["id"])
        return latest, not is_finished(latest)
    return finished, False
