"""The one door to the LLM (AGENTS.md rule 3). Everything that asks a model for structured
data goes through `LLMClient.complete_json`; tests use `tests/fakes.py:FakeLLM`.

`ClaudeClient` uses the Anthropic SDK with **structured outputs** (`output_config.format`):
the API constrains the reply to the request's JSON schema, so a normal reply always parses.
The two exceptions are handled explicitly: a refusal and running out of tokens.

Errors are sorted by what the caller can do about them (`LLMError.retryable`):
  retry later   rate limit, timeout, overload / server error, network
  give up       bad configuration (key, permissions, model), bad request, refusal,
                truncated or malformed output
The SDK has already retried transient failures `llm_max_retries` times before any of these
is raised. Messages carry status codes and request ids only, never prompt or document text.
"""

import json
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

import anthropic
import httpx2

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Server-side refusal fallback: on a policy decline the API re-runs the request on a
# fallback model chosen by the API ("default"), inside the same call.
REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


# --- request / result --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str  # instructions: trusted, stable (cached)
    user: str  # the task, with any document text delimited inside it (untrusted)
    schema: Mapping[str, Any]  # JSON schema the reply must match (see `check_schema`)
    purpose: str  # short label for logs and events, e.g. "extract_invoice_v1"
    max_output_tokens: int | None = None  # default: settings.llm_max_output_tokens
    effort: Effort | None = None  # default: the client's (settings.llm_effort)


@dataclass(frozen=True, slots=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def __add__(self, other: "LLMUsage") -> "LLMUsage":
        return LLMUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_input_tokens + other.cache_read_input_tokens,
            self.cache_creation_input_tokens + other.cache_creation_input_tokens,
        )

    def as_meta(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
        }

    @classmethod
    def from_sdk(cls, usage: Any) -> "LLMUsage":
        return cls(
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cache_read_input_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_creation_input_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        )


@dataclass(frozen=True, slots=True)
class LLMResult:
    data: dict[str, Any]  # the parsed JSON reply (matches the request schema)
    model: str  # the model that answered (a fallback model if the first one declined)
    usage: LLMUsage
    stop_reason: str
    request_id: str | None = None
    latency_ms: float = 0.0


# --- errors ------------------------------------------------------------------------------


class LLMError(Exception):
    retryable: ClassVar[bool] = False
    reason: ClassVar[str] = "llm_error"  # short code for event meta / metrics

    def __init__(
        self,
        message: str,
        *,
        request_id: str | None = None,
        usage: LLMUsage | None = None,
    ) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.usage = usage or LLMUsage()  # tokens are billed even when the reply is unusable


class LLMConfigError(LLMError):
    """Missing/invalid API key, no permission, unknown model: fix the configuration."""

    reason = "config"


class LLMRequestError(LLMError):
    """The API rejected the request (a bug on our side, e.g. an unsupported schema)."""

    reason = "bad_request"


