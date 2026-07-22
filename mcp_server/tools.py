"""MCP tools. Docstrings are prompts — the calling model reads them to decide
whether to use each tool, so they state what it does, when to use it, and when
NOT to (naming the better alternative)."""

import asyncio
import uuid

from sqlalchemy import select

from app.db import repo
from app.db.models import Document, FieldRow, Page
from app.db.session import get_session
from app.graph.pipeline import run_pipeline
from app.ingest import IngestError, ingest_pdf
from app.llm.client import get_llm_client
from app.scoring.normalize import normalize_amount
from mcp_server.core import mcp
from mcp_server.formatting import envelope, paginate

_JOBS: dict[str, dict] = {}


@mcp.tool()
async def search_documents(query: str = "", doc_type: str | None = None,
                           vendor: str | None = None,
                           date_from: str | None = None,
                           date_to: str | None = None,
                           min_amount: float | None = None,
                           limit: int = 20, cursor: str | None = None) -> dict:
    """Search processed documents by content and metadata (hybrid text +
    structured filters). Use for finding documents — e.g. "invoices from Acme
    over 50,000 last quarter". Do NOT use it to fetch a document you already
    have an ID for — use get_extraction instead.

    Filters: doc_type (invoice|purchase_order|bank_statement), vendor
    (substring), date_from/date_to (ISO, on invoice_date), min_amount (total).
    Paginated; pass next_cursor to continue.
    Example: search_documents(query="widget", vendor="Acme", min_amount=1000)
    """
    session = get_session()
    try:
        docs = list(await session.scalars(
            select(Document).where(Document.status == "processed")
            .order_by(Document.id.desc())
        ))
        results = []
        for doc in docs:
            if doc_type and doc.doc_type != doc_type:
                continue
            fields = list(await session.scalars(
                select(FieldRow).where(FieldRow.document_id == doc.id)))
            by_path = {f.field_path: f for f in fields}

            if vendor:
                v = by_path.get("vendor.name")
                if not v or vendor.lower() not in (v.value_text or "").lower():
                    continue
            inv_date = (by_path.get("invoice_date").value_text
                        if by_path.get("invoice_date") else None)
            if date_from and (not inv_date or inv_date < date_from):
                continue
            if date_to and (not inv_date or inv_date > date_to):
                continue
            if min_amount is not None:
                t = by_path.get("total")
                amount = normalize_amount(t.value_text) if t else None
                if amount is None or amount < min_amount:
                    continue
            if query:
                page_texts = await session.scalars(
                    select(Page.text_content).where(Page.document_id == doc.id))
                haystack = " ".join(page_texts).lower() + " " + " ".join(
                    (f.value_text or "").lower() for f in fields)
                if query.lower() not in haystack:
                    continue
            results.append({
                "document_id": doc.id, "filename": doc.filename,
                "doc_type": doc.doc_type,
                "vendor": envelope(by_path["vendor.name"]) if "vendor.name" in by_path else None,
                "total": envelope(by_path["total"]) if "total" in by_path else None,
                "invoice_date": inv_date,
                "unreviewed_fields": sum(1 for f in fields if f.status == "needs_review"),
            })
        return paginate(results, int(cursor) if cursor else None, limit)
    finally:
        await session.close()


@mcp.tool()
async def get_extraction(document_id: int, include_low_confidence: bool = False,
                         fields: list[str] | None = None) -> dict:
    """Get the structured extraction for a document you already have an ID for.
    Every value keeps its confidence envelope {value, confidence, verified,
    page} — treat low-confidence or unverified values as uncertain.

    By default, fields still awaiting human review are OMITTED. Setting
    include_low_confidence=True returns them too — those values MAY BE WRONG
    and must be presented to the user as uncertain, never as fact.
    Optionally pass fields=["total", "vendor.name"] to fetch a subset.
    Do NOT use this to find documents — use search_documents for that.
    """
    session = get_session()
    try:
        doc = await repo.get_document(session, document_id)
        if not doc:
            return {"error": f"document {document_id} not found"}
        extraction = doc.extractions[-1] if doc.extractions else None
        rows = extraction.fields if extraction else []
        out, omitted = {}, 0
        for f in rows:
            if fields and f.field_path not in fields:
                continue
            if f.status == "needs_review" and not include_low_confidence:
                omitted += 1
                continue
            out[f.field_path] = envelope(f)
        return {
            "document_id": doc.id, "doc_type": doc.doc_type,
            "schema_version": extraction.schema_version if extraction else None,
            "fields": out,
            "fields_omitted_pending_review": omitted,
            "note": ("omitted fields await human review; pass "
                     "include_low_confidence=True to see them as uncertain values")
            if omitted else None,
        }
    finally:
        await session.close()


@mcp.tool()
async def get_field_provenance(field_id: int) -> dict:
    """Show where an extracted value came from: page number, bounding box
    (points, origin top-left), the verbatim source span, and whether that span
    was verified to exist in the document. Use when the user asks "where did
    this number come from?" or to cite evidence. The agent can show its work.
    """
    session = get_session()
    try:
        field = await repo.get_field(session, field_id)
        if not field:
            return {"error": f"field {field_id} not found"}
        return {
            "field_id": field.id, "document_id": field.document_id,
            "path": field.field_path, "value": field.value_text,
            "page": field.page_number, "bbox": field.bbox,
            "source_span": field.source_span,
            "span_verified": field.span_verified,
            "confidence": round(field.confidence, 3),
        }
    finally:
        await session.close()


