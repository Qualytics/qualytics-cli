"""CLI commands for datastore management."""

import typer
from rich import print

from ..api.client import get_client, QualyticsAPIError
from ..api.datastores import (
    connect_enrichment,
    create_datastore,
    delete_datastore,
    disconnect_enrichment,
    get_datastore,
    list_all_datastores,
    update_datastore,
    update_default_settings,
    verify_connection,
)
from ..config import ConfigError
from ..services.connections import get_connection_by
from ..services.datastores import (
    build_create_datastore_payload,
    build_update_datastore_payload,
    flatten_datastore_for_put,
    get_datastore_by,
)
from ..utils import OutputFormat, format_for_display, redact_payload

from . import add_suggestion_callback
from .output import err_console
from .progress import status

datastores_app = typer.Typer(name="datastores", help="Manage datastores")
add_suggestion_callback(datastores_app, "datastores")

_AUTO_PROFILE_HELP = (
    "Profile the tables Qualytics writes to this datastore's enrichment "
    "destination after each write"
)

_VALID_REMEDIATION = {"none", "append", "overwrite"}


# ── helpers ──────────────────────────────────────────────────────────────


def _parse_comma_list(value: str) -> list[str]:
    """Parse '1,2,3' or '[1,2,3]' into a list of stripped strings."""
    return [x.strip() for x in value.strip("[]").split(",") if x.strip()]


# ── create ───────────────────────────────────────────────────────────────


