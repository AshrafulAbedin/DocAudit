from http import HTTPStatus
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbSession, SettingsDep
from app.api.ratelimit import RateLimiter, client_host
from app.core.errors import AppError, ErrorCode
from app.core.security import create_access_token
from app.schemas.auth import (
    AuthConfig,
    FirebaseLoginRequest,
    FirebaseWebConfig,
    LoginRequest,
    TokenResponse,
    UserOut,
)
from app.schemas.errors import ErrorResponse
from app.services import firebase_auth
from app.services import users as users_service

router = APIRouter(prefix="/auth", tags=["auth"])

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "INVALID_CREDENTIALS"},
    429: {"model": ErrorResponse, "description": "RATE_LIMITED"},
}


async def _login(
    request: Request, db: DbSession, settings: SettingsDep, email: str, password: str
) -> TokenResponse:
    limiter: RateLimiter = request.app.state.rate_limiter
    limiter.check_login(email, client_host(request.scope))
    user = await users_service.authenticate(db, email, password)
    if user is None:
        raise AppError(
            ErrorCode.INVALID_CREDENTIALS,
            "Wrong email or password",  # never says which one
            status_code=HTTPStatus.UNAUTHORIZED,
        )
    token = create_access_token(user.id, user.role, settings)
    return TokenResponse(
        access_token=token.token, expires_in=token.expires_in, user=UserOut.model_validate(user)
    )


@router.post("/login", response_model=TokenResponse, responses=_ERRORS, summary="Log in")
async def login(
    body: LoginRequest, request: Request, db: DbSession, settings: SettingsDep
) -> TokenResponse:
    """Returns a bearer token for `Authorization: Bearer <token>`."""
    return await _login(request, db, settings, body.email, body.password)


@router.post(
    "/token",
    response_model=TokenResponse,
    responses=_ERRORS,
    summary="Log in (OAuth2 form, for the API docs' Authorize button)",
    include_in_schema=False,
)
async def token(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    request: Request,
    db: DbSession,
    settings: SettingsDep,
) -> TokenResponse:
    return await _login(request, db, settings, form.username, form.password)


@router.get("/config", response_model=AuthConfig, summary="Sign-in options")
async def auth_config(settings: SettingsDep) -> AuthConfig:
    """Public: the Firebase web config when Firebase sign-in is on (all public values)."""
    if not settings.firebase_enabled:
        return AuthConfig(firebase=None)
    project_id = settings.firebase_project_id or ""
    return AuthConfig(
        firebase=FirebaseWebConfig(
            api_key=settings.firebase_api_key or "",
            auth_domain=settings.firebase_auth_domain or f"{project_id}.firebaseapp.com",
            project_id=project_id,
            app_id=settings.firebase_app_id,
        )
    )


_FIREBASE_ERRORS: dict[int | str, dict[str, Any]] = {
    **_ERRORS,
    403: {
        "model": ErrorResponse,
        "description": "EMAIL_NOT_VERIFIED, or FORBIDDEN (no DocAudit account / domain)",
    },
    404: {"model": ErrorResponse, "description": "NOT_FOUND (Firebase sign-in not configured)"},
}


@router.post(
    "/firebase",
    response_model=TokenResponse,
    responses=_FIREBASE_ERRORS,
    summary="Log in with Firebase",
)
async def firebase_login(
    body: FirebaseLoginRequest, request: Request, db: DbSession, settings: SettingsDep
) -> TokenResponse:
    """Exchanges a Firebase ID token for a DocAudit bearer token (same as /login)."""
    project_id = settings.firebase_project_id
    if not settings.firebase_enabled or not project_id:
        raise AppError(
            ErrorCode.NOT_FOUND, "Firebase sign-in is not set up", status_code=HTTPStatus.NOT_FOUND
        )
    limiter: RateLimiter = request.app.state.rate_limiter
    limiter.check_login("firebase", client_host(request.scope))
    try:
        identity = await anyio.to_thread.run_sync(
            firebase_auth.verify_id_token, body.id_token, project_id
        )
    except firebase_auth.EmailNotVerified:
        raise AppError(
            ErrorCode.EMAIL_NOT_VERIFIED,
            "Confirm your email address first: open the link we sent you, then sign in again.",
            status_code=HTTPStatus.FORBIDDEN,
        ) from None
    except firebase_auth.InvalidFirebaseToken:
        raise AppError(
            ErrorCode.INVALID_CREDENTIALS,
            "Sign-in failed; try again",
            status_code=HTTPStatus.UNAUTHORIZED,
        ) from None
    if not firebase_auth.domain_allowed(identity.email, settings.auth_domain_list):
        raise AppError(
            ErrorCode.FORBIDDEN,
            "This email domain can't sign in here",
            status_code=HTTPStatus.FORBIDDEN,
        )
    user = await firebase_auth.user_for(db, identity, settings.auth_new_user_role)
    if user is None:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "No DocAudit account for this email yet. Ask an admin to add you.",
            status_code=HTTPStatus.FORBIDDEN,
        )
    token = create_access_token(user.id, user.role, settings)
    return TokenResponse(
        access_token=token.token, expires_in=token.expires_in, user=UserOut.model_validate(user)
    )


@router.get("/me", response_model=UserOut, summary="The logged-in user")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
