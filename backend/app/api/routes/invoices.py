"""Invoice filtering, detail, manual corrections, approval and CSV export."""
from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.db import get_db
from app.models import Invoice
from app.schemas import ApproveIn, InvoiceCorrection, InvoiceList, InvoiceOut
from app.security import require_api_key
from app.services.review import apply_correction, approve
from app.services.search import SearchFilters

router = APIRouter(prefix="/invoices", tags=["invoices"])


def _filters(supplier: str | None = Query(None, max_length=200), customer: str | None = Query(None, max_length=200),
             invoice_number: str | None = Query(None, max_length=128), currency: str | None = Query(None, max_length=3),
             date_from: dt.date | None = None, date_to: dt.date | None = None,
             min_total: Decimal | None = None, max_total: Decimal | None = None,
             needs_review: bool | None = None) -> SearchFilters:
    return SearchFilters(supplier=supplier, customer=customer, invoice_number=invoice_number, currency=currency,
                         date_from=date_from, date_to=date_to, min_total=min_total, max_total=max_total,
                         needs_review=needs_review)


def _query(f: SearchFilters, document_id: uuid.UUID | None):
    stmt = select(Invoice).where(*f.invoice_conditions())
    if document_id:
        stmt = stmt.where(Invoice.document_id == document_id)
    return stmt


@router.get("", response_model=InvoiceList, summary="Keyword/structured filtering of extracted invoices")
def list_invoices(f: SearchFilters = Depends(_filters), document_id: uuid.UUID | None = None,
                  sort: str = Query("-created_at", pattern="^-?(created_at|invoice_date|total|supplier_name)$"),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    stmt = _query(f, document_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    col = getattr(Invoice, sort.lstrip("-"))
    stmt = stmt.order_by(col.desc() if sort.startswith("-") else col.asc(), Invoice.id)
    return InvoiceList(total=total, limit=limit, offset=offset, items=db.scalars(stmt.limit(limit).offset(offset)).all())


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(v) -> str:
    """Neutralise CSV/Excel formula injection for text cells."""
    if v is None:
        return ""
    s = str(v)
    return "'" + s if s.startswith(_FORMULA_PREFIXES) else s


@router.get("/export.csv", summary="Export filtered invoices as CSV (for ERP import)")
def export_csv(f: SearchFilters = Depends(_filters), document_id: uuid.UUID | None = None,
               db: Session = Depends(get_db)):
    stmt = _query(f, document_id).order_by(Invoice.created_at).limit(100_000)
    cols = ["invoice_id", "document_id", "invoice_number", "invoice_date", "supplier_name", "customer_name",
            "subtotal", "tax", "total", "currency", "needs_review", "review_status", "is_corrected"]

    def rows():
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        yield buf.getvalue()
        for inv in db.scalars(stmt).yield_per(500):
            buf.seek(0)
            buf.truncate()
            w.writerow([inv.id, inv.document_id, _safe_cell(inv.invoice_number), inv.invoice_date or "",
                        _safe_cell(inv.supplier_name), _safe_cell(inv.customer_name),
                        inv.subtotal if inv.subtotal is not None else "", inv.tax if inv.tax is not None else "",
                        inv.total if inv.total is not None else "", inv.currency or "", inv.needs_review,
                        inv.review_status, inv.is_corrected])
            yield buf.getvalue()

    return StreamingResponse(rows(), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="invoices.csv"'})


def _get(db: Session, invoice_id: uuid.UUID) -> Invoice:
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id)
                    .options(selectinload(Invoice.line_items), selectinload(Invoice.issues)))
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    return inv


@router.get("/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    return _get(db, invoice_id)


@router.patch("/{invoice_id}", response_model=InvoiceOut, summary="Manually correct extracted values")
def correct_invoice(invoice_id: uuid.UUID, body: InvoiceCorrection, db: Session = Depends(get_db),
                    principal: str = Depends(require_api_key)):
    inv = _get(db, invoice_id)
    changed = apply_correction(db, inv, body, get_settings(), principal)
    db.commit()
    if not changed:
        raise HTTPException(422, "No changes: the submitted values equal the current values")
    db.expire_all()
    return _get(db, invoice_id)


@router.post("/{invoice_id}/approve", response_model=InvoiceOut, summary="Mark a reviewed invoice as approved")
def approve_invoice(invoice_id: uuid.UUID, body: ApproveIn | None = None, db: Session = Depends(get_db),
                    principal: str = Depends(require_api_key)):
    inv = _get(db, invoice_id)
    approve(db, inv, (body.approved_by if body and body.approved_by else principal), body.note if body else None)
    db.commit()
    db.expire_all()
    return _get(db, invoice_id)