@datastores_app.command("create")
def datastores_create(
    name: str = typer.Option(..., "--name", "-n", help="Datastore name"),
    connection_name: str | None = typer.Option(
        None,
        "--connection-name",
        "-cn",
        help="Name of an existing connection in Qualytics (required if --connection-id is not set)",
    ),
    connection_id: int | None = typer.Option(
        None,
        "--connection-id",
        help="Existing connection ID (required if --connection-name is not set)",
    ),
    database: str = typer.Option(
        ...,
        "--database",
        "-db",
        help="The database name from the connection being used",
    ),
    schema: str = typer.Option(
        ..., "--schema", "-sc", help="The schema name from the connection being used"
    ),
    tags: str | None = typer.Option(None, "--tags", help="Comma-separated tags"),
    teams: str | None = typer.Option(
        None, "--teams", help="Comma-separated team names"
    ),
    enrichment_only: bool = typer.Option(
        False,
        "--enrichment-only/--no-enrichment-only",
        help="Set if datastore will be an enrichment one",
    ),
    enrichment_prefix: str | None = typer.Option(
        None, "--enrichment-prefix", help="Prefix for enrichment artifacts"
    ),
    enrichment_source_record_limit: int | None = typer.Option(
        None, "--enrichment-source-record-limit", min=1
    ),
    enrichment_remediation_strategy: str = typer.Option(
        "none", "--enrichment-remediation-strategy"
    ),
    high_count_rollup_threshold: int | None = typer.Option(
        None, "--high-count-rollup-threshold", min=1
    ),
    trigger_sync: bool = typer.Option(
        True,
        "--trigger-sync/--no-trigger-sync",
        help="Whether to trigger sync. Default is TRUE",
    ),
    enrichment_auto_profile: bool | None = typer.Option(
        None,
        "--enrichment-auto-profile/--no-enrichment-auto-profile",
        help=_AUTO_PROFILE_HELP,
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print payload only; no HTTP"
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Create a new datastore."""
    client = get_client()

    try:
        if connection_name and connection_id:
            err_console.print(
                "[red]Error: Cannot specify both --connection-name and --connection-id. Please use only one.[/red]"
            )
            raise typer.Exit(code=1)

        if not connection_name and not connection_id:
            err_console.print(
                "[red]Error: Must specify either --connection-name or --connection-id.[/red]"
            )
            raise typer.Exit(code=1)

        if connection_name:
            err_console.print(
                f"[cyan]Looking up connection '{connection_name}'...[/cyan]"
            )
            existing_connection = get_connection_by(
                client, connection_name=connection_name
            )

            if existing_connection:
                connection_id = existing_connection["id"]
                err_console.print(
                    f"[green]Found existing connection with ID: {connection_id}[/green]"
                )
            else:
                err_console.print(
                    f"[red]Connection '{connection_name}' not found. "
                    "Create it first with: qualytics connections create[/red]"
                )
                raise typer.Exit(code=1)

        payload = build_create_datastore_payload(
            name=name,
            connection_id=connection_id,
            tags=[t.strip() for t in tags.split(",")] if tags else None,
            teams=[t.strip() for t in teams.split(",")] if teams else None,
            enrichment_only=enrichment_only,
            enrichment_prefix=enrichment_prefix,
            enrichment_source_record_limit=enrichment_source_record_limit,
            enrichment_remediation_strategy=enrichment_remediation_strategy,
            high_count_rollup_threshold=high_count_rollup_threshold,
            trigger_sync=trigger_sync,
            database=database,
            schema=schema,
            enrichment_auto_profile=enrichment_auto_profile,
        )

        err_console.print(
            "[bold]Datastore Create Payload (preview with redacted secrets):[/bold]"
        )
        typer.echo(format_for_display(redact_payload(payload), fmt))

        if dry_run:
            err_console.print(
                "[green]Dry run successful. No HTTP request was made.[/green]"
            )
            raise typer.Exit(code=0)

        err_console.print("[cyan]POSTing datastore to API...[/cyan]")
        result = create_datastore(client, payload)
        err_console.print("[green]Datastore created successfully![/green]")
        err_console.print(f"[green]Datastore ID: {result.get('id')}[/green]")
        err_console.print(f"[green]Datastore Name: {result.get('name')}[/green]")
        if result.get("connection"):
            err_console.print(
                f"[green]Connection ID: {result.get('connection', {}).get('id')}[/green]"
            )
    except ConfigError as e:
        err_console.print(f"[red]Config error:[/red] {e}")
        raise typer.Exit(code=2)
    except QualyticsAPIError as e:
        if e.status_code == 409 or "conflict" in e.message.lower():
            err_console.print(
                "[red]Error: A connection with these credentials already exists.[/red]"
            )
            err_console.print(
                "[yellow]Suggestion: Use the --connection-id flag to reference the existing connection instead.[/yellow]"
            )
            err_console.print(f"[yellow]Details: {e.message}[/yellow]")
        else:
            err_console.print(f"[red]{e}[/red]")
        raise typer.Exit(code=5)
    except typer.Exit:
        raise
    except Exception as e:
        err_console.print(f"[red]Unexpected error:[/red] {e}")
        raise typer.Exit(code=1)


# ── update ───────────────────────────────────────────────────────────────


@datastores_app.command("update")
def datastores_update(
    datastore_id: int = typer.Option(..., "--id", help="Datastore ID to update"),
    name: str | None = typer.Option(None, "--name", "-n", help="New datastore name"),
    connection_id: int | None = typer.Option(
        None, "--connection-id", help="New connection ID"
    ),
    database: str | None = typer.Option(None, "--database", "-db", help="New database"),
    schema: str | None = typer.Option(None, "--schema", "-sc", help="New schema"),
    tags: str | None = typer.Option(None, "--tags", help="Comma-separated tags"),
    teams: str | None = typer.Option(
        None, "--teams", help="Comma-separated team names"
    ),
    enrichment_only: bool | None = typer.Option(
        None, "--enrichment-only/--no-enrichment-only", help="Enrichment-only flag"
    ),
    enrichment_prefix: str | None = typer.Option(
        None, "--enrichment-prefix", help="Prefix for enrichment artifacts"
    ),
    enrichment_source_record_limit: int | None = typer.Option(
        None, "--enrichment-source-record-limit", min=1
    ),
    enrichment_remediation_strategy: str | None = typer.Option(
        None, "--enrichment-remediation-strategy"
    ),
    high_count_rollup_threshold: int | None = typer.Option(
        None, "--high-count-rollup-threshold", min=1
    ),
    enrichment_auto_profile: bool | None = typer.Option(
        None,
        "--enrichment-auto-profile/--no-enrichment-auto-profile",
        help=_AUTO_PROFILE_HELP,
    ),
    one_record_anomaly_per_check: bool | None = typer.Option(
        None,
        "--one-record-anomaly-per-check/--no-one-record-anomaly-per-check",
        help=(
            "Scan default: a record failing several checks gets one anomaly per "
            "failed check instead of one listing every check. A change is also "
            "written to every container in the datastore"
        ),
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Update an existing datastore (partial update)."""
    if (
        enrichment_remediation_strategy
        and enrichment_remediation_strategy not in _VALID_REMEDIATION
    ):
        err_console.print(
            f"[red]--enrichment-remediation-strategy must be one of: {', '.join(sorted(_VALID_REMEDIATION))}.[/red]"
        )
        raise typer.Exit(code=1)

    payload = build_update_datastore_payload(
        name=name,
        connection_id=connection_id,
        database=database,
        schema=schema,
        tags=[t.strip() for t in tags.split(",")] if tags else None,
        teams=[t.strip() for t in teams.split(",")] if teams else None,
        enrichment_only=enrichment_only,
        enrichment_prefix=enrichment_prefix,
        enrichment_source_record_limit=enrichment_source_record_limit,
        enrichment_remediation_strategy=enrichment_remediation_strategy,
        high_count_rollup_threshold=high_count_rollup_threshold,
        enrichment_auto_profile=enrichment_auto_profile,
    )
    # Scan defaults live on their own endpoint, not on the datastore PUT. The
    # server writes a changed one_record_anomaly_per_check to every container
    # whatever `propagate` says (QUA-3135), so no propagate flag is offered.
    defaults: dict = {}
    if one_record_anomaly_per_check is not None:
        defaults["one_record_anomaly_per_check"] = one_record_anomaly_per_check

    if not payload and not defaults:
        err_console.print(
            "[yellow]No fields to update. Provide at least one option.[/yellow]"
        )
        raise typer.Exit(code=1)

    client = get_client()

    result = None
    if payload:
        with status("[bold cyan]Fetching current datastore...[/bold cyan]"):
            current = get_datastore(client, datastore_id)

        # PUT requires a full payload — merge user changes on top of current state
        full_payload = {**flatten_datastore_for_put(current), **payload}
        result = update_datastore(client, datastore_id, full_payload)

    if defaults:
        try:
            settings = update_default_settings(client, datastore_id, defaults)
        except QualyticsAPIError as e:
            if result is None:
                raise
            # The PUT above is already applied: say so instead of a bare error.
            err_console.print(
                f"[red]Datastore {datastore_id} fields were updated, but changing "
                f"its default settings failed: {e.message}[/red]"
            )
            raise typer.Exit(code=1)
        result = {**result, "default_settings": settings} if result else settings

    err_console.print(f"[green]Datastore {datastore_id} updated successfully.[/green]")
    typer.echo(format_for_display(result, fmt))


# ── get ──────────────────────────────────────────────────────────────────


@datastores_app.command("get")
def datastores_get(
    id: int | None = typer.Option(None, "--id", help="Datastore ID"),
    name: str | None = typer.Option(None, "--name", help="Datastore name"),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Get a datastore by ID or name."""
    if id and name:
        err_console.print(
            "[red]Error: Cannot specify both --id and --name. Please use only one.[/red]"
        )
        raise typer.Exit(code=1)

    if not id and not name:
        err_console.print("[red]Error: Must specify either --id or --name.[/red]")
        raise typer.Exit(code=1)

    client = get_client()

    if id:
        result = get_datastore(client, id)
    else:
        result = get_datastore_by(client, datastore_name=name)

    if result is None:
        identifier = f"ID {id}" if id else f"name '{name}'"
        err_console.print(f"[red]Datastore with {identifier} not found.[/red]")
        raise typer.Exit(code=1)

    err_console.print("[green]Datastore found:[/green]")
    typer.echo(format_for_display(result, fmt))


# ── list ─────────────────────────────────────────────────────────────────


@datastores_app.command("list")
def datastores_list(
    name: str | None = typer.Option(
        None, "--name", help="Filter datastores by name (search)"
    ),
    datastore_type: str | None = typer.Option(
        None,
        "--type",
        help="Comma-separated connection types to filter by (e.g. postgresql,snowflake)",
    ),
    tag: str | None = typer.Option(None, "--tag", help="Tag name to filter by"),
    enrichment_only: bool | None = typer.Option(
        None,
        "--enrichment-only/--no-enrichment-only",
        help="Filter by enrichment-only datastores",
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """List datastores with optional filters."""
    client = get_client()

    type_list = (
        [t.strip() for t in datastore_type.split(",")] if datastore_type else None
    )

    with status("[bold cyan]Fetching datastores...[/bold cyan]"):
        all_ds = list_all_datastores(
            client,
            name=name,
            datastore_type=type_list,
            tag=tag,
            enrichment_only=enrichment_only,
        )

    err_console.print(f"[green]Found {len(all_ds)} datastores.[/green]")
    typer.echo(format_for_display(all_ds, fmt))


# ── delete ───────────────────────────────────────────────────────────────


@datastores_app.command("delete")
def datastores_delete(
    id: int = typer.Option(..., "--id", help="Datastore ID to delete"),
):
    """Delete a datastore. Use with caution!"""
    client = get_client()
    result = delete_datastore(client, id)
    print(f"[green]Datastore with ID {id} deleted successfully![/green]")
    if result.get("message"):
        print(f"[green]{result.get('message')}[/green]")


# ── verify ───────────────────────────────────────────────────────────────


@datastores_app.command("verify")
def datastores_verify(
    id: int = typer.Option(..., "--id", help="Datastore ID to verify connection for"),
    fmt: OutputFormat = typer.Option(
        OutputFormat.YAML, "--format", "-f", help="Output format: yaml or json"
    ),
):
    """Verify the connection for an existing datastore."""
    client = get_client()
    result = verify_connection(client, id)

    connected = result.get("connected", False)
    if connected:
        err_console.print(
            f"[green]Datastore {id}: connection verified successfully.[/green]"
        )
    else:
        msg = result.get("message", "Unknown error")
        err_console.print(f"[red]Datastore {id}: connection failed — {msg}[/red]")

    typer.echo(format_for_display(result, fmt))


# ── enrichment ───────────────────────────────────────────────────────────


@datastores_app.command("enrichment")
def datastores_enrichment(
    id: int = typer.Option(..., "--id", help="Source datastore ID"),
    link: int | None = typer.Option(
        None, "--link", help="Enrichment datastore ID to link"
    ),
    unlink: bool = typer.Option(False, "--unlink", help="Unlink enrichment datastore"),
):
    """Link or unlink an enrichment datastore."""
    if link and unlink:
        print("[red]Cannot specify both --link and --unlink.[/red]")
        raise typer.Exit(code=1)

    if not link and not unlink:
        print("[red]Must specify either --link <enrichment_id> or --unlink.[/red]")
        raise typer.Exit(code=1)

    client = get_client()

    if link:
        result = connect_enrichment(client, id, link)
        print(f"[green]Enrichment datastore {link} linked to datastore {id}.[/green]")
        print(f"[green]{result}[/green]")
    else:
        result = disconnect_enrichment(client, id)
        print(f"[green]Enrichment unlinked from datastore {id}.[/green]")
        if result.get("message"):
            print(f"[green]{result['message']}[/green]")
