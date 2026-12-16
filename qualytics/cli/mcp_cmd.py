"""CLI command to start the Qualytics MCP server."""

from pathlib import Path

import httpx
import typer
from rich.console import Console
from fastmcp.client import Client
from fastmcp.client.auth import OAuth
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from key_value.aio.stores.filetree import (
    FileTreeStore,
    FileTreeV1CollectionSanitizationStrategy,
    FileTreeV1KeySanitizationStrategy,
)

from ..config import BASE_PATH, CONFIG_PATH, load_config
from ..mcp.server import auth_status
from . import add_suggestion_callback

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

mcp_app = typer.Typer(name="mcp", help="Start an MCP server for LLM integrations")
add_suggestion_callback(mcp_app, "mcp")


@mcp_app.command("serve")
def mcp_serve(
    transport: str = typer.Option(
        "stdio",
        "--transport",
        "-t",
        help="Transport protocol: stdio (default) or streamable-http",
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Host for streamable-http transport (default: 127.0.0.1)",
    ),
    port: int = typer.Option(
        8000,
        "--port",
        "-p",
        help="Port for streamable-http transport (default: 8000)",
    ),
):
    """Start the Qualytics MCP server for Claude Code, Cursor, and other LLM tools.

    Proxies the full Qualytics MCP tool set from the remote deployment over a
    local stdio transport, combining the platform's native tool surface with
    easy connectivity for desktop LLM clients.

    STDIO transport (default) is used by Claude Code and Cursor.
    Streamable-HTTP transport is available for network-accessible deployments.

    Setup for Claude Code (~/.claude.json):

        {
          "mcpServers": {
            "qualytics": {
              "command": "qualytics",
              "args": ["mcp", "serve"]
            }
          }
        }
    """
    config = load_config()
    if config is None:
        raise typer.BadParameter(
            f"Not authenticated. Run 'qualytics auth login' or "
            f"'qualytics auth init'. Config expected at {CONFIG_PATH}",
            param_hint="authentication",
        )

    url = config.get("url", "").rstrip("/")
    token = config.get("token", "")
    ssl_verify = config.get("ssl_verify", True)

    if not url or not token:
        raise typer.BadParameter(
            f"Config at {CONFIG_PATH} is missing 'url' or 'token'. "
            f"Run 'qualytics auth login' to re-authenticate.",
            param_hint="authentication",
        )

    mcp_url = f"{url}/mcp"
    # OAuth grants are scoped to MCP and refresh without reusing the REST PAT as
    # a transport bearer. A browser opens on first use to authorize this client.
    storage_directory = Path(BASE_PATH) / "mcp-oauth"
    storage_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    storage_directory.chmod(0o700)

    def client_factory(**kwargs):
        return httpx.AsyncClient(verify=ssl_verify, **kwargs)

    mcp_auth = OAuth(
        mcp_url=mcp_url,
        scopes=["read", "write"],
        client_name="Qualytics CLI MCP bridge",
        callback_host="127.0.0.1",
        token_storage=FileTreeStore(
            data_directory=storage_directory,
            key_sanitization_strategy=FileTreeV1KeySanitizationStrategy(
                storage_directory
            ),
            collection_sanitization_strategy=FileTreeV1CollectionSanitizationStrategy(
                storage_directory
            ),
        ),
        httpx_client_factory=client_factory,
    )
    remote_transport = StreamableHttpTransport(
        url=mcp_url,
        auth=mcp_auth,
        httpx_client_factory=client_factory,
    )
    proxy = create_proxy(Client(remote_transport), name="Qualytics")
    proxy.add_tool(auth_status)

    if transport in ("streamable-http", "http", "sse"):
        if host not in _LOOPBACK_HOSTS:
            # The local endpoint has no login of its own: whoever reaches it acts
            # with this user's Qualytics grant. Off loopback, FastMCP also skips
            # its Host/Origin (DNS-rebinding) checks.
            Console(stderr=True).print(
                f"[bold yellow]Serving on {host}:{port}: anyone who can reach this "
                "address can use your Qualytics access, with no login. Keep the "
                "default 127.0.0.1 unless the network is trusted.[/bold yellow]"
            )
        proxy.run(transport="streamable-http", host=host, port=port)
    else:
        proxy.run(transport="stdio")
