"""Live progress over Server-Sent Events."""

import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import DocumentStatus, FileType
from app.db.models import Document, ProcessingEvent
from app.services.document_views import stream_progress

pytestmark = pytest.mark.integration


def parse(stream: str) -> list[tuple[str, dict[str, object], str | None]]:
    """(event, data, id) per SSE message; comments (keep-alives) skipped."""
    messages = []
    for block in stream.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith(":")
        )
        if fields:
            messages.append((fields["event"], json.loads(fields["data"]), fields.get("id")))
    return messages


async def add(db: AsyncSession, status: DocumentStatus, events: int = 2) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        original_filename="a.pdf",
        storage_key=f"x/{uuid.uuid4().hex}",
        sha256="0" * 64,
        mime_type="application/pdf",
        file_type=FileType.PDF,
        size_bytes=1,
        status=status,
        page_count=4,
        pages_done=1,
    )
    db.add(doc)
    for i in range(events):
        db.add(ProcessingEvent(document_id=doc.id, stage="ocr", message=f"step {i}"))
    await db.commit()
    return doc


async def test_finished_document_streams_history_then_done(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    doc = await add(async_db, DocumentStatus.COMPLETED)

    response = await db_client.get(f"/api/v1/documents/{doc.id}/events/stream")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    messages = parse(response.text)
    assert [m[0] for m in messages] == ["processing", "processing", "status", "done"]
    assert [m[1]["message"] for m in messages[:2]] == ["step 0", "step 1"]
    assert messages[2][1]["status"] == "completed"
    assert messages[0][2] is not None  # ids, for Last-Event-ID


async def test_reconnect_continues_after_last_event_id(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    doc = await add(async_db, DocumentStatus.FAILED, events=3)
    first = parse((await db_client.get(f"/api/v1/documents/{doc.id}/events/stream")).text)
    second_id = first[1][2]

    resumed = await db_client.get(
        f"/api/v1/documents/{doc.id}/events/stream", headers={"Last-Event-ID": str(second_id)}
    )

    messages = parse(resumed.text)
    assert [m[1].get("message") for m in messages if m[0] == "processing"] == ["step 2"]


async def test_unknown_document_is_404_before_streaming(db_client: AsyncClient) -> None:
    response = await db_client.get(f"/api/v1/documents/{uuid.uuid4()}/events/stream")
    assert response.status_code == 404


async def test_progress_while_processing_until_done(async_db: AsyncSession) -> None:
    doc = await add(async_db, DocumentStatus.OCR, events=1)
    stream = stream_progress(async_db, doc.id, poll_seconds=0.01, max_seconds=5)

    first = [await anext(stream), await anext(stream)]  # the event, then the status
    assert [m[0] for m in parse("".join(first))] == ["processing", "status"]

    doc.pages_done = 4
    doc.status = DocumentStatus.NEEDS_REVIEW
    async_db.add(ProcessingEvent(document_id=doc.id, stage="pipeline", message="done"))
    await async_db.commit()
    rest = parse("".join([chunk async for chunk in stream]))

    assert [m[0] for m in rest] == ["processing", "status", "done"]
    assert rest[1][1] == {
        "status": "needs_review",
        "pages_done": 4,
        "page_count": 4,
        "error_code": None,
    }


async def test_stream_stops_after_the_time_limit(async_db: AsyncSession) -> None:
    doc = await add(async_db, DocumentStatus.INGESTING, events=0)
    chunks = [
        c async for c in stream_progress(async_db, doc.id, poll_seconds=0.01, max_seconds=0.05)
    ]
    assert [m[0] for m in parse("".join(chunks))] == ["status"]  # no "done": still busy
