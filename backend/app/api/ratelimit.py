"""Rate limiting (DESIGN.md §6) with the `limits` library, moving window.

Keys:
  * every request: the user id in a valid bearer token, else the client IP. Not just the IP:
    the web app reaches the API through its own proxy, so every browser would share one.
  * login attempts: the email tried (and, separately, the IP), so one account can't be
    brute-forced from many places and one place can't try many accounts.

`memory://` storage is per process; with several API processes use the Redis URL.
Exceeded → 429 with the error envelope and `Retry-After`.
"""

import math
import time
from typing import Final

from limits import RateLimitItem, parse
from limits.storage import storage_from_string
from limits.strategies import MovingWindowRateLimiter
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode, error_response
from app.core.security import InvalidTokenError, decode_access_token

EXEMPT_PATHS: Final = frozenset({"/healthz", "/readyz", "/docs", "/openapi.json"})
_MESSAGE: Final = "Too many requests; try again later"


class RateLimiter:
    def __init__(self, settings: Settings) -> None:
        self.enabled = settings.rate_limit_enabled
        self.settings = settings
        self._limiter = MovingWindowRateLimiter(
            storage_from_string(settings.rate_limit_storage_uri)
        )
        self.default: RateLimitItem = parse(settings.rate_limit_default)
        self.login: RateLimitItem = parse(settings.rate_limit_login)

    def hit(self, item: RateLimitItem, *key: str) -> float | None:
        """None if allowed, else the seconds until the next request is allowed."""
        if not self.enabled or self._limiter.hit(item, *key):
            return None
        reset = self._limiter.get_window_stats(item, *key).reset_time
        return max(1.0, reset - time.time())

    def check_login(self, email: str, client: str) -> None:
        for key in (f"email:{email.strip().casefold()}", f"ip:{client}"):
            if (wait := self.hit(self.login, "login", key)) is not None:
                raise AppError(
                    ErrorCode.RATE_LIMITED,
                    "Too many login attempts; try again later",
                    status_code=429,
                    headers={"Retry-After": str(math.ceil(wait))},
                )

    def request_key(self, scope: Scope) -> str:
        auth = Headers(scope=scope).get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                return f"user:{decode_access_token(auth[7:].strip(), self.settings)}"
            except InvalidTokenError:
                pass  # counted by IP; the endpoint answers 401
        return f"ip:{client_host(scope)}"


def client_host(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, limiter: RateLimiter) -> None:
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT_PATHS or not self.limiter.enabled:
            await self.app(scope, receive, send)
            return
        wait = self.limiter.hit(self.limiter.default, "api", self.limiter.request_key(scope))
        if wait is None:
            await self.app(scope, receive, send)
            return
        response = error_response(429, ErrorCode.RATE_LIMITED, _MESSAGE)
        response.headers["Retry-After"] = str(math.ceil(wait))
        await response(scope, receive, send)


class SecurityHeadersMiddleware:
    """Headers for an API that serves JSON only (no HTML of its own except /docs)."""

    HEADERS: Final = (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer"),
        (b"cross-origin-resource-policy", b"same-origin"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {name for name, _ in message.get("headers", [])}
                extra = [(n, v) for n, v in self.HEADERS if n not in existing]
                if not scope["path"].startswith(("/docs", "/openapi")):
                    extra.append((b"cache-control", b"no-store"))  # API data: never cached
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, with_headers)
