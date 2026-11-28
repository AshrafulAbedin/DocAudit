"""Login, tokens, roles, rate limits, CORS and security headers."""

import io
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.api.deps import get_current_user
from app.core.config import Settings
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.main import create_app
from tests.conftest import TEST_PASSWORD, RecordingQueue, make_user
from tests.pdf_factory import INVOICE_TEXT, make_pdf

pytestmark = pytest.mark.integration


async def login(client: AsyncClient, email: str, password: str = TEST_PASSWORD) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- passwords -----------------------------------------------------------------------------


def test_password_hashing() -> None:
    hashed = hash_password("a long enough password")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "a long enough password")
    assert not verify_password(hashed, "wrong password!!")
    assert not verify_password(None, "anything at all")
    assert not verify_password("not-a-hash", "anything at all")
    with pytest.raises(ValueError, match="at least"):
        hash_password("short")


# --- login ---------------------------------------------------------------------------------


async def test_login_and_me(anon_client: AsyncClient, async_db: AsyncSession) -> None:
    user = await make_user(async_db, UserRole.REVIEWER, "Rev@Example.com")

    response = await anon_client.post(
        "/api/v1/auth/login", json={"email": "rev@example.com", "password": TEST_PASSWORD}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert body["user"] == {"id": str(user.id), "email": "Rev@Example.com", "role": "reviewer"}
    me = await anon_client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200 and me.json()["id"] == str(user.id)  # email is case-insensitive


@pytest.mark.parametrize("email", ["admin@example.com", "nobody@example.com"])
async def test_wrong_credentials_say_nothing_about_which(
    anon_client: AsyncClient, async_db: AsyncSession, email: str
) -> None:
    await make_user(async_db, UserRole.ADMIN, "admin@example.com")
    response = await anon_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "wrong password!!"}
    )
    assert response.status_code == 401
    assert response.json()["error"] == {
        "code": "INVALID_CREDENTIALS",
        "message": "Wrong email or password",
        "details": {},
    }


async def test_disabled_user_cannot_log_in_or_use_a_token(
    anon_client: AsyncClient, async_db: AsyncSession
) -> None:
    user = await make_user(async_db, UserRole.ADMIN, "gone@example.com")
    token = await login(anon_client, "gone@example.com")
    user.is_active = False
    await async_db.commit()

    again = await anon_client.post(
        "/api/v1/auth/login", json={"email": "gone@example.com", "password": TEST_PASSWORD}
    )
    assert again.status_code == 401
    me = await anon_client.get("/api/v1/auth/me", headers=bearer(token))
    assert me.status_code == 401  # takes effect at once, not at token expiry


async def test_oauth2_form_login_for_the_docs(
    anon_client: AsyncClient, async_db: AsyncSession
) -> None:
    await make_user(async_db, UserRole.VIEWER, "v@example.com")
    response = await anon_client.post(
        "/api/v1/auth/token", data={"username": "v@example.com", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200


# --- tokens --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer",
        "Bearer not-a-jwt",
        "Basic dXNlcjpwYXNz",
    ],
)
async def test_requests_without_a_valid_token_are_401(
    anon_client: AsyncClient, header: str | None
) -> None:
    headers = {"Authorization": header} if header else {}
    response = await anon_client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
    assert response.headers["www-authenticate"] == "Bearer"


async def test_expired_tampered_and_foreign_tokens(
    anon_client: AsyncClient, async_db: AsyncSession, settings: Settings
) -> None:
    user = await make_user(async_db)
    secret = settings.jwt_secret.get_secret_value()
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
        },
        secret,
        algorithm="HS256",
    )
    other_secret = jwt.encode(
        {"sub": str(user.id), "type": "access", "iat": now, "exp": now + timedelta(hours=1)},
        "someone-elses-secret-key-1234567890",
        algorithm="HS256",
    )
    unsigned = jwt.encode(
        {"sub": str(user.id), "type": "access", "iat": now, "exp": now + timedelta(hours=1)},
        None,
        algorithm="none",
    )
    wrong_type = jwt.encode(
        {"sub": str(user.id), "type": "refresh", "iat": now, "exp": now + timedelta(hours=1)},
        secret,
        algorithm="HS256",
    )
    for token, message in [
        (expired, "The session has expired; log in again"),
        (other_secret, "Invalid access token"),
        (unsigned, "Invalid access token"),
        (wrong_type, "Invalid access token"),
    ]:
        response = await anon_client.get("/api/v1/auth/me", headers=bearer(token))
        assert response.status_code == 401, token
        assert response.json()["error"]["message"] == message


async def test_token_of_a_deleted_user(anon_client: AsyncClient, settings: Settings) -> None:
    token = create_access_token(uuid.uuid4(), UserRole.ADMIN, settings).token
    response = await anon_client.get("/api/v1/auth/me", headers=bearer(token))
    assert response.status_code == 401


