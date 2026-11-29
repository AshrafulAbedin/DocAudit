"""Shared fixtures.

Database fixtures use a real Postgres in a throwaway `<dbname>_test` database. They need the
compose Postgres running (docker compose -f infra/docker-compose.yml up -d); if it isn't
reachable, tests that use them are SKIPPED with a reason (see the `pytest -ra` summary).
Override the target with TEST_DATABASE_URL (sync psycopg URL).
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from psycopg import sql
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.config import Settings
from app.core.security import hash_password
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.main import create_app
from app.pipeline.ocr.tesseract import OcrUnavailableError, TesseractEngine
from app.services import processing
from tests.fakes import FakeEmbedder, FakeLLM, invoice_reply

BACKEND_DIR = Path(__file__).resolve().parents[1]


# --- real LLM calls: opt-in only (AGENTS.md rule 3) ------------------------------------


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-llm",
        action="store_true",
        help="also run tests marked live_llm (real Claude API calls: needs a key, costs money)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--live-llm"):
        return
    skip = pytest.mark.skip(reason="real LLM API call: run with --live-llm")
    for item in items:
        if "live_llm" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_real_llm_calls(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point LLM clients at a closed local port, so a test that forgets FakeLLM fails
    fast instead of calling (and billing) a real API."""
    if request.node.get_closest_marker("live_llm") is None:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
        monkeypatch.setenv("GEMINI_BASE_URL", "http://127.0.0.1:9")


@pytest.fixture(autouse=True)
def fake_embedder(monkeypatch: pytest.MonkeyPatch) -> FakeEmbedder:
    """The pipeline's embedding model in every test (no model download)."""
    embedder = FakeEmbedder()
    monkeypatch.setattr(processing, "default_embedder", lambda: embedder)
    return embedder


@pytest.fixture(autouse=True)
def fake_llm(monkeypatch: pytest.MonkeyPatch) -> FakeLLM:
    """The pipeline's default LLM in every test: answers every call with a correct
    extraction of the shared fixture invoice (tests/pdf_factory.py INVOICE_TEXT). Tests
    queue other replies or errors on it (`fake_llm.replies`)."""
    llm = FakeLLM()
    llm.default = invoice_reply()
    monkeypatch.setattr(processing, "default_llm", lambda: llm)
    return llm


# --- app ---------------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # `_env_file=None`: tests must not depend on a developer's local .env.
    return Settings(
        _env_file=None,
        app_env="test",
        storage_dir=tmp_path / "storage",
        rate_limit_enabled=False,  # tests that check limits turn it on
        jwt_secret="test-secret-that-is-at-least-32-bytes-long",
    )


class RecordingQueue:
    """Stands in for Celery in tests: records what would have been enqueued."""

    def __init__(self) -> None:
        self.enqueued: list[uuid.UUID] = []
        self.cross_verifications: list[uuid.UUID] = []

    def enqueue_processing(self, document_id: uuid.UUID) -> None:
        self.enqueued.append(document_id)

    def enqueue_cross_verification(self, cross_verification_id: uuid.UUID) -> None:
        self.cross_verifications.append(cross_verification_id)


@pytest.fixture
def queue() -> RecordingQueue:
    return RecordingQueue()


@pytest.fixture
def app(settings: Settings, queue: RecordingQueue, fake_embedder: FakeEmbedder) -> FastAPI:
    return create_app(settings, queue=queue, embedder=fake_embedder)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


# --- OCR ---------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def tesseract() -> TesseractEngine:
    """The real Tesseract, found via TESSERACT_CMD (env or .env) or PATH.

    Tests using it are SKIPPED with a reason when it isn't installed. CI installs it
    (apt-get install tesseract-ocr).
    """
    cmd = Settings().tesseract_cmd  # reads .env: the Windows installer doesn't touch PATH
    engine = TesseractEngine(cmd=cmd, languages="eng", timeout_s=60)
    try:
        engine.version()
    except OcrUnavailableError:
        pytest.skip(f"Tesseract not available ({cmd!r}); set TESSERACT_CMD")
    return engine


# --- database ----------------------------------------------------------------------------


def _test_database_url() -> str:
    if url := os.environ.get("TEST_DATABASE_URL"):
        return url
    dev = make_url(Settings(_env_file=None).sync_database_url)
    return dev.set(database=f"{dev.database}_test").render_as_string(hide_password=False)


def make_alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    """Create a fresh, empty test database for this test session."""
    url = make_url(_test_database_url())
    admin_dsn = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    try:
        with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3) as conn:
            name = sql.Identifier(url.database or "")
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
            conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable at {url.host}:{url.port} ({type(exc).__name__})")
    return url.render_as_string(hide_password=False)


@pytest.fixture
def alembic_config(database_url: str) -> Config:
    return make_alembic_config(database_url)


@pytest.fixture(scope="session")
def migrated_engine(database_url: str) -> Iterator[Engine]:
    """Sync engine on a database upgraded to head."""
    command.upgrade(make_alembic_config(database_url), "head")
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(migrated_engine: Engine) -> Iterator[Session]:
    """Sync session in a transaction rolled back after the test.

    With create_savepoint, commit() inside code under test only releases a SAVEPOINT, so
    nothing leaks between tests.
    """
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


@pytest.fixture
def db_sessionmaker(migrated_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """A session factory (like the workers use) whose sessions all share one connection
    inside a transaction that is rolled back after the test."""
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield sessionmaker(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
        finally:
            transaction.rollback()


@pytest.fixture
async def async_db(migrated_engine: Engine) -> AsyncIterator[AsyncSession]:
    """Async session (the API's driver) in a transaction rolled back after the test."""
    engine = create_async_engine(migrated_engine.url.set(drivername="postgresql+asyncpg"))
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            session = AsyncSession(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            try:
                yield session
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()


TEST_PASSWORD = "correct horse battery"


async def make_user(
    db: AsyncSession, role: UserRole = UserRole.ADMIN, email: str | None = None
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email or f"{role.value}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash=hash_password(TEST_PASSWORD),
        role=role,
    )
    db.add(user)
    await db.commit()
    return user


@pytest.fixture
async def api_user(async_db: AsyncSession) -> User:
    """The user `db_client` is logged in as (an admin, stored in the test DB)."""
    return await make_user(async_db, UserRole.ADMIN, "admin@example.com")


@pytest.fixture
async def anon_client(app: FastAPI, async_db: AsyncSession) -> AsyncIterator[AsyncClient]:
    """HTTP client on the test DB with no login: for auth tests."""

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield async_db

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
async def db_client(
    app: FastAPI, anon_client: AsyncClient, api_user: User
) -> AsyncIterator[AsyncClient]:
    """HTTP client whose requests use `async_db` (so tests can inspect the rows), logged in
    as `api_user`. Override `app.dependency_overrides[get_current_user]` for other roles."""
    app.dependency_overrides[get_current_user] = lambda: api_user
    yield anon_client
