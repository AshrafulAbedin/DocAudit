"""Celery application: broker, queues, reliability settings.

Run a worker locally (from backend/):
    uv run celery -A app.workers.celery_app worker -l info -Q ingest,ocr,llm,default --pool=solo
`--pool=solo` because Celery's default prefork pool doesn't work on Windows. In Docker (Linux)
the default pool is fine.

This module stays light (no pipeline imports): the API imports it only to publish tasks.
"""

from typing import Any

from celery import Celery, signals
from kombu import Queue

from app.core.config import get_settings
from app.core.logging import configure_logging

# Task names are plain strings so the API can enqueue without importing worker code.
PROCESS_DOCUMENT = "app.workers.tasks.process_document"
CROSS_VERIFY = "app.workers.tasks.cross_verify"  # default queue

QUEUES = ("ingest", "ocr", "llm", "default")

WORKER_MAX_TASKS_PER_CHILD = 50
WORKER_MAX_MEMORY_KIB = 1_500_000  # ~1.5 GB resident: replace the process after its task


def create_celery_app() -> Celery:
    settings = get_settings()
    # `include`: the worker imports the task modules when it starts; the API never does.
    app = Celery("docaudit", include=["app.workers.tasks"])
    app.conf.update(
        broker_url=settings.redis_url,
        # Status lives in Postgres; a result backend is only needed for chords (page fan-out,
        # later), so results are ignored unless a task opts in.
        result_backend=settings.redis_url,
        task_ignore_result=True,
        result_expires=24 * 3600,
        # Queues: slow OCR can't starve fast work, and each can be scaled on its own.
        task_queues=[Queue(name) for name in QUEUES],
        task_default_queue="default",
        task_routes={PROCESS_DOCUMENT: {"queue": "ingest"}, CROSS_VERIFY: {"queue": "default"}},
        # Reliability: a message is acked only after the task finishes, so a worker crash
        # means another worker re-runs it (tasks must be idempotent, AGENTS.md rule 7).
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,  # long tasks: don't hoard messages
        # Recycle pool processes (prefork, i.e. Docker/Linux): native PDF/OCR/image libraries
        # fragment memory over many large files. The limit is checked after each task.
        worker_max_tasks_per_child=WORKER_MAX_TASKS_PER_CHILD,
        worker_max_memory_per_child=WORKER_MAX_MEMORY_KIB,
        task_soft_time_limit=settings.task_soft_time_limit_s,
        task_time_limit=settings.task_time_limit_s,
        broker_transport_options={
            # Redis re-delivers unacked messages after this; must exceed the longest task,
            # or a slow task would run twice in parallel.
            "visibility_timeout": settings.task_time_limit_s * 2,
            "socket_connect_timeout": 3,
        },
        # If Redis is down, the upload request fails fast instead of hanging.
        task_publish_retry_policy={
            "max_retries": 2,
            "interval_start": 0,
            "interval_step": 0.5,
            "interval_max": 1,
        },
        broker_connection_retry_on_startup=True,
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        worker_send_task_events=True,  # for Flower
        task_send_sent_event=True,
    )
    return app


@signals.setup_logging.connect
def _use_json_logging(**_: Any) -> None:
    """Connecting this signal stops Celery from installing its own plain-text logging."""
    configure_logging(get_settings().log_level)


celery_app = create_celery_app()
