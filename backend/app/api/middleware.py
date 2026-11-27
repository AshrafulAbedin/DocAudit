"""ASGI middleware."""

from http import HTTPStatus

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import ErrorCode, error_response

_TOO_LARGE_MESSAGE = "Request body is too large"


class RequestBodyTooLarge(HTTPException):
    """An HTTPException, so FastAPI's body parsing re-raises it as-is and the regular
    exception handler renders it with the error envelope."""

    def __init__(self) -> None:
        super().__init__(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, _TOO_LARGE_MESSAGE)


class BodySizeLimitMiddleware:
    """Reject request bodies larger than `max_bytes` with 413, before they fill the disk.

    - Declared `Content-Length` too big: rejected immediately, the app never runs.
    - No/false `Content-Length` (chunked): bytes are counted while streaming and the request
      is aborted as soon as the limit is crossed.

    (Used instead of FastAPI's `max_body_size`, which answers with a plain-text 413 that
    bypasses our error envelope.)
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > self.max_bytes:
            await self._reject(scope, receive, send)
            return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise RequestBodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except Exception as exc:
            # Normally the exception handler already answered; this catches the case where
            # the error escaped it (e.g. wrapped in an ExceptionGroup by a task group).
            if response_started or not _contains_too_large(exc):
                raise
            await self._reject(scope, receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = error_response(
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            ErrorCode.REQUEST_TOO_LARGE,
            _TOO_LARGE_MESSAGE,
            {"max_bytes": self.max_bytes},
        )
        await response(scope, receive, send)


def _contains_too_large(exc: BaseException) -> bool:
    if isinstance(exc, RequestBodyTooLarge):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_contains_too_large(inner) for inner in exc.exceptions)
    return False
