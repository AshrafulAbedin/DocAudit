"""Passwords (Argon2id) and access tokens (JWT, HS256).

A token carries the user id (`sub`), the role at login and an expiry. The API still loads
the user on every request (deps.py), so a deactivated user or a changed role takes effect
immediately rather than when the token expires.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings
from app.db.enums import UserRole

ALGORITHM: Final = "HS256"
TOKEN_TYPE: Final = "access"  # noqa: S105 (a claim value, not a secret)
MIN_PASSWORD_LENGTH: Final = 10

_hasher = PasswordHasher()  # argon2id, library defaults (RFC 9106 low-memory profile)
# Verified when the email is unknown, so a login takes as long either way (no user probing).
_DUMMY_HASH: Final = _hasher.hash("docaudit-dummy-password")


class InvalidTokenError(Exception):
    """Missing, malformed, expired or tampered token. The message is safe to return."""


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Passwords need at least {MIN_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True, slots=True)
class AccessToken:
    token: str
    expires_in: int  # seconds


def create_access_token(user_id: uuid.UUID, role: UserRole, settings: Settings) -> AccessToken:
    now = datetime.now(UTC)
    lifetime = timedelta(minutes=settings.access_token_minutes)
    claims = {
        "sub": str(user_id),
        "role": role.value,
        "type": TOKEN_TYPE,
        "iat": now,
        "exp": now + lifetime,
    }
    token = jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)
    return AccessToken(token, int(lifetime.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> uuid.UUID:
    """The user id in a valid token. Raises InvalidTokenError."""
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],  # never trust the token's own "alg"
            options={"require": ["sub", "exp", "iat", "type"]},
        )
    except jwt.ExpiredSignatureError:
        raise InvalidTokenError("The session has expired; log in again") from None
    except jwt.PyJWTError:
        raise InvalidTokenError("Invalid access token") from None
    if claims.get("type") != TOKEN_TYPE:
        raise InvalidTokenError("Invalid access token")
    try:
        return uuid.UUID(str(claims["sub"]))
    except ValueError:
        raise InvalidTokenError("Invalid access token") from None
