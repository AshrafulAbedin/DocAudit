"""Tesseract wrapper and `ocr_page`. Tests using the `tesseract` fixture run the real engine
and are skipped (with a reason) where it isn't installed."""

from decimal import Decimal

import cv2
import numpy as np
import pytest

from app.db.enums import PageMethod
from app.pipeline.ingest.result import PageImage
from app.pipeline.ocr.page import ocr_page
from app.pipeline.ocr.tesseract import (
    OcrOutput,
    OcrPageError,
    OcrUnavailableError,
    TesseractEngine,
    output_from_data,
)
from tests.image_factory import text_page, words_found


def page_image(image: np.ndarray, dpi: float | None = 300, page_no: int = 1) -> PageImage:  # type: ignore[type-arg]
    return PageImage(
        page_no=page_no,
        width=image.shape[1],
        height=image.shape[0],
        dpi=dpi,
        pixels=image.tobytes(),
    )


def scan(**kwargs: object) -> np.ndarray:  # type: ignore[type-arg]
    return np.asarray(text_page(**kwargs))  # type: ignore[arg-type]


# --- text reconstruction (no Tesseract needed) -------------------------------------------


def data(*words: tuple[int, int, int, str, float]) -> dict[str, list[object]]:
    """Rows of (block, paragraph, line, text, confidence) in image_to_data's shape."""
    return {
        "block_num": [w[0] for w in words],
        "par_num": [w[1] for w in words],
        "line_num": [w[2] for w in words],
        "text": [w[3] for w in words],
        "conf": [w[4] for w in words],
    }


def test_output_rebuilds_lines_and_paragraphs() -> None:
    output = output_from_data(
        data(
            (1, 0, 0, "", -1),  # block marker row: ignored
            (1, 1, 1, "Invoice", 96),
            (1, 1, 1, "INV-42", 90),
            (1, 1, 2, "Total", 94),
            (1, 1, 2, "1,150.00", 80),
            (2, 1, 1, "Thank", 70),
            (2, 1, 1, "  ", 95),  # whitespace "word": ignored
            (2, 1, 1, "you", 50),
        )
    )

    assert output.text == "Invoice INV-42\nTotal 1,150.00\n\nThank you"
    assert output.word_count == 6
    assert output.confidence == Decimal("80.00")


def test_low_confidence_words_are_kept_not_dropped() -> None:
    """Nothing is guessed or removed: the confidence tells the reviewer how far to trust it."""
    output = output_from_data(data((1, 1, 1, "l,15O.OO", 12)))

    assert output.text == "l,15O.OO"
    assert output.confidence == Decimal("12.00")


def test_no_words_means_no_confidence() -> None:
    assert output_from_data(data((1, 0, 0, "", -1))) == OcrOutput("", None, 0)


def test_multipass_retries_on_low_confidence_and_picks_better_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = TesseractEngine(cmd="tesseract", languages="eng+ben", timeout_s=30)
    calls: list[int] = []

    def fake_run(image: np.ndarray, psm: int) -> OcrOutput:  # type: ignore[type-arg]
        calls.append(psm)
        if psm == 3:
            return OcrOutput("x?", Decimal("35.00"), 1)
        return OcrOutput("চালান নং ১২৩৪ মোট টাকা ৫০০০", Decimal("84.00"), 5)

    monkeypatch.setattr(engine, "_run_pass", fake_run)
    non_blank = scan()

    out = engine.recognize(non_blank)

    assert calls[:2] == [3, 6]
    assert "চালান" in out.text
    assert out.meta["ocr_pass"] == "psm6"


