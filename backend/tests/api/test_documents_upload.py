"""POST /api/v1/documents against a real (test) database."""

import hashlib
import io
import re
import uuid
import zipfile
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.enums import DocumentStatus, EventLevel
from app.db.models import Document, ProcessingEvent
from app.services.storage import LocalStorage
from tests.conftest import RecordingQueue

pytestmark = pytest.mark.integration

URL = "/api/v1/documents"

PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\ntrailer\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
CSV = b"invoice,date,total\nINV-1,2024-01-02,10.00\nINV-2,2024-01-03,20.50\n"
TEXT = b"Just a plain text note.\nIt is not a PDF, whatever its name says.\n"


def xlsx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


def files(*items: tuple[str, bytes]) -> list[tuple[str, tuple[str, bytes, str]]]:
    # The client-sent content type is deliberately wrong: the server must ignore it.
    return [("files", (name, data, "application/octet-stream")) for name, data in items]


def storage_of(app: FastAPI) -> LocalStorage:
    storage: LocalStorage = app.state.storage
    return storage


def stored_files(app: FastAPI) -> list[Any]:
    root = storage_of(app).root
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


async def count(db: AsyncSession, model: type[Document] | type[ProcessingEvent]) -> int:
    return (await db.scalar(select(func.count()).select_from(model))) or 0


