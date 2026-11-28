from http import HTTPStatus
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbSession, SettingsDep
from app.api.ratelimit import RateLimiter, client_host
from app.core.errors import AppError, ErrorCode
from app.core.security import create_access_token
from app.schemas.auth import LoginRequest, TokenResponse, UserOut
from app.schemas.errors import ErrorResponse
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


@router.get("/me", response_model=UserOut, summary="The logged-in user")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
