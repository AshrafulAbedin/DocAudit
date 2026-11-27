import io
import json
import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.core.logging import (
    REDACTED,
    JsonFormatter,
    configure_logging,
    log_context,
    log_stage,
)
from app.pipeline.ingest.errors import CorruptedFileError

ReadLogs = Callable[[], list[dict[str, Any]]]


@pytest.fixture
def logger() -> Iterator[tuple[logging.Logger, ReadLogs]]:
    """An isolated logger writing JSON into a buffer; yields (logger, read_lines)."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())

    test_logger = logging.getLogger(f"test.{uuid.uuid4().hex}")
    test_logger.addHandler(handler)
    test_logger.setLevel(logging.DEBUG)
    test_logger.propagate = False

    def read() -> list[dict[str, Any]]:
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield test_logger, read
    test_logger.removeHandler(handler)


def test_each_line_is_json_with_base_fields(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    log.info("document %s queued", "abc")

    [line] = read()
    assert line["level"] == "INFO"
    assert line["logger"] == log.name
    assert line["message"] == "document abc queued"
    assert line["ts"].endswith("+00:00")


def test_extra_fields_are_top_level_keys(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    log.info("done", extra={"document_id": "d1", "stage": "ocr", "duration_ms": 12.5})

    [line] = read()
    assert line["document_id"] == "d1"
    assert line["stage"] == "ocr"
    assert line["duration_ms"] == 12.5


def test_non_json_types_are_stringified(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger
    doc_id = uuid.uuid4()

    log.info("x", extra={"document_id": doc_id, "total": Decimal("10.50")})

    [line] = read()
    assert line["document_id"] == str(doc_id)
    assert line["total"] == "10.50"


@pytest.mark.parametrize("key", ["text", "quote", "prompt", "page_text", "api_key", "Password"])
def test_sensitive_keys_are_redacted(logger: tuple[logging.Logger, ReadLogs], key: str) -> None:
    log, read = logger

    log.info("x", extra={key: "INVOICE TOTAL 1,234.00 ACME LTD"})

    [line] = read()
    assert line[key] == REDACTED
    assert "ACME" not in json.dumps(line)


def test_sensitive_keys_in_context_are_redacted(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    with log_context(content="secret page text"):
        log.info("x")

    [line] = read()
    assert line["content"] == REDACTED


def test_exception_traceback_is_included(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("failed")

    [line] = read()
    assert "ValueError" in line["exc_info"]


def test_log_context_binds_and_unbinds(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    with log_context(document_id="d1"):
        log.info("outer")
        with log_context(stage="ocr"):
            log.info("inner")
        log.info("outer again")
    log.info("outside")

    outer, inner, outer_again, outside = read()
    assert outer["document_id"] == "d1" and "stage" not in outer
    assert inner["document_id"] == "d1" and inner["stage"] == "ocr"
    assert "stage" not in outer_again
    assert "document_id" not in outside


def test_explicit_extra_overrides_context(logger: tuple[logging.Logger, ReadLogs]) -> None:
    log, read = logger

    with log_context(stage="ingest"):
        log.info("x", extra={"stage": "ocr"})

    [line] = read()
    assert line["stage"] == "ocr"


def test_log_context_is_isolated_between_threads(
    logger: tuple[logging.Logger, ReadLogs],
) -> None:
    log, read = logger

    def worker() -> None:
        log.info("from thread")

    with log_context(document_id="main-thread-doc"):
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

    [line] = read()
    assert "document_id" not in line


def test_log_stage_logs_completion_with_duration(
    logger: tuple[logging.Logger, ReadLogs],
) -> None:
    log, read = logger

    with log_context(document_id="d1"), log_stage(log, "ocr", page_count=3):
        log.info("working")

    started, working, completed = read()
    assert started["message"] == "stage started" and started["level"] == "DEBUG"
    assert working["stage"] == "ocr" and working["page_count"] == 3
    assert completed["message"] == "stage completed"
    assert completed["document_id"] == "d1"
    assert completed["stage"] == "ocr"
    assert completed["duration_ms"] >= 0


def test_log_stage_failure_logs_type_only_and_reraises(
    logger: tuple[logging.Logger, ReadLogs],
) -> None:
    log, read = logger

    with pytest.raises(ValueError), log_stage(log, "extract"):
        raise ValueError("Total due: 1,234.00 (document text)")

    failed = read()[-1]
    assert failed["message"] == "stage failed"
    assert failed["level"] == "ERROR"
    assert failed["error_type"] == "ValueError"
    assert failed["duration_ms"] >= 0
    assert "1,234.00" not in json.dumps(failed)


def test_log_stage_expected_failure_is_a_warning(
    logger: tuple[logging.Logger, ReadLogs],
) -> None:
    """A damaged upload is an expected outcome: it must not trigger ERROR-level alerts."""
    log, read = logger

    with pytest.raises(CorruptedFileError), log_stage(log, "pdf_text"):
        raise CorruptedFileError

    failed = read()[-1]
    assert (failed["message"], failed["level"]) == ("stage failed", "WARNING")
    assert failed["error_type"] == "CorruptedFileError"


@pytest.fixture
def restore_root_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root_logging")
def test_configure_logging_is_idempotent_and_keeps_foreign_handlers() -> None:
    root = logging.getLogger()
    foreign = logging.NullHandler()
    root.addHandler(foreign)

    configure_logging("WARNING")
    configure_logging("DEBUG")

    ours = [h for h in root.handlers if isinstance(h.formatter, JsonFormatter)]
    assert len(ours) == 1
    assert foreign in root.handlers
    assert root.level == logging.DEBUG


@pytest.mark.usefixtures("restore_root_logging")
def test_configure_logging_routes_uvicorn_through_root() -> None:
    access = logging.getLogger("uvicorn.access")
    access.addHandler(logging.NullHandler())
    access.propagate = False

    configure_logging()

    assert access.handlers == []
    assert access.propagate is True
