"""Search, reconciliation (cross-verification), jobs and stats endpoints."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import Document, DocumentPage, DocumentStatus, Invoice, ProcessingEvent, Reconciliation, ValidationIssue
from app.processing.file_detection import SPREADSHEET_TYPES
from app.schemas import ReconciliationIn, ReconciliationOut, ReprocessFailedIn, SearchMode
from app.security import require_api_key
from app.services.queue import QueueUnavailable, enqueue_document
from app.services.reconciliation import cross_verify
from app.services.search import SearchFilters, search

router = APIRouter()

PERMANENT_ERRORS = {"CORRUPTED_FILE", "ENCRYPTED_FILE", "UNSUPPORTED_FILE_TYPE", "EMPTY_FILE", "EMPTY_DOCUMENT",
                    "FILE_TOO_LARGE"}


# ----------------------------------------------------------------------------- search
@router.get("/search", tags=["search"], summary="Keyword, semantic or hybrid document search with filters")
def search_documents(
    q: str | None = Query(None, max_length=500),
    mode: SearchMode = "hybrid",
    status: str | None = None,
    file_type: str | None = None,
    supplier: str | None = Query(None, max_length=200),
    customer: str | None = Query(None, max_length=200),
    invoice_number: str | None = Query(None, max_length=128),
    currency: str | None = Query(None, max_length=3),
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    min_total: Decimal | None = None,
    max_total: Decimal | None = None,
    needs_review: bool | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    filters = SearchFilters(status=status, file_type=file_type, supplier=supplier, customer=customer,
                            invoice_number=invoice_number, currency=currency, date_from=date_from, date_to=date_to,
                            min_total=min_total, max_total=max_total, needs_review=needs_review)
    return search(db, q=q, mode=mode, filters=filters, limit=limit, offset=offset)


# ----------------------------------------------------------------------------- reconciliation
def _kind(a: Document, b: Document) -> str:
    sa, sb = a.file_type in SPREADSHEET_TYPES, b.file_type in SPREADSHEET_TYPES
    if not sa and not sb:
        return "pdf_pdf" if a.file_type == b.file_type == "pdf" else "document_document"
    if sa != sb:
        return "document_spreadsheet"
    return "spreadsheet_spreadsheet"


@router.post("/reconciliations", response_model=ReconciliationOut, status_code=201, tags=["reconciliation"],
             summary="Cross-verify two documents (PDF↔PDF, PDF↔Excel/CSV)")
def create_reconciliation(body: ReconciliationIn, db: Session = Depends(get_db),
                          principal: str = Depends(require_api_key)):
    if body.source_document_id == body.target_document_id:
        raise HTTPException(422, "Source and target must be different documents")
    docs = {d.id: d for d in db.scalars(select(Document).where(
        Document.id.in_([body.source_document_id, body.target_document_id])))}
    if len(docs) != 2:
        raise HTTPException(404, "Document not found")
    for d in docs.values():
        if d.status not in (DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW):
            raise HTTPException(409, f"Document '{d.original_filename}' is not processed yet (status {d.status})")

    def load(doc_id):
        return db.scalars(select(Invoice).where(Invoice.document_id == doc_id)
                          .options(selectinload(Invoice.line_items)).order_by(Invoice.segment_index)).all()

    report = cross_verify(list(load(body.source_document_id)), list(load(body.target_document_id)), body.tolerance)
    rec = Reconciliation(source_document_id=body.source_document_id, target_document_id=body.target_document_id,
                         kind=_kind(docs[body.source_document_id], docs[body.target_document_id]),
                         summary=report["summary"], results=report["results"], created_by=principal)
    db.add(rec)
    db.commit()
    return rec


@router.get("/reconciliations", response_model=list[ReconciliationOut], tags=["reconciliation"])
def list_reconciliations(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return db.scalars(select(Reconciliation).order_by(Reconciliation.created_at.desc()).limit(limit)).all()


@router.get("/reconciliations/{rec_id}", response_model=ReconciliationOut, tags=["reconciliation"])
def get_reconciliation(rec_id: uuid.UUID, db: Session = Depends(get_db)):
    rec = db.get(Reconciliation, rec_id)
    if rec is None:
        raise HTTPException(404, "Reconciliation not found")
    return rec


# ----------------------------------------------------------------------------- jobs
@router.post("/jobs/reprocess-failed", tags=["jobs"], summary="Re-queue failed jobs")
def reprocess_failed(body: ReprocessFailedIn | None = None, include_permanent: bool = False,
                     db: Session = Depends(get_db)):
    body = body or ReprocessFailedIn()
    stmt = select(Document).where(Document.status == DocumentStatus.FAILED)
    if body.document_ids:
        stmt = stmt.where(Document.id.in_(body.document_ids))
    if body.error_code:
        stmt = stmt.where(Document.error_code == body.error_code)
    elif not include_permanent and not body.document_ids:
        # corrupted/encrypted files fail deterministically; skip them unless explicitly requested
        stmt = stmt.where(Document.error_code.notin_(PERMANENT_ERRORS))
    docs = db.scalars(stmt.limit(1000)).all()
    for doc in docs:
        doc.status, doc.stage, doc.progress, doc.attempts = DocumentStatus.QUEUED, "queued", 0, 0
        db.add(ProcessingEvent(document_id=doc.id, attempt=0, stage="reprocess", status="info",
                               message="bulk reprocess of failed job"))
    db.commit()
    queued = []
    for doc in docs:
        try:
            enqueue_document(doc.id)
        except QueueUnavailable:
            pass
        queued.append(str(doc.id))
    return {"requeued": len(queued), "document_ids": queued}


@router.get("/jobs/summary", tags=["jobs"], summary="Queue / job state counts")
def jobs_summary(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    failures = dict(db.execute(select(Document.error_code, func.count()).where(
        Document.status == DocumentStatus.FAILED).group_by(Document.error_code)).all())
    return {"by_status": {s: counts.get(s, 0) for s in sorted(DocumentStatus.ALL)},
            "failed_by_error": failures}


# ----------------------------------------------------------------------------- stats
@router.get("/stats", tags=["stats"], summary="Dashboard statistics")
def stats(db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    by_type = dict(db.execute(select(Document.file_type, func.count()).group_by(Document.file_type)).all())
    total_docs = sum(by_status.values())
    terminal = sum(by_status.get(s, 0) for s in DocumentStatus.TERMINAL)
    succeeded = by_status.get(DocumentStatus.COMPLETED, 0) + by_status.get(DocumentStatus.NEEDS_REVIEW, 0)
    avg_ms = db.execute(select(Document.file_type, func.avg(Document.processing_ms), func.count())
                        .where(Document.processing_ms.is_not(None),
                               Document.status.in_([DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW]))
                        .group_by(Document.file_type)).all()
    pages = (db.scalar(select(func.count()).select_from(DocumentPage)) or 0,
             db.scalar(select(func.count()).select_from(DocumentPage).where(DocumentPage.method == "ocr")) or 0)
    inv_total = db.scalar(select(func.count()).select_from(Invoice)) or 0
    inv_review = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.needs_review.is_(True))) or 0
    inv_corrected = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.is_corrected.is_(True))) or 0
    issues = db.execute(select(ValidationIssue.code, func.count()).group_by(ValidationIssue.code)
                        .order_by(func.count().desc()).limit(12)).all()
    from app.config import get_settings
    from app.extraction.extractor import Extractor
    from app.services.embeddings import get_embedder

    settings = get_settings()
    return {
        "config": {"extractor": Extractor(settings).mode, "llm_model": settings.llm_model if
                   Extractor(settings).mode != "rules" else None, "embedding_model": get_embedder().name,
                   "queue_mode": settings.queue_mode},
        "documents": {"total": total_docs, "by_status": by_status, "by_type": by_type,
                      "success_rate": round(succeeded / terminal, 4) if terminal else None,
                      "failure_rate": round(by_status.get(DocumentStatus.FAILED, 0) / terminal, 4) if terminal else None},
        "pages": {"total": pages[0], "ocr": pages[1]},
        "invoices": {"total": inv_total, "needs_review": inv_review, "corrected": inv_corrected},
        "processing_ms_avg_by_type": {t: {"avg_ms": int(a or 0), "count": n} for t, a, n in avg_ms},
        "issues_by_code": {c: n for c, n in issues},
    }
