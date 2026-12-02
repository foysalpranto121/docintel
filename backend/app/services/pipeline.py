"""Document processing pipeline (runs inside the background worker).

    detect -> parse (text / OCR / spreadsheet) -> segment -> extract
           -> validate (+ duplicates) -> persist -> index (chunks + embeddings)

Properties:
* idempotent: a (re)run first clears previous results for the document,
* observable: every stage writes a ProcessingEvent (history) and progress %,
* resilient: permanent errors (corrupt file) fail fast; transient errors are
  retried with back-off up to JOB_MAX_ATTEMPTS; a crash never leaves a
  document stuck because the beat sweeper re-queues stale jobs.
"""
from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, insert, select

from app.config import Settings, get_settings
from app.db import get_sessionmaker
from app.extraction.extractor import Extractor
from app.extraction.schema import InvoiceData
from app.extraction.spreadsheet_mapper import map_tables
from app.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    Invoice,
    LineItem,
    ProcessingEvent,
    ValidationIssue,
)
from app.processing import parse_file
from app.processing.file_detection import SPREADSHEET_TYPES, detect_file_type
from app.processing.segmentation import segment_pages
from app.processing.types import ParsedDocument, ProcessingError
from app.services.embeddings import chunk_text, get_embedder
from app.services.validation import Issue, check_duplicates, duplicate_key, needs_review, validate_invoice

log = logging.getLogger(__name__)


class RetryableJobError(Exception):
    """Raised to ask the queue to retry the job later."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ProgressReporter:
    """Maps a stage's (done, total) onto an overall % range; throttles DB writes."""

    def __init__(self, document_id: uuid.UUID):
        self.document_id = document_id
        self._last = (-1, None, 0.0)

    def set(self, pct: int, stage: str, force: bool = False) -> None:
        last_pct, last_stage, last_t = self._last
        now = time.monotonic()
        if not force and stage == last_stage and (pct - last_pct < 2 and now - last_t < 2.0):
            return
        self._last = (pct, stage, now)
        with get_sessionmaker()() as s:
            doc = s.get(Document, self.document_id)
            if doc is not None:
                doc.progress = max(0, min(100, pct))
                doc.stage = stage
                s.commit()

    def range_callback(self, start: int, end: int):
        def cb(done: int, total: int, stage: str) -> None:
            self.set(start + int((end - start) * done / max(total, 1)), stage)
        return cb


def _event(session, document_id, attempt: int, stage: str, status: str, message: str | None = None,
           duration_ms: int | None = None, details: dict[str, Any] | None = None) -> None:
    session.add(ProcessingEvent(document_id=document_id, attempt=attempt, stage=stage, status=status,
                                message=message, duration_ms=duration_ms, details=details))


def clear_results(session, document_id: uuid.UUID) -> None:
    session.execute(delete(ValidationIssue).where(ValidationIssue.document_id == document_id))
    inv_ids = select(Invoice.id).where(Invoice.document_id == document_id)
    session.execute(delete(LineItem).where(LineItem.invoice_id.in_(inv_ids)))
    session.execute(delete(Invoice).where(Invoice.document_id == document_id))
    session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
    session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))


def invoice_row(document_id: uuid.UUID, idx: int, inv: InvoiceData) -> Invoice:
    return Invoice(
        id=uuid.uuid4(), document_id=document_id, segment_index=idx, page_start=inv.page_start,
        page_end=inv.page_end, source_ref=inv.source_ref,
        invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, supplier_name=inv.supplier_name,
        customer_name=inv.customer_name, subtotal=inv.subtotal, tax=inv.tax, total=inv.total,
        currency=inv.currency, field_confidence=inv.field_confidence, evidence=inv.evidence,
        extraction_method=inv.method, extraction_warnings=inv.warnings,
        raw_extraction=inv.raw if inv.raw else None,
        duplicate_key=duplicate_key(inv.supplier_name, inv.invoice_number),
        line_items=[LineItem(position=i, description=li.description, quantity=li.quantity,
                             unit_price=li.unit_price, amount=li.amount)
                    for i, li in enumerate(inv.line_items, start=1)],
    )


def persist_issues(session, document_id, invoice_id, issues: list[Issue]) -> None:
    for i in issues:
        session.add(ValidationIssue(document_id=document_id, invoice_id=invoice_id, code=i.code,
                                    severity=i.severity, field=i.field, message=i.message,
                                    details=i.details or None))