class LLMRateLimitError(LLMError):
    retryable = True
    reason = "rate_limited"

    def __init__(self, message: str, *, retry_after_s: float | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after_s = retry_after_s


class LLMTimeoutError(LLMError):
    retryable = True
    reason = "timeout"


class LLMUnavailableError(LLMError):
    """Network failure, overload (529) or server error (5xx)."""

    retryable = True
    reason = "unavailable"


class LLMRefusalError(LLMError):
    reason = "refusal"

    def __init__(self, message: str, *, category: str | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.category = category


class LLMTruncatedError(LLMError):
    """Hit max_tokens: the JSON is incomplete. Retry with a larger budget or less input."""

    reason = "truncated"


class LLMOutputError(LLMError):
    """The reply is not the JSON object the schema asked for."""

    reason = "malformed_output"


# --- interface ---------------------------------------------------------------------------


class LLMClient(ABC):
    @abstractmethod
    def complete_json(self, request: LLMRequest) -> LLMResult:
        """Ask for a JSON object matching `request.schema`. Raises `LLMError`."""


def check_schema(schema: Mapping[str, Any], path: str = "$") -> None:
    """Structured outputs need every object closed (`additionalProperties: false`) and its
    properties listed in `required` (use `"type": ["string", "null"]` for optional values,
    so "absent" is an explicit null rather than a missing key). Fails fast on our own bugs
    instead of at the API."""
    if schema.get("type") == "object" or "properties" in schema:
        if schema.get("additionalProperties") is not False:
            raise ValueError(f"{path}: objects need additionalProperties: false")
        properties = schema.get("properties", {})
        missing = set(properties) - set(schema.get("required", []))
        if missing:
            raise ValueError(f"{path}: properties not in required: {sorted(missing)}")
        for name, sub in properties.items():
            check_schema(sub, f"{path}.{name}")
    if isinstance(schema.get("items"), Mapping):
        check_schema(schema["items"], f"{path}[]")
    for keyword in ("anyOf", "allOf"):
        for i, sub in enumerate(schema.get(keyword, [])):
            check_schema(sub, f"{path}.{keyword}[{i}]")
    for name, sub in schema.get("$defs", {}).items():
        check_schema(sub, f"{path}.$defs.{name}")


# --- Claude ------------------------------------------------------------------------------


@dataclass
class ClaudeClient(LLMClient):
    client: anthropic.Anthropic
    model: str = "claude-opus-5-5"
    effort: Effort = "high"
    max_output_tokens: int = 16000
    refusal_fallback: bool = True
    _logger: logging.Logger = field(default=logger, repr=False)

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, *, http_client: httpx2.Client | None = None
    ) -> "ClaudeClient":
        settings = settings or get_settings()
        key = settings.anthropic_api_key
        try:
            client = anthropic.Anthropic(
                # None: the SDK falls back to ANTHROPIC_API_KEY / an `ant auth login` profile.
                api_key=key.get_secret_value() if key is not None else None,
                timeout=settings.llm_timeout_s,
                max_retries=settings.llm_max_retries,
                http_client=http_client,
            )
        except anthropic.AnthropicError:
            raise LLMConfigError("No Anthropic credentials configured") from None
        return cls(
            client=client,
            model=settings.llm_model,
            effort=settings.llm_effort,
            max_output_tokens=settings.llm_max_output_tokens,
            refusal_fallback=settings.llm_refusal_fallback,
        )

    def complete_json(self, request: LLMRequest) -> LLMResult:
        check_schema(request.schema)
        started = time.perf_counter()
        response = self._send(request)
        latency_ms = round((time.perf_counter() - started) * 1000, 1)

        request_id: str | None = getattr(response, "_request_id", None)
        usage = LLMUsage.from_sdk(response.usage)
        stop_reason = str(response.stop_reason)
        self._log(request, response.model, usage, stop_reason, request_id, latency_ms)

        if stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None)
            raise LLMRefusalError(
                f"The model declined the request (category: {category})",
                category=category,
                request_id=request_id,
                usage=usage,
            )
        if stop_reason == "max_tokens":
            raise LLMTruncatedError(
                "The reply hit the output token limit", request_id=request_id, usage=usage
            )

        text = "".join(block.text for block in response.content if block.type == "text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise LLMOutputError(
                "The reply is not valid JSON", request_id=request_id, usage=usage
            ) from None
        if not isinstance(data, dict):
            raise LLMOutputError(
                "The reply is not a JSON object", request_id=request_id, usage=usage
            )
        return LLMResult(
            data=data,
            model=str(response.model),
            usage=usage,
            stop_reason=stop_reason,
            request_id=request_id,
            latency_ms=latency_ms,
        )

    def _send(self, request: LLMRequest) -> Any:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_output_tokens or self.max_output_tokens,
            # The instructions are identical across calls: cache them (ignored by the API
            # below the model's minimum cacheable size).
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [{"role": "user", "content": request.user}],
            "output_config": {
                "effort": request.effort or self.effort,
                "format": {"type": "json_schema", "schema": dict(request.schema)},
            },
        }
        if self.refusal_fallback:
            params["betas"] = [REFUSAL_FALLBACK_BETA]
            params["fallbacks"] = "default"
        try:
            return self.client.beta.messages.create(**params)
        # Most specific first. Only types, statuses and request ids go into our messages:
        # an API error text could echo request content.
        except anthropic.APITimeoutError:
            raise LLMTimeoutError("The LLM request timed out") from None
        except anthropic.APIConnectionError:
            raise LLMUnavailableError("Could not reach the LLM API") from None
        except anthropic.RateLimitError as exc:
            raise LLMRateLimitError(
                "The LLM API rate limit was hit",
                retry_after_s=_retry_after(exc.response),
                request_id=exc.request_id,
            ) from None
        except (
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as exc:
            raise LLMConfigError(
                f"LLM API rejected the credentials or model (HTTP {exc.status_code})",
                request_id=exc.request_id,
            ) from None
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:  # 500, 529 overloaded, ...
                raise LLMUnavailableError(
                    f"LLM API unavailable (HTTP {exc.status_code})", request_id=exc.request_id
                ) from None
            raise LLMRequestError(
                f"LLM API rejected the request (HTTP {exc.status_code}, {exc.type})",
                request_id=exc.request_id,
            ) from None
        except anthropic.AnthropicError:  # e.g. no credentials could be resolved
            raise LLMConfigError("LLM client is not configured") from None
        except TypeError:
            # The SDK only finds out there are no credentials when it builds the first
            # request ("Could not resolve authentication method"), and raises TypeError.
            raise LLMConfigError("No LLM credentials configured") from None

    def _log(
        self,
        request: LLMRequest,
        model: str,
        usage: LLMUsage,
        stop_reason: str,
        request_id: str | None,
        latency_ms: float,
    ) -> None:
        # Ids and numbers only (rule 8): never the prompt or the reply.
        self._logger.info(
            "llm call",
            extra={
                "purpose": request.purpose,
                "model": model,
                "stop_reason": stop_reason,
                "request_id": request_id,
                "latency_ms": latency_ms,
                **usage.as_meta(),
            },
        )


def _retry_after(response: httpx2.Response | None) -> float | None:
    if response is None:
        return None
    value = response.headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def get_llm_client(settings: Settings | None = None) -> LLMClient:
    """The configured client for the pipeline (tests pass a FakeLLM instead)."""
    settings = settings or get_settings()
    if settings.llm_provider == "rules":
        # Imported here: rules_client imports this module (it implements LLMClient).
        from app.pipeline.extract.rules_client import RulesClient

        return RulesClient()
    if settings.llm_provider == "gemini":
        from app.pipeline.extract.gemini_client import GeminiClient

        return GeminiClient.from_settings(settings)
    return ClaudeClient.from_settings(settings)
