"""Document processing pipeline: the work a Celery worker does for one document.

Sync code (runs in workers). The task in `workers/tasks.py` is a thin wrapper around this.

Stages: ingest (pages: text layer / OCR / sheets) -> extract + validate (services/invoices.py).

Rules applied here (AGENTS.md):
  6. Never crash on bad input: errors end as status=failed + error_code + an event row.
  7. Idempotent: a re-delivered message for a finished document does nothing.

LLM errors: retryable ones (rate limit, timeout, overload) raise `RetryLater`; the task puts
the message back with a delay, and the next run resumes at extraction (the pages are kept,
OCR doesn't run again). Others fail the document with LLM_FAILED and the reason code.
"""

import enum
import logging
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import log_stage
from app.db.enums import DocumentErrorCode, DocumentStatus, EventLevel
from app.db.models import Document
from app.db.session import SessionFactory, session_scope
from app.pipeline.extract.llm_client import (
    LLMClient,
    LLMConfigError,
    LLMError,
    LLMRateLimitError,
    get_llm_client,
)
from app.pipeline.ingest.errors import FileMissingError, IngestError
from app.pipeline.ocr.tesseract import OcrEngine, TesseractEngine
from app.pipeline.ocr.vision import GeminiVisionOcrEngine, HybridOcrEngine, OllamaVisionOcrEngine
from app.pipeline.search.embeddings import Embedder, FastEmbedder
from app.services import invoices as invoice_stage
from app.services import search as search_index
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
    COMPLETED = "completed"  # the pipeline ran to the end (status completed or needs_review)
    FAILED = "failed"
    SKIPPED = "skipped"


# The document is ingested; extraction failed for a reason that may pass. Not a failure.
RESUMABLE_STATUSES = frozenset({DocumentStatus.EXTRACTING, DocumentStatus.VALIDATING})
LLM_RETRY_DELAY_S = 30.0  # when the API gives no retry-after


class RetryLater(Exception):
    """The LLM is temporarily unavailable: run the task again in `countdown` seconds."""

    def __init__(self, countdown: float, reason: str) -> None:
        super().__init__(reason)
        self.countdown = countdown
        self.reason = reason


def default_storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_dir)


def default_llm() -> LLMClient | None:
    """The configured LLM, or None (spreadsheets still work; page documents fail clearly)."""
    try:
        return get_llm_client()
    except LLMConfigError:
        return None


@lru_cache
def default_embedder() -> Embedder | None:
    """One model per worker process (loading it takes seconds); None when semantic search
    is switched off."""
    settings = get_settings()
    return FastEmbedder(settings.model_cache_dir) if settings.semantic_search_enabled else None


def default_ocr_engine() -> OcrEngine:
    settings = get_settings()
    tesseract = TesseractEngine(
        cmd=settings.tesseract_cmd,
        languages=settings.ocr_languages,
        timeout_s=settings.ocr_page_timeout_s,
    )
    if settings.ocr_engine == "tesseract":
        return tesseract
    gemini_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    if settings.ocr_engine == "gemini":
        return GeminiVisionOcrEngine(
            api_key=gemini_key,
            model=settings.gemini_ocr_model,
            base_url=settings.gemini_base_url,
            timeout_s=settings.ocr_vision_timeout_s,
            rotation_detector=tesseract.detect_rotation,
        )
    vision: OcrEngine
    if settings.ocr_engine == "hybrid" and gemini_key:
        vision = GeminiVisionOcrEngine(
            api_key=gemini_key,
            model=settings.gemini_ocr_model,
            base_url=settings.gemini_base_url,
            timeout_s=settings.ocr_vision_timeout_s,
            rotation_detector=tesseract.detect_rotation,
        )
    else:
        vision = OllamaVisionOcrEngine(
            base_url=settings.ocr_ollama_url,
            model=settings.ocr_ollama_model,
            timeout_s=settings.ocr_vision_timeout_s,
            rotation_detector=tesseract.detect_rotation,
        )
    if settings.ocr_engine == "ollama":
        return vision
    return HybridOcrEngine(
        tesseract,
        vision,
        min_confidence=Decimal(str(settings.ocr_vision_fallback_confidence)),
    )


