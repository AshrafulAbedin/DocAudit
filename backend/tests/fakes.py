"""Test doubles shared by several test modules."""

import copy
import hashlib
import math
import re
from collections.abc import Sequence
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


def _field(value: str | None, quote: str | None = None, page: int = 1) -> dict[str, Any]:
    if value is None:
        return {"value": None, "confidence": 0.0, "evidence": None}
    return {"value": value, "confidence": 0.95, "evidence": {"page": page, "quote": quote or value}}


def invoice_reply(**overrides: Any) -> dict[str, Any]:
    """A correct extraction of tests/pdf_factory.py INVOICE_TEXT (page 1): every quote is a
    line of that text, so the evidence check passes and the totals add up."""
    reply: dict[str, Any] = {
        "invoice_number": _field("INV-2026-0042", "Invoice No: INV-2026-0042"),
        "invoice_date": _field("2026-11-01", "Invoice Date: 2026-11-01"),
        "supplier_name": _field("ACME Supplies Ltd"),
        "customer_name": _field(None),
        "subtotal": _field("1,000.00", "Subtotal: 1,000.00"),
        "tax": _field("150.00", "VAT 15%: 150.00"),
        "discount": _field(None),
        "shipping": _field(None),
        "total": _field("1,150.00", "Total Due: 1,150.00 USD"),
        "currency": _field("USD", "Total Due: 1,150.00 USD"),
        "line_items": [],
        "warnings": [],
    }
    reply.update(overrides)
    return reply


class FakeEmbedder:
    """Stands in for the embedding model: a hashed bag of words (384 dimensions,
    normalized), so texts sharing words are close. Deterministic, no download."""

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        vectors = []
        for text in texts:
            vector = [0.0] * 384
            for word in re.findall(r"\w+", text.lower()):
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 384] += 1.0  # noqa: S324
            norm = math.sqrt(sum(x * x for x in vector)) or 1.0
            vectors.append([x / norm for x in vector])
        return vectors
