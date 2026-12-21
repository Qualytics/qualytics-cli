"""Output streams for commands that emit ``--format`` data.

The structured payload goes to stdout through ``typer.echo`` so it pipes
cleanly into ``jq`` or ``yaml``; status lines, warnings and errors around it
go to stderr through ``err_console`` so they never corrupt that payload.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import typer
from rich.console import Console
from rich.markup import escape

from ..api.client import QualyticsAPIError

err_console = Console(stderr=True)


@contextmanager
def api_errors(action: str, hint: str | None = None) -> Iterator[None]:
    """Turn an API or network error into a one-line message (plus an optional hint) and exit 1."""
    try:
        yield
    except (QualyticsAPIError, ConnectionError) as e:
        # The client raises the built-in ConnectionError (no .message) for
        # connection, SSL and timeout failures.
        message = e.message if isinstance(e, QualyticsAPIError) else str(e)
        # Server text can hold square brackets; print it literally, not as markup.
        err_console.print(f"[red]Failed to {escape(action)}: {escape(message)}[/red]")
        if hint:
            err_console.print(f"[yellow]{hint}[/yellow]")
        raise typer.Exit(code=1)
