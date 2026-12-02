"""Document upload, status, results, page text, history, reprocess."""
from __future__ import annotations

import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.db import get_db
from app.models import (
    Correction,
    Document,
    DocumentPage,
    DocumentStatus,
    Invoice,
    ProcessingEvent,
    ValidationIssue,
)
from app.processing.file_detection import MIME_TYPES, extension_of
from app.schemas import (
    DocumentDetail,
    DocumentList,
    DocumentOut,
    DocumentStatusOut,
    HistoryOut,
    InvoiceOut,
    PageTextList,
    UploadAccepted,
    UploadRejectedOut,
    UploadResponse,
)
from app.security import require_api_key
from app.services.queue import QueueUnavailable, enqueue_document
from app.services.storage import LocalStorage, UploadRejected, sanitize_filename

router = APIRouter(prefix="/documents", tags=["documents"])

EXT_TO_TYPE = {".pdf": "pdf", ".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".tif": "tiff", ".tiff": "tiff",
               ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv"}


def get_document_or_404(db: Session, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


def _with_counts(db: Session, docs: list[Document]) -> list[DocumentOut]:
    ids = [d.id for d in docs]
    review: dict[uuid.UUID, int] = defaultdict(int)
    issues: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"error": 0, "warning": 0})
    if ids:
        for doc_id, n in db.execute(select(Invoice.document_id, func.count()).where(
                Invoice.document_id.in_(ids), Invoice.needs_review.is_(True)).group_by(Invoice.document_id)):
            review[doc_id] = n
        for doc_id, sev, n in db.execute(select(ValidationIssue.document_id, ValidationIssue.severity, func.count())
                                         .where(ValidationIssue.document_id.in_(ids))
                                         .group_by(ValidationIssue.document_id, ValidationIssue.severity)):
            issues[doc_id][sev] = n
    out = []
    for d in docs:
        item = DocumentOut.model_validate(d)
        item.needs_review_count = review[d.id]
        item.issue_counts = dict(issues[d.id])
        out.append(item)
    return out


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=UploadResponse,
             summary="Upload one or more documents for processing")
async def upload_documents(files: list[UploadFile] = File(..., description="PDF, JPG, PNG, TIFF, XLSX, XLS or CSV"),
                           db: Session = Depends(get_db), principal: str = Depends(require_api_key)):
    settings = get_settings()
    if len(files) > settings.max_files_per_request:
        raise HTTPException(413,
                            f"At most {settings.max_files_per_request} files per request")
    storage = LocalStorage(settings)
    accepted: list[tuple[Document, UploadAccepted]] = []
    rejected: list[UploadRejectedOut] = []
    for upload in files:
        name = sanitize_filename(upload.filename)
        try:
            stored = await storage.save_upload(upload)
        except UploadRejected as exc:
            rejected.append(UploadRejectedOut(filename=name, code=exc.code, message=str(exc)))
            continue
        finally:
            await upload.close()
        file_type = stored.sniffed_type if stored.sniffed_type not in (None, "zip") else \
            EXT_TO_TYPE.get(extension_of(name), "xlsx")
        dup = db.scalar(select(Document.id).where(Document.sha256 == stored.sha256)
                        .order_by(Document.created_at).limit(1))
        doc = Document(original_filename=name, file_type=file_type, mime_type=MIME_TYPES.get(file_type, "application/octet-stream"),
                       size_bytes=stored.size, sha256=stored.sha256, storage_path=stored.path,
                       status=DocumentStatus.QUEUED, stage="queued", progress=0, duplicate_of_id=dup,
                       uploaded_by=principal)
        db.add(doc)
        db.flush()
        db.add(ProcessingEvent(document_id=doc.id, attempt=0, stage="upload", status="succeeded",
                               message=f"received {stored.size} bytes", details={"sha256": stored.sha256}))
        db.commit()
        accepted.append((doc, UploadAccepted(id=doc.id, filename=name, file_type=file_type, size_bytes=stored.size,
                                             status=doc.status, duplicate_of_id=dup)))
    for doc, out in accepted:
        try:
            enqueue_document(doc.id)
        except QueueUnavailable:
            out.warning = "Queued; the processing queue is temporarily unavailable and will pick it up automatically"
        db.refresh(doc)
        out.status = doc.status
    body = UploadResponse(accepted=[a for _, a in accepted], rejected=rejected)
    if not accepted:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=body.model_dump(mode="json"))
    return body


@router.get("", response_model=DocumentList, summary="List documents with filters")
def list_documents(
    status_: str | None = Query(None, alias="status"),
    file_type: str | None = None,
    q: str | None = Query(None, max_length=200, description="filename contains"),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    stmt = select(Document)
    if status_:
        stmt = stmt.where(Document.status.in_(status_.split(",")))
    if file_type:
        stmt = stmt.where(Document.file_type.in_(file_type.split(",")))
    if q:
        stmt = stmt.where(Document.original_filename.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)).all()
    return DocumentList(total=total or 0, limit=limit, offset=offset, items=_with_counts(db, list(docs)))


