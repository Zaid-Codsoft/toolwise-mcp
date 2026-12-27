"""A tiny real MCP server used by the live-mode tests (stdio transport)."""

from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

mcp = Server("live-fixture")


@mcp.tool()
def delete_note(note_id: str) -> str:
    return note_id


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_notes(
    tag: Annotated[str, Field(description="Only notes with this tag, e.g. work.")],
) -> list[str]:
    """List notes with a tag. Use when the user asks for their notes. Returns note ids."""
    return []


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:  # "http PORT": serve streamable HTTP for the --url test
        mcp.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[2]))
    else:
        mcp.run()
