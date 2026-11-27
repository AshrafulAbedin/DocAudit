"""Structured JSON logging.

One JSON object per line on stdout, e.g.:

    {"ts": "2026-11-27T10:00:00.123+00:00", "level": "INFO", "logger": "app.workers.tasks",
     "message": "stage completed", "document_id": "3f2c...", "stage": "ocr", "duration_ms": 812.4}

Rule (AGENTS.md #8): log IDs, never document contents. Pass identifiers and numbers as fields,
never page text, LLM prompts/answers, or extracted values. Keys that usually carry content
(`text`, `quote`, `prompt`, ...) are redacted as a safety net, but don't rely on it.

Usage:

    logger = logging.getLogger(__name__)

    with log_context(document_id=doc_id):          # every log line inside gets document_id
        with log_stage(logger, "ocr", page_count=12):  # adds stage + logs duration_ms
            ...
"""

import json
import logging
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

# Fields bound with `log_context`. A ContextVar is per-thread and per-asyncio-task, so
# concurrent requests and Celery tasks never see each other's document_id.
_context: ContextVar[Mapping[str, Any]] = ContextVar(
    "docaudit_log_context", default=MappingProxyType({})
)

# Attributes every LogRecord has. Anything else on a record came from `extra=`.
# `color_message` is uvicorn's ANSI-coloured duplicate of the message.
_BLANK_RECORD = logging.LogRecord("", logging.INFO, "", 0, "", None, None)
_STANDARD_ATTRS = frozenset(_BLANK_RECORD.__dict__) | {"message", "asctime", "color_message"}

SENSITIVE_KEYS = frozenset(
    {
        # document content
        "text",
        "content",
        "raw_text",
        "page_text",
        "document_text",
        "quote",
        "prompt",
        "completion",
        "llm_response",
        # credentials
        "password",
        "token",
        "access_token",
        "api_key",
        "secret",
        "authorization",
    }
)
REDACTED = "[REDACTED]"

# Marks handlers installed by `configure_logging`, so re-running it replaces only ours.
_HANDLER_MARKER = "_docaudit_handler"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_ATTRS and not key.startswith("_")
        }
        # Explicit `extra=` wins over bound context.
        for key, value in {**_context.get(), **extras}.items():
            payload[key] = REDACTED if key.lower() in SENSITIVE_KEYS else value

        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        # default=str: UUID, Decimal, datetime, Path... become strings instead of crashing.
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Send all logs (ours, uvicorn's, celery's) to stdout as JSON. Safe to call repeatedly."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_MARKER, False)]:
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    setattr(handler, _HANDLER_MARKER, True)
    root.addHandler(handler)
    root.setLevel(level)

    # These libraries install their own plain-text handlers; route them through root instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "celery"):
        lib_logger = logging.getLogger(name)
        lib_logger.handlers.clear()
        lib_logger.propagate = True


@contextmanager
def log_context(**fields: Any) -> Iterator[None]:
    """Attach fields (IDs only!) to every log line emitted inside the block."""
    token = _context.set(MappingProxyType({**_context.get(), **fields}))
    try:
        yield
    finally:
        _context.reset(token)


@contextmanager
def log_stage(logger: logging.Logger, stage: str, **fields: Any) -> Iterator[None]:
    """Time a pipeline stage: binds `stage`, logs completion or failure with `duration_ms`.

    On failure it logs only the exception *type*, not its message (which may quote document
    text), and re-raises. The caller that handles the error logs the traceback once.

    Severity is ERROR unless the exception class says otherwise with a `log_level`
    attribute: a damaged upload is an expected outcome (WARNING), not a fault to alert on.
    """
    start = time.perf_counter()
    with log_context(stage=stage, **fields):
        logger.debug("stage started")
        try:
            yield
        except Exception as exc:
            logger.log(
                getattr(exc, "log_level", logging.ERROR),
                "stage failed",
                extra={"duration_ms": _elapsed_ms(start), "error_type": type(exc).__name__},
            )
            raise
        logger.info("stage completed", extra={"duration_ms": _elapsed_ms(start)})


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)
