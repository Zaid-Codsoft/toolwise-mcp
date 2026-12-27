"""A server with common tool-definition problems. Parsed by tests, never run."""

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP("orders")


@mcp.tool()
def run(query: str) -> str:
    return query


@mcp.tool()
def delete_order(order_id: str) -> str:
    """Delete one order by id. Use this when the customer cancels before shipping.

    Args:
        order_id: The order's id, for example "ord_123".
    """
    return order_id


@mcp.tool(description="Search")
def search_orders(
    status: Annotated[str, Field(description="Order status: open, shipped or cancelled.")],
    limit: int = 20,
) -> list[str]:
    return []


@mcp.tool(name="search_orders")
async def search_orders_v2(text: str) -> list[str]:  # toolwise: disable=TW201
    """Search orders by free text. Use when the user does not know the order id."""
    return []
