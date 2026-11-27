"""Turn a stored file into `pages` rows: PDF text layer, then OCR where it's needed; images
(every frame) through OCR; spreadsheets one page per sheet.

Failure policy (rule 6):
  * The whole file is unusable (damaged, encrypted, too large) -> `IngestError` -> the
    document fails with that code.
  * One page fails (damaged frame, OCR timeout) -> recorded on that page, the rest go on.
  * Every page failed -> `CorruptedFileError` / `OcrFailedError`.
  * OCR engine missing -> `OcrFailedError` right away (every page would fail).
"""

import itertools
import logging
import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import log_stage
from app.db.enums import DocumentStatus, EventLevel, FileType, PageMethod
from app.db.session import SessionFactory, session_scope
from app.pipeline.ingest.errors import (
    CorruptedFileError,
    OcrFailedError,
    UnsupportedFileError,
)
from app.pipeline.ingest.image import ImageFile
from app.pipeline.ingest.pdf import OcrReason, PdfFile
from app.pipeline.ingest.result import PageResult
from app.pipeline.ingest.spreadsheet import SPREADSHEET_TYPES, open_spreadsheet
from app.pipeline.ingest.table import sheet_to_page
from app.pipeline.ingest.text import usable_char_count
from app.pipeline.ocr.page import ocr_page
from app.pipeline.ocr.tesseract import OcrEngine, OcrPageError, OcrUnavailableError
from app.services import pages
from app.services.events import MAX_LISTED_PAGES, new_event, set_status

logger = logging.getLogger(__name__)

INGEST_STAGE = "ingest"
PDF_TEXT_STAGE = "pdf_text"
OCR_STAGE = "ocr"
SPREADSHEET_STAGE = "spreadsheet"
# Pages below this mean OCR confidence are listed in the OCR event (review hint).
LOW_CONFIDENCE = Decimal(60)

# The text layer of these pages is unusable, so OCR replaces it even if it finds less.
_ALWAYS_USE_OCR = frozenset({OcrReason.GARBLED_TEXT, OcrReason.PAGE_UNREADABLE})


def ingest_file(
    document_id: uuid.UUID,
    file_type: FileType,
    path: Path,
    factory: SessionFactory | None,
    ocr: OcrEngine,
) -> None:
    if file_type is FileType.PDF:
        _ingest_pdf(document_id, path, factory, ocr)
    elif file_type in {FileType.IMAGE, FileType.TIFF}:
        _ingest_image(document_id, path, factory, ocr)
    elif file_type in SPREADSHEET_TYPES:
        _ingest_spreadsheet(document_id, file_type, path, factory)
    else:  # every FileType is handled above; a new one must not pass silently
        raise UnsupportedFileError


def choose_text(text_layer: PageResult, ocr: PageResult) -> PageResult:
    """Keep the better of the two versions of a page flagged for OCR.

    OCR wins only if it found more letters/digits than the text layer (or the text layer is
    garbage). A genuinely short page ("Payment terms: 30 days net") keeps its exact text
    layer: OCR can only match it, never improve it.
    """
    reason = text_layer.preprocess.get("ocr_reason")
    if reason in _ALWAYS_USE_OCR or usable_char_count(ocr.text) > usable_char_count(
        text_layer.text
    ):
        return replace(ocr, preprocess={"ocr_reason": reason, **ocr.preprocess})
    return replace(
        text_layer,
        needs_ocr=False,
        preprocess={
            "ocr_reason": reason,
            "ocr_rejected": True,  # OCR ran but found no more than the text layer
            "ocr_confidence": float(ocr.confidence) if ocr.confidence is not None else None,
        },
    )


@dataclass
class _OcrStats:
    attempted: int = 0
    failed: int = 0
    unreadable: int = 0
    kept_text_layer: int = 0
    confidences: list[Decimal] = field(default_factory=list)
    low_confidence_pages: list[int] = field(default_factory=list)

    def record(self, result: PageResult) -> None:
        if result.method is PageMethod.OCR and result.confidence is not None:
            self.confidences.append(result.confidence)
            if result.confidence < LOW_CONFIDENCE:
                self.low_confidence_pages.append(result.page_no)

    def meta(self) -> dict[str, Any]:
        mean = sum(self.confidences) / len(self.confidences) if self.confidences else None
        return {
            "ocr_pages": self.attempted,
            "failed_pages": self.failed,
            "unreadable_pages": self.unreadable,
            "kept_text_layer": self.kept_text_layer,
            "mean_confidence": round(float(mean), 2) if mean is not None else None,
            "low_confidence_count": len(self.low_confidence_pages),
            "low_confidence_pages": self.low_confidence_pages[:MAX_LISTED_PAGES],
        }

    @property
    def has_problems(self) -> bool:
        return bool(self.failed or self.unreadable or self.low_confidence_pages)