class Pipeline:
    def __init__(self, settings: Settings | None = None, extractor: Extractor | None = None):
        self.settings = settings or get_settings()
        self.extractor = extractor or Extractor(self.settings)
        self.Session = get_sessionmaker()

    # ------------------------------------------------------------------ stages
    def _extract(self, parsed: ParsedDocument, file_type: str, progress: ProgressReporter) -> list[InvoiceData]:
        if file_type in SPREADSHEET_TYPES:
            invoices, warnings = map_tables(parsed.tables, self.settings.date_day_first)
            parsed.warnings.extend(warnings)
            for inv in invoices:
                sheet = (inv.source_ref or "").split(" rows")[0]
                page = next((p.page_number for p in parsed.pages if p.sheet_name == sheet), None)
                inv.page_start = inv.page_end = page
            return invoices
        segments = segment_pages(parsed.pages)
        total = len(segments)
        cb = progress.range_callback(60, 85)

        def run(seg) -> InvoiceData:
            inv = self.extractor.extract(seg.text, ocr_confidence=seg.ocr_confidence)
            inv.page_start, inv.page_end = seg.page_start, seg.page_end
            inv.source_ref = f"pages {seg.page_start}-{seg.page_end}" if seg.page_end != seg.page_start \
                else f"page {seg.page_start}"
            return inv

        results: list[InvoiceData] = []
        if self.extractor.mode == "rules" or total <= 1:
            for i, seg in enumerate(segments, start=1):
                results.append(run(seg))
                cb(i, total, "extraction")
        else:  # LLM calls are I/O bound: run segments concurrently (bounded by a global semaphore)
            with ThreadPoolExecutor(max_workers=self.settings.llm_max_concurrency) as pool:
                for i, inv in enumerate(pool.map(run, segments), start=1):
                    results.append(inv)
                    cb(i, total, "extraction")
        return results

    def _index(self, session, document_id: uuid.UUID, parsed: ParsedDocument, progress: ProgressReporter) -> int:
        embedder = get_embedder(self.settings)
        rows: list[dict[str, Any]] = []
        for page in parsed.pages:
            for ci, chunk in enumerate(chunk_text(page.text, self.settings.chunk_chars, self.settings.chunk_overlap)):
                rows.append({"page_number": page.page_number, "chunk_index": ci, "content": chunk})
        batch = 256
        cb = progress.range_callback(88, 99)
        for start in range(0, len(rows), batch):
            part = rows[start:start + batch]
            vectors = embedder.embed([r["content"] for r in part])
            session.execute(insert(DocumentChunk), [
                {"id": uuid.uuid4(), "document_id": document_id, "embedding_model": embedder.name,
                 "embedding": vec, **r} for r, vec in zip(part, vectors)
            ])
            session.commit()  # small transactions: bounded lock time / WAL size on huge documents
            cb(min(start + batch, len(rows)), len(rows), "indexing")
        return len(rows)

    # ------------------------------------------------------------------ main
    def run(self, document_id: uuid.UUID) -> str:
        started = time.perf_counter()
        progress = ProgressReporter(document_id)
        with self.Session() as s:
            doc = s.get(Document, document_id)
            if doc is None:
                log.warning("document %s not found", document_id)
                return "missing"
            attempt = doc.attempts + 1
            doc.attempts = attempt
            doc.status, doc.stage, doc.progress = DocumentStatus.PROCESSING, "starting", 1
            doc.started_at, doc.completed_at, doc.error_code, doc.error_message = _now(), None, None, None
            doc.invoice_count = 0
            clear_results(s, document_id)
            _event(s, document_id, attempt, "pipeline", "started", f"attempt {attempt}")
            s.commit()
            path, filename, dup_of = doc.storage_path, doc.original_filename, doc.duplicate_of_id

        stage = "detect"
        try:
            t = time.perf_counter()
            detected = detect_file_type(path, filename)
            file_type = detected.file_type
            progress.set(2, "parsing", force=True)

            stage = "parse"
            parsed = parse_file(path, file_type, self.settings, progress.range_callback(2, 60))
            parse_ms = int((time.perf_counter() - t) * 1000)
            with self.Session() as s:
                s.add_all(DocumentPage(document_id=document_id, page_number=p.page_number, sheet_name=p.sheet_name,
                                       method=p.method, ocr_confidence=p.ocr_confidence, char_count=len(p.text),
                                       text=p.text) for p in parsed.pages)
                doc = s.get(Document, document_id)
                doc.file_type = file_type
                doc.page_count, doc.ocr_page_count = parsed.page_count, parsed.ocr_page_count
                _event(s, document_id, attempt, "parse", "succeeded",
                       f"{parsed.page_count} page(s), {parsed.ocr_page_count} via OCR", parse_ms,
                       {"warnings": parsed.warnings[:50], "extension_mismatch": detected.extension_mismatch,
                        "metadata": {k: str(v)[:200] for k, v in parsed.metadata.items()}})
                s.commit()

            stage = "extract"
            t = time.perf_counter()
            progress.set(60, "extraction", force=True)
            invoices = self._extract(parsed, file_type, progress)
            extract_ms = int((time.perf_counter() - t) * 1000)

            stage = "validate"
            t = time.perf_counter()
            progress.set(86, "validation", force=True)
            any_review = False
            with self.Session() as s:
                doc = s.get(Document, document_id)
                seen: dict[str, Any] = {}
                for idx, inv in enumerate(invoices):
                    row = invoice_row(document_id, idx, inv)
                    s.add(row)
                    s.flush()
                    issues = validate_invoice(inv, self.settings)
                    issues += check_duplicates(s, invoice_id=row.id, document_id=document_id, key=row.duplicate_key,
                                               total=row.total, file_type=file_type, seen_in_batch=seen)
                    row.needs_review = needs_review(issues)
                    any_review |= row.needs_review
                    persist_issues(s, document_id, row.id, issues)
                doc_issues: list[Issue] = []
                if not invoices:
                    doc_issues.append(Issue("NO_INVOICE_FOUND", "error",
                                            "No invoice data could be identified in this document"))
                if dup_of:
                    doc_issues.append(Issue("DUPLICATE_FILE", "warning",
                                            "An identical file (same SHA-256) was uploaded before",
                                            details={"duplicate_of": str(dup_of)}))
                if detected.extension_mismatch:
                    doc_issues.append(Issue("EXTENSION_MISMATCH", "warning",
                                            f"File extension does not match its content (detected {file_type})"))
                persist_issues(s, document_id, None, doc_issues)
                doc.invoice_count = len(invoices)
                doc.warnings = parsed.warnings[:200]
                _event(s, document_id, attempt, "extract", "succeeded",
                       f"{len(invoices)} invoice(s) via {self.extractor.mode if file_type not in SPREADSHEET_TYPES else 'spreadsheet'}",
                       extract_ms)
                _event(s, document_id, attempt, "validate", "succeeded",
                       f"{sum(1 for _ in invoices)} invoice(s) validated, review needed: {any_review}",
                       int((time.perf_counter() - t) * 1000))
                s.commit()

            stage = "index"
            t = time.perf_counter()
            with self.Session() as s:
                n_chunks = self._index(s, document_id, parsed, progress)
                _event(s, document_id, attempt, "index", "succeeded", f"{n_chunks} chunk(s) embedded",
                       int((time.perf_counter() - t) * 1000), {"embedding_model": get_embedder(self.settings).name})
                s.commit()

            final = DocumentStatus.NEEDS_REVIEW if (any_review or not invoices) else DocumentStatus.COMPLETED
            with self.Session() as s:
                doc = s.get(Document, document_id)
                doc.status, doc.stage, doc.progress = final, "done", 100
                doc.completed_at = _now()
                doc.processing_ms = int((time.perf_counter() - started) * 1000)
                _event(s, document_id, attempt, "pipeline", "succeeded", f"finished with status {final}",
                       doc.processing_ms)
                s.commit()
            return final

        except ProcessingError as exc:
            return self._fail(document_id, attempt, stage, exc.code, str(exc), exc.retryable, started)
        except Exception as exc:  # unexpected bug / infrastructure error: retry, then fail
            log.exception("pipeline crashed for %s at stage %s", document_id, stage)
            return self._fail(document_id, attempt, stage, "INTERNAL_ERROR",
                              f"{type(exc).__name__}: {str(exc)[:400]}", True, started)

    def _fail(self, document_id, attempt, stage, code, message, retryable, started) -> str:
        will_retry = retryable and attempt < self.settings.job_max_attempts
        with self.Session() as s:
            s.rollback()
            doc = s.get(Document, document_id)
            if doc is None:
                return "missing"
            clear_results(s, document_id)
            doc.status = DocumentStatus.QUEUED if will_retry else DocumentStatus.FAILED
            doc.stage = "retry_scheduled" if will_retry else f"failed_at_{stage}"
            doc.error_code, doc.error_message = code, message
            doc.processing_ms = int((time.perf_counter() - started) * 1000)
            doc.progress = 0 if will_retry else doc.progress
            doc.invoice_count = 0
            if not will_retry:
                doc.completed_at = _now()
            _event(s, document_id, attempt, stage, "failed", f"{code}: {message}",
                   details={"retryable": retryable, "will_retry": will_retry})
            s.commit()
        if will_retry:
            raise RetryableJobError(f"{code}: {message}")
        return DocumentStatus.FAILED


def process_document(document_id: uuid.UUID | str, settings: Settings | None = None) -> str:
    if isinstance(document_id, str):
        document_id = uuid.UUID(document_id)
    return Pipeline(settings).run(document_id)