async def test_upload_multiple_files(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    response = await db_client.post(
        URL,
        files=files(
            ("a.pdf", PDF), ("scan.png", PNG), ("ledger.csv", CSV), ("b.xlsx", xlsx_bytes())
        ),
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["rejected"] == []
    by_name = {d["original_filename"]: d for d in body["documents"]}
    assert {name: d["file_type"] for name, d in by_name.items()} == {
        "a.pdf": "pdf",
        "scan.png": "image",
        "ledger.csv": "csv",
        "b.xlsx": "xlsx",
    }
    assert by_name["scan.png"]["mime_type"] == "image/png"
    assert all(d["status"] == "queued" and d["duplicate_of"] is None for d in body["documents"])

    pdf_row = await async_db.get(Document, by_name["a.pdf"]["id"])
    assert pdf_row is not None
    assert pdf_row.status is DocumentStatus.QUEUED
    assert pdf_row.sha256 == hashlib.sha256(PDF).hexdigest()
    assert pdf_row.size_bytes == len(PDF)
    # A UUID key, never the user's filename. (Not `"a.pdf" not in key`: a random hex name
    # ending in "a" made that fail about one run in 16.)
    assert re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32}\.pdf", pdf_row.storage_key)
    with storage_of(app).open(pdf_row.storage_key) as f:
        assert f.read() == PDF

    assert await count(async_db, Document) == 4
    assert await count(async_db, ProcessingEvent) == 4  # one `upload` event per document
    assert len(stored_files(app)) == 4


async def test_text_renamed_to_pdf_is_rejected(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    response = await db_client.post(URL, files=files(("notes.pdf", TEXT)))

    assert response.status_code == 415
    error = response.json()["error"]
    assert error["code"] == "UNSUPPORTED_TYPE"
    assert error["details"]["rejected"][0]["filename"] == "notes.pdf"
    assert await count(async_db, Document) == 0
    assert stored_files(app) == []


async def test_mixed_batch_accepts_good_and_reports_bad(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    response = await db_client.post(
        URL, files=files(("good.pdf", PDF), ("notes.pdf", TEXT), ("empty.csv", b""))
    )

    assert response.status_code == 202
    body = response.json()
    assert [d["original_filename"] for d in body["documents"]] == ["good.pdf"]
    assert {(r["filename"], r["code"]) for r in body["rejected"]} == {
        ("notes.pdf", "UNSUPPORTED_TYPE"),
        ("empty.csv", "EMPTY_FILE"),
    }
    assert await count(async_db, Document) == 1
    assert len(stored_files(app)) == 1


async def test_empty_file(db_client: AsyncClient) -> None:
    response = await db_client.post(URL, files=files(("empty.pdf", b"")))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "EMPTY_FILE"


async def test_different_rejection_reasons_give_generic_code(db_client: AsyncClient) -> None:
    response = await db_client.post(URL, files=files(("a.pdf", TEXT), ("b.pdf", b"")))

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "UPLOAD_REJECTED"
    assert len(error["details"]["rejected"]) == 2


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """Small limits so the limit tests stay fast (applies to every test in this module)."""
    return settings.model_copy(update={"max_upload_mb": 1, "max_files_per_upload": 4})


async def test_file_over_size_limit(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    too_big = PDF + b"0" * (1024 * 1024)

    response = await db_client.post(URL, files=files(("big.pdf", too_big)))

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert await count(async_db, Document) == 0
    assert stored_files(app) == []


async def test_too_many_files(db_client: AsyncClient) -> None:
    response = await db_client.post(URL, files=files(*[(f"{i}.pdf", PDF) for i in range(5)]))

    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "TOO_MANY_FILES"
    assert error["details"] == {"max_files": 4, "received": 5}


async def test_duplicate_upload_points_to_first_document(db_client: AsyncClient) -> None:
    first = (await db_client.post(URL, files=files(("a.pdf", PDF)))).json()["documents"][0]

    second = await db_client.post(URL, files=files(("copy.pdf", PDF), ("copy2.pdf", PDF)))

    docs = second.json()["documents"]
    assert [d["duplicate_of"] for d in docs] == [first["id"], first["id"]]


async def test_duplicates_within_one_batch(db_client: AsyncClient) -> None:
    response = await db_client.post(URL, files=files(("a.pdf", PDF), ("a-again.pdf", PDF)))

    first, second = response.json()["documents"]
    assert first["duplicate_of"] is None
    assert second["duplicate_of"] == first["id"]


async def test_hostile_filename_is_sanitized(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    response = await db_client.post(URL, files=files(("../../etc/passwd.pdf", PDF)))

    doc = response.json()["documents"][0]
    assert doc["original_filename"] == "passwd.pdf"
    row = await async_db.get(Document, doc["id"])
    assert row is not None and "passwd" not in row.storage_key


async def test_missing_files_field(db_client: AsyncClient) -> None:
    response = await db_client.post(URL, data={"something": "else"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"]["errors"][0]["loc"] == ["body", "files"]


async def test_db_failure_removes_stored_files(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_commit() -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(async_db, "commit", broken_commit)
    # Starlette re-raises unhandled errors after sending the 500; let the client see the 500.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(URL, files=files(("a.pdf", PDF), ("b.csv", CSV)))

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert stored_files(app) == []


# --- hand-off to the workers -------------------------------------------------------------


async def test_accepted_documents_are_enqueued(
    db_client: AsyncClient, queue: RecordingQueue
) -> None:
    response = await db_client.post(
        URL, files=files(("a.pdf", PDF), ("bad.pdf", TEXT), ("b.csv", CSV))
    )

    accepted_ids = [uuid.UUID(d["id"]) for d in response.json()["documents"]]
    assert len(accepted_ids) == 2
    assert queue.enqueued == accepted_ids  # rejected files are never enqueued


async def test_enqueue_happens_after_commit(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enqueue before commit and a fast worker finds no row (BUILD_GUIDE §5, first trap)."""
    order: list[str] = []
    real_commit = async_db.commit

    async def tracking_commit() -> None:
        order.append("commit")
        await real_commit()

    class OrderQueue:
        def enqueue_processing(self, document_id: uuid.UUID) -> None:
            order.append("enqueue")

    monkeypatch.setattr(async_db, "commit", tracking_commit)
    app.state.queue = OrderQueue()

    await db_client.post(URL, files=files(("a.pdf", PDF)))

    assert order == ["commit", "enqueue"]


async def test_broker_down_keeps_upload_and_records_warning(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    class DownQueue:
        def enqueue_processing(self, document_id: uuid.UUID) -> None:
            raise ConnectionError("redis unreachable")

    app.state.queue = DownQueue()

    response = await db_client.post(URL, files=files(("a.pdf", PDF)))

    assert response.status_code == 202  # the file is safely stored and recorded
    doc_id = response.json()["documents"][0]["id"]
    doc = await async_db.get(Document, doc_id)
    assert doc is not None and doc.status is DocumentStatus.QUEUED
    levels = (
        await async_db.scalars(
            select(ProcessingEvent.level).where(ProcessingEvent.document_id == doc.id)
        )
    ).all()
    assert EventLevel.WARN in levels
