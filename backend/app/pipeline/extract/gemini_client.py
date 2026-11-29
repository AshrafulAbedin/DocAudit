"""Google Gemini implementation of `LLMClient` (`LLM_PROVIDER=gemini`).

Uses Gemini's REST `generateContent` endpoint with standard JSON Schema structured outputs
(`responseMimeType: "application/json"` + `responseJsonSchema`), `x-goog-api-key` header
authentication (never in the URL), and stdlib HTTP (`urllib.request`) so it adds zero
runtime dependencies.

Errors map into the same `LLMError` hierarchy as `ClaudeClient`, so worker delayed retries
for 429/timeout/5xx and permanent failure handling work identically.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings, get_settings
from app.pipeline.extract.llm_client import (
    LLMClient,
    LLMConfigError,
    LLMOutputError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnavailableError,
    LLMUsage,
    check_schema,
)

logger = logging.getLogger(__name__)

_REFUSAL_REASONS = frozenset(
    {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}
)
_MAX_BACKOFF_S = 10.0

HttpPost = Callable[[str, dict[str, Any], dict[str, str], float], tuple[dict[str, Any], str | None]]


def _validate_base_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise LLMConfigError("GEMINI_BASE_URL must be a valid http(s) URL")
    return url.strip().rstrip("/")


def _retry_after(headers: Any) -> float | None:
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def _default_post(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
) -> tuple[dict[str, Any], str | None]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(  # noqa: S310 (scheme validated to http/https)
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310
            raw = response.read().decode("utf-8")
            request_id = response.headers.get("x-request-id") or response.headers.get(
                "x-goog-request-id"
            )
    except urllib.error.HTTPError as exc:
        request_id = exc.headers.get("x-request-id") if exc.headers else None
        if exc.code == 429:
            raise LLMRateLimitError(
                "The Gemini API rate limit was hit",
                retry_after_s=_retry_after(exc.headers),
                request_id=request_id,
            ) from None
        if exc.code in {401, 403, 404}:
            raise LLMConfigError(
                f"Gemini API rejected the credentials or model (HTTP {exc.code})",
                request_id=request_id,
            ) from None
        if exc.code >= 500:
            raise LLMUnavailableError(
                f"Gemini API unavailable (HTTP {exc.code})", request_id=request_id
            ) from None
        raise LLMRequestError(
            f"Gemini API rejected the request (HTTP {exc.code})", request_id=request_id
        ) from None
    except TimeoutError:
        raise LLMTimeoutError("The Gemini request timed out") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise LLMTimeoutError("The Gemini request timed out") from None
        raise LLMUnavailableError("Could not reach the Gemini API") from None
    except OSError:
        raise LLMUnavailableError("Could not reach the Gemini API") from None

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise LLMOutputError("Gemini returned invalid JSON", request_id=request_id) from None
    if not isinstance(parsed, dict):
        raise LLMOutputError("Gemini response is not a JSON object", request_id=request_id)
    return parsed, request_id


def _usage_from_response(response: dict[str, Any]) -> LLMUsage:
    meta = response.get("usageMetadata")
    if not isinstance(meta, dict):
        return LLMUsage()
    return LLMUsage(
        input_tokens=int(meta.get("promptTokenCount") or 0),
        output_tokens=int(meta.get("candidatesTokenCount") or 0),
        cache_read_input_tokens=int(meta.get("cachedContentTokenCount") or 0),
    )


@dataclass
class GeminiClient(LLMClient):
    api_key: str = field(repr=False)
    model: str = "gemini-2.5-flash"
    base_url: str = "https://generativelanguage.googleapis.com"
    max_output_tokens: int = 16000
    timeout_s: float = 120.0
    max_retries: int = 2
    _post: HttpPost = field(default=_default_post, repr=False)
    _logger: logging.Logger = field(default=logger, repr=False)

    def __post_init__(self) -> None:
        if not self.api_key or not self.api_key.strip():
            raise LLMConfigError("No Gemini API key configured (set GEMINI_API_KEY)")
        self.api_key = self.api_key.strip()
        self.base_url = _validate_base_url(self.base_url)

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, *, post: HttpPost | None = None
    ) -> "GeminiClient":
        settings = settings or get_settings()
        key = settings.gemini_api_key
        if key is None or not key.get_secret_value().strip():
            raise LLMConfigError("No Gemini API key configured (set GEMINI_API_KEY)")
        return cls(
            api_key=key.get_secret_value(),
            model=settings.gemini_model,
            base_url=settings.gemini_base_url,
            max_output_tokens=settings.llm_max_output_tokens,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            _post=post or _default_post,
        )

    def complete_json(self, request: LLMRequest) -> LLMResult:
        check_schema(request.schema)
        started = time.perf_counter()
        response, request_id = self._send_with_retries(request)
        latency_ms = round((time.perf_counter() - started) * 1000, 1)

        usage = _usage_from_response(response)
        model_name = str(response.get("modelVersion") or self.model)
        request_id = request_id or (
            str(response["responseId"]) if response.get("responseId") else None
        )

        prompt_feedback = response.get("promptFeedback")
        if isinstance(prompt_feedback, dict) and prompt_feedback.get("blockReason"):
            reason = str(prompt_feedback["blockReason"])
            self._log(request, model_name, usage, f"blocked:{reason}", request_id, latency_ms)
            raise LLMRefusalError(
                f"Gemini blocked the prompt ({reason})",
                category=reason,
                request_id=request_id,
                usage=usage,
            )

        candidates = response.get("candidates")
        if (
            not isinstance(candidates, list)
            or not candidates
            or not isinstance(candidates[0], dict)
        ):
            self._log(request, model_name, usage, "no_candidates", request_id, latency_ms)
            raise LLMOutputError(
                "Gemini returned no candidates", request_id=request_id, usage=usage
            )

        candidate = candidates[0]
        finish_reason = str(candidate.get("finishReason") or "UNKNOWN")
        self._log(request, model_name, usage, finish_reason, request_id, latency_ms)

        if finish_reason in _REFUSAL_REASONS:
            raise LLMRefusalError(
                f"Gemini declined the request ({finish_reason})",
                category=finish_reason,
                request_id=request_id,
                usage=usage,
            )
        if finish_reason == "MAX_TOKENS":
            raise LLMTruncatedError(
                "The reply hit the output token limit", request_id=request_id, usage=usage
            )

        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise LLMOutputError(
                "Gemini reply has no content parts", request_id=request_id, usage=usage
            )
        # Skip thinking parts (thought=True) if the model emits reasoning blocks.
        text = "".join(
            p["text"]
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("text"), str) and not p.get("thought")
        )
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
            model=model_name,
            usage=usage,
            stop_reason=finish_reason,
            request_id=request_id,
            latency_ms=latency_ms,
        )

    def _send_with_retries(self, request: LLMRequest) -> tuple[dict[str, Any], str | None]:
        model_path = urllib.parse.quote(self.model, safe="")
        url = f"{self.base_url}/v1beta/models/{model_path}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": [{"role": "user", "parts": [{"text": request.user}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": request.max_output_tokens or self.max_output_tokens,
                "responseMimeType": "application/json",
                "responseJsonSchema": dict(request.schema),
            },
        }
        headers = {"x-goog-api-key": self.api_key}
        for attempt in range(self.max_retries + 1):
            try:
                return self._post(url, payload, headers, self.timeout_s)
            except (LLMRateLimitError, LLMTimeoutError, LLMUnavailableError) as exc:
                if attempt >= self.max_retries:
                    raise
                delay = (
                    exc.retry_after_s
                    if isinstance(exc, LLMRateLimitError) and exc.retry_after_s is not None
                    else float(2**attempt)
                )
                time.sleep(min(delay, _MAX_BACKOFF_S))
        raise LLMUnavailableError("Gemini request failed")  # pragma: no cover

    def _log(
        self,
        request: LLMRequest,
        model: str,
        usage: LLMUsage,
        stop_reason: str,
        request_id: str | None,
        latency_ms: float,
    ) -> None:
        # IDs and counts only (AGENTS.md rule 8): never log prompt, document text, or key.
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
