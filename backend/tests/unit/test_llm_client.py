"""ClaudeClient against a mock HTTP transport: the real SDK, no network, no cost.

Covers the request we send (structured outputs, effort, caching, refusal fallback, no
sampling parameters) and every way a call can fail (AGENTS.md: LLM timeout/429, malformed
LLM JSON...).
"""

import json
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from app.core.config import Settings
from app.pipeline.extract import llm_client
from app.pipeline.extract.llm_client import (
    REFUSAL_FALLBACK_BETA,
    ClaudeClient,
    LLMClient,
    LLMConfigError,
    LLMOutputError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnavailableError,
    LLMUsage,
    check_schema,
)
from tests.fakes import FakeLLM

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "invoice_number": {"type": ["string", "null"]},
        "total": {"type": ["string", "null"]},
    },
    "required": ["invoice_number", "total"],
    "additionalProperties": False,
}
SECRET_TEXT = "ACME-CONFIDENTIAL Total due 1,150.00 USD"
REQUEST = LLMRequest(
    system="Extract invoice fields. Use null when absent.",
    user=f"<document>{SECRET_TEXT}</document>",
    schema=SCHEMA,
    purpose="test_extract",
)

Handler = Callable[[httpx2.Request], httpx2.Response]


def message(
    text: str = '{"invoice_number": "INV-1", "total": "1150.00"}',
    *,
    stop_reason: str = "end_turn",
    stop_details: dict[str, Any] | None = None,
    model: str = "claude-opus-5-5",
) -> dict[str, Any]:
    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},  # omitted by default
            {"type": "text", "text": text},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "stop_details": stop_details,
        "usage": {
            "input_tokens": 120,
            "output_tokens": 45,
            "cache_read_input_tokens": 30,
            "cache_creation_input_tokens": 0,
        },
    }


def respond(status: int, body: dict[str, Any], **headers: str) -> Handler:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json=body, headers={"request-id": "req_123", **headers})

    return handler


def api_error(status: int, error_type: str) -> Handler:
    return respond(status, {"type": "error", "error": {"type": error_type, "message": "nope"}})


def client_with(handler: Handler, **settings: Any) -> ClaudeClient:
    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    settings = {"llm_max_retries": 0, **settings}  # no retries unless a test asks for them
    config = Settings(_env_file=None, anthropic_api_key="sk-test", **settings)
    return ClaudeClient.from_settings(config, http_client=http)


# --- the request -------------------------------------------------------------------------


def test_request_uses_structured_outputs_effort_caching_and_fallback() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=message(), headers={"request-id": "req_123"})

    client_with(handler).complete_json(REQUEST)

    (request,) = seen
    body = json.loads(request.content)
    assert request.url.path == "/v1/messages"
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 16000
    assert body["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert body["system"] == [
        {"type": "text", "text": REQUEST.system, "cache_control": {"type": "ephemeral"}}
    ]
    assert body["messages"] == [{"role": "user", "content": REQUEST.user}]
    assert body["fallbacks"] == "default"
    assert REFUSAL_FALLBACK_BETA in request.headers["anthropic-beta"]
    # API version 2026-10-21 rejects sampling parameters; we never send them.
    assert not {"temperature", "top_p", "top_k"} & body.keys()


def test_settings_drive_the_request() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=message())

    client = client_with(
        handler, llm_model="claude-sonnet-5-5", llm_effort="medium", llm_refusal_fallback=False
    )
    client.complete_json(
        LLMRequest(system="s", user="u", schema=SCHEMA, purpose="p", max_output_tokens=2000)
    )

    body = seen[0]
    assert (body["model"], body["max_tokens"]) == ("claude-sonnet-5-5", 2000)
    assert body["output_config"]["effort"] == "medium"
    assert "fallbacks" not in body


