"""MCP server assembly + transport selection.

stdio (default): for local Claude Desktop / Claude Code — credentials via env
at startup, no per-connection auth (the client is our child process).
streamable-http: `python -m mcp_server.server --http` (or MCP_TRANSPORT=http)
— serves at http://{MCP_HOST}:{MCP_PORT}/mcp for remote clients / Inspector.
"""

import asyncio
import os
import sys

from app.db.session import init_db
from mcp_server.core import mcp

# importing registers tools/resources/prompts on the shared FastMCP instance
import mcp_server.prompts    # noqa: F401  E402
import mcp_server.resources  # noqa: F401
import mcp_server.tools      # noqa: F401


def main() -> None:
    asyncio.run(init_db())
    use_http = "--http" in sys.argv or os.environ.get("MCP_TRANSPORT") == "http"
    mcp.run(transport="streamable-http" if use_http else "stdio")


if __name__ == "__main__":
    main()
