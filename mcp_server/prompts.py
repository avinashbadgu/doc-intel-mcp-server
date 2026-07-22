"""MCP prompts — reusable workflow templates that walk a calling agent through
multi-step document workflows."""

from mcp_server.core import mcp


@mcp.prompt()
def audit_invoice_batch(vendor: str, date_from: str, date_to: str) -> str:
    """Walk through auditing a vendor's invoices for duplicates and anomalies."""
    return f"""Audit the invoices from vendor "{vendor}" between {date_from} and {date_to}.

Work through these steps:
1. search_documents(doc_type="invoice", vendor="{vendor}", date_from="{date_from}", date_to="{date_to}") — page through all results.
2. For each document, get_extraction(document_id) and collect invoice_number, invoice_date, and total.
3. Duplicates: flag any repeated invoice_number, and any pair with identical total + invoice_date.
4. Anomalies: flag totals more than 3x the batch median, and any total whose confidence envelope shows verified=false or confidence < 0.7.
5. Unverified data: list every field you relied on that was below 0.7 confidence, using get_field_provenance to cite its page and source span.
6. Report: a summary table of invoices, a duplicates section, an anomalies section, and an "uncertain data" section. Never present a low-confidence value as fact — mark it as unverified."""


@mcp.prompt()
def reconcile_po(invoice_id: int, po_id: int) -> str:
    """Invoice-to-purchase-order line-item reconciliation workflow."""
    return f"""Reconcile invoice #{invoice_id} against purchase order #{po_id}.

Work through these steps:
1. compare_documents({invoice_id}, {po_id}) for the field-level diff.
2. get_extraction on both (include_low_confidence=True) and align line items by description (fuzzy match — descriptions rarely match exactly).
3. For each aligned pair, compare quantity, unit_price, and amount. Flag: quantity mismatches, price increases, and items on the invoice with no PO counterpart.
4. Check the invoice total against the PO total; explain any difference using the line-item findings.
5. For every mismatch, include both confidence envelopes — a mismatch where one side is unverified (verified=false) is a data-quality question, not necessarily a billing discrepancy. Use get_field_provenance to cite where each disputed number appears.
6. Verdict: APPROVE (totals and items align), QUERY VENDOR (real discrepancies), or NEEDS HUMAN REVIEW (discrepancies rest on low-confidence extractions)."""
