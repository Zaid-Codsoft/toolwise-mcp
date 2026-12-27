"""A server with clean tool definitions. Parsed by tests, never run."""

from typing import Annotated

from fastmcp import Context, FastMCP
from pydantic import Field

server: FastMCP = FastMCP("billing")


@server.tool(annotations={"destructiveHint": True, "readOnlyHint": False})
def refund_payment(
    payment_id: Annotated[str, Field(description="Id of the payment to refund, e.g. pay_42.")],
    ctx: Context,
    amount_cents: Annotated[
        int | None, Field(description="Amount to refund in cents. Leave out for a full refund.")
    ] = None,
) -> str:
    """Refund a card payment in full or in part. Use when a customer asks for their money back.

    Returns:
        The refund id, e.g. re_9.
    """
    return payment_id


@server.tool(annotations={"readOnlyHint": True})
def list_invoices(
    customer_id: Annotated[str, Field(description="Customer id, e.g. cus_7.")],
) -> list[str]:
    """List a customer's invoices, newest first. Use to answer billing questions.

    Returns the invoice ids.
    """
    return []
