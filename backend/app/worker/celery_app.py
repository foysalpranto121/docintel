"""Celery application (Redis broker). Job state lives in PostgreSQL, so no result backend."""
from __future__ import annotations

from celery import Celery

from app.config import get_settings
from app.logging_setup import configure_logging

settings = get_settings()
configure_logging(settings)

celery_app = Celery("docintel", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,  # a job is only removed from Redis after it finished
    task_reject_on_worker_lost=True,  # ...and is redelivered if the worker process dies
    worker_prefetch_multiplier=1,  # long jobs: don't hoard tasks on one worker
    worker_max_tasks_per_child=100,  # recycle processes (OCR libs can fragment memory)
    broker_transport_options={"visibility_timeout": 4 * 3600},  # > longest job
    broker_connection_retry_on_startup=True,
    task_default_queue="documents",
    task_time_limit=3 * 3600,
    task_soft_time_limit=int(2.75 * 3600),
    timezone="UTC",
    beat_schedule={
        "requeue-stale-jobs": {"task": "docintel.requeue_stale_jobs", "schedule": 300.0},
    },
)