# --- roles ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "status"),
    [(UserRole.VIEWER, 403), (UserRole.REVIEWER, 202), (UserRole.ADMIN, 202)],
)
async def test_upload_needs_the_reviewer_role(
    anon_client: AsyncClient, async_db: AsyncSession, role: UserRole, status: int
) -> None:
    user = await make_user(async_db, role)
    token = await login(anon_client, user.email)

    response = await anon_client.post(
        "/api/v1/documents",
        files=[("files", ("a.pdf", make_pdf([INVOICE_TEXT]), "application/pdf"))],
        headers=bearer(token),
    )

    assert response.status_code == status, response.text
    if status == 403:
        assert response.json()["error"]["details"] == {
            "required_role": "reviewer",
            "your_role": "viewer",
        }
    else:
        batch_id = response.json()["batch_id"]
        assert batch_id is not None


async def test_upload_without_login_is_401(anon_client: AsyncClient) -> None:
    response = await anon_client.post(
        "/api/v1/documents", files=[("files", ("a.pdf", b"%PDF-1.4", "application/pdf"))]
    )
    assert response.status_code == 401


# --- rate limits ---------------------------------------------------------------------------


async def limited_client(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession, **limits: str
) -> tuple[FastAPI, AsyncClient]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        storage_dir=tmp_path_factory.mktemp("storage"),
        rate_limit_enabled=True,
        jwt_secret="test-secret-that-is-at-least-32-bytes-long",
        **limits,  # type: ignore[arg-type]
    )
    app = create_app(settings, queue=RecordingQueue())

    async def override_get_db():  # type: ignore[no-untyped-def]
        yield async_db

    app.dependency_overrides[get_db] = override_get_db
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return app, client


async def test_login_attempts_are_limited_per_email(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    await make_user(async_db, UserRole.ADMIN, "target@example.com")
    _, client = await limited_client(
        tmp_path_factory, async_db, rate_limit_login="3/minute", rate_limit_default="1000/minute"
    )
    async with client:
        codes = []
        for _ in range(4):
            response = await client.post(
                "/api/v1/auth/login",
                json={"email": "target@example.com", "password": "wrong password!!"},
            )
            codes.append(response.status_code)
        assert codes == [401, 401, 401, 429]
        assert response.json()["error"]["code"] == "RATE_LIMITED"
        assert int(response.headers["retry-after"]) >= 1
        # Even the right password waits now: the attempts are counted per account.
        blocked = await client.post(
            "/api/v1/auth/login",
            json={"email": "target@example.com", "password": TEST_PASSWORD},
        )
        assert blocked.status_code == 429


async def test_requests_are_limited_per_user_not_per_proxy_ip(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    a = await make_user(async_db, UserRole.VIEWER, "a@example.com")
    b = await make_user(async_db, UserRole.VIEWER, "b@example.com")
    app, client = await limited_client(
        tmp_path_factory, async_db, rate_limit_default="3/minute", rate_limit_login="100/minute"
    )
    settings = app.state.settings
    token_a = create_access_token(a.id, a.role, settings).token
    token_b = create_access_token(b.id, b.role, settings).token
    async with client:
        statuses_a = [
            (await client.get("/api/v1/auth/me", headers=bearer(token_a))).status_code
            for _ in range(4)
        ]
        status_b = (await client.get("/api/v1/auth/me", headers=bearer(token_b))).status_code
        health = (await client.get("/healthz")).status_code
    assert statuses_a == [200, 200, 200, 429]
    assert status_b == 200  # same IP (the web proxy), separate budget
    assert health == 200  # health checks are never limited


# --- headers -------------------------------------------------------------------------------


async def test_security_headers(db_client: AsyncClient) -> None:
    response = await db_client.get("/api/v1/auth/me")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"


async def test_cors_allows_the_web_app_origin_only(client: AsyncClient) -> None:
    allowed = await client.options(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = await client.options(
        "/api/v1/auth/login",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in other.headers


# --- CLI -----------------------------------------------------------------------------------


def test_cli_creates_a_user(
    db_sessionmaker: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("a very good password\n"))
    code = cli.main(
        ["create-user", "--email", "boss@example.com", "--role", "admin", "--password-stdin"],
        factory=db_sessionmaker,
    )
    assert code == 0
    with db_sessionmaker() as session:
        user = session.scalars(select(User).where(User.email == "boss@example.com")).one()
    assert user.role is UserRole.ADMIN
    assert verify_password(user.password_hash, "a very good password")

    monkeypatch.setattr("sys.stdin", io.StringIO("a very good password\n"))
    again = cli.main(
        ["create-user", "--email", "BOSS@example.com", "--password-stdin"], factory=db_sessionmaker
    )
    assert again == 1  # duplicate email, case-insensitive


def test_cli_rejects_a_short_password(
    db_sessionmaker: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert (
        cli.main(
            ["create-user", "--email", "x@example.com", "--password-stdin"], factory=db_sessionmaker
        )
        == 1
    )


def test_role_dependency_override_is_available() -> None:
    assert callable(get_current_user)
