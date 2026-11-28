"""Users: authentication (API, async) and creation (CLI, sync)."""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.security import hash_password, needs_rehash, verify_password
from app.db.enums import UserRole
from app.db.models import User

logger = logging.getLogger(__name__)

ROLE_RANK = {UserRole.VIEWER: 0, UserRole.REVIEWER: 1, UserRole.ADMIN: 2}


def has_role(role: UserRole, required: UserRole) -> bool:
    return ROLE_RANK[role] >= ROLE_RANK[required]


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    """The active user with this email and password, else None. Same work either way."""
    user = await db.scalar(select(User).where(User.email == email.strip()))
    ok = verify_password(user.password_hash if user else None, password)
    if user is None or not ok or not user.is_active:
        logger.info("login failed", extra={"user_id": str(user.id) if user else None})
        return None
    if needs_rehash(user.password_hash):  # hashing parameters were raised since
        user.password_hash = hash_password(password)
        await db.commit()
    return user


async def get_active(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    user = await db.get(User, user_id)
    return user if user is not None and user.is_active else None


def create_user(session: Session, email: str, password: str, role: UserRole) -> User:
    """Raises ValueError for a short password or an email already in use."""
    email = email.strip()
    if "@" not in email:
        raise ValueError("Not an email address")
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise ValueError("A user with this email already exists")
    user = User(id=uuid.uuid4(), email=email, password_hash=hash_password(password), role=role)
    session.add(user)
    return user
