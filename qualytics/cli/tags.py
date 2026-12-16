"""CLI commands for tag management."""

import json

import typer
from rich import print

from ..api.client import get_client, QualyticsAPIError
from ..api.tags import (
    create_tag,
    delete_tag_by_id,
    find_tags_by_name,
    get_tag,
    list_all_tags,
)
from ..utils.serialization import OutputFormat, format_for_display

from . import add_suggestion_callback
from .output import err_console
from .progress import status

tags_app = typer.Typer(
    name="tags",
    help="Manage tags",
)
add_suggestion_callback(tags_app, "tags")


def _api_detail(error: QualyticsAPIError) -> str:
    """The readable part of an API error: a 422's messages, else its text."""
    detail = None
    for text in (error.message, error.message.split(": ", 1)[-1]):
        try:
            detail = json.loads(text).get("detail")
            break
        except (ValueError, AttributeError):
            continue
    if isinstance(detail, list):
        return "; ".join(str(item.get("msg", item)) for item in detail)
    return str(detail) if detail else error.message


@tags_app.command("list")
def tags_list(
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """List all tags."""
    client = get_client()

    with status("[bold cyan]Fetching tags...[/bold cyan]"):
        all_tags = list_all_tags(client)

    # An empty result still prints [] so stdout stays parseable.
    if not all_tags:
        err_console.print("[yellow]No tags found.[/yellow]")
    else:
        err_console.print(f"[bold]Found {len(all_tags)} tag(s).[/bold]\n")
    typer.echo(format_for_display(all_tags, fmt))


@tags_app.command("get")
def tags_get(
    name: str = typer.Option(..., "--name", "-n", help="Tag name"),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Get a single tag by name."""
    client = get_client()

    with status("[bold cyan]Fetching tag...[/bold cyan]"):
        result = get_tag(client, name)

    typer.echo(format_for_display(result, fmt))


@tags_app.command("create")
def tags_create(
    name: str = typer.Option(..., "--name", "-n", help="Tag name"),
    color: str | None = typer.Option(
        None, "--color", help="Tag color (hex, e.g. #FF2000)"
    ),
    description: str | None = typer.Option(
        None, "--description", "-d", help="Tag description"
    ),
    category: str | None = typer.Option(None, "--category", help="Tag category"),
    weight_modifier: int | None = typer.Option(
        None, "--weight-modifier", help="Weight modifier (-10 to 10)"
    ),
    team_id: int | None = typer.Option(
        None,
        "--team-id",
        help=(
            "Team that owns the tag: only its members can find and apply it. "
            "Omit for a global tag (Admin only)"
        ),
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Create a new tag."""
    client = get_client()
    payload: dict = {"type": "global", "name": name}
    if color is not None:
        payload["color"] = color
    if description is not None:
        payload["description"] = description
    if category is not None:
        payload["category"] = category
    if weight_modifier is not None:
        payload["weight_modifier"] = weight_modifier
    if team_id is not None:
        payload["team_id"] = team_id

    try:
        result = create_tag(client, payload)
    except QualyticsAPIError as e:
        print(f"[red]Failed to create tag '{name}': {_api_detail(e)}[/red]")
        raise typer.Exit(code=1)
    err_console.print("[green]Tag created successfully![/green]")
    err_console.print(f"[green]Tag name: {result.get('name')}[/green]\n")
    typer.echo(format_for_display(result, fmt))


@tags_app.command("delete")
def tags_delete(
    name: str | None = typer.Option(None, "--name", "-n", help="Tag name to delete"),
    tag_id: int | None = typer.Option(
        None, "--id", help="Tag ID to delete (when names are shared or ambiguous)"
    ),
):
    """Delete a tag by name or ID."""
    if (name is None) == (tag_id is None):
        print("[red]Specify exactly one of --name or --id.[/red]")
        raise typer.Exit(code=1)

    client = get_client()
    label = name if name is not None else f"#{tag_id}"

    try:
        if tag_id is None:
            matches = find_tags_by_name(client, name)
            if not matches:
                print(f"[red]Tag '{name}' not found.[/red]")
                raise typer.Exit(code=1)
            if len(matches) > 1:
                ids = ", ".join(str(tag.get("id")) for tag in matches)
                print(
                    f"[red]Several tags are named '{name}' (IDs {ids}). "
                    "Delete one with --id.[/red]"
                )
                raise typer.Exit(code=1)
            tag_id = matches[0]["id"]
        delete_tag_by_id(client, tag_id, fallback_name=name)
        print(f"[green]Tag '{label}' deleted successfully.[/green]")
    except QualyticsAPIError as e:
        print(f"[red]Failed to delete tag '{label}': {e.message}[/red]")
        raise typer.Exit(code=1)
