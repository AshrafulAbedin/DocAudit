"""GeminiClient against mocked HTTP (zero network, zero cost)."""

import json
from typing import Any

import pytest

from app.core.config import Settings
from app.pipeline.extract.gemini_client import GeminiClient
from app.pipeline.extract.llm_client import (
    LLMConfigError,
    LLMOutputError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequest,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUsage,
    get_llm_client,
)
from app.pipeline.extract.schema import INVOICE_SCHEMA

SIMPLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"total": {"type": ["string", "null"]}},
    "required": ["total"],
    "additionalProperties": False,
}


def make_request(schema: dict[str, Any] = SIMPLE_SCHEMA) -> LLMRequest:
    return LLMRequest(
        system="Extract invoice fields strictly.",
        user="<document><page n='1'>Total: 150,000.00</page></document>",
        schema=schema,
        purpose="extract_invoice_v1",
    )


def gemini_ok(
    data: dict[str, Any],
    *,
    finish_reason: str = "STOP",
    model_version: str = "gemini-2.5-flash",
    response_id: str = "resp-123",
    parts: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], str | None]:
    return (
        {
            "modelVersion": model_version,
            "responseId": response_id,
            "candidates": [
                {
                    "finishReason": finish_reason,
                    "content": {"parts": parts or [{"text": json.dumps(data)}]},
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 320,
                "candidatesTokenCount": 85,
                "cachedContentTokenCount": 100,
            },
        },
        "req-hdr-1",
    )


def test_gemini_client_sends_structured_schema_and_parses_result() -> None:
    seen: list[tuple[str, dict[str, Any], dict[str, str], float]] = []

    def fake_post(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> tuple[dict[str, Any], str | None]:
        seen.append((url, payload, headers, timeout_s))
        return gemini_ok({"total": "150,000.00"})

    client = GeminiClient(
        api_key="test-gemini-secret",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/",
        max_output_tokens=8000,
        timeout_s=60.0,
        max_retries=0,
        _post=fake_post,
    )

    result = client.complete_json(make_request())

    assert len(seen) == 1
    url, payload, headers, timeout = seen[0]
    assert (
        url
        == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    )
    assert "test-gemini-secret" not in url  # key goes in header only, never URL
    assert headers == {"x-goog-api-key": "test-gemini-secret"}
    assert timeout == 60.0
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert payload["generationConfig"]["responseJsonSchema"] == SIMPLE_SCHEMA
    assert payload["generationConfig"]["temperature"] == 0
    assert payload["generationConfig"]["maxOutputTokens"] == 8000
    assert result.data == {"total": "150,000.00"}
    assert result.model == "gemini-2.5-flash"
    assert result.usage == LLMUsage(input_tokens=320, output_tokens=85, cache_read_input_tokens=100)
    assert result.stop_reason == "STOP"
    assert result.request_id == "req-hdr-1"
    assert "test-gemini-secret" not in repr(client)


def test_gemini_client_accepts_full_invoice_schema_and_skips_thought_parts() -> None:
    reply = {"total": "1150.00"}
    parts = [
        {"thought": True, "text": "thinking about numbers..."},
        {"text": json.dumps(reply)},
    ]
    client = GeminiClient(
        api_key="k",
        max_retries=0,
        _post=lambda *_: gemini_ok(reply, parts=parts),
    )

    result = client.complete_json(make_request(schema=INVOICE_SCHEMA))

    assert result.data == reply


def test_gemini_client_retries_transient_rate_limit_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.pipeline.extract.gemini_client.time.sleep", lambda _: None)
    attempts = 0

    def flaky(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> tuple[dict[str, Any], str | None]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise LLMRateLimitError("rate limited", retry_after_s=0.1)
        return gemini_ok({"total": "50.00"})

    client = GeminiClient(api_key="k", max_retries=2, _post=flaky)

    result = client.complete_json(make_request())

    assert attempts == 2
    assert result.data == {"total": "50.00"}


def test_gemini_client_raises_after_exhausting_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.pipeline.extract.gemini_client.time.sleep", lambda _: None)
    attempts = 0

    def always_timeout(*_: Any) -> tuple[dict[str, Any], str | None]:
        nonlocal attempts
        attempts += 1
        raise LLMTimeoutError("timed out")

    client = GeminiClient(api_key="k", max_retries=2, _post=always_timeout)

    with pytest.raises(LLMTimeoutError):
        client.complete_json(make_request())
    assert attempts == 3


def test_gemini_client_maps_safety_refusal_truncation_and_bad_json() -> None:
    refused = GeminiClient(
        api_key="k",
        max_retries=0,
        _post=lambda *_: ({"promptFeedback": {"blockReason": "SAFETY"}}, None),
    )
    with pytest.raises(LLMRefusalError) as refusal_exc:
        refused.complete_json(make_request())
    assert refusal_exc.value.category == "SAFETY"

    truncated = GeminiClient(
        api_key="k",
        max_retries=0,
        _post=lambda *_: gemini_ok({"total": "1"}, finish_reason="MAX_TOKENS"),
    )
    with pytest.raises(LLMTruncatedError):
        truncated.complete_json(make_request())

    bad_json = GeminiClient(
        api_key="k",
        max_retries=0,
        _post=lambda *_: gemini_ok({}, parts=[{"text": "not json"}]),
    )
    with pytest.raises(LLMOutputError):
        bad_json.complete_json(make_request())


def test_gemini_from_settings_requires_api_key_and_selects_in_factory() -> None:
    with pytest.raises(LLMConfigError, match="GEMINI_API_KEY"):
        GeminiClient.from_settings(Settings(_env_file=None, llm_provider="gemini"))

    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="AIza-test",  # type: ignore[arg-type]
        gemini_model="gemini-2.5-flash-lite",
    )
    client = get_llm_client(settings)
    assert isinstance(client, GeminiClient)
    assert client.model == "gemini-2.5-flash-lite"