@router.get("/status", response_model=list[DocumentStatusOut], summary="Batch processing status (polling)")
def batch_status(ids: str = Query(..., description="comma-separated document ids (max 200)"),
                 db: Session = Depends(get_db)):
    try:
        id_list = [uuid.UUID(x) for x in ids.split(",") if x.strip()][:200]
    except ValueError:
        raise HTTPException(422, "ids must be UUIDs")
    return db.scalars(select(Document).where(Document.id.in_(id_list))).all()


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = get_document_or_404(db, document_id)
    invoices = db.scalars(select(Invoice).where(Invoice.document_id == document_id)
                          .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))
                          .order_by(Invoice.segment_index)).all()
    doc_issues = db.scalars(select(ValidationIssue).where(ValidationIssue.document_id == document_id,
                                                          ValidationIssue.invoice_id.is_(None))).all()
    base = _with_counts(db, [doc])[0]
    return DocumentDetail(**base.model_dump(), invoices=[InvoiceOut.model_validate(i) for i in invoices],
                          document_issues=doc_issues)


@router.get("/{document_id}/status", response_model=DocumentStatusOut)
def get_status(document_id: uuid.UUID, db: Session = Depends(get_db)):
    return get_document_or_404(db, document_id)


@router.get("/{document_id}/results", response_model=list[InvoiceOut], summary="Extracted invoices + validation")
def get_results(document_id: uuid.UUID, db: Session = Depends(get_db)):
    get_document_or_404(db, document_id)
    return db.scalars(select(Invoice).where(Invoice.document_id == document_id)
                      .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))
                      .order_by(Invoice.segment_index)).all()


@router.get("/{document_id}/pages", response_model=PageTextList, summary="Extracted text, paginated by page")
def get_pages(document_id: uuid.UUID, limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0),
              db: Session = Depends(get_db)):
    get_document_or_404(db, document_id)
    total = db.scalar(select(func.count()).where(DocumentPage.document_id == document_id)) or 0
    pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == document_id)
                       .order_by(DocumentPage.page_number).limit(limit).offset(offset)).all()
    return PageTextList(total=total, limit=limit, offset=offset, items=pages)


@router.get("/{document_id}/history", response_model=HistoryOut, summary="Processing events and corrections")
def get_history(document_id: uuid.UUID, db: Session = Depends(get_db)):
    get_document_or_404(db, document_id)
    events = db.scalars(select(ProcessingEvent).where(ProcessingEvent.document_id == document_id)
                        .order_by(ProcessingEvent.created_at)).all()
    corrections = db.execute(
        select(Correction, Invoice.invoice_number).join(Invoice, Invoice.id == Correction.invoice_id)
        .where(Invoice.document_id == document_id).order_by(Correction.created_at)).all()
    return HistoryOut(events=events, corrections=[{
        "id": str(c.id), "invoice_id": str(c.invoice_id), "invoice_number": num, "field": c.field,
        "old_value": c.old_value, "new_value": c.new_value, "corrected_by": c.corrected_by, "reason": c.reason,
        "created_at": c.created_at.isoformat()} for c, num in corrections])


@router.get("/{document_id}/pages/{page_number}/preview", summary="Rendered page image (PNG) for side-by-side review",
            responses={200: {"content": {"image/png": {}}}})
def page_preview(document_id: uuid.UUID, page_number: int, width: int = Query(1100, ge=200, le=2000),
                 db: Session = Depends(get_db)):
    """Renders a PDF page or an image frame at the requested width. Spreadsheets have no visual page (415)."""
    from app.services.preview import PreviewUnavailable, render_preview

    doc = get_document_or_404(db, document_id)
    try:
        png = render_preview(doc.storage_path, doc.file_type, page_number, width, get_settings())
    except PreviewUnavailable as exc:
        raise HTTPException(exc.status, str(exc))
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{document_id}/file", summary="Download the original file")
def download_file(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = get_document_or_404(db, document_id)
    return FileResponse(doc.storage_path, media_type=doc.mime_type, filename=doc.original_filename,
                        content_disposition_type="attachment")


@router.post("/{document_id}/reprocess", response_model=DocumentStatusOut, status_code=202,
             summary="Re-run processing (failed or completed documents)")
def reprocess(document_id: uuid.UUID, force: bool = False, db: Session = Depends(get_db)):
    doc = get_document_or_404(db, document_id)
    if doc.status == DocumentStatus.PROCESSING and not force:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is currently processing (use force=true)")
    doc.status, doc.stage, doc.progress, doc.attempts = DocumentStatus.QUEUED, "queued", 0, 0
    doc.error_code = doc.error_message = None
    db.add(ProcessingEvent(document_id=doc.id, attempt=0, stage="reprocess", status="info",
                           message="manual reprocess requested"))
    db.commit()
    try:
        enqueue_document(doc.id)
    except QueueUnavailable:
        pass
    db.refresh(doc)
    return doc


@router.delete("/{document_id}", status_code=204, summary="Delete a document and its results")
def delete_document(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = get_document_or_404(db, document_id)
    path = doc.storage_path
    db.delete(doc)
    db.commit()
    LocalStorage(get_settings()).delete(path)
