"""MCP resources — read-only, app-controlled context. Schemas are derived from
the live Pydantic models (never hand-copied) so they cannot drift."""

import json

from sqlalchemy import select

from app.db import repo
from app.db.models import Page
from app.db.session import get_session
from app.schemas import BankStatement, Invoice, PurchaseOrder
from mcp_server.core import mcp
from mcp_server.formatting import truncate_text


@mcp.resource("schema://invoice")
def invoice_schema() -> str:
    """JSON Schema of the invoice extraction (from the live Pydantic model)."""
    return json.dumps(Invoice.model_json_schema(), indent=2)


@mcp.resource("schema://purchase_order")
def purchase_order_schema() -> str:
    """JSON Schema of the purchase order extraction."""
    return json.dumps(PurchaseOrder.model_json_schema(), indent=2)


@mcp.resource("schema://bank_statement")
def bank_statement_schema() -> str:
    """JSON Schema of the bank statement extraction."""
    return json.dumps(BankStatement.model_json_schema(), indent=2)


@mcp.resource("stats://pipeline")
async def pipeline_stats() -> str:
    """Live pipeline stats: throughput, review queue depth, cost."""
    session = get_session()
    try:
        return json.dumps(await repo.stats(session), indent=2)
    finally:
        await session.close()


@mcp.resource("doc://{document_id}/text")
async def document_text(document_id: int) -> str:
    """Raw extracted text of a processed document (truncated with an explicit
    marker if long — tool results share the caller's context window)."""
    session = get_session()
    try:
        texts = list(await session.scalars(
            select(Page.text_content)
            .where(Page.document_id == int(document_id))
            .order_by(Page.page_number)
        ))
        if not texts:
            return json.dumps({"error": f"document {document_id} not found"})
        return json.dumps(truncate_text("\n\n".join(texts)), indent=2)
    finally:
        await session.close()
