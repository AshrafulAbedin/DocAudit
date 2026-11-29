"""Local Ollama Vision OCR and HybridOcrEngine (all HTTP calls mocked, zero network)."""

import base64
import io
from decimal import Decimal
from typing import Any

import numpy as np
import pytest
from PIL import Image

from app.core.config import Settings
from app.pipeline.ocr.tesseract import (
    OcrOutput,
    OcrPageError,
    OcrUnavailableError,
    TesseractEngine,
)
from app.pipeline.ocr.vision import (
    GeminiVisionOcrEngine,
    HybridOcrEngine,
    OllamaVisionOcrEngine,
    encode_page_png,
)
from app.services import processing
from tests.image_factory import text_page


def non_blank_gray() -> np.ndarray:  # type: ignore[type-arg]
    return np.asarray(text_page())


class StubEngine:
    def __init__(
        self,
        output: OcrOutput | Exception,
        *,
        rotation: int = 0,
    ) -> None:
        self.output = output
        self.rotation = rotation
        self.calls = 0

    def recognize(self, image: np.ndarray) -> OcrOutput:  # type: ignore[type-arg]
        self.calls += 1
        if isinstance(self.output, Exception):
            raise self.output
        return self.output

    def detect_rotation(self, image: np.ndarray) -> int:  # type: ignore[type-arg]
        return self.rotation


def test_encode_page_png_downscales_oversized_pages() -> None:
    huge = np.full((3200, 2400), 255, np.uint8)
    encoded = encode_page_png(huge, max_side=1200)

    decoded = Image.open(io.BytesIO(base64.b64decode(encoded)))
    assert decoded.format == "PNG"
    assert max(decoded.size) == 1200


def test_ollama_rejects_non_http_urls() -> None:
    with pytest.raises(ValueError, match="http"):
        OllamaVisionOcrEngine(base_url="file:///etc/passwd", model="qwen2.5vl:3b", timeout_s=30)


