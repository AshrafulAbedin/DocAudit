"""The error envelope for framework-level errors (no database needed)."""

from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient

from app.core.config import Settings


async def test_unknown_route_uses_envelope(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nope")

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "NOT_FOUND", "message": "Not Found", "details": {}}
    }


async def test_wrong_method_uses_envelope(client: AsyncClient) -> None:
    response = await client.delete("/api/v1/documents")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"max_request_mb": 1})


async def test_request_over_body_limit_is_rejected_before_parsing(client: AsyncClient) -> None:
    body = b"%PDF-1.7\n" + b"0" * (1024 * 1024 + 1)

    response = await client.post(
        "/api/v1/documents", files=[("files", ("big.pdf", body, "application/pdf"))]
    )

    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "REQUEST_TOO_LARGE"
    assert error["details"] == {"max_bytes": 1024 * 1024}


async def test_chunked_body_without_content_length_is_cut_off(client: AsyncClient) -> None:
    """A client can omit Content-Length; the limit must still hold while streaming."""
    boundary = "x-boundary"
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="files"; filename="big.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n%PDF-1.7\n"
    ).encode()
    chunks_sent = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal chunks_sent
        yield head
        for _ in range(64):  # up to 4 MB, but the server should stop reading after ~1 MB
            chunks_sent += 1
            yield b"0" * (64 * 1024)
        yield f"\r\n--{boundary}--\r\n".encode()

    response = await client.post(
        "/api/v1/documents",
        content=body(),
        headers={"content-type": f"multipart/form-data; boundary={boundary}"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert chunks_sent < 64
