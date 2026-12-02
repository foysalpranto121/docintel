"""Job queue facade: Celery (production), in-process threads (dev) or eager (tests)."""
from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from app.config import get_settings

log = logging.getLogger(__name__)


class QueueUnavailable(Exception):
    pass


def run_with_retries(document_id: str) -> str:
    """Synchronous execution with immediate retries (eager/thread modes)."""
    from app.services.pipeline import RetryableJobError, process_document

    for _ in range(get_settings().job_max_attempts):
        try:
            return process_document(uuid.UUID(document_id))
        except RetryableJobError as exc:
            log.warning("retrying %s: %s", document_id, exc)
    return "failed"


@lru_cache
def _thread_pool() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=2, thread_name_prefix="docjob")


def enqueue_document(document_id: uuid.UUID | str) -> None:
    doc_id = str(document_id)
    mode = get_settings().queue_mode
    if mode == "eager":
        run_with_retries(doc_id)
    elif mode == "thread":
        _thread_pool().submit(run_with_retries, doc_id)
    else:
        from app.worker.tasks import process_document_task

        try:
            process_document_task.apply_async(args=[doc_id], queue="documents")
        except Exception as exc:  # broker down: document stays 'queued'; the sweeper re-enqueues it
            log.error("could not enqueue %s: %s", doc_id, exc)
            raise QueueUnavailable(str(exc)) from exc
