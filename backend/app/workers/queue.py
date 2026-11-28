"""Celery-backed `DocumentQueue`: what the API uses to hand documents to the workers."""

import uuid

from app.workers.celery_app import CROSS_VERIFY, PROCESS_DOCUMENT, celery_app


class CeleryDocumentQueue:
    def enqueue_processing(self, document_id: uuid.UUID) -> None:
        # By name: the API doesn't import worker code. Routed to the `ingest` queue.
        celery_app.send_task(PROCESS_DOCUMENT, args=[str(document_id)])

    def enqueue_cross_verification(self, cross_verification_id: uuid.UUID) -> None:
        celery_app.send_task(CROSS_VERIFY, args=[str(cross_verification_id)])