# --- PDF ---------------------------------------------------------------------------------


def _ingest_pdf(
    document_id: uuid.UUID, path: Path, factory: SessionFactory | None, ocr: OcrEngine
) -> None:
    with PdfFile(path) as pdf:
        with log_stage(logger, PDF_TEXT_STAGE):
            pending = _extract_text_layer(document_id, pdf, factory)
        if pending:
            with log_stage(logger, OCR_STAGE, pages=len(pending)):
                _ocr_pdf_pages(document_id, pdf, pending, factory, ocr)


def _extract_text_layer(
    document_id: uuid.UUID, pdf: PdfFile, factory: SessionFactory | None
) -> dict[int, PageResult]:
    """Store every page's text layer; return the pages that still need OCR."""
    with session_scope(factory) as session:
        pages.reset_pages(session, document_id, pdf.page_count)

    pending: dict[int, PageResult] = {}
    for batch in itertools.batched(pdf.pages(), pages.PAGE_BATCH_SIZE):
        with session_scope(factory) as session:
            pages.add_pages(session, document_id, batch)
        pending.update((p.page_no, p) for p in batch if p.needs_ocr)

    unreadable = sum(
        p.preprocess.get("ocr_reason") == OcrReason.PAGE_UNREADABLE for p in pending.values()
    )
    if unreadable == pdf.page_count:
        raise CorruptedFileError("None of the PDF's pages could be read")

    with session_scope(factory) as session:
        session.add(
            new_event(
                document_id,
                PDF_TEXT_STAGE,
                "text layer extracted",
                meta={
                    "page_count": pdf.page_count,
                    "text_layer_pages": pdf.page_count - len(pending),
                    "needs_ocr_count": len(pending),
                    "needs_ocr_pages": sorted(pending)[:MAX_LISTED_PAGES],
                    "unreadable_pages": unreadable,
                },
            )
        )
    return pending


def _ocr_pdf_pages(
    document_id: uuid.UUID,
    pdf: PdfFile,
    pending: dict[int, PageResult],
    factory: SessionFactory | None,
    ocr: OcrEngine,
) -> None:
    _start_ocr(document_id, len(pending), factory)
    stats = _OcrStats()
    for page_no, text_layer in sorted(pending.items()):
        stats.attempted += 1
        try:
            result = choose_text(text_layer, ocr_page(pdf.render(page_no), ocr))
        except OcrUnavailableError as exc:
            raise _ocr_unavailable(exc) from None
        except CorruptedFileError:
            stats.unreadable += 1
            result = _with_error(text_layer, "render_failed")
        except OcrPageError as exc:
            stats.failed += 1
            result = _with_error(text_layer, str(exc))
        else:
            stats.kept_text_layer += result.method is PageMethod.TEXT_LAYER
        stats.record(result)
        with session_scope(factory) as session:
            pages.replace_page(session, document_id, result)

    good_text_pages = pdf.page_count - len(pending)
    if stats.failed + stats.unreadable == stats.attempted and good_text_pages == 0:
        raise OcrFailedError
    _finish_ocr(document_id, stats, factory)


# --- images ------------------------------------------------------------------------------


