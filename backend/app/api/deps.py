"""Shared FastAPI dependencies. Settings, storage and queue live on `app.state` (create_app),
so tests can build an app with their own settings without touching globals."""

from collections.abc import Callable, Coroutine
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.security import InvalidTokenError, decode_access_token
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.services import users as users_service
from app.services.documents import DocumentQueue
from app.services.storage import LocalStorage


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_storage(request: Request) -> LocalStorage:
    storage: LocalStorage = request.app.state.storage
    return storage


def get_queue(request: Request) -> DocumentQueue:
    queue: DocumentQueue = request.app.state.queue
    return queue


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
StorageDep = Annotated[LocalStorage, Depends(get_storage)]
DbSession = Annotated[AsyncSession, Depends(get_db)]
QueueDep = Annotated[DocumentQueue, Depends(get_queue)]


# --- auth --------------------------------------------------------------------------------
#
# Every endpoint except /healthz, /readyz and the login routes needs a valid bearer token.
# The user is re-read on each request: deactivation or a role change applies at once.

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /api/v1/auth/login")


async def get_current_user(
    db: DbSession,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Log in to use the API")
    try:
        user_id = decode_access_token(credentials.credentials, settings)
    except InvalidTokenError as exc:
        raise _unauthorized(str(exc)) from None
    user = await users_service.get_active(db, user_id)
    if user is None:
        raise _unauthorized("The account no longer exists or is disabled")
    return user


def _unauthorized(message: str) -> AppError:
    return AppError(
        ErrorCode.UNAUTHORIZED,
        message,
        status_code=HTTPStatus.UNAUTHORIZED,
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_role(role: UserRole) -> Callable[..., Coroutine[Any, Any, User]]:
    async def check(user: Annotated[User, Depends(get_current_user)]) -> User:
        if not users_service.has_role(user.role, role):
            raise AppError(
                ErrorCode.FORBIDDEN,
                f"This needs the {role.value} role",
                status_code=HTTPStatus.FORBIDDEN,
                details={"required_role": role.value, "your_role": user.role.value},
            )
        return user

    return check


CurrentUser = Annotated[User, Depends(get_current_user)]
Reviewer = Annotated[User, Depends(require_role(UserRole.REVIEWER))]
Admin = Annotated[User, Depends(require_role(UserRole.ADMIN))]
