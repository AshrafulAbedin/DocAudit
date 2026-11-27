import uuid
from decimal import Decimal

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.db.enums import DocumentStatus, EventLevel, FileType, PageMethod
from app.db.models import Document, Page, ProcessingEvent

pytestmark = pytest.mark.integration


def make_document(**overrides: object) -> Document:
    fields: dict[str, object] = {
        "original_filename": "invoice.pdf",
        "storage_key": f"ab/cd/{uuid.uuid4().hex}.pdf",
        "sha256": "0" * 64,
        "mime_type": "application/pdf",
        "file_type": FileType.PDF,
        "size_bytes": 1234,
    }
    return Document(**(fields | overrides))


def test_document_defaults(db: Session) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    db.refresh(doc)

    assert isinstance(doc.id, uuid.UUID)
    assert doc.status is DocumentStatus.QUEUED
    assert doc.pages_done == 0
    assert doc.page_count is None
    assert doc.created_at is not None and doc.created_at.tzinfo is not None
    assert doc.updated_at is not None


def test_enums_are_stored_as_lowercase_values(db: Session) -> None:
    doc = make_document(status=DocumentStatus.NEEDS_REVIEW)
    db.add(doc)
    db.flush()

    raw = db.execute(
        text("SELECT status::text, file_type::text FROM documents WHERE id = :id"),
        {"id": doc.id},
    ).one()
    assert tuple(raw) == ("needs_review", "pdf")


def test_storage_key_is_unique(db: Session) -> None:
    db.add(make_document(storage_key="same/key.pdf"))
    db.flush()
    db.add(make_document(storage_key="same/key.pdf"))

    with pytest.raises(IntegrityError):
        db.flush()


def test_duplicate_pdf_page_is_rejected_even_with_null_sheet_name(db: Session) -> None:
    """NULLS NOT DISTINCT: a retried task must not insert page 1 twice (idempotency)."""
    doc = make_document()
    db.add(doc)
    db.flush()
    db.add(Page(document_id=doc.id, page_no=1, method=PageMethod.TEXT_LAYER, text="a"))
    db.flush()
    db.add(Page(document_id=doc.id, page_no=1, method=PageMethod.TEXT_LAYER, text="b"))

    with pytest.raises(IntegrityError):
        db.flush()


def test_spreadsheet_sheets_with_different_names_are_allowed(db: Session) -> None:
    doc = make_document(file_type=FileType.XLSX, storage_key="x/y.xlsx")
    db.add(doc)
    db.flush()
    for sheet_no, name in enumerate(["Jan", "Feb"], start=1):
        db.add(
            Page(
                document_id=doc.id, page_no=sheet_no, sheet_name=name, method=PageMethod.SPREADSHEET
            )
        )
    db.flush()

    assert db.scalar(select(func.count()).where(Page.document_id == doc.id)) == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [("page_no", 0), ("ocr_confidence", Decimal("100.01")), ("ocr_confidence", Decimal("-1"))],
)
def test_page_check_constraints(db: Session, field: str, value: object) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    page_fields: dict[str, object] = {"page_no": 1, "method": PageMethod.OCR, field: value}
    db.add(Page(document_id=doc.id, **page_fields))

    with pytest.raises(IntegrityError):
        db.flush()


def test_ocr_confidence_round_trips_as_exact_decimal(db: Session) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    page = Page(
        document_id=doc.id, page_no=1, method=PageMethod.OCR, ocr_confidence=Decimal("87.35")
    )
    db.add(page)
    db.flush()
    db.expire(page)

    assert page.ocr_confidence == Decimal("87.35")


def test_full_text_search_vector_is_generated(db: Session) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    db.add(
        Page(
            document_id=doc.id,
            page_no=1,
            method=PageMethod.TEXT_LAYER,
            text="Invoice from Acme Supplies, total due 1,240.00",
        )
    )
    db.flush()

    # English stemming: "invoices" matches "Invoice", "supply" matches "Supplies".
    query = text("SELECT count(*) FROM pages WHERE tsv @@ plainto_tsquery('english', :q)")
    assert db.scalar(query, {"q": "invoices supply"}) == 1
    assert db.scalar(query, {"q": "receipt"}) == 0


def test_processing_event_defaults(db: Session) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    event = ProcessingEvent(document_id=doc.id, stage="ingest", message="queued")
    db.add(event)
    db.flush()
    db.refresh(event)

    assert isinstance(event.id, int)
    assert event.level is EventLevel.INFO
    assert event.meta == {}


def test_deleting_document_cascades_to_pages_and_events(db: Session) -> None:
    doc = make_document()
    db.add(doc)
    db.flush()
    db.add(Page(document_id=doc.id, page_no=1, method=PageMethod.TEXT_LAYER))
    db.add(ProcessingEvent(document_id=doc.id, stage="ingest", message="started"))
    db.flush()

    db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": doc.id})

    assert db.scalar(select(func.count()).select_from(Page)) == 0
    assert db.scalar(select(func.count()).select_from(ProcessingEvent)) == 0


async def test_async_engine_reads_and_writes(migrated_engine: Engine) -> None:
    """The API path: asyncpg driver against the same schema."""
    async_url = migrated_engine.url.set(drivername="postgresql+asyncpg")
    engine = create_async_engine(async_url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            session = async_sessionmaker(bind=conn, expire_on_commit=False)()
            doc = make_document()
            session.add(doc)
            await session.flush()

            loaded = await session.get(Document, doc.id)
            assert loaded is not None and loaded.status is DocumentStatus.QUEUED

            await session.close()
            await transaction.rollback()
    finally:
        await engine.dispose()
