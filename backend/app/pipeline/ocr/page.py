"""OCR one page image: preprocess, recognise, return a `PageResult`."""

import time

import numpy as np

from app.db.enums import PageMethod
from app.pipeline.ingest.result import PageImage, PageResult
from app.pipeline.ingest.text import clean_text
from app.pipeline.ocr.preprocess import prepare
from app.pipeline.ocr.tesseract import OcrEngine


def ocr_page(image: PageImage, engine: OcrEngine) -> PageResult:
    """Raises `OcrPageError` (this page) or `OcrUnavailableError` (every page)."""
    started = time.perf_counter()
    gray = np.frombuffer(image.pixels, dtype=np.uint8).reshape(image.height, image.width)
    prepared = prepare(gray, dpi=image.dpi, detect_rotation=engine.detect_rotation)
    output = engine.recognize(prepared.image)
    return PageResult(
        page_no=image.page_no,
        text=clean_text(output.text),
        method=PageMethod.OCR,
        confidence=output.confidence,
        preprocess={
            **prepared.info,
            **output.meta,
            "source_dpi": round(image.dpi, 1) if image.dpi else None,
            "word_count": output.word_count,
            "ocr_ms": round((time.perf_counter() - started) * 1000),
        },
    )
