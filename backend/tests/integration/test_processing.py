"""The worker-side pipeline (services.processing) and its Celery task, on the test DB."""

import io
import struct
import uuid
import zlib
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.db import session as db_session
from app.db.enums import DocumentErrorCode, DocumentStatus, EventLevel, FileType, PageMethod
from app.db.models import Document, Page, ProcessingEvent
from app.pipeline.ingest import table
from app.pipeline.ocr.preprocess import Gray
from app.pipeline.ocr.tesseract import (
    OcrOutput,
    OcrPageError,
    OcrUnavailableError,
    TesseractEngine,
)
from app.services import pages as pages_service
from app.services import processing
from app.services.processing import Outcome
from app.services.storage import LocalStorage
from app.workers import tasks
from tests.fakes import FakeOcr
from tests.image_factory import encode, multi_frame_tiff, text_page, words_found
from tests.pdf_factory import INVOICE_TEXT, ScanPage, encrypt_pdf, make_pdf
from tests.sheet_factory import INVOICE_ROWS, encrypt_xlsx, make_csv, make_xls, make_xlsx

pytestmark = pytest.mark.integration

DIGITAL_PDF = make_pdf([INVOICE_TEXT, "Payment terms: 30 days net from invoice date"])


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> FakeOcr:
    """Every pipeline run in this module uses the fake unless a test passes `ocr=`."""
    engine = FakeOcr()
    monkeypatch.setattr(processing, "default_ocr_engine", lambda: engine)
    return engine


def add_document(
    factory: sessionmaker[Session],
    status: DocumentStatus = DocumentStatus.QUEUED,
    *,
    storage: LocalStorage | None = None,
    data: bytes = DIGITAL_PDF,
    file_type: FileType = FileType.PDF,
) -> uuid.UUID:
    """A document row; with `storage`, its file is stored too (else the key points nowhere)."""
    if storage is not None:
        key = storage.save(io.BytesIO(data), extension="pdf", max_bytes=10**8).key
    else:
        key = f"x/{uuid.uuid4().hex}.pdf"
    with factory() as session:
        doc = Document(
            id=uuid.uuid4(),
            original_filename="a.pdf",
            storage_key=key,
            sha256="0" * 64,
            mime_type="application/pdf",
            file_type=file_type,
            size_bytes=len(data),
            status=status,
        )
        session.add(doc)
        session.commit()
        return doc.id


def load(factory: sessionmaker[Session], document_id: uuid.UUID) -> Document:
    with factory() as session:
        doc = session.get(Document, document_id)
        assert doc is not None
        return doc


def events(factory: sessionmaker[Session], document_id: uuid.UUID) -> list[ProcessingEvent]:
    with factory() as session:
        query = select(ProcessingEvent).where(ProcessingEvent.document_id == document_id)
        return list(session.scalars(query.order_by(ProcessingEvent.id)))


def last_event(
    factory: sessionmaker[Session], document_id: uuid.UUID, stage: str
) -> ProcessingEvent:
    return [event for event in events(factory, document_id) if event.stage == stage][-1]


# Every document that is ingested then goes through extraction and validation.
EXTRACTION_EVENTS = (
    ("extract", "extraction started"),
    ("extract", "extraction finished"),
    ("validate", "validation finished"),
    ("index", "search index built"),
)


def stored_pages(factory: sessionmaker[Session], document_id: uuid.UUID) -> list[Page]:
    with factory() as session:
        query = select(Page).where(Page.document_id == document_id).order_by(Page.page_no)
        return list(session.scalars(query))


# --- state machine ---------------------------------------------------------------------


def test_queued_document_is_completed(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage)

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.COMPLETED
    doc = load(db_sessionmaker, doc_id)
    assert doc.status is DocumentStatus.COMPLETED
    assert doc.completed_at is not None
    assert doc.error_code is None
    stages = [(e.stage, e.message) for e in events(db_sessionmaker, doc_id)]
    assert stages == [
        ("ingest", "processing started"),
        ("pdf_text", "text layer extracted"),
        *EXTRACTION_EVENTS,
        ("pipeline", "processing completed"),
    ]
    assert events(db_sessionmaker, doc_id)[-1].meta["duration_ms"] >= 0


