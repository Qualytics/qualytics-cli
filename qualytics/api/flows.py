"""Flow API operations using the centralized client."""

from ..api.client import QualyticsClient


def list_flows(
    client: QualyticsClient,
    *,
    name: str | None = None,
    search: str | None = None,
    datastore: list[int] | None = None,
    trigger_type: list[str] | None = None,
    tag: list[str] | None = None,
    only_deactivated: bool | None = None,
    system_managed: bool | None = None,
    sort_created: str | None = None,
    page: int = 1,
    size: int = 100,
) -> dict:
    """List flows with pagination and filters.

    Returns the raw paginated response: {items, total, page, size}.
    """
    params: dict = {"page": page, "size": size}
    if name:
        params["name"] = name
    if search:
        params["search"] = search
    if datastore:
        params["datastore"] = datastore
    if trigger_type:
        params["trigger_type"] = trigger_type
    if tag:
        params["tag"] = tag
    if only_deactivated is not None:
        params["only_deactivated"] = str(only_deactivated).lower()
    if system_managed is not None:
        params["system_managed"] = str(system_managed).lower()
    if sort_created:
        params["sort_created"] = sort_created
    response = client.get("flows", params=params)
    return response.json()


def list_all_flows(client: QualyticsClient, **filters) -> list[dict]:
    """Fetch ALL flows across all pages."""
    page = 1
    size = 100
    all_flows: list[dict] = []

    while True:
        data = list_flows(client, page=page, size=size, **filters)
        items = data.get("items", [])
        all_flows.extend(items)
        total = data.get("total", 0)
        if not items or page * size >= total:
            break
        page += 1

    return all_flows


def get_flow(client: QualyticsClient, flow_id: int) -> dict:
    """Get a single flow by ID, with its trigger filters and actions."""
    response = client.get(f"flows/{flow_id}")
    return response.json()


def set_flow_deactivated(
    client: QualyticsClient, flow_id: int, deactivated: bool
) -> dict:
    """Activate (``deactivated=False``) or deactivate (``True``) a flow."""
    response = client.patch(
        f"flows/{flow_id}/deactivated", json={"deactivated": deactivated}
    )
    return response.json()


def execute_flow(client: QualyticsClient, flow_id: int) -> dict:
    """Run a flow now. Returns the created flow execution."""
    response = client.post(f"flows/{flow_id}/execute")
    return response.json()


def list_flow_executions(
    client: QualyticsClient,
    *,
    flow: list[int] | None = None,
    trigger_type: list[str] | None = None,
    result: list[str] | None = None,
    created: str | None = None,
    sort_created: str | None = None,
    page: int = 1,
    size: int = 100,
) -> dict:
    """List flow executions with pagination and filters.

    Returns the raw paginated response: {items, total, page, size}.
    """
    params: dict = {"page": page, "size": size}
    if flow:
        params["flow"] = flow
    if trigger_type:
        params["trigger_type"] = trigger_type
    if result:
        params["result"] = result
    if created:
        params["created"] = created
    if sort_created:
        params["sort_created"] = sort_created
    response = client.get("flows/executions", params=params)
    return response.json()


def get_flow_execution(client: QualyticsClient, execution_id: int) -> dict:
    """Get a flow execution by ID, with its action executions."""
    response = client.get(f"flows/executions/{execution_id}")
    return response.json()


def abort_flow_execution(client: QualyticsClient, execution_id: int) -> dict:
    """Abort a running flow execution and the operations its actions started."""
    response = client.post(f"flows/executions/{execution_id}/abort")
    return response.json()