def test_multipass_skips_retries_when_primary_pass_is_confident(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = TesseractEngine(cmd="tesseract", languages="eng+ben", timeout_s=30)
    calls: list[int] = []

    def fake_run(image: np.ndarray, psm: int) -> OcrOutput:  # type: ignore[type-arg]
        calls.append(psm)
        return OcrOutput("Invoice No INV-100 Subtotal 1000 Tax 150 Total 1150", Decimal("92.00"), 9)

    monkeypatch.setattr(engine, "_run_pass", fake_run)

    out = engine.recognize(scan())

    assert calls == [3]
    assert out.meta["ocr_pass"] == "psm3"


def test_multipass_keeps_primary_if_fallback_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = TesseractEngine(cmd="tesseract", languages="eng+ben", timeout_s=30)
    attempts = 0

    def fake_run(image: np.ndarray, psm: int) -> OcrOutput:  # type: ignore[type-arg]
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return OcrOutput("partial text", Decimal("50.00"), 2)
        raise OcrPageError("timeout")

    monkeypatch.setattr(engine, "_run_pass", fake_run)

    out = engine.recognize(scan())

    assert out.text == "partial text"
    assert out.meta["ocr_pass"] == "psm3"


def test_multipass_rejects_noisy_low_confidence_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a fallback hallucinating hundreds of low-confidence garbage tokens must
    not beat a cleaner --psm 3 result."""
    engine = TesseractEngine(cmd="tesseract", languages="eng+ben", timeout_s=30)

    def fake_run(image: np.ndarray, psm: int) -> OcrOutput:  # type: ignore[type-arg]
        if psm == 3:
            return OcrOutput("Invoice INV-42 Total 1150", Decimal("68.00"), 4)
        return OcrOutput(" ".join(["ae"] * 200), Decimal("28.00"), 200)

    monkeypatch.setattr(engine, "_run_pass", fake_run)

    out = engine.recognize(scan())

    assert out.text == "Invoice INV-42 Total 1150"
    assert out.meta["ocr_pass"] == "psm3"


# --- the real engine ---------------------------------------------------------------------


def test_missing_binary_is_reported_as_unavailable() -> None:
    engine = TesseractEngine(cmd="definitely-not-tesseract-xyz", languages="eng", timeout_s=5)

    with pytest.raises(OcrUnavailableError):
        engine.version()
    with pytest.raises(OcrUnavailableError):
        engine.recognize(scan())


def test_missing_language_is_reported_as_unavailable(tesseract: TesseractEngine) -> None:
    engine = TesseractEngine(cmd=tesseract.cmd, languages="zzz", timeout_s=30)

    with pytest.raises(OcrUnavailableError):
        engine.recognize(scan())


def test_missing_languages_are_left_out_when_others_are_installed(
    tesseract: TesseractEngine,
) -> None:
    # "eng+zzz" on a machine with English only: English is used, the page is read.
    engine = TesseractEngine(cmd=tesseract.cmd, languages="eng+zzz", timeout_s=60)

    assert engine.usable_languages() == "eng"


def test_timeout_fails_only_that_page(tesseract: TesseractEngine) -> None:
    engine = TesseractEngine(cmd=tesseract.cmd, languages="eng", timeout_s=0.001)

    with pytest.raises(OcrPageError, match="timeout"):
        engine.recognize(scan(noise=40))


def test_recognize_clean_page(tesseract: TesseractEngine) -> None:
    output = tesseract.recognize(scan())

    assert words_found(output.text) == 1.0
    assert "Invoice No: INV-2026-0042" in output.text.splitlines()
    assert output.confidence is not None and output.confidence > 85


def test_blank_page_gives_empty_text(tesseract: TesseractEngine) -> None:
    output = tesseract.recognize(np.full((1000, 800), 255, np.uint8))

    assert output == OcrOutput("", None, 0)


@pytest.mark.parametrize(
    ("turn", "expected"),
    [
        (None, 0),
        (cv2.ROTATE_90_CLOCKWISE, 270),
        (cv2.ROTATE_180, 180),
        (cv2.ROTATE_90_COUNTERCLOCKWISE, 90),
    ],
)
def test_detect_rotation(tesseract: TesseractEngine, turn: int | None, expected: int) -> None:
    image = scan()
    if turn is not None:
        image = cv2.rotate(image, turn)

    assert tesseract.detect_rotation(image) == expected


def test_detect_rotation_is_zero_when_unsure(tesseract: TesseractEngine) -> None:
    assert tesseract.detect_rotation(np.full((1000, 800), 255, np.uint8)) == 0


@pytest.mark.parametrize(
    "degraded",
    [
        pytest.param({"angle": 4}, id="skewed"),
        pytest.param({"noise": 40, "angle": 2}, id="noisy"),
        pytest.param({"shade": True, "noise": 15}, id="shadow"),
        pytest.param({"shade": True, "noise": 25, "angle": -3}, id="shadow+skew"),
    ],
)
def test_ocr_page_reads_degraded_scans(
    tesseract: TesseractEngine, degraded: dict[str, object]
) -> None:
    """Without preprocessing these score 0-89% of words (and noise takes 20+ s); with it,
    94-100% (see preprocess.py). The bar leaves room for other Tesseract versions."""
    result = ocr_page(page_image(scan(**degraded)), tesseract)

    assert result.method is PageMethod.OCR
    assert words_found(result.text) >= 0.85
    assert result.confidence is not None and result.confidence > 70
    assert result.preprocess["word_count"] >= 15


def test_ocr_page_upscales_low_resolution_scans(tesseract: TesseractEngine) -> None:
    result = ocr_page(page_image(scan(dpi=100, blur=0.6), dpi=100), tesseract)

    assert words_found(result.text) == 1.0
    assert result.preprocess["upscale"] == 3.0
    assert result.preprocess["source_dpi"] == 100


def test_ocr_page_turns_a_sideways_page_upright(tesseract: TesseractEngine) -> None:
    sideways = cv2.rotate(scan(), cv2.ROTATE_90_COUNTERCLOCKWISE)

    result = ocr_page(page_image(sideways), tesseract)

    assert result.preprocess["rotation"] == 90
    assert words_found(result.text) == 1.0
