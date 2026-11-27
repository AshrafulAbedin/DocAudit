"""Test doubles shared by several test modules."""

import copy
from decimal import Decimal
from typing import Any

from app.pipeline.extract.llm_client import (
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResult,
    LLMUsage,
    check_schema,
)
from app.pipeline.ocr.preprocess import Gray
from app.pipeline.ocr.tesseract import OcrOutput


class FakeLLM(LLMClient):
    """Stands in for Claude (AGENTS.md rule 3): returns queued JSON replies, or raises
    queued `LLMError`s, in order; records every request for assertions. Enforces the same
    schema contract as the real client, so a bad schema fails here too."""

    def __init__(self, *replies: dict[str, Any] | LLMError) -> None:
        self.replies: list[dict[str, Any] | LLMError] = list(replies)
        self.default: dict[str, Any] | None = None  # returned once the queue is empty
        self.requests: list[LLMRequest] = []

    def complete_json(self, request: LLMRequest) -> LLMResult:
        check_schema(request.schema)
        self.requests.append(request)
        reply = self.replies.pop(0) if self.replies else self.default
        if reply is None:
            raise AssertionError(f"FakeLLM: no reply queued for {request.purpose!r}")
        if isinstance(reply, LLMError):
            raise reply
        return LLMResult(
            data=copy.deepcopy(reply),
            model="fake-llm",
            usage=LLMUsage(input_tokens=len(request.user) // 4, output_tokens=len(str(reply)) // 4),
            stop_reason="end_turn",
            request_id=f"fake-{len(self.requests)}",
        )


class FakeOcr:
    """Stands in for Tesseract: returns queued outputs (or raises queued errors) in order,
    then `default`. Real Tesseract is covered in tests/unit/test_tesseract.py and the
    end-to-end tests that use the `tesseract` fixture."""

    def __init__(self) -> None:
        self.queue: list[OcrOutput | Exception] = []
        self.default = OcrOutput("Scanned invoice INV-0007 Total 99.00", Decimal("91.50"), 6)
        self.calls = 0

    def recognize(self, image: Gray) -> OcrOutput:
        self.calls += 1
        result = self.queue.pop(0) if self.queue else self.default
        if isinstance(result, Exception):
            raise result
        return result

    def detect_rotation(self, image: Gray) -> int:
        return 0
