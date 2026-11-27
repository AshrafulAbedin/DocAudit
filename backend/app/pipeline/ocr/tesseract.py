"""Tesseract OCR behind a small interface (`OcrEngine`), so tests can use a fake engine and
the pipeline never touches pytesseract directly.

Errors:
  * `OcrUnavailableError`: the engine itself is missing/broken. Every page would fail, so
    the caller stops instead of trying 1000 pages.
  * `OcrPageError`: this one page failed (timeout, Tesseract error). The caller records it
    and carries on with the other pages.

Settings measured on synthetic scans: `--psm 3` (automatic layout) beat `--psm 4/6/11`
(single block / column / sparse text: down to 17% of words on a shadowed, skewed page), and
passing `--dpi 300` made the same page *worse* (94% -> 83% of words), so neither is used.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import pytesseract

from app.pipeline.ocr.preprocess import Gray

# Below this the orientation guess is not trusted (clear pages score ~2.5-3).
MIN_ORIENTATION_CONFIDENCE = 2.0
TWO_PLACES = Decimal("0.01")


class OcrUnavailableError(Exception):
    pass


class OcrPageError(Exception):
    """One page failed. The message is a short category (no document text)."""


@dataclass(frozen=True, slots=True)
class OcrOutput:
    text: str
    confidence: Decimal | None  # mean word confidence 0-100; None when no words were found
    word_count: int


class OcrEngine(Protocol):
    def recognize(self, image: Gray) -> OcrOutput: ...

    def detect_rotation(self, image: Gray) -> int: ...


class TesseractEngine:
    def __init__(self, cmd: str, languages: str, timeout_s: float) -> None:
        self.cmd = cmd
        self.languages = languages
        self.timeout_s = timeout_s

    def version(self) -> str:
        """Fails fast with `OcrUnavailableError` if the binary can't run."""
        return str(self._call(pytesseract.get_tesseract_version))

    def recognize(self, image: Gray) -> OcrOutput:
        data = self._call(
            pytesseract.image_to_data,
            image,
            lang=self.languages,
            config="--psm 3",  # fully automatic layout; measured best (see module docstring)
            output_type=pytesseract.Output.DICT,
            timeout=self.timeout_s,
        )
        return output_from_data(data)

    def detect_rotation(self, image: Gray) -> int:
        """Clockwise degrees (0/90/180/270) that make the page upright; 0 when unsure."""
        try:
            osd = self._call(
                pytesseract.image_to_osd,
                image,
                config="--psm 0",  # orientation and script detection only
                output_type=pytesseract.Output.DICT,
                timeout=self.timeout_s,
            )
        except OcrPageError:
            return 0  # e.g. "too few characters": nothing to orient, OCR proceeds as is
        if float(osd.get("orientation_conf", 0)) < MIN_ORIENTATION_CONFIDENCE:
            return 0
        return int(osd.get("rotate", 0)) % 360

    def _call(self, func: Any, *args: Any, **kwargs: Any) -> Any:
        pytesseract.pytesseract.tesseract_cmd = self.cmd
        try:
            return func(*args, **kwargs)
        except pytesseract.TesseractNotFoundError:
            raise OcrUnavailableError("tesseract binary not found") from None
        except pytesseract.TesseractError as exc:
            if "Failed loading language" in str(exc.message):
                raise OcrUnavailableError("tesseract language data missing") from None
            raise OcrPageError("tesseract error") from None
        except RuntimeError as exc:  # pytesseract signals its timeout this way
            if "timeout" in str(exc).lower():
                raise OcrPageError("timeout") from None
            raise


def output_from_data(data: Mapping[str, Sequence[Any]]) -> OcrOutput:
    """Rebuild text from `image_to_data` (one call gives words *and* confidences).

    Words on a Tesseract line are joined by spaces, lines by newlines, and paragraphs or
    blocks are separated by a blank line. Every recognised word is kept, low confidence
    included: the confidence is reported, nothing is dropped or guessed.
    """
    lines: list[str] = []
    confidences: list[float] = []
    current: tuple[int, int, int] | None = None
    paragraph: tuple[int, int] | None = None
    words: list[str] = []

    for i, raw_word in enumerate(data["text"]):
        word = str(raw_word).strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        if key != current:
            if words:
                lines.append(" ".join(words))
                words = []
            if paragraph is not None and key[:2] != paragraph:
                lines.append("")
            current, paragraph = key, key[:2]
        words.append(word)
        confidences.append(conf)
    if words:
        lines.append(" ".join(words))

    confidence = None
    if confidences:
        mean = min(100.0, max(0.0, sum(confidences) / len(confidences)))
        confidence = Decimal(str(mean)).quantize(TWO_PLACES)
    return OcrOutput(text="\n".join(lines), confidence=confidence, word_count=len(confidences))