def test_ollama_vision_transcribes_bengali_and_strips_fences() -> None:
    seen: list[tuple[str, dict[str, Any], float]] = []

    def fake_post(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        seen.append((url, payload, timeout_s))
        return {
            "message": {
                "content": "```text\nচালান নং: ১২৩৪\nমোট: ৫,০০০ টাকা\n```"  # noqa: RUF001
            }
        }

    engine = OllamaVisionOcrEngine(
        base_url="http://127.0.0.1:11434/",
        model="qwen2.5vl:3b",
        timeout_s=45.0,
        rotation_detector=lambda _: 90,
        post=fake_post,
    )

    out = engine.recognize(non_blank_gray())

    assert len(seen) == 1
    url, payload, timeout = seen[0]
    assert url == "http://127.0.0.1:11434/api/chat"
    assert payload["model"] == "qwen2.5vl:3b"
    assert payload["stream"] is False
    assert payload["options"] == {"temperature": 0}
    assert len(payload["messages"][0]["images"]) == 1
    assert timeout == 45.0
    assert out.text == "চালান নং: ১২৩৪\nমোট: ৫,০০০ টাকা"  # noqa: RUF001
    assert out.confidence is None
    assert out.word_count == 6
    assert out.meta == {"ocr_engine": "ollama", "ocr_model": "qwen2.5vl:3b"}
    assert engine.detect_rotation(non_blank_gray()) == 90


def test_ollama_vision_skips_blank_pages() -> None:
    called = False

    def fake_post(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    engine = OllamaVisionOcrEngine(
        base_url="http://127.0.0.1:11434", model="qwen2.5vl:3b", timeout_s=30, post=fake_post
    )

    out = engine.recognize(np.full((400, 400), 255, np.uint8))

    assert not called
    assert out == OcrOutput("", None, 0)


def test_ollama_vision_raises_page_error_on_missing_content() -> None:
    engine = OllamaVisionOcrEngine(
        base_url="http://127.0.0.1:11434",
        model="qwen2.5vl:3b",
        timeout_s=30,
        post=lambda *_: {"unexpected": True},
    )

    with pytest.raises(OcrPageError, match="missing content"):
        engine.recognize(non_blank_gray())


def test_hybrid_keeps_confident_tesseract_without_calling_vision() -> None:
    primary = StubEngine(
        OcrOutput("Invoice No 100 Subtotal 1000 Tax 150 Total 1150 USD OK", Decimal("89.50"), 11),
        rotation=180,
    )
    fallback = StubEngine(OcrOutput("should not be called", None, 4))
    hybrid = HybridOcrEngine(primary, fallback, min_confidence=Decimal("75.0"))

    out = hybrid.recognize(non_blank_gray())

    assert primary.calls == 1
    assert fallback.calls == 0
    assert out.confidence == Decimal("89.50")
    assert hybrid.detect_rotation(non_blank_gray()) == 180


def test_hybrid_falls_back_to_vision_on_low_confidence_bengali_page() -> None:
    primary = StubEngine(
        OcrOutput("garbled ???", Decimal("42.00"), 2, meta={"ocr_engine": "tesseract"})
    )
    fallback = StubEngine(
        OcrOutput(
            "আবুল খায়ের স্টিল\nচালান নং ৫৬৭৮",
            None,
            6,
            meta={"ocr_engine": "ollama", "ocr_model": "qwen2.5vl:3b"},
        )
    )
    hybrid = HybridOcrEngine(primary, fallback, min_confidence=Decimal("75.0"))

    out = hybrid.recognize(non_blank_gray())

    assert primary.calls == 1
    assert fallback.calls == 1
    assert "আবুল খায়ের" in out.text
    assert out.meta["vision_fallback"] == "used"
    assert out.meta["tesseract_confidence"] == 42.0


def test_hybrid_gracefully_keeps_tesseract_when_ollama_is_offline() -> None:
    primary = StubEngine(
        OcrOutput("best effort text", Decimal("55.00"), 3, meta={"ocr_engine": "tesseract"})
    )
    fallback = StubEngine(OcrUnavailableError("ollama unreachable"))
    hybrid = HybridOcrEngine(primary, fallback, min_confidence=Decimal("75.0"))

    out = hybrid.recognize(non_blank_gray())

    assert out.text == "best effort text"
    assert out.confidence == Decimal("55.00")
    assert out.meta["vision_fallback"] == "skipped"


def test_hybrid_does_not_call_vision_on_blank_page() -> None:
    primary = StubEngine(OcrOutput("", None, 0))
    fallback = StubEngine(OcrOutput("invented", None, 1))
    hybrid = HybridOcrEngine(primary, fallback)

    out = hybrid.recognize(np.full((400, 400), 255, np.uint8))

    assert fallback.calls == 0
    assert out == OcrOutput("", None, 0)


@pytest.mark.parametrize(
    ("mode", "gemini_key", "expected_type"),
    [
        ("tesseract", None, TesseractEngine),
        ("hybrid", None, HybridOcrEngine),
        ("hybrid", "AIza-test", HybridOcrEngine),
        ("gemini", "AIza-test", GeminiVisionOcrEngine),
        ("ollama", None, OllamaVisionOcrEngine),
    ],
)
def test_default_ocr_engine_selects_configured_mode(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    gemini_key: str | None,
    expected_type: type[object],
) -> None:
    monkeypatch.setattr(
        processing,
        "get_settings",
        lambda: Settings(_env_file=None, ocr_engine=mode, gemini_api_key=gemini_key),  # type: ignore[arg-type]
    )

    engine = processing.default_ocr_engine()
    assert isinstance(engine, expected_type)
    if mode == "hybrid":
        assert isinstance(engine, HybridOcrEngine)
        assert isinstance(
            engine.fallback, GeminiVisionOcrEngine if gemini_key else OllamaVisionOcrEngine
        )


def test_gemini_vision_ocr_sends_key_in_header_and_transcribes_bengali() -> None:
    seen: list[tuple[str, dict[str, Any], dict[str, str], float]] = []

    def fake_post(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> dict[str, Any]:
        seen.append((url, payload, headers, timeout_s))
        return {
            "candidates": [
                {"content": {"parts": [{"text": "```\nআবুল খায়ের স্টীল মেল্টিং লিঃ\nনং 101733\n```"}]}}
            ]
        }

    engine = GeminiVisionOcrEngine(
        api_key="AIza-secret",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com",
        timeout_s=60.0,
        rotation_detector=lambda _: 270,
        post=fake_post,
    )

    out = engine.recognize(non_blank_gray())

    assert len(seen) == 1
    url, payload, headers, timeout = seen[0]
    assert "AIza-secret" not in url
    assert headers == {"x-goog-api-key": "AIza-secret"}
    assert timeout == 60.0
    parts = payload["contents"][0]["parts"]
    assert parts[1]["inlineData"]["mimeType"] == "image/png"
    assert out.text == "আবুল খায়ের স্টীল মেল্টিং লিঃ\nনং 101733"
    assert out.meta == {"ocr_engine": "gemini", "ocr_model": "gemini-2.5-flash"}
    assert engine.detect_rotation(non_blank_gray()) == 270


def test_gemini_vision_ocr_requires_key_and_skips_blank_pages() -> None:
    unconfigured = GeminiVisionOcrEngine(api_key=None)
    with pytest.raises(OcrUnavailableError, match="GEMINI_API_KEY"):
        unconfigured.recognize(non_blank_gray())

    called = False

    def fake_post(*_: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    engine = GeminiVisionOcrEngine(api_key="AIza-test", post=fake_post)
    out = engine.recognize(np.full((400, 400), 255, np.uint8))

    assert not called
    assert out == OcrOutput("", None, 0)