def _ingest_image(
    document_id: uuid.UUID, path: Path, factory: SessionFactory | None, ocr: OcrEngine
) -> None:
    with ImageFile(path) as source, log_stage(logger, OCR_STAGE, pages=source.frame_count):
        with session_scope(factory) as session:
            pages.reset_pages(session, document_id, source.frame_count)
        _start_ocr(document_id, source.frame_count, factory)

        stats = _OcrStats()
        batch: list[PageResult] = []
        for page_no in range(1, source.frame_count + 1):
            stats.attempted += 1
            try:
                result = ocr_page(source.frame(page_no), ocr)
            except OcrUnavailableError as exc:
                raise _ocr_unavailable(exc) from None
            except CorruptedFileError:
                stats.unreadable += 1
                result = _empty_ocr_page(page_no, {"error": "frame_unreadable"})
            except OcrPageError as exc:
                stats.failed += 1
                result = _empty_ocr_page(page_no, {"ocr_error": str(exc)})
            stats.record(result)
            batch.append(result)
            if len(batch) >= pages.PAGE_BATCH_SIZE:
                _save_batch(document_id, batch, factory)
                batch = []
        _save_batch(document_id, batch, factory)

        if stats.unreadable == stats.attempted:
            raise CorruptedFileError("The image is damaged and could not be read")
        if stats.unreadable + stats.failed == stats.attempted:
            raise OcrFailedError
        _finish_ocr(document_id, stats, factory)


# --- spreadsheets ------------------------------------------------------------------------


def _ingest_spreadsheet(
    document_id: uuid.UUID, file_type: FileType, path: Path, factory: SessionFactory | None
) -> None:
    fallback = get_settings().csv_fallback_encoding
    with (
        log_stage(logger, SPREADSHEET_STAGE),
        open_spreadsheet(path, file_type, csv_fallback_encoding=fallback) as book,
    ):
        with session_scope(factory) as session:
            pages.reset_pages(session, document_id, book.sheet_count)

        rows = data_rows = hidden = empty = 0
        source_info: dict[str, Any] = {}
        batch: list[PageResult] = []
        for page_no, sheet in enumerate(book.sheets(), start=1):
            page = sheet_to_page(sheet, page_no)
            rows += page.preprocess["rows"]
            data_rows += page.preprocess["data_rows"]
            hidden += sheet.hidden
            empty += not sheet.rows
            source_info = sheet.info  # CSV: encoding and delimiter (one sheet)
            batch.append(page)
            if len(batch) >= pages.PAGE_BATCH_SIZE:
                _save_batch(document_id, batch, factory)
                batch = []
        _save_batch(document_id, batch, factory)

    with session_scope(factory) as session:
        session.add(
            new_event(
                document_id,
                SPREADSHEET_STAGE,
                "spreadsheet parsed",
                # A workbook without any data is suspicious enough to flag.
                level=EventLevel.WARN if rows == 0 else EventLevel.INFO,
                meta={
                    "sheets": book.sheet_count,
                    "rows": rows,
                    "data_rows": data_rows,
                    "hidden_sheets": hidden,
                    "empty_sheets": empty,
                    **source_info,
                },
            )
        )


# --- helpers -----------------------------------------------------------------------------


def _start_ocr(document_id: uuid.UUID, page_count: int, factory: SessionFactory | None) -> None:
    with session_scope(factory) as session:
        set_status(session, document_id, DocumentStatus.OCR)
        session.add(new_event(document_id, OCR_STAGE, "ocr started", meta={"pages": page_count}))


def _finish_ocr(document_id: uuid.UUID, stats: _OcrStats, factory: SessionFactory | None) -> None:
    with session_scope(factory) as session:
        session.add(
            new_event(
                document_id,
                OCR_STAGE,
                "ocr completed",
                level=EventLevel.WARN if stats.has_problems else EventLevel.INFO,
                meta=stats.meta(),
            )
        )


def _save_batch(
    document_id: uuid.UUID, batch: list[PageResult], factory: SessionFactory | None
) -> None:
    if batch:
        with session_scope(factory) as session:
            pages.add_pages(session, document_id, batch)


def _with_error(text_layer: PageResult, error: str) -> PageResult:
    """OCR failed: keep whatever the text layer had and say why."""
    return replace(
        text_layer, needs_ocr=False, preprocess={**text_layer.preprocess, "ocr_error": error}
    )


def _empty_ocr_page(page_no: int, info: dict[str, Any]) -> PageResult:
    return PageResult(page_no=page_no, text="", method=PageMethod.OCR, preprocess=info)


def _ocr_unavailable(exc: OcrUnavailableError) -> OcrFailedError:
    # A server problem, not the user's file: loud in the worker log.
    logger.error("ocr engine unavailable", extra={"reason": str(exc)})
    return OcrFailedError("Text recognition (OCR) is not available on this server")