@pytest.mark.parametrize(
    "status", [DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW, DocumentStatus.FAILED]
)
def test_finished_document_is_not_reprocessed(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, status: DocumentStatus
) -> None:
    """A re-delivered message (acks_late) must not redo finished work (rule 7)."""
    doc_id = add_document(db_sessionmaker, status, storage=storage)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (
        Outcome.SKIPPED
    )

    assert load(db_sessionmaker, doc_id).status is status
    assert events(db_sessionmaker, doc_id) == []
    assert stored_pages(db_sessionmaker, doc_id) == []


def test_interrupted_document_is_resumed(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    """`ingesting` means a worker died mid-way; the re-delivered message finishes it."""
    doc_id = add_document(db_sessionmaker, DocumentStatus.INGESTING, storage=storage)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (
        Outcome.COMPLETED
    )


def test_missing_document_is_skipped(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    assert processing.process_document(uuid.uuid4(), db_sessionmaker, storage=storage) is (
        Outcome.SKIPPED
    )


def test_unexpected_error_fails_document_without_crashing(
    db_sessionmaker: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_stage(*_: object) -> None:
        raise ValueError("Total due 1,234.00 ACME")  # may quote document text

    monkeypatch.setattr(processing, "_run_stages", broken_stage)
    doc_id = add_document(db_sessionmaker)

    outcome = processing.process_document(doc_id, db_sessionmaker)  # must not raise

    assert outcome is Outcome.FAILED
    doc = load(db_sessionmaker, doc_id)
    assert doc.status is DocumentStatus.FAILED
    assert doc.error_code == DocumentErrorCode.INTERNAL_ERROR
    assert doc.error_message == "Unexpected error (ValueError)"  # no document text
    last = events(db_sessionmaker, doc_id)[-1]
    assert last.level is EventLevel.ERROR
    assert last.meta == {"error_code": "INTERNAL_ERROR"}


def test_database_blip_is_raised_for_retry(
    db_sessionmaker: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    def db_down(*_: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection reset"))

    monkeypatch.setattr(processing, "_run_stages", db_down)
    doc_id = add_document(db_sessionmaker)

    with pytest.raises(OperationalError):
        processing.process_document(doc_id, db_sessionmaker)

    assert load(db_sessionmaker, doc_id).status is DocumentStatus.INGESTING  # retry resumes


def test_reprocessing_clears_a_previous_error(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage)
    with db_sessionmaker() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None
        doc.error_code, doc.error_message = "OLD", "old message"
        session.commit()

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    doc = load(db_sessionmaker, doc_id)
    assert (doc.error_code, doc.error_message) == (None, None)


# --- PDF ingestion ---------------------------------------------------------------------


def test_digital_pdf_pages_are_stored_with_text(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage)

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    doc = load(db_sessionmaker, doc_id)
    assert (doc.page_count, doc.pages_done) == (2, 2)
    stored = stored_pages(db_sessionmaker, doc_id)
    assert [p.page_no for p in stored] == [1, 2]
    assert all(p.method is PageMethod.TEXT_LAYER and p.sheet_name is None for p in stored)
    assert all(p.ocr_confidence is None and p.preprocess is None for p in stored)
    with db_sessionmaker() as session:  # SQL NULL, not the JSON value `null` (both load as None)
        sql_nulls = session.scalar(
            select(func.count()).where(Page.document_id == doc_id, Page.preprocess.is_(None))
        )
    assert sql_nulls == 2
    assert "Total Due: 1,150.00 USD" in stored[0].text
    assert stored[1].text == "Payment terms: 30 days net from invoice date"
    extracted = events(db_sessionmaker, doc_id)[1]
    assert extracted.meta == {
        "page_count": 2,
        "text_layer_pages": 2,
        "needs_ocr_count": 0,
        "needs_ocr_pages": [],
        "unreadable_pages": 0,
    }


def test_full_text_search_vector_is_filled(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage)
    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    with db_sessionmaker() as session:
        query = select(Page.page_no).where(
            Page.document_id == doc_id,
            Page.tsv.bool_op("@@")(func.to_tsquery("english", "supplies & invoice")),
        )
        assert list(session.scalars(query)) == [1]


def test_reprocessing_replaces_pages_instead_of_duplicating(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    """Rule 7: delete-then-insert. Also removes pages a crashed earlier run left behind."""
    doc_id = add_document(db_sessionmaker, storage=storage)
    with db_sessionmaker() as session:
        session.add(Page(document_id=doc_id, page_no=99, text="stale", method=PageMethod.OCR))
        session.commit()

    processing.process_document(doc_id, db_sessionmaker, storage=storage)
    with db_sessionmaker() as session:  # the reprocess endpoint will do this
        doc = session.get(Document, doc_id)
        assert doc is not None
        doc.status = DocumentStatus.QUEUED
        session.commit()
    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert [p.page_no for p in stored_pages(db_sessionmaker, doc_id)] == [1, 2]
    assert load(db_sessionmaker, doc_id).pages_done == 2


def test_large_pdf_is_saved_in_batches(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pages_service, "PAGE_BATCH_SIZE", 2)
    data = make_pdf([f"{INVOICE_TEXT}\nPage {n}" for n in range(1, 6)])
    doc_id = add_document(db_sessionmaker, storage=storage, data=data)

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    doc = load(db_sessionmaker, doc_id)
    assert (doc.page_count, doc.pages_done) == (5, 5)
    assert [p.page_no for p in stored_pages(db_sessionmaker, doc_id)] == [1, 2, 3, 4, 5]


def test_scanned_pdf_pages_are_ocred(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    short_page = "Payment terms: 30 days"  # real text, but short: flagged, OCR can't beat it
    data = make_pdf([INVOICE_TEXT, ScanPage(), short_page])
    doc_id = add_document(db_sessionmaker, storage=storage, data=data)
    fake_ocr.queue = [
        OcrOutput("Scanned invoice INV-0007 Total 99.00", Decimal("91.50"), 6),
        OcrOutput("Payment terms 3O days", Decimal("88.00"), 4),  # OCR finds no more
    ]

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.COMPLETED
    assert fake_ocr.calls == 2  # only the flagged pages
    doc = load(db_sessionmaker, doc_id)
    assert (doc.page_count, doc.pages_done) == (3, 3)
    first, scanned, short = stored_pages(db_sessionmaker, doc_id)
    assert first.method is PageMethod.TEXT_LAYER and first.preprocess is None
    assert (scanned.method, scanned.text) == (
        PageMethod.OCR,
        "Scanned invoice INV-0007 Total 99.00",
    )
    assert scanned.ocr_confidence == Decimal("91.50")
    assert scanned.preprocess is not None
    assert scanned.preprocess["ocr_reason"] == "little_text"
    assert scanned.preprocess["word_count"] == 6
    # The exact text layer is kept; OCR's lookalike "3O" never replaces it.
    assert (short.method, short.text, short.ocr_confidence) == (
        PageMethod.TEXT_LAYER,
        short_page,
        None,
    )
    assert short.preprocess == {
        "ocr_reason": "little_text",
        "ocr_rejected": True,
        "ocr_confidence": 88.0,
    }
    stages = [(e.stage, e.message) for e in events(db_sessionmaker, doc_id)]
    assert stages == [
        ("ingest", "processing started"),
        ("pdf_text", "text layer extracted"),
        ("ocr", "ocr started"),
        ("ocr", "ocr completed"),
        *EXTRACTION_EVENTS,
        ("pipeline", "processing completed"),
    ]
    ocr_done = last_event(db_sessionmaker, doc_id, "ocr")
    assert ocr_done.level is EventLevel.INFO
    assert ocr_done.meta == {
        "ocr_pages": 2,
        "failed_pages": 0,
        "unreadable_pages": 0,
        "kept_text_layer": 1,
        "mean_confidence": 91.5,
        "low_confidence_count": 0,
        "low_confidence_pages": [],
    }


def test_status_is_ocr_while_ocr_runs(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    seen: list[DocumentStatus] = []
    doc_id = add_document(db_sessionmaker, storage=storage, data=make_pdf([ScanPage()]))
    original = fake_ocr.recognize

    def spying(image: Gray) -> OcrOutput:
        seen.append(load(db_sessionmaker, doc_id).status)
        return original(image)

    fake_ocr.recognize = spying  # type: ignore[method-assign]
    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert seen == [DocumentStatus.OCR]


def test_ocr_failure_on_one_page_keeps_the_rest(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    data = make_pdf([ScanPage(), ScanPage(), ScanPage()])
    doc_id = add_document(db_sessionmaker, storage=storage, data=data)
    fake_ocr.queue = [fake_ocr.default, OcrPageError("timeout"), fake_ocr.default]

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.COMPLETED
    stored = stored_pages(db_sessionmaker, doc_id)
    assert [p.method for p in stored] == [PageMethod.OCR, PageMethod.TEXT_LAYER, PageMethod.OCR]
    assert stored[1].text == ""
    assert stored[1].preprocess == {"ocr_reason": "little_text", "ocr_error": "timeout"}
    assert load(db_sessionmaker, doc_id).pages_done == 3
    ocr_done = last_event(db_sessionmaker, doc_id, "ocr")
    assert ocr_done.level is EventLevel.WARN
    assert ocr_done.meta["failed_pages"] == 1


def test_low_confidence_pages_are_listed(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=make_pdf([ScanPage()] * 2))
    fake_ocr.queue = [fake_ocr.default, OcrOutput("blurry 1,1S0.0O", Decimal("41.00"), 2)]

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    ocr_done = last_event(db_sessionmaker, doc_id, "ocr")
    assert ocr_done.level is EventLevel.WARN
    assert ocr_done.meta["low_confidence_pages"] == [2]
    assert ocr_done.meta["mean_confidence"] == 66.25


@pytest.mark.parametrize(
    ("data", "file_type"),
    [
        pytest.param(make_pdf([ScanPage(), ScanPage()]), FileType.PDF, id="scanned pdf"),
        pytest.param(encode(text_page(), "PNG"), FileType.IMAGE, id="image"),
    ],
)
def test_every_page_failing_ocr_fails_the_document(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    fake_ocr: FakeOcr,
    data: bytes,
    file_type: FileType,
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=file_type)
    fake_ocr.queue = [OcrPageError("tesseract error")] * 2

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (Outcome.FAILED)
    doc = load(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.OCR_FAILED
    assert doc.error_message == "Text recognition (OCR) failed for every page"


def test_missing_ocr_engine_fails_fast(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=make_pdf([ScanPage()] * 5))
    fake_ocr.queue = [OcrUnavailableError("tesseract binary not found")]

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (Outcome.FAILED)
    assert fake_ocr.calls == 1  # didn't try the other 4 pages
    doc = load(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.OCR_FAILED
    assert doc.error_message == "Text recognition (OCR) is not available on this server"


# --- images ------------------------------------------------------------------------------


def test_image_is_ocred_into_one_page(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    data = encode(text_page(), "JPEG")
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.IMAGE)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (
        Outcome.COMPLETED
    )
    doc = load(db_sessionmaker, doc_id)
    assert (doc.page_count, doc.pages_done) == (1, 1)
    (page,) = stored_pages(db_sessionmaker, doc_id)
    assert (page.page_no, page.method) == (1, PageMethod.OCR)
    assert page.ocr_confidence == Decimal("91.50")
    assert page.preprocess is not None and page.preprocess["source_dpi"] == 300
    stages = [(e.stage, e.message) for e in events(db_sessionmaker, doc_id)]
    assert stages == [
        ("ingest", "processing started"),
        ("ocr", "ocr started"),
        ("ocr", "ocr completed"),
        ("extract", "extraction started"),
        ("extract", "extraction finished"),
        # The fake OCR text isn't the fixture invoice the fake LLM describes: the evidence
        # check removes every value, so nothing is saved and the document goes to review.
        ("validate", "no invoice found in the document"),
        ("index", "search index built"),
        ("pipeline", "processing completed"),
    ]
    assert doc.status is DocumentStatus.NEEDS_REVIEW


def test_multi_frame_tiff_gives_one_page_per_frame(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_ocr: FakeOcr
) -> None:
    data = multi_frame_tiff([text_page(lines=[f"Page {n}"], size_in=(4, 2)) for n in (1, 2, 3)])
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.TIFF)
    fake_ocr.queue = [OcrOutput(f"Page {n}", Decimal(90), 2) for n in (1, 2, 3)]

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    stored = stored_pages(db_sessionmaker, doc_id)
    assert [(p.page_no, p.text) for p in stored] == [(1, "Page 1"), (2, "Page 2"), (3, "Page 3")]
    assert load(db_sessionmaker, doc_id).page_count == 3


def test_reprocessing_an_image_replaces_its_pages(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    data = encode(text_page(), "PNG")
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.IMAGE)
    processing.process_document(doc_id, db_sessionmaker, storage=storage)
    with db_sessionmaker() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None
        doc.status = DocumentStatus.OCR  # e.g. the worker died during OCR
        session.commit()

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert len(stored_pages(db_sessionmaker, doc_id)) == 1


def png_claiming(width: int, height: int) -> bytes:
    """A PNG header claiming a size, with no pixel data (decompression-bomb shape)."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


@pytest.mark.parametrize(
    ("data", "code"),
    [
        pytest.param(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50, "CORRUPTED_FILE", id="broken"),
        pytest.param(encode(text_page(noise=30), "JPEG")[:3000], "CORRUPTED_FILE", id="truncated"),
        pytest.param(png_claiming(100_000, 100_000), "IMAGE_TOO_LARGE", id="bomb"),
    ],
)
def test_bad_image_fails_with_error_code(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, data: bytes, code: str
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.IMAGE)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (Outcome.FAILED)
    assert load(db_sessionmaker, doc_id).error_code == code


# --- real Tesseract, end to end ----------------------------------------------------------


def scanned_pdf() -> bytes:
    return make_pdf([ScanPage(image=text_page(angle=2, noise=20))])


def photo_like_jpeg() -> bytes:
    return encode(text_page(dpi=150, shade=True, noise=15), "JPEG")


@pytest.mark.parametrize(
    ("make", "file_type"),
    [(scanned_pdf, FileType.PDF), (photo_like_jpeg, FileType.IMAGE)],
)
def test_real_ocr_end_to_end(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    tesseract: TesseractEngine,
    make: Callable[[], bytes],
    file_type: FileType,
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=make(), file_type=file_type)

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage, ocr=tesseract)

    assert outcome is Outcome.COMPLETED
    (page,) = stored_pages(db_sessionmaker, doc_id)
    assert page.method is PageMethod.OCR
    assert words_found(page.text) >= 0.85
    assert "INV-2026-0042" in page.text
    assert page.ocr_confidence is not None and page.ocr_confidence > 70


@pytest.mark.parametrize(
    ("data", "code", "message"),
    [
        pytest.param(
            encrypt_pdf(DIGITAL_PDF, user_password="secret"),
            DocumentErrorCode.ENCRYPTED_PDF,
            "The PDF is password-protected",
            id="encrypted",
        ),
        pytest.param(
            DIGITAL_PDF[:200],
            DocumentErrorCode.CORRUPTED_FILE,
            "The PDF is damaged and could not be read",
            id="truncated",
        ),
        pytest.param(
            make_pdf([]),  # PDFium already refuses an empty page tree as malformed
            DocumentErrorCode.CORRUPTED_FILE,
            "The PDF is damaged and could not be read",
            id="no pages",
        ),
    ],
)
def test_bad_pdf_fails_with_error_code(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    data: bytes,
    code: DocumentErrorCode,
    message: str,
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=data)

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.FAILED
    doc = load(db_sessionmaker, doc_id)
    assert (doc.status, doc.error_code, doc.error_message) == (DocumentStatus.FAILED, code, message)
    assert stored_pages(db_sessionmaker, doc_id) == []
    last = events(db_sessionmaker, doc_id)[-1]
    assert (last.level, last.meta) == (EventLevel.ERROR, {"error_code": code.value})


def test_missing_stored_file_fails_with_file_missing(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker)  # no file saved under its key

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.FAILED
    assert load(db_sessionmaker, doc_id).error_code == DocumentErrorCode.FILE_MISSING


# --- spreadsheets ------------------------------------------------------------------------


def test_workbook_sheets_become_pages(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    data = make_xlsx(
        {
            "Invoices": [["ACME export"], [], *INVOICE_ROWS],
            "Empty": [],
            "Rates": [["Currency", "Rate"], ["EUR", 0.92]],
        },
        hidden=["Rates"],
    )
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.XLSX)

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.COMPLETED
    doc = load(db_sessionmaker, doc_id)
    assert (doc.page_count, doc.pages_done) == (3, 3)
    invoices, empty, rates = stored_pages(db_sessionmaker, doc_id)
    assert [(p.page_no, p.sheet_name, p.method) for p in (invoices, empty, rates)] == [
        (1, "Invoices", PageMethod.SPREADSHEET),
        (2, "Empty", PageMethod.SPREADSHEET),
        (3, "Rates", PageMethod.SPREADSHEET),
    ]
    assert invoices.text.split("\n") == [
        "ACME export",
        "Invoice No\tSupplier\tDate\tAmount\tCurrency",
        "INV-2026-0042\tACME Supplies Ltd\t2026-11-01\t1150.00\tUSD",
        "INV-2026-0043\tGlobex GmbH\t2026-11-02\t99.50\tEUR",
    ]
    assert invoices.preprocess == {"header_row": 3, "rows": 4, "data_rows": 2, "columns": 5}
    assert empty.text == ""
    assert rates.preprocess is not None and rates.preprocess["hidden"] is True
    assert invoices.ocr_confidence is None
    stages = [(e.stage, e.message) for e in events(db_sessionmaker, doc_id)]
    assert stages == [
        ("ingest", "processing started"),
        ("spreadsheet", "spreadsheet parsed"),
        *EXTRACTION_EVENTS,
        ("pipeline", "processing completed"),
    ]
    parsed = events(db_sessionmaker, doc_id)[1]
    assert (parsed.level, parsed.meta) == (
        EventLevel.INFO,
        {"sheets": 3, "rows": 6, "data_rows": 3, "hidden_sheets": 1, "empty_sheets": 1},
    )


def test_legacy_xls_is_read(db_sessionmaker: sessionmaker[Session], storage: LocalStorage) -> None:
    data = make_xls({"Sheet1": INVOICE_ROWS})
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.XLS)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (
        Outcome.COMPLETED
    )
    (page,) = stored_pages(db_sessionmaker, doc_id)
    assert page.sheet_name == "Sheet1"
    assert "INV-2026-0042\tACME Supplies Ltd" in page.text


def test_csv_becomes_one_page_with_its_encoding(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    rows = [["Rechnung", "Kunde", "Betrag"], ["RE-1", "Café Müller", "1.150,00 €"]]
    data = make_csv(rows, delimiter=";", encoding="cp1252")
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.CSV)

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    (page,) = stored_pages(db_sessionmaker, doc_id)
    assert page.sheet_name is None
    assert page.text == "Rechnung\tKunde\tBetrag\nRE-1\tCafé Müller\t1.150,00 €"
    meta = events(db_sessionmaker, doc_id)[1].meta
    assert meta["encoding"] == "cp1252"
    assert meta["encoding_source"] == "fallback"
    assert meta["delimiter"] == ";"


def test_workbook_without_data_is_flagged(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    data = make_xlsx({"Sheet1": []})
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.XLSX)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (
        Outcome.COMPLETED
    )
    assert events(db_sessionmaker, doc_id)[1].level is EventLevel.WARN


def test_reprocessing_a_workbook_replaces_its_pages(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    data = make_xlsx({"A": INVOICE_ROWS, "B": INVOICE_ROWS})
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.XLSX)
    processing.process_document(doc_id, db_sessionmaker, storage=storage)
    with db_sessionmaker() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None
        doc.status = DocumentStatus.INGESTING  # worker died, message redelivered
        session.commit()

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert [p.sheet_name for p in stored_pages(db_sessionmaker, doc_id)] == ["A", "B"]


@pytest.mark.parametrize(
    ("data", "file_type", "code"),
    [
        pytest.param(
            encrypt_xlsx(make_xlsx({"S": INVOICE_ROWS})),
            FileType.XLS,  # what upload detects for it (OLE2 container)
            "ENCRYPTED_FILE",
            id="password-protected xlsx",
        ),
        pytest.param(b"PK\x03\x04 broken", FileType.XLSX, "CORRUPTED_FILE", id="broken xlsx"),
        pytest.param(
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600,
            FileType.XLS,
            "CORRUPTED_FILE",
            id="broken xls",
        ),
    ],
)
def test_bad_spreadsheet_fails_with_error_code(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    data: bytes,
    file_type: FileType,
    code: str,
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=file_type)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (Outcome.FAILED)
    assert load(db_sessionmaker, doc_id).error_code == code
    assert stored_pages(db_sessionmaker, doc_id) == []


def test_oversized_spreadsheet_fails_with_its_code(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(table, "MAX_CELLS", 10)
    data = make_xlsx({"Big": [[f"r{r}c{c}" for c in range(5)] for r in range(10)]})
    doc_id = add_document(db_sessionmaker, storage=storage, data=data, file_type=FileType.XLSX)

    assert processing.process_document(doc_id, db_sessionmaker, storage=storage) is (Outcome.FAILED)
    doc = load(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.SPREADSHEET_TOO_LARGE
    assert doc.error_message == "The spreadsheet has more than 10 cells"


# --- poison-message guard ----------------------------------------------------------------


def test_each_start_counts_as_an_attempt(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add_document(db_sessionmaker, storage=storage)

    processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert load(db_sessionmaker, doc_id).processing_attempts == 1


def test_file_that_keeps_killing_the_worker_is_given_up(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    """With acks_late, a worker process that dies mid-task gets the message back, forever.
    After MAX_PROCESSING_ATTEMPTS starts that never finished, the document fails instead."""
    doc_id = add_document(db_sessionmaker, DocumentStatus.OCR, storage=storage)
    with db_sessionmaker() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None
        doc.processing_attempts = processing.MAX_PROCESSING_ATTEMPTS  # 5 crashed runs
        session.commit()

    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.FAILED
    doc = load(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.PROCESSING_INTERRUPTED
    assert doc.error_message is not None and "interrupted too many times" in doc.error_message
    assert stored_pages(db_sessionmaker, doc_id) == []  # the file was not touched again
    last = events(db_sessionmaker, doc_id)[-1]
    assert (last.level, last.meta) == (EventLevel.ERROR, {"error_code": "PROCESSING_INTERRUPTED"})


def test_database_retries_stay_within_the_attempt_budget(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1 run + 3 Celery retries for database blips must not trip the guard."""
    calls = 0
    real_run_stages = processing._run_stages

    def flaky(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise OperationalError("SELECT 1", {}, Exception("connection reset"))
        real_run_stages(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(processing, "_run_stages", flaky)
    doc_id = add_document(db_sessionmaker, storage=storage)

    for _ in range(3):
        with pytest.raises(OperationalError):
            processing.process_document(doc_id, db_sessionmaker, storage=storage)
    outcome = processing.process_document(doc_id, db_sessionmaker, storage=storage)

    assert outcome is Outcome.COMPLETED
    assert load(db_sessionmaker, doc_id).processing_attempts == 4


# --- the Celery task wrapper -----------------------------------------------------------


@pytest.fixture
def worker_db(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> sessionmaker[Session]:
    """Make the task (which uses the app's defaults) use the test DB and storage."""
    monkeypatch.setattr(db_session, "get_sync_sessionmaker", lambda: db_sessionmaker)
    monkeypatch.setattr(processing, "default_storage", lambda: storage)
    return db_sessionmaker


def test_task_processes_document(worker_db: sessionmaker[Session], storage: LocalStorage) -> None:
    doc_id = add_document(worker_db, storage=storage)

    result = tasks.process_document.apply(args=[str(doc_id)])

    assert result.get() == "completed"
    assert load(worker_db, doc_id).status is DocumentStatus.COMPLETED
    assert len(stored_pages(worker_db, doc_id)) == 2


def test_task_drops_malformed_message(worker_db: sessionmaker[Session]) -> None:
    result = tasks.process_document.apply(args=["not-a-uuid"])

    assert result.get() == "skipped"


def test_task_timeout_fails_document_with_timeout_code(
    worker_db: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_slow(*_: object) -> None:
        raise SoftTimeLimitExceeded

    monkeypatch.setattr(processing, "_run_stages", too_slow)
    doc_id = add_document(worker_db)

    result = tasks.process_document.apply(args=[str(doc_id)])

    assert result.get() == "failed"
    doc = load(worker_db, doc_id)
    assert doc.status is DocumentStatus.FAILED
    assert doc.error_code == DocumentErrorCode.TIMEOUT
