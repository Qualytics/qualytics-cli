"""Tag API operations using the centralized client."""

from urllib.parse import quote

from ..api.client import NotFoundError, QualyticsClient


def get_tag(client: QualyticsClient, tag_name: str) -> dict:
    """Get a single tag by name (quoted, so ``?`` and ``#`` stay in the path)."""
    response = client.get(f"global-tags/{quote(tag_name, safe='')}")
    return response.json()


def list_tags(
    client: QualyticsClient,
    *,
    name: str | None = None,
    page: int = 1,
    size: int = 100,
) -> dict:
    """List tags with pagination: the global ones plus those of the caller's teams.

    Returns the raw paginated response: {items, total, page, size}.
    """
    params: dict = {"page": page, "size": size}
    if name:
        params["name"] = name
    response = client.get("global-tags", params=params)
    return response.json()


def list_all_tags(client: QualyticsClient, *, name: str | None = None) -> list[dict]:
    """Fetch ALL tags across all pages."""
    page = 1
    size = 100
    all_tags: list[dict] = []

    while True:
        data = list_tags(client, name=name, page=page, size=size)
        items = data.get("items", [])
        all_tags.extend(items)
        total = data.get("total", 0)
        if page * size >= total:
            break
        page += 1

    return all_tags


def find_tag_by_name(client: QualyticsClient, tag_name: str) -> dict | None:
    """The visible tag named exactly ``tag_name``, or None.

    Tag names are unique across the workspace (global and team tags alike); the
    ``name`` filter also matches longer names, so keep only the exact one.
    """
    return next(
        (
            tag
            for tag in list_all_tags(client, name=tag_name)
            if tag.get("name") == tag_name
        ),
        None,
    )


def create_tag(client: QualyticsClient, payload: dict) -> dict:
    """Create a new tag. Returns the created tag."""
    response = client.post("global-tags", json=payload)
    return response.json()


def _deleted(response) -> dict:
    if not response.content or response.status_code == 204:
        return {"success": True, "message": "Tag deleted successfully"}
    return response.json()


def delete_tag(client: QualyticsClient, tag_name: str) -> dict:
    """Delete a tag by name (the route every deployment has)."""
    return _deleted(client.delete(f"global-tags/{quote(tag_name, safe='')}"))


def delete_tag_by_id(
    client: QualyticsClient, tag_id: int, *, fallback_name: str | None = None
) -> dict:
    """Delete a tag by id, as the UI does; works for any tag name.

    Deployments before 2026.11.6 have no id route and answer 404; with
    ``fallback_name`` the name route is tried then.
    """
    try:
        return _deleted(client.post(f"global-tags/{tag_id}/delete"))
    except NotFoundError:
        if fallback_name is None:
            raise
        return delete_tag(client, fallback_name)
