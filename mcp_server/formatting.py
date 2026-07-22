"""Return-shape helpers for MCP tool results.

Tool results land in a calling model's CONTEXT WINDOW — that is the scarce
resource being budgeted here, not bandwidth. Hence:
- every list-returning tool paginates (cursor = offset) and reports
  {"truncated": true, "next_cursor": ...} instead of dumping everything;
- long text truncates explicitly rather than silently;
- values keep their confidence envelope: {"value", "confidence", "verified",
  "page"} — never a bare scalar. The whole system's thesis is uncertainty
  tracking; if the MCP layer flattened it away, the agent on the other side
  would hallucinate with our data.
"""

from app.db.models import FieldRow

MAX_TEXT_CHARS = 4000


def envelope(field: FieldRow) -> dict:
    """The confidence envelope. Never flatten to a bare scalar."""
    return {
        "value": field.value_text,
        "confidence": round(field.confidence, 3),
        "verified": field.span_verified,
        "page": field.page_number,
        "status": field.status,
    }


def truncate_text(text: str, limit: int = MAX_TEXT_CHARS) -> dict:
    if len(text) <= limit:
        return {"text": text, "truncated": False}
    return {"text": text[:limit], "truncated": True,
            "total_chars": len(text)}


def paginate(items: list, cursor: int | None, limit: int) -> dict:
    offset = int(cursor or 0)
    window = items[offset:offset + limit]
    next_cursor = offset + limit if offset + limit < len(items) else None
    return {
        "items": window,
        "total": len(items),
        "truncated": next_cursor is not None,
        "next_cursor": str(next_cursor) if next_cursor is not None else None,
    }
