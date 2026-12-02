"""Celery tasks."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import or_, select

from app.config import get_settings
from app.db import session_scope
from app.models import Document, DocumentStatus, ProcessingEvent
from app.services.pipeline import RetryableJobError, process_document
from app.worker.celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task(bind=True, name="docintel.process_document", max_retries=5)
def process_document_task(self, document_id: str) -> str:
    try:
        return process_document(document_id)
    except RetryableJobError as exc:
        countdown = min(600, 30 * (2 ** self.request.retries))  # 30s, 60s, 120s ... (exponential back-off)
        log.warning("document %s will retry in %ss: %s", document_id, countdown, exc)
        raise self.retry(exc=exc, countdown=countdown)
    except SoftTimeLimitExceeded:
        with session_scope() as s:
            doc = s.get(Document, uuid.UUID(document_id))
            if doc:
                doc.status, doc.error_code = DocumentStatus.FAILED, "TIMEOUT"
                doc.error_message = "Processing exceeded the time limit"
                s.add(ProcessingEvent(document_id=doc.id, attempt=doc.attempts, stage="pipeline",
                                      status="failed", message="soft time limit exceeded"))
        return DocumentStatus.FAILED


@celery_app.task(name="docintel.requeue_stale_jobs")
def requeue_stale_jobs() -> int:
    """Crash recovery: re-enqueue jobs stuck in queued/processing (lost message, dead worker)."""
    settings = get_settings()
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.stale_job_minutes)
    with session_scope() as s:
        stale = s.scalars(
            select(Document.id).where(
                or_(
                    (Document.status == DocumentStatus.QUEUED) & (Document.updated_at < cutoff),
                    (Document.status == DocumentStatus.PROCESSING) & (Document.updated_at < cutoff),
                )
            ).where(Document.attempts < settings.job_max_attempts).limit(500)
        ).all()
        for doc_id in stale:
            s.add(ProcessingEvent(document_id=doc_id, attempt=0, stage="sweeper", status="info",
                                  message="re-queued stale job"))
    for doc_id in stale:
        process_document_task.apply_async(args=[str(doc_id)], queue="documents")
    if stale:
        log.info("re-queued %d stale job(s)", len(stale))
    return len(stale)
