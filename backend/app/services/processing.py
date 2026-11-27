"""Document processing pipeline: the work a Celery worker does for one document.

Sync code (runs in workers). The task in `workers/tasks.py` is a thin wrapper around this.

Rules applied here (AGENTS.md):
  6. Never crash on bad input: errors end as status=failed + error_code + an event row.
  7. Idempotent: a re-delivered message for a finished document does nothing.
"""

import enum
import logging
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import log_stage
from app.db.enums import DocumentErrorCode, DocumentStatus, EventLevel
from app.db.models import Document
from app.db.session import SessionFactory, session_scope
from app.pipeline.ingest.errors import FileMissingError, IngestError
from app.pipeline.ocr.tesseract import OcrEngine, TesseractEngine
from app.services.events import new_event
from app.services.ingest import INGEST_STAGE, ingest_file
from app.services.storage import LocalStorage

logger = logging.getLogger(__name__)

PIPELINE_STAGE = "pipeline"

# Statuses that still need work. A document in one of these when a message arrives is
# (re)processed: e.g. `ingesting` means a worker died mid-way and the message came back.
ACTIVE_STATUSES = frozenset(
    {
        DocumentStatus.QUEUED,
        DocumentStatus.INGESTING,
        DocumentStatus.OCR,
        DocumentStatus.EXTRACTING,
        DocumentStatus.VALIDATING,
    }
)

# Errors worth retrying (the database blinked). Everything else fails the document.
RETRYABLE_ERRORS: tuple[type[Exception], ...] = (OperationalError,)

# Starts allowed per document: 1 run + 3 task retries (database blips) + 1 spare. Beyond
# that, the earlier runs must have died with the worker process.
MAX_PROCESSING_ATTEMPTS = 5


class Outcome(enum.StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


def default_storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_dir)


def default_ocr_engine() -> OcrEngine:
    settings = get_settings()
    return TesseractEngine(
        cmd=settings.tesseract_cmd,
        languages=settings.ocr_languages,
        timeout_s=settings.ocr_page_timeout_s,
    )


def process_document(
    document_id: uuid.UUID,
    factory: SessionFactory | None = None,
    *,
    storage: LocalStorage | None = None,
    ocr: OcrEngine | None = None,
    passthrough: tuple[type[BaseException], ...] = (),
) -> Outcome:
    """Run the pipeline for one document.

    `passthrough`: exceptions to re-raise untouched so the caller can handle them (the
    Celery task passes its time-limit exception to record TIMEOUT instead of INTERNAL_ERROR).
    """
    started = time.perf_counter()
    storage = storage or default_storage()
    ocr = ocr or default_ocr_engine()

    with session_scope(factory) as session:
        doc = session.get(Document, document_id, with_for_update=True)
        if doc is None:
            logger.warning("document not found, nothing to process")
            return Outcome.SKIPPED
        if doc.status not in ACTIVE_STATUSES:
            logger.info("document already processed, skipping", extra={"status": doc.status})
            return Outcome.SKIPPED
        doc.processing_attempts += 1
        if doc.processing_attempts > MAX_PROCESSING_ATTEMPTS:
            # Earlier attempts never finished: the worker process died on this file (native
            # crash, out of memory, hard time limit) and Celery redelivered it. Stop the loop.
            logger.error("document keeps interrupting processing, giving up")
            _record_failure(
                session,
                doc,
                DocumentErrorCode.PROCESSING_INTERRUPTED,
                "Processing was interrupted too many times (the file may crash the processor)",
            )
            return Outcome.FAILED
        doc.status = DocumentStatus.INGESTING
        doc.error_code = None
        doc.error_message = None
        session.add(new_event(document_id, INGEST_STAGE, "processing started"))

    try:
        with log_stage(logger, INGEST_STAGE):
            _run_stages(document_id, factory, storage, ocr)
    except RETRYABLE_ERRORS:
        raise  # the task retries with backoff
    except IngestError as exc:  # a known problem with the file: its message is user-safe
        mark_failed(document_id, exc.code, exc.message, factory)
        return Outcome.FAILED
    except Exception as exc:
        if isinstance(exc, passthrough):
            raise
        # Traceback goes to the worker log (document id bound by the task), not to the DB/UI.
        logger.exception("document processing failed")
        mark_failed(
            document_id,
            DocumentErrorCode.INTERNAL_ERROR,
            f"Unexpected error ({type(exc).__name__})",
            factory,
        )
        return Outcome.FAILED

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    with session_scope(factory) as session:
        doc = session.get(Document, document_id, with_for_update=True)
        if doc is None:  # deleted while processing
            return Outcome.SKIPPED
        doc.status = DocumentStatus.COMPLETED
        doc.completed_at = datetime.now(UTC)
        session.add(
            new_event(
                document_id,
                PIPELINE_STAGE,
                "processing completed",
                meta={"duration_ms": duration_ms},
            )
        )
    logger.info("document completed", extra={"duration_ms": duration_ms})
    return Outcome.COMPLETED


def mark_failed(
    document_id: uuid.UUID,
    code: DocumentErrorCode,
    message: str,
    factory: SessionFactory | None = None,
) -> None:
    """Record a failure. `message` is shown to users: no document text, no tracebacks."""
    with session_scope(factory) as session:
        doc = session.get(Document, document_id, with_for_update=True)
        if doc is None:
            return
        _record_failure(session, doc, code, message)


def _record_failure(session: Session, doc: Document, code: DocumentErrorCode, message: str) -> None:
    doc.status = DocumentStatus.FAILED
    doc.error_code = code
    doc.error_message = message
    session.add(
        new_event(
            doc.id,
            PIPELINE_STAGE,
            "processing failed",
            level=EventLevel.ERROR,
            meta={"error_code": code},
        )
    )
    logger.warning("document failed", extra={"error_code": code})


def _run_stages(
    document_id: uuid.UUID,
    factory: SessionFactory | None,
    storage: LocalStorage,
    ocr: OcrEngine,
) -> None:
    """Ingest the file into `pages` (text layer / OCR). Still to come: spreadsheets
    (Step 10), then extraction and validation (Day 2)."""
    with session_scope(factory) as session:
        doc = session.get(Document, document_id)
        if doc is None:  # deleted after the task started; the final update skips it
            return
        file_type, storage_key = doc.file_type, doc.storage_key

    path = storage.path_for(storage_key)
    if not path.is_file():
        raise FileMissingError

    ingest_file(document_id, file_type, path, factory, ocr)
