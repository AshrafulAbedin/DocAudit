"""Search API (keyword / semantic / hybrid) and search indexing in the pipeline."""

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from app.db.enums import DocumentStatus, FileType, PageMethod
from app.db.models import Chunk, Document, Page, ProcessingEvent
from app.pipeline.search.embeddings import EmbeddingUnavailableError, chunk_text
from app.services import processing
from app.services.storage import LocalStorage
from tests.fakes import FakeEmbedder
from tests.integration.test_extraction import add, run
from tests.pdf_factory import INVOICE_TEXT

pytestmark = pytest.mark.integration
API = "/api/v1/search"

PAPER = "ACME Supplies Ltd\nInvoice No: P-1\nA4 Paper (box) 10 24.50 245.00\nTotal Due: 245.00"
CONSULTING = "Globex Advisory\nInvoice No: C-9\nConsulting services, March\nTotal Due: 900.00"


async def add_indexed(db: AsyncSession, text: str, name: str) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        original_filename=name,
        storage_key=f"x/{uuid.uuid4().hex}",
        sha256=uuid.uuid4().hex * 2,
        mime_type="application/pdf",
        file_type=FileType.PDF,
        size_bytes=1,
        status=DocumentStatus.COMPLETED,
        page_count=1,
        pages_done=1,
    )
    page = Page(document_id=doc.id, page_no=1, text=text, method=PageMethod.TEXT_LAYER)
    db.add_all([doc, page])
    await db.flush()
    embedder = FakeEmbedder()
    for i, piece in enumerate(chunk_text(text), start=1):
        db.add(
            Chunk(
                document_id=doc.id,
                page_id=page.id,
                page_no=1,
                chunk_no=i,
                content=piece,
                embedding=embedder.embed([piece])[0],
            )
        )
    await db.commit()
    return doc


async def test_keyword_search_with_highlights(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    paper = await add_indexed(async_db, PAPER, "paper.pdf")
    await add_indexed(async_db, CONSULTING, "consulting.pdf")

    response = await db_client.get(API, params={"q": "paper", "mode": "keyword"})

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "keyword"
    (hit,) = body["hits"]
    assert hit["document_id"] == str(paper.id) and hit["original_filename"] == "paper.pdf"
    assert hit["page_no"] == 1 and hit["sources"] == ["keyword"]
    assert [hit["snippet"][a:b] for a, b in hit["highlights"]] == ["Paper"]


async def test_keyword_search_stems_and_supports_phrases(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    await add_indexed(async_db, PAPER, "paper.pdf")
    stems = (await db_client.get(API, params={"q": "papers", "mode": "keyword"})).json()
    assert len(stems["hits"]) == 1  # "papers" finds "Paper"
    phrase = (await db_client.get(API, params={"q": '"total due"', "mode": "keyword"})).json()
    assert len(phrase["hits"]) == 1
    excluded = (await db_client.get(API, params={"q": "paper -acme", "mode": "keyword"})).json()
    assert excluded["hits"] == []


async def test_semantic_search(db_client: AsyncClient, async_db: AsyncSession) -> None:
    await add_indexed(async_db, PAPER, "paper.pdf")
    consulting = await add_indexed(async_db, CONSULTING, "consulting.pdf")

    body = (await db_client.get(API, params={"q": "consulting march", "mode": "semantic"})).json()

    assert body["mode"] == "semantic" and body["semantic_available"] is True
    assert body["hits"][0]["document_id"] == str(consulting.id)
    assert body["hits"][0]["sources"] == ["semantic"]
    assert 0 < body["hits"][0]["score"] <= 1


async def test_hybrid_fuses_both(db_client: AsyncClient, async_db: AsyncSession) -> None:
    paper = await add_indexed(async_db, PAPER, "paper.pdf")
    await add_indexed(async_db, CONSULTING, "consulting.pdf")

    body = (await db_client.get(API, params={"q": "paper box"})).json()  # hybrid by default

    assert body["mode"] == "hybrid"
    top = body["hits"][0]
    assert top["document_id"] == str(paper.id)
    assert top["sources"] == ["keyword", "semantic"]
    assert top["highlights"]  # the keyword snippet is kept


async def test_without_semantic_search_hybrid_falls_back_to_keyword(
    tmp_path: Path, async_db: AsyncSession
) -> None:
    from httpx import ASGITransport

    from app.api.deps import get_current_user
    from app.core.config import Settings
    from app.db.session import get_db
    from app.main import create_app
    from tests.conftest import RecordingQueue, make_user

    settings = Settings(
        _env_file=None,
        app_env="test",
        storage_dir=tmp_path,
        semantic_search_enabled=False,
        rate_limit_enabled=False,
    )
    app = create_app(settings, queue=RecordingQueue())
    user = await make_user(async_db)

    async def override_get_db():  # type: ignore[no-untyped-def]
        yield async_db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user
    await add_indexed(async_db, PAPER, "paper.pdf")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        hybrid = (await client.get(API, params={"q": "paper"})).json()
        semantic = (await client.get(API, params={"q": "paper", "mode": "semantic"})).json()
    assert (hybrid["mode"], hybrid["semantic_available"], len(hybrid["hits"])) == (
        "keyword",
        False,
        1,
    )
    assert semantic["hits"] == [] and semantic["semantic_available"] is False


async def test_query_validation(db_client: AsyncClient) -> None:
    assert (await db_client.get(API, params={"q": "x"})).status_code == 422
    assert (await db_client.get(API, params={"q": "ok", "mode": "fuzzy"})).status_code == 422


# --- indexing in the pipeline ----------------------------------------------------------------


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


def chunks_of(factory: sessionmaker[Session], doc_id: uuid.UUID) -> list[Chunk]:
    with factory() as session:
        return list(session.scalars(select(Chunk).where(Chunk.document_id == doc_id)))


def messages(factory: sessionmaker[Session], doc_id: uuid.UUID) -> list[str]:
    with factory() as session:
        return list(
            session.scalars(
                select(ProcessingEvent.message).where(ProcessingEvent.document_id == doc_id)
            )
        )


def test_processing_indexes_the_pages(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_embedder: FakeEmbedder
) -> None:
    doc_id = add(db_sessionmaker, storage)
    run(db_sessionmaker, storage, doc_id)

    (chunk,) = chunks_of(db_sessionmaker, doc_id)
    assert chunk.page_no == 1 and chunk.invoice_id is not None
    assert chunk.content == " ".join(INVOICE_TEXT.split())
    assert len(chunk.embedding) == 384
    assert fake_embedder.calls == 1


class BrokenEmbedder:
    def embed(self, texts: object) -> list[list[float]]:
        raise EmbeddingUnavailableError("offline")


@pytest.mark.parametrize("embedder", [None, BrokenEmbedder()], ids=["disabled", "unavailable"])
def test_documents_complete_without_semantic_index(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
    embedder: object,
) -> None:
    monkeypatch.setattr(processing, "default_embedder", lambda: embedder)
    doc_id = add(db_sessionmaker, storage)

    assert run(db_sessionmaker, storage, doc_id) is processing.Outcome.COMPLETED
    assert chunks_of(db_sessionmaker, doc_id) == []
    assert "semantic index skipped" in messages(db_sessionmaker, doc_id)
    with db_sessionmaker() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None and doc.status is DocumentStatus.COMPLETED