def test_request_can_lower_the_effort() -> None:
    """Cheap yes/no classifications (segmentation) run at low effort on the same model."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=message())

    client_with(handler).complete_json(
        LLMRequest(system="s", user="u", schema=SCHEMA, purpose="p", effort="low")
    )
    assert seen[0]["output_config"]["effort"] == "low"
    assert seen[0]["model"] == "claude-opus-5-5"


# --- the result --------------------------------------------------------------------------


def test_successful_reply_is_parsed_with_usage() -> None:
    result = client_with(respond(200, message())).complete_json(REQUEST)

    assert result.data == {"invoice_number": "INV-1", "total": "1150.00"}
    assert result.model == "claude-opus-5-5"
    assert result.stop_reason == "end_turn"
    assert result.request_id == "req_123"
    assert result.usage == LLMUsage(120, 45, 30, 0)
    assert result.latency_ms >= 0


def test_fallback_model_is_reported() -> None:
    """If the first model declined and the fallback answered, the result says which."""
    result = client_with(respond(200, message(model="claude-opus-4-8"))).complete_json(REQUEST)

    assert result.model == "claude-opus-4-8"


def test_logs_ids_and_numbers_never_content(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=llm_client.__name__):
        client_with(respond(200, message())).complete_json(REQUEST)

    (record,) = [r for r in caplog.records if r.getMessage() == "llm call"]
    assert record.__dict__["purpose"] == "test_extract"
    assert record.__dict__["input_tokens"] == 120
    dumped = json.dumps({k: str(v) for k, v in record.__dict__.items()})
    assert "ACME-CONFIDENTIAL" not in dumped
    assert "INV-1" not in dumped  # nor the reply


# --- failures ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("handler", "error", "retryable"),
    [
        pytest.param(api_error(429, "rate_limit_error"), LLMRateLimitError, True, id="429"),
        pytest.param(api_error(500, "api_error"), LLMUnavailableError, True, id="500"),
        pytest.param(api_error(529, "overloaded_error"), LLMUnavailableError, True, id="529"),
        pytest.param(api_error(400, "invalid_request_error"), LLMRequestError, False, id="400"),
        pytest.param(api_error(401, "authentication_error"), LLMConfigError, False, id="401"),
        pytest.param(api_error(403, "permission_error"), LLMConfigError, False, id="403"),
        pytest.param(api_error(404, "not_found_error"), LLMConfigError, False, id="404 model"),
    ],
)
def test_http_errors_are_classified(
    handler: Handler, error: type[Exception], retryable: bool
) -> None:
    with pytest.raises(error) as info:
        client_with(handler).complete_json(REQUEST)

    assert info.value.retryable is retryable  # type: ignore[attr-defined]
    assert "nope" not in str(info.value)  # API error text is not passed on


def test_rate_limit_carries_retry_after() -> None:
    handler = respond(
        429,
        {"type": "error", "error": {"type": "rate_limit_error", "message": "x"}},
        **{"retry-after": "7"},
    )

    with pytest.raises(LLMRateLimitError) as info:
        client_with(handler).complete_json(REQUEST)

    assert info.value.retry_after_s == 7
    assert info.value.request_id == "req_123"


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        pytest.param(httpx2.ReadTimeout, LLMTimeoutError, id="timeout"),
        pytest.param(httpx2.ConnectError, LLMUnavailableError, id="network"),
    ],
)
def test_transport_failures_are_retryable(
    exception: type[Exception], error: type[Exception]
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise exception("boom", request=request)  # type: ignore[call-arg]

    with pytest.raises(error) as info:
        client_with(handler).complete_json(REQUEST)

    assert info.value.retryable is True  # type: ignore[attr-defined]


def test_sdk_retries_transient_errors_before_giving_up() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx2.Response(
                529,
                json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}},
                headers={"retry-after-ms": "10"},
            )
        return httpx2.Response(200, json=message())

    result = client_with(handler, llm_max_retries=1).complete_json(REQUEST)

    assert calls == 2
    assert result.data["invoice_number"] == "INV-1"


def test_refusal_is_reported_with_its_category_and_cost() -> None:
    body = message(
        text="",
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "x"},
    )

    with pytest.raises(LLMRefusalError) as info:
        client_with(respond(200, body)).complete_json(REQUEST)

    assert info.value.category == "cyber"
    assert info.value.retryable is False
    assert info.value.usage.output_tokens == 45  # still billed


def test_truncated_reply_is_not_parsed() -> None:
    body = message(text='{"invoice_number": "INV-1", "tot', stop_reason="max_tokens")

    with pytest.raises(LLMTruncatedError):
        client_with(respond(200, body)).complete_json(REQUEST)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("not json at all", id="malformed"),
        pytest.param('["a", "list"]', id="not an object"),
        pytest.param("", id="empty"),
    ],
)
def test_malformed_reply(text: str) -> None:
    with pytest.raises(LLMOutputError):
        client_with(respond(200, message(text=text))).complete_json(REQUEST)


def test_tests_cannot_reach_the_real_api_by_accident() -> None:
    """The autouse guard in conftest points the SDK at a closed port."""
    client = ClaudeClient.from_settings(
        Settings(_env_file=None, anthropic_api_key="sk-test", llm_max_retries=0)
    )

    with pytest.raises(LLMUnavailableError):
        client.complete_json(REQUEST)


# --- schema contract ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("schema", "problem"),
    [
        pytest.param(
            {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
            "additionalProperties",
            id="open object",
        ),
        pytest.param(
            {
                "type": "object",
                "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
                "required": ["a"],
                "additionalProperties": False,
            },
            "not in required",
            id="optional key",
        ),
        pytest.param(
            {
                "type": "object",
                "properties": {
                    "items": {"type": "array", "items": {"type": "object", "properties": {}}}
                },
                "required": ["items"],
                "additionalProperties": False,
            },
            r"\$\.items\[\]",
            id="nested array of open objects",
        ),
    ],
)
def test_check_schema_rejects_what_structured_outputs_cannot_enforce(
    schema: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        check_schema(schema)


def test_check_schema_accepts_a_closed_schema() -> None:
    check_schema(SCHEMA)


# --- the fake ----------------------------------------------------------------------------


def test_fake_llm_follows_the_same_contract() -> None:
    fake = FakeLLM({"invoice_number": "INV-9", "total": None}, LLMRateLimitError("slow down"))
    assert isinstance(fake, LLMClient)

    first = fake.complete_json(REQUEST)
    assert first.data == {"invoice_number": "INV-9", "total": None}
    with pytest.raises(LLMRateLimitError):
        fake.complete_json(REQUEST)
    assert [r.purpose for r in fake.requests] == ["test_extract", "test_extract"]
    with pytest.raises(ValueError):
        fake.complete_json(LLMRequest(system="s", user="u", schema={"type": "object"}, purpose="x"))


def test_missing_credentials_are_a_config_error() -> None:
    """With no key or profile, the SDK only notices when it builds the first request and
    raises TypeError ("Could not resolve authentication method"). That must surface as
    LLMConfigError (-> LLM_FAILED), not as an unexpected bug (INTERNAL_ERROR)."""

    def create(**_: Any) -> None:
        raise TypeError("Could not resolve authentication method.")

    sdk = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    client = ClaudeClient(client=sdk)  # type: ignore[arg-type]
    with pytest.raises(LLMConfigError):
        client.complete_json(REQUEST)