@mcp.tool()
async def list_review_queue(limit: int = 20, max_confidence: float = 0.7,
                            doc_type: str | None = None) -> dict:
    """List extracted fields flagged for human review, lowest confidence first
    — lets an agent triage on a human's behalf. Read-only; to act on an entry
    use approve_field or correct_field with its explicit field_id.
    """
    session = get_session()
    try:
        rows = await repo.review_queue(session, limit, max_confidence, doc_type)
        items = [{
            "field_id": f.id, "document_id": f.document_id,
            "path": f.field_path, **envelope(f),
        } for f in rows]
        return paginate(items, None, limit)
    finally:
        await session.close()


@mcp.tool()
async def compare_documents(doc_id_a: int, doc_id_b: int) -> dict:
    """Compare two documents field-by-field (e.g. an invoice against its
    purchase order — a real reconciliation use case). Returns matching and
    mismatching fields with both confidence envelopes so uncertainty is
    visible on each side of every mismatch.
    """
    a = await get_extraction(doc_id_a, include_low_confidence=True)
    b = await get_extraction(doc_id_b, include_low_confidence=True)
    if "error" in a or "error" in b:
        return {"error": a.get("error") or b.get("error")}
    matches, mismatches = [], []
    for path in sorted(set(a["fields"]) & set(b["fields"])):
        va, vb = a["fields"][path], b["fields"][path]
        (matches if va["value"] == vb["value"] else mismatches).append(
            {"path": path, "a": va, "b": vb})
    return {"doc_a": doc_id_a, "doc_b": doc_id_b,
            "matches": len(matches), "mismatches": mismatches,
            "only_in_a": sorted(set(a["fields"]) - set(b["fields"])),
            "only_in_b": sorted(set(b["fields"]) - set(a["fields"]))}


# --- write tools -------------------------------------------------------------
# These MODIFY stored data. They require explicit IDs (no bulk-by-predicate:
# nothing like "approve everything above 0.8") and every mutation is written
# to review_actions with the calling client identity.


def _caller() -> str:
    try:
        ctx = mcp.get_context()
        return getattr(ctx.session, "client_params", None) and \
            ctx.session.client_params.clientInfo.name or "mcp-client"
    except Exception:
        return "mcp-client"


@mcp.tool()
async def approve_field(field_id: int, note: str | None = None) -> dict:
    """MUTATES STORED DATA: marks one flagged field as human-approved.
    Requires the explicit field_id from list_review_queue. Only call this when
    the user has confirmed the value is correct — never approve in bulk.
    """
    session = get_session()
    try:
        field = await repo.get_field(session, field_id)
        if not field:
            return {"error": f"field {field_id} not found"}
        action = await repo.approve_field(session, field, reviewer=_caller(),
                                          note=note)
        return {"action_id": action.id, "field_id": field_id, "status": "approved"}
    finally:
        await session.close()


@mcp.tool()
async def correct_field(field_id: int, new_value: str,
                        note: str | None = None) -> dict:
    """MUTATES STORED DATA: replaces a field's value with a human-supplied
    correction. Requires the explicit field_id. The correction is logged to
    review_actions (which doubles as the gold-label source for future evals).
    """
    session = get_session()
    try:
        field = await repo.get_field(session, field_id)
        if not field:
            return {"error": f"field {field_id} not found"}
        action = await repo.correct_field(session, field, new_value,
                                          reviewer=_caller(), note=note)
        return {"action_id": action.id, "field_id": field_id,
                "old_value": action.old_value, "new_value": action.new_value}
    finally:
        await session.close()


@mcp.tool()
async def process_document(file_path: str, doc_type_hint: str | None = None) -> dict:
    """MUTATES STORED DATA: kicks off extraction of a PDF at a local file path
    and returns a job id immediately (does not block). Poll get_job_status for
    the resulting document_id, then use get_extraction.
    """
    try:
        record = ingest_pdf(file_path)
    except (IngestError, OSError) as exc:
        return {"error": str(exc)}

    job_id = uuid.uuid4().hex[:12]
    _JOBS[job_id] = {"status": "processing", "document_id": None}

    async def worker() -> None:
        session = get_session()
        try:
            doc = await repo.upsert_document(session, record)
            llm = get_llm_client()
            result = await asyncio.to_thread(run_pipeline, record, llm)
            await repo.save_result(session, doc, result, model_version=llm.provider)
            _JOBS[job_id] = {"status": "done", "document_id": doc.id}
        except Exception as exc:
            _JOBS[job_id] = {"status": "failed", "error": str(exc)}
        finally:
            await session.close()

    asyncio.get_running_loop().create_task(worker())
    return {"job_id": job_id, "status": "processing"}


@mcp.tool()
async def get_job_status(job_id: str) -> dict:
    """Check a process_document job. Returns document_id once done."""
    return _JOBS.get(job_id, {"error": f"unknown job {job_id}"})
