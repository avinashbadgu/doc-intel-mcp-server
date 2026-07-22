import os

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    "doc-intel",
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "8765")),
)
