"""BUILD_GUIDE Step 11 "done when": a mixed batch of good and bad files goes through the
Celery task one after another (like a single worker); every document ends `completed` or
`failed` with an error code, and the worker keeps going.

Files rejected at upload (zero bytes, wrong extension, unsupported type) never reach the
worker; those cases are in tests/api/test_documents_upload.py.
"""

import io
import struct
import uuid
import zlib
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.db import session as db_session
from app.db.enums import DocumentStatus, FileType
from app.db.models import Document
from app.services import processing
from app.services.storage import LocalStorage
from app.workers import tasks
from tests.fakes import FakeOcr
from tests.image_factory import encode, multi_frame_tiff, text_page
from tests.pdf_factory import INVOICE_TEXT, ScanPage, encrypt_pdf, make_pdf
from tests.sheet_factory import INVOICE_ROWS, encrypt_xlsx, make_csv, make_xls, make_xlsx

pytestmark = pytest.mark.integration


def png_claiming(width: int, height: int) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


DIGITAL_PDF = make_pdf([INVOICE_TEXT])

# name: (bytes or None for "stored file missing", file type, expected outcome / error code)
BATCH: dict[str, tuple[bytes | None, FileType, str]] = {
    "digital.pdf": (DIGITAL_PDF, FileType.PDF, "completed"),
    "scanned.pdf": (make_pdf([ScanPage(), ScanPage()]), FileType.PDF, "completed"),
    "photo.jpg": (encode(text_page(), "JPEG"), FileType.IMAGE, "completed"),
    "fax.tiff": (multi_frame_tiff([text_page()] * 2), FileType.TIFF, "completed"),
    "export.xlsx": (make_xlsx({"S": INVOICE_ROWS}), FileType.XLSX, "completed"),
    "legacy.xls": (make_xls({"S": INVOICE_ROWS}), FileType.XLS, "completed"),
    "export.csv": (make_csv(INVOICE_ROWS), FileType.CSV, "completed"),
    "truncated.pdf": (DIGITAL_PDF[:200], FileType.PDF, "CORRUPTED_FILE"),
    "locked.pdf": (encrypt_pdf(DIGITAL_PDF, user_password="x"), FileType.PDF, "ENCRYPTED_PDF"),
    "unreadable.png": (b"\x89PNG\r\n\x1a\n" + b"\0" * 64, FileType.IMAGE, "CORRUPTED_FILE"),
    "truncated.jpg": (encode(text_page(noise=30), "JPEG")[:3000], FileType.IMAGE, "CORRUPTED_FILE"),
    "bomb.png": (png_claiming(100_000, 100_000), FileType.IMAGE, "IMAGE_TOO_LARGE"),
    "locked.xlsx": (encrypt_xlsx(make_xlsx({"S": INVOICE_ROWS})), FileType.XLS, "ENCRYPTED_FILE"),
    "broken.xlsx": (b"PK\x03\x04 broken", FileType.XLSX, "CORRUPTED_FILE"),
    "gone.pdf": (None, FileType.PDF, "FILE_MISSING"),
}


@pytest.fixture
def worker(
    db_sessionmaker: sessionmaker[Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> LocalStorage:
    """The task with the app's defaults pointed at the test DB, storage and a fake OCR."""
    storage = LocalStorage(tmp_path / "storage")
    monkeypatch.setattr(db_session, "get_sync_sessionmaker", lambda: db_sessionmaker)
    monkeypatch.setattr(processing, "default_storage", lambda: storage)
    monkeypatch.setattr(processing, "default_ocr_engine", FakeOcr)
    return storage


def add(factory: sessionmaker[Session], storage: LocalStorage, name: str) -> uuid.UUID:
    data, file_type, _ = BATCH[name]
    key = (
        storage.save(io.BytesIO(data), extension="bin", max_bytes=10**8).key
        if data is not None
        else "gone/missing.bin"
    )
    with factory() as session:
        doc = Document(
            id=uuid.uuid4(),
            original_filename=name,
            storage_key=key,
            sha256="0" * 64,
            mime_type="application/octet-stream",
            file_type=file_type,
            size_bytes=len(data or b""),
        )
        session.add(doc)
        session.commit()
        return doc.id


def test_mixed_batch_every_document_ends_completed_or_failed_with_a_code(
    db_sessionmaker: sessionmaker[Session], worker: LocalStorage
) -> None:
    ids = {name: add(db_sessionmaker, worker, name) for name in BATCH}

    for doc_id in ids.values():  # one worker, one message after another
        result = tasks.process_document.apply(args=[str(doc_id)])
        assert result.successful()  # the task itself never raised

    with db_sessionmaker() as session:
        outcomes = {}
        for name, doc_id in ids.items():
            doc = session.get(Document, doc_id)
            assert doc is not None
            if doc.status in {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW}:
                outcomes[name] = "completed"  # processed to the end (review is a result)
            else:
                assert doc.status is DocumentStatus.FAILED
                assert doc.error_message  # always a user-facing explanation
                outcomes[name] = doc.error_code
    assert outcomes == {name: expected for name, (_, _, expected) in BATCH.items()}


def test_an_unexpected_bug_fails_one_document_and_the_worker_carries_on(
    db_sessionmaker: sessionmaker[Session], worker: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = add(db_sessionmaker, worker, "digital.pdf")
    fine = add(db_sessionmaker, worker, "export.csv")
    real_ingest = processing.ingest_file

    def buggy_for_one(document_id: uuid.UUID, *args: object) -> None:
        if document_id == broken:
            raise ZeroDivisionError("a bug in our code")
        real_ingest(document_id, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(processing, "ingest_file", buggy_for_one)

    first = tasks.process_document.apply(args=[str(broken)])
    second = tasks.process_document.apply(args=[str(fine)])

    assert (first.get(), second.get()) == ("failed", "completed")
    with db_sessionmaker() as session:
        doc = session.get(Document, broken)
        assert doc is not None
        assert (doc.error_code, doc.error_message) == (
            "INTERNAL_ERROR",
            "Unexpected error (ZeroDivisionError)",
        )