def process_document(
    document_id: uuid.UUID,
    factory: SessionFactory | None = None,
    *,
    storage: LocalStorage | None = None,
    ocr: OcrEngine | None = None,
    llm: LLMClient | None = None,
    passthrough: tuple[type[BaseException], ...] = (),
) -> Outcome:
    """Run the pipeline for one document.

    `passthrough`: exceptions to re-raise untouched so the caller can handle them (the
    Celery task passes its time-limit exception to record TIMEOUT instead of INTERNAL_ERROR).
    """
    started = time.perf_counter()
    storage = storage or default_storage()
    ocr = ocr or default_ocr_engine()
    settings = get_settings()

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
        resume = doc.status in RESUMABLE_STATUSES and doc.pages_done == doc.page_count
        doc.error_code = None
        doc.error_message = None
        if resume:
            session.add(new_event(document_id, INGEST_STAGE, "resuming at extraction"))
        else:
            doc.status = DocumentStatus.INGESTING
            session.add(new_event(document_id, INGEST_STAGE, "processing started"))

    try:
        if not resume:
            with log_stage(logger, INGEST_STAGE):
                _run_stages(document_id, factory, storage, ocr)
        with log_stage(logger, invoice_stage.EXTRACT_STAGE):
            result = invoice_stage.extract_and_validate(
                document_id,
                factory,
                llm if llm is not None else default_llm(),
                date_order=settings.date_order_default,
                currency_defaults=settings.currency_default_map,
            )
    except RETRYABLE_ERRORS:
        raise  # the task retries with backoff
    except LLMError as exc:
        if exc.retryable:
            delay = exc.retry_after_s if isinstance(exc, LLMRateLimitError) else None
            raise RetryLater(delay or LLM_RETRY_DELAY_S, exc.reason) from None
        mark_failed(
            document_id,
            DocumentErrorCode.LLM_FAILED,
            _llm_failure_message(exc),
            factory,
            meta={"reason": exc.reason, "request_id": exc.request_id},
        )
        return Outcome.FAILED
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

    _index(document_id, factory)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    with session_scope(factory) as session:
        doc = session.get(Document, document_id, with_for_update=True)
        if doc is None:  # deleted while processing
            return Outcome.SKIPPED
        doc.status = result.status if result is not None else DocumentStatus.COMPLETED
        doc.completed_at = datetime.now(UTC)
        session.add(
            new_event(
                document_id,
                PIPELINE_STAGE,
                "processing completed",
                meta={
                    "duration_ms": duration_ms,
                    "status": doc.status,
                    "invoices": result.invoices if result is not None else 0,
                },
            )
        )
    logger.info("document completed", extra={"duration_ms": duration_ms})
    return Outcome.COMPLETED


def _index(document_id: uuid.UUID, factory: SessionFactory | None) -> None:
    """Best effort: the document is processed whether or not it can be searched."""
    try:
        with log_stage(logger, search_index.INDEX_STAGE):
            search_index.index_document(document_id, factory, default_embedder())
    except RETRYABLE_ERRORS:
        raise
    except Exception:
        logger.exception("search indexing failed")
        with session_scope(factory) as session:
            session.add(
                new_event(
                    document_id,
                    search_index.INDEX_STAGE,
                    "semantic index skipped",
                    level=EventLevel.WARN,
                    meta={"reason": "unexpected error"},
                )
            )


def mark_failed(
    document_id: uuid.UUID,
    code: DocumentErrorCode,
    message: str,
    factory: SessionFactory | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> None:
    """Record a failure. `message` is shown to users: no document text, no tracebacks."""
    with session_scope(factory) as session:
        doc = session.get(Document, document_id, with_for_update=True)
        if doc is None:
            return
        _record_failure(session, doc, code, message, meta)


def _llm_failure_message(exc: LLMError) -> str:
    if isinstance(exc, invoice_stage.NoLLMConfigured):
        return (
            "Extraction needs an LLM and none is configured (set ANTHROPIC_API_KEY, "
            "LLM_PROVIDER=gemini with GEMINI_API_KEY, or LLM_PROVIDER=rules for free rules mode)"
        )
    return f"Extraction failed: the LLM call did not succeed ({exc.reason})"


def _record_failure(
    session: Session,
    doc: Document,
    code: DocumentErrorCode,
    message: str,
    meta: dict[str, Any] | None = None,
) -> None:
    doc.status = DocumentStatus.FAILED
    doc.error_code = code
    doc.error_message = message
    session.add(
        new_event(
            doc.id,
            PIPELINE_STAGE,
            "processing failed",
            level=EventLevel.ERROR,
            meta={"error_code": code, **(meta or {})},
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
