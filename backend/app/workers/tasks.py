"""Celery tasks: thin wrappers. Logic lives in `services/` and `pipeline/`."""

import logging
import uuid
from typing import Any

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded

from app.core.logging import log_context
from app.db.enums import DocumentErrorCode
from app.services import processing
from app.workers.celery_app import PROCESS_DOCUMENT, celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name=PROCESS_DOCUMENT,
    bind=True,
    autoretry_for=processing.RETRYABLE_ERRORS,
    max_retries=3,
    retry_backoff=2,  # 2s, 4s, 8s (+ jitter)
    retry_backoff_max=60,
    retry_jitter=True,
)
def process_document(self: Task[Any, Any], document_id: str) -> str:
    try:
        doc_id = uuid.UUID(document_id)
    except ValueError:
        logger.error("invalid document id in task message, dropped")  # poison message
        return processing.Outcome.SKIPPED

    with log_context(document_id=document_id, task_id=self.request.id):
        try:
            return processing.process_document(doc_id, passthrough=(SoftTimeLimitExceeded,))
        except SoftTimeLimitExceeded:
            processing.mark_failed(
                doc_id, DocumentErrorCode.TIMEOUT, "Processing took longer than the time limit"
            )
            return processing.Outcome.FAILED
