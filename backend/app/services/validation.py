"""Validation rules engine.

Each rule produces `Issue`s with a stable machine-readable code. Errors always
send the invoice to manual review; warnings are informational unless they are
in REVIEW_WARNING_CODES. Duplicate detection needs the database and lives in
`check_duplicates`.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.extraction.normalize import ISO_4217, norm_invoice_number, norm_key
from app.extraction.schema import InvoiceData

REQUIRED_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total")
RECOMMENDED_FIELDS = ("customer_name", "subtotal", "tax", "currency")
REVIEW_WARNING_CODES = {"LOW_CONFIDENCE", "EXTRACTION_CONFLICT", "UNGROUNDED_VALUE_DISCARDED", "INVALID_DATE",
                        "UNUSUAL_TAX_RATE"}


@dataclass
class Issue:
    code: str
    severity: str  # error | warning
    message: str
    field: str | None = None
    details: dict[str, Any] = dc_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _fmt(d: Decimal | None) -> str:
    return "—" if d is None else f"{d:,.2f}"


def validate_invoice(inv: InvoiceData, settings: Settings, today: dt.date | None = None) -> list[Issue]:
    issues: list[Issue] = []
    tol = Decimal(str(settings.amount_abs_tolerance))
    today = today or dt.date.today()

    # --- completeness -------------------------------------------------------
    for f in REQUIRED_FIELDS:
        if getattr(inv, f) is None:
            issues.append(Issue("MISSING_FIELD", "error", f"Required field '{f}' is missing", f))
    for f in RECOMMENDED_FIELDS:
        if getattr(inv, f) is None:
            issues.append(Issue("MISSING_FIELD", "warning", f"Field '{f}' was not found in the document", f))

    # --- numeric sanity -----------------------------------------------------
    for f in ("subtotal", "tax", "total"):
        v = getattr(inv, f)
        if v is not None and v < 0:
            issues.append(Issue("NEGATIVE_AMOUNT", "warning",
                                f"{f} is negative ({_fmt(v)}); confirm this is a credit note", f))
        if v is not None and abs(v) >= Decimal("1e13"):
            issues.append(Issue("INVALID_AMOUNT", "error", f"{f} value {v} is implausibly large", f))
    if inv.tax is not None and inv.subtotal is not None and inv.subtotal > 0:
        rate = inv.tax / inv.subtotal
        if rate > Decimal(str(settings.max_reasonable_tax_rate)):
            issues.append(Issue("UNUSUAL_TAX_RATE", "warning",
                                f"Tax is {rate:.0%} of subtotal, above the expected maximum", "tax",
                                {"rate": float(rate)}))

    # --- arithmetic consistency ---------------------------------------------
    if inv.subtotal is not None and inv.tax is not None and inv.total is not None:
        expected = inv.subtotal + inv.tax
        if abs(expected - inv.total) > tol:
            issues.append(Issue(
                "TOTAL_MISMATCH", "error",
                f"Subtotal {_fmt(inv.subtotal)} + tax {_fmt(inv.tax)} = {_fmt(expected)}, "
                f"but total is {_fmt(inv.total)} (difference {_fmt(inv.total - expected)})",
                "total", {"expected": str(expected), "actual": str(inv.total)}))
    elif inv.subtotal is not None and inv.tax is None and inv.total is not None and abs(inv.subtotal - inv.total) > tol:
        issues.append(Issue("TOTAL_MISMATCH", "warning",
                            f"Total {_fmt(inv.total)} differs from subtotal {_fmt(inv.subtotal)} but no tax was found",
                            "total"))
    if inv.subtotal is not None and inv.total is not None and inv.tax is not None and inv.total < inv.subtotal \
            and inv.tax >= 0:
        pass  # already covered by TOTAL_MISMATCH

    for idx, li in enumerate(inv.line_items, start=1):
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = (li.quantity * li.unit_price).quantize(Decimal("0.01"))
            if abs(expected - li.amount) > tol:
                issues.append(Issue(
                    "LINE_ITEM_MISMATCH", "error",
                    f"Line {idx} '{(li.description or '')[:40]}': {li.quantity} × {_fmt(li.unit_price)} = "
                    f"{_fmt(expected)}, but amount is {_fmt(li.amount)}", "line_items",
                    {"line": idx, "expected": str(expected), "actual": str(li.amount)}))
        if li.amount is None:
            issues.append(Issue("LINE_ITEM_INCOMPLETE", "warning", f"Line {idx} has no amount", "line_items",
                                {"line": idx}))
    amounts = [li.amount for li in inv.line_items if li.amount is not None]
    if amounts and len(amounts) == len(inv.line_items):
        items_sum = sum(amounts, Decimal("0"))
        target_field = "subtotal" if inv.subtotal is not None else ("total" if inv.total is not None and inv.tax in (None, Decimal(0)) else None)
        target = getattr(inv, target_field) if target_field else None
        if target is not None and abs(items_sum - target) > tol * max(1, len(amounts)):
            issues.append(Issue(
                "LINE_ITEMS_SUM_MISMATCH", "error",
                f"Line items sum to {_fmt(items_sum)} but {target_field} is {_fmt(target)} "
                f"(difference {_fmt(target - items_sum)})", target_field,
                {"line_items_sum": str(items_sum), target_field: str(target)}))
    if not inv.line_items:
        issues.append(Issue("MISSING_FIELD", "warning", "No line items were found", "line_items"))

    # --- dates / codes --------------------------------------------------------
    if inv.invoice_date is not None:
        if inv.invoice_date > today + dt.timedelta(days=1):
            issues.append(Issue("INVALID_DATE", "warning", f"Invoice date {inv.invoice_date} is in the future",
                                "invoice_date"))
        elif inv.invoice_date < dt.date(1990, 1, 1):
            issues.append(Issue("INVALID_DATE", "warning", f"Invoice date {inv.invoice_date} is implausibly old",
                                "invoice_date"))
    if inv.currency is not None and inv.currency not in ISO_4217:
        issues.append(Issue("INVALID_CURRENCY", "error", f"'{inv.currency}' is not an ISO-4217 currency code",
                            "currency"))

    # --- extraction quality ---------------------------------------------------
    for f, c in sorted(inv.field_confidence.items()):
        if getattr(inv, f, None) not in (None, []) and c < settings.review_confidence_threshold:
            issues.append(Issue("LOW_CONFIDENCE", "warning", f"Low extraction confidence for {f} ({c:.0%})", f,
                                {"confidence": c}))
    for w in inv.warnings:
        if "discarded ungrounded" in w:
            issues.append(Issue("UNGROUNDED_VALUE_DISCARDED", "warning", w))
        elif "LLM read" in w or "differs between rows" in w:
            issues.append(Issue("EXTRACTION_CONFLICT", "warning", w))
        elif "ambiguous date" in w:
            issues.append(Issue("AMBIGUOUS_DATE", "warning", w, "invoice_date"))
    return issues


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity == "error" or i.code in REVIEW_WARNING_CODES for i in issues)


def duplicate_key(supplier: str | None, number: str | None) -> str | None:
    n = norm_invoice_number(number)
    if not n:
        return None
    return f"{norm_key(supplier)}|{n}"


def check_duplicates(session: Session, *, invoice_id, document_id, key: str | None,
                     total: Decimal | None, file_type: str | None = None,
                     seen_in_batch: dict[str, Any] | None = None) -> list[Issue]:
    """Same supplier + invoice number already stored in another document, or twice in this one.

    Two scanned/PDF copies of one invoice are a double-payment risk -> error.
    A PDF invoice that also appears in a spreadsheet (e.g. an ERP/ledger export
    uploaded for cross-verification) is expected -> warning only.
    """
    from app.models import Document, Invoice
    from app.processing.file_detection import SPREADSHEET_TYPES

    if not key:
        return []
    issues: list[Issue] = []
    stmt = (
        select(Invoice.id, Invoice.document_id, Invoice.total, Document.original_filename, Document.file_type)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.duplicate_key == key)
        .where(Invoice.document_id != document_id)
        .limit(5)
    )
    this_is_sheet = file_type in SPREADSHEET_TYPES
    for other_id, other_doc, other_total, fname, other_type in session.execute(stmt):
        same_amount = total is not None and other_total is not None and abs(total - other_total) <= Decimal("0.01")
        cross_source = this_is_sheet != (other_type in SPREADSHEET_TYPES)
        details = {"other_invoice_id": str(other_id), "other_document_id": str(other_doc),
                   "same_total": same_amount, "cross_source": cross_source}
        if cross_source:
            issues.append(Issue(
                "CROSS_SOURCE_MATCH", "warning" if same_amount else "error",
                f"Same invoice also appears in '{fname}'" +
                ("" if same_amount else f" with a different total ({_fmt(other_total)} vs {_fmt(total)})"),
                "invoice_number", details))
        else:
            issues.append(Issue(
                "DUPLICATE_INVOICE", "error",
                f"Possible duplicate: invoice already exists in '{fname}'" +
                ("" if same_amount else " with a different total"), "invoice_number", details))
    if seen_in_batch is not None:
        if key in seen_in_batch:
            issues.append(Issue("DUPLICATE_INVOICE", "error", "Invoice appears more than once in this document",
                                "invoice_number", {"other_invoice_id": str(seen_in_batch[key])}))
        else:
            seen_in_batch[key] = invoice_id
    return issues
