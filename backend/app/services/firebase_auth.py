"""Firebase Authentication: verify a Firebase ID token and find (or create) the DocAudit user.

The browser signs in with Firebase (Google, or email and password) and posts the ID token
to `POST /auth/firebase`. It is checked the way Firebase documents for third-party JWT
libraries: RS256 signature against Google's published `securetoken` keys (cached),
audience = our project ID, issuer `https://securetoken.google.com/<project>`, not expired,
issued and authenticated in the past, a subject (the Firebase uid). No service account or
Admin SDK is needed, so the API holds no Firebase secret.

Identity is the email, and only a **verified** email counts: an unverified password
account could otherwise claim anyone's address. Roles stay in DocAudit's own users table.
"""

import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final

import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.db.enums import UserRole
from app.db.models import User

logger = logging.getLogger(__name__)

FIREBASE_CERTS_URL: Final = (
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
)
CLOCK_SKEW_S: Final = 30


class InvalidFirebaseToken(Exception):
    """Not a valid, current Firebase ID token for this project."""


class EmailNotVerified(Exception):
    """A real token, but the account's email address is not confirmed yet."""


@dataclass(frozen=True)
class FirebaseIdentity:
    email: str
    uid: str
    provider: str  # "google.com", "password", ...


@lru_cache(maxsize=1)
def _jwks_client() -> jwt.PyJWKClient:
    # The keys rotate; PyJWKClient refetches when it meets an unknown key id.
    return jwt.PyJWKClient(FIREBASE_CERTS_URL, cache_keys=True, lifespan=3600, timeout=10)


def verify_id_token(token: str, project_id: str) -> FirebaseIdentity:
    """Blocking (may fetch the public keys): call it in a worker thread."""
    try:
        signing_key = _jwks_client().get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=project_id,
            issuer=f"https://securetoken.google.com/{project_id}",
            options={"require": ["exp", "iat", "iss", "aud", "sub", "auth_time"]},
            leeway=CLOCK_SKEW_S,
        )
    except (jwt.PyJWTError, ValueError) as exc:
        raise InvalidFirebaseToken(str(exc)) from exc

    now = time.time() + CLOCK_SKEW_S
    if not str(claims.get("sub") or "").strip():
        raise InvalidFirebaseToken("no subject")
    if not isinstance(claims.get("auth_time"), int | float) or claims["auth_time"] > now:
        raise InvalidFirebaseToken("authenticated in the future")
    email = str(claims.get("email") or "").strip()
    if "@" not in email:
        raise InvalidFirebaseToken("the account has no email address")
    if claims.get("email_verified") is not True:
        raise EmailNotVerified(email)
    provider = str((claims.get("firebase") or {}).get("sign_in_provider") or "unknown")
    return FirebaseIdentity(email=email, uid=str(claims["sub"]), provider=provider)


def domain_allowed(email: str, allowed: list[str]) -> bool:
    return not allowed or email.rsplit("@", 1)[1].casefold() in allowed


async def user_for(
    db: AsyncSession, identity: FirebaseIdentity, new_user_role: UserRole | None
) -> User | None:
    """The active user with this email; a new one with `new_user_role` if that is set and
    there is none; otherwise None. A disabled account is never revived."""
    user = await db.scalar(select(User).where(User.email == identity.email))
    if user is not None:
        return user if user.is_active else None
    if new_user_role is None:
        return None
    # The stored password is random and unknown: password login stays closed until an
    # admin sets one. Firebase is the way in.
    user = User(
        id=uuid.uuid4(),
        email=identity.email,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        role=new_user_role,
    )
    db.add(user)
    await db.commit()
    logger.info(
        "user created from Firebase sign-in",
        extra={"user_id": str(user.id), "provider": identity.provider},
    )
    return user
