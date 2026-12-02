"""Manual corrections, approvals and re-validation."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.extraction.normalize import ISO_4217
from app.extraction.schema import InvoiceData, LineItemData
from app.models import Correction, Document, DocumentStatus, Invoice, LineItem, ValidationIssue
from app.schemas import InvoiceCorrection
from app.services.pipeline import persist_issues
from app.services.validation import check_duplicates, duplicate_key, needs_review, validate_invoice

EDITABLE = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def to_invoice_data(inv: Invoice) -> InvoiceData:
    return InvoiceData(
        invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, supplier_name=inv.supplier_name,
        customer_name=inv.customer_name, subtotal=inv.subtotal, tax=inv.tax, total=inv.total, currency=inv.currency,
        line_items=[LineItemData(description=li.description, quantity=li.quantity, unit_price=li.unit_price,
                                 amount=li.amount) for li in inv.line_items],
        field_confidence=dict(inv.field_confidence or {}), method=inv.extraction_method,
        warnings=list(inv.extraction_warnings or []),
    )


def revalidate(session: Session, inv: Invoice, settings: Settings) -> None:
    session.execute(delete(ValidationIssue).where(ValidationIssue.invoice_id == inv.id))
    data = to_invoice_data(inv)
    doc = session.get(Document, inv.document_id)
    issues = validate_invoice(data, settings)
    issues += check_duplicates(session, invoice_id=inv.id, document_id=inv.document_id, key=inv.duplicate_key,
                               total=inv.total, file_type=doc.file_type if doc else None)
    persist_issues(session, inv.document_id, inv.id, issues)
    if inv.review_status != "approved":
        inv.needs_review = needs_review(issues)


def refresh_document_status(session: Session, document_id) -> None:
    doc = session.get(Document, document_id)
    if doc is None or doc.status not in (DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW):
        return
    session.flush()
    invoices = session.scalars(select(Invoice).where(Invoice.document_id == document_id)).all()
    blocking_doc_issue = session.scalar(
        select(ValidationIssue.id).where(ValidationIssue.document_id == document_id,
                                         ValidationIssue.invoice_id.is_(None),
                                         ValidationIssue.severity == "error").limit(1))
    review = (not invoices) or any(i.needs_review for i in invoices) or blocking_doc_issue is not None
    doc.status = DocumentStatus.NEEDS_REVIEW if review else DocumentStatus.COMPLETED


def apply_correction(session: Session, inv: Invoice, body: InvoiceCorrection, settings: Settings,
                     principal: str) -> list[str]:
    data = body.model_dump(exclude_unset=True)
    reason = data.pop("reason", None)
    by = data.pop("corrected_by", None) or principal
    items = data.pop("line_items", None) if "line_items" in data else None
    changed: list[str] = []
    conf = dict(inv.field_confidence or {})
    evidence = dict(inv.evidence or {})
    for field, new in data.items():
        if field not in EDITABLE:
            continue
        if field == "currency" and new is not None:
            new = new.upper()
            if new not in ISO_4217:
                raise HTTPException(422, f"'{new}' is not an ISO-4217 currency code")
        if field in ("invoice_number", "supplier_name", "customer_name") and isinstance(new, str):
            new = new.strip() or None
        old = getattr(inv, field)
        if _s(old) == _s(new):
            continue
        session.add(Correction(invoice_id=inv.id, field=field, old_value=_s(old), new_value=_s(new),
                               corrected_by=by, reason=reason))
        setattr(inv, field, new)
        conf[field] = 1.0
        evidence[field] = "manual correction"
        changed.append(field)
    if items is not None:
        old_summary = f"{len(inv.line_items)} item(s), sum {_s(sum((li.amount or 0 for li in inv.line_items), Decimal(0)))}"
        session.execute(delete(LineItem).where(LineItem.invoice_id == inv.id))
        session.expire(inv, ["line_items"])
        for i, li in enumerate(items, start=1):
            session.add(LineItem(invoice_id=inv.id, position=i, description=li.get("description"),
                                 quantity=li.get("quantity"), unit_price=li.get("unit_price"),
                                 amount=li.get("amount")))
        new_sum = sum((Decimal(str(li["amount"])) for li in items if li.get("amount") is not None), Decimal(0))
        session.add(Correction(invoice_id=inv.id, field="line_items", old_value=old_summary,
                               new_value=f"{len(items)} item(s), sum {_s(new_sum)}", corrected_by=by, reason=reason))
        conf["line_items"] = 1.0
        changed.append("line_items")
    if not changed:
        return changed
    inv.field_confidence = conf
    inv.evidence = evidence
    inv.extraction_warnings = [w for w in (inv.extraction_warnings or [])
                               if not any(f in w for f in changed)]
    inv.is_corrected = True
    inv.review_status = "pending"
    inv.duplicate_key = duplicate_key(inv.supplier_name, inv.invoice_number)
    session.flush()
    session.refresh(inv, ["line_items"])
    revalidate(session, inv, settings)
    refresh_document_status(session, inv.document_id)
    return changed


def approve(session: Session, inv: Invoice, principal: str, note: str | None) -> None:
    if inv.review_status != "approved":
        session.add(Correction(invoice_id=inv.id, field="review_status", old_value=inv.review_status,
                               new_value="approved", corrected_by=principal, reason=note))
    inv.review_status = "approved"
    inv.needs_review = False
    refresh_document_status(session, inv.document_id)
