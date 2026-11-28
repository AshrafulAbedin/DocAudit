"""Celery tasks: thin wrappers. Logic lives in `services/` and `pipeline/`."""

import logging
import uuid
from typing import Any

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded

from app.core.logging import log_context
from app.db.enums import DocumentErrorCode
from app.services import crossverify, processing
from app.workers.celery_app import CROSS_VERIFY, PROCESS_DOCUMENT, celery_app

logger = logging.getLogger(__name__)

# Delayed retries for a rate-limited / overloaded LLM (the SDK has already retried quickly).
# Shares the task's retry counter; MAX_PROCESSING_ATTEMPTS (5) leaves room for it.
LLM_MAX_TASK_RETRIES = 3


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
        except processing.RetryLater as later:
            if self.request.retries >= LLM_MAX_TASK_RETRIES:
                processing.mark_failed(
                    doc_id,
                    DocumentErrorCode.LLM_FAILED,
                    "Extraction failed: the LLM service stayed unavailable",
                    meta={"reason": later.reason, "retries": self.request.retries},
                )
                return processing.Outcome.FAILED
            logger.warning(
                "LLM unavailable, retrying later",
                extra={"reason": later.reason, "countdown_s": later.countdown},
            )
            # The next run resumes at extraction (status stays `extracting`).
            raise self.retry(countdown=later.countdown, max_retries=LLM_MAX_TASK_RETRIES) from None
        except SoftTimeLimitExceeded:
            processing.mark_failed(
                doc_id, DocumentErrorCode.TIMEOUT, "Processing took longer than the time limit"
            )
            return processing.Outcome.FAILED


@celery_app.task(
    name=CROSS_VERIFY,
    bind=True,
    autoretry_for=processing.RETRYABLE_ERRORS,
    max_retries=3,
    retry_backoff=2,
    retry_jitter=True,
)
def cross_verify(self: Task[Any, Any], cross_verification_id: str) -> bool:
    try:
        cv_id = uuid.UUID(cross_verification_id)
    except ValueError:
        logger.error("invalid cross-verification id in task message, dropped")
        return False
    with log_context(cross_verification_id=cross_verification_id, task_id=self.request.id):
        return crossverify.run(cv_id)
