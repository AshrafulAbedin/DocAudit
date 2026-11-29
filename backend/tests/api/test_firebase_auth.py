"""Firebase sign-in: ID token verification and the account rules (POST /auth/firebase)."""

import time
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.main import create_app
from app.services import firebase_auth
from tests.conftest import RecordingQueue, make_user

pytestmark = pytest.mark.integration

PROJECT = "docaudit-test"
FIREBASE = {
    "firebase_project_id": PROJECT,
    "firebase_api_key": "AIza-test-key",
    "firebase_auth_domain": f"{PROJECT}.firebaseapp.com",
    "firebase_app_id": "1:123:web:abc",
}
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def firebase_token(key: rsa.RSAPrivateKey = SIGNING_KEY, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": "firebase-uid-123",
        "auth_time": now - 5,
        "iat": now,
        "exp": now + 600,
        "email": "rev@example.com",
        "email_verified": True,
        "firebase": {"sign_in_provider": "google.com"},
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


@pytest.fixture(autouse=True)
def firebase_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Google's securetoken key set, replaced by our test key (no network in tests)."""
    fake = SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=SIGNING_KEY.public_key())
    )
    monkeypatch.setattr(firebase_auth, "_jwks_client", lambda: fake)


async def client_with(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession, **settings: Any
) -> tuple[FastAPI, AsyncClient]:
    app = create_app(
        Settings(
            _env_file=None,
            app_env="test",
            storage_dir=tmp_path_factory.mktemp("storage"),
            rate_limit_enabled=False,
            jwt_secret="test-secret-that-is-at-least-32-bytes-long",
            **settings,
        ),
        queue=RecordingQueue(),
    )

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield async_db

    app.dependency_overrides[get_db] = override_get_db
    return app, AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def sign_in(client: AsyncClient, token: str) -> Response:
    return await client.post("/api/v1/auth/firebase", json={"id_token": token})


async def test_config_hands_the_browser_the_public_firebase_config(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    _, off = await client_with(tmp_path_factory, async_db)
    _, on = await client_with(tmp_path_factory, async_db, **FIREBASE)
    async with off, on:
        assert (await off.get("/api/v1/auth/config")).json() == {"firebase": None}
        assert (await on.get("/api/v1/auth/config")).json() == {
            "firebase": {
                "api_key": "AIza-test-key",
                "auth_domain": f"{PROJECT}.firebaseapp.com",
                "project_id": PROJECT,
                "app_id": "1:123:web:abc",
            }
        }
        assert (await sign_in(off, firebase_token())).status_code == 404


async def test_an_existing_user_signs_in_and_gets_a_normal_token(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    user = await make_user(async_db, UserRole.REVIEWER, "Rev@Example.com")
    _, client = await client_with(tmp_path_factory, async_db, **FIREBASE)
    async with client:
        response = await sign_in(client, firebase_token(email="rev@example.com"))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["user"] == {"id": str(user.id), "email": "Rev@Example.com", "role": "reviewer"}
        me = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
        )
        assert me.status_code == 200


async def test_an_unverified_email_is_refused_even_for_an_existing_account(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    # A password account at Firebase can name any address; until it is confirmed it must
    # not open the DocAudit account that has that address.
    await make_user(async_db, UserRole.ADMIN, "rev@example.com")
    _, client = await client_with(tmp_path_factory, async_db, **FIREBASE)
    async with client:
        response = await sign_in(
            client,
            firebase_token(email_verified=False, firebase={"sign_in_provider": "password"}),
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


async def test_no_account_is_refused_by_default(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    _, client = await client_with(tmp_path_factory, async_db, **FIREBASE)
    async with client:
        response = await sign_in(client, firebase_token(email="new@example.com"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert await async_db.scalar(select(User).where(User.email == "new@example.com")) is None


async def test_new_users_get_the_configured_role(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    _, client = await client_with(
        tmp_path_factory, async_db, **FIREBASE, auth_new_user_role="viewer"
    )
    async with client:
        response = await sign_in(client, firebase_token(email="new@example.com"))
        assert response.status_code == 200, response.text
        assert response.json()["user"]["role"] == "viewer"
        again = await sign_in(client, firebase_token(email="new@example.com"))
        assert again.json()["user"]["id"] == response.json()["user"]["id"]  # not a second user


@pytest.mark.parametrize(
    ("allowed", "status"),
    [("example.com", 200), ("Example.COM, other.org", 200), ("other.org", 403), ("", 200)],
)
async def test_domain_allowlist(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession, allowed: str, status: int
) -> None:
    await make_user(async_db, UserRole.VIEWER, "rev@example.com")
    _, client = await client_with(
        tmp_path_factory, async_db, **FIREBASE, auth_allowed_domains=allowed
    )
    async with client:
        assert (await sign_in(client, firebase_token())).status_code == status


async def test_a_disabled_account_stays_out(
    tmp_path_factory: pytest.TempPathFactory, async_db: AsyncSession
) -> None:
    user = await make_user(async_db, UserRole.ADMIN, "rev@example.com")
    user.is_active = False
    await async_db.commit()
    _, client = await client_with(
        tmp_path_factory, async_db, **FIREBASE, auth_new_user_role="viewer"
    )
    async with client:
        assert (await sign_in(client, firebase_token())).status_code == 403


NOW = int(time.time())
BAD_TOKENS: list[tuple[str, Callable[[], str]]] = [
    ("another project", lambda: firebase_token(aud="someone-else")),
    ("wrong issuer", lambda: firebase_token(iss="https://securetoken.google.com/someone-else")),
    ("expired", lambda: firebase_token(iat=NOW - 7200, exp=NOW - 3600, auth_time=NOW - 7300)),
    ("signed in the future", lambda: firebase_token(auth_time=NOW + 3600)),
    ("no subject", lambda: firebase_token(sub="")),
    ("no email", lambda: firebase_token(email=None)),
    ("signed by another key", lambda: firebase_token(key=OTHER_KEY)),
    ("not a JWT", lambda: "x" * 40),
]


@pytest.mark.parametrize(("case", "token"), BAD_TOKENS, ids=[c for c, _ in BAD_TOKENS])
async def test_bad_tokens_are_401(
    tmp_path_factory: pytest.TempPathFactory,
    async_db: AsyncSession,
    case: str,
    token: Callable[[], str],
) -> None:
    await make_user(async_db, UserRole.ADMIN, "rev@example.com")
    _, client = await client_with(tmp_path_factory, async_db, **FIREBASE)
    async with client:
        response = await sign_in(client, token())
    assert response.status_code == 401, case
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_blank_settings_mean_unset() -> None:
    settings = Settings(
        _env_file=None, firebase_project_id=" ", firebase_api_key="", auth_new_user_role=""
    )
    assert settings.firebase_project_id is None
    assert settings.auth_new_user_role is None
    assert not settings.firebase_enabled
    domains = Settings(_env_file=None, auth_allowed_domains=" @A.com , b.org ").auth_domain_list
    assert domains == ["a.com", "b.org"]
