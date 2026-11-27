"""Celery configuration: the reliability settings DESIGN.md promises."""

import subprocess
import sys

import pytest

from app.core.config import BACKEND_DIR, Settings
from app.workers.celery_app import PROCESS_DOCUMENT, QUEUES, celery_app


def test_queues_and_routing() -> None:
    conf = celery_app.conf

    assert {q.name for q in conf.task_queues} == set(QUEUES) == {"ingest", "ocr", "llm", "default"}
    assert conf.task_default_queue == "default"
    assert conf.task_routes[PROCESS_DOCUMENT] == {"queue": "ingest"}


def test_reliability_settings() -> None:
    conf = celery_app.conf

    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_soft_time_limit < conf.task_time_limit


def test_pool_processes_are_recycled() -> None:
    """Native PDF/OCR libraries fragment memory: long-lived processes would only grow."""
    conf = celery_app.conf

    assert conf.worker_max_tasks_per_child > 0
    assert conf.worker_max_memory_per_child > 0


def test_redelivery_timeout_exceeds_longest_task() -> None:
    """Otherwise Redis would hand a still-running task to a second worker."""
    conf = celery_app.conf

    assert conf.broker_transport_options["visibility_timeout"] > conf.task_time_limit


def test_json_only_serialization() -> None:
    """No pickle: a forged message must not be able to run code in the worker."""
    assert celery_app.conf.task_serializer == "json"
    assert list(celery_app.conf.accept_content) == ["json"]


def test_task_is_registered_under_its_public_name() -> None:
    import app.workers.tasks  # noqa: F401  (the worker imports it via `include`)

    assert PROCESS_DOCUMENT in celery_app.tasks
    assert "app.workers.tasks" in celery_app.conf.include


def test_api_does_not_load_worker_code() -> None:
    """The API publishes by task name, so worker code (OCR, LLM... later) stays out of it."""
    code = "import sys, app.main; print('app.workers.tasks' in sys.modules)"
    result = subprocess.run(  # noqa: S603 (fixed command, our own interpreter)
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=BACKEND_DIR
    )

    assert result.stdout.strip() == "False"


def test_hard_limit_must_exceed_soft_limit() -> None:
    with pytest.raises(ValueError, match="TASK_TIME_LIMIT_S"):
        Settings(_env_file=None, task_soft_time_limit_s=100, task_time_limit_s=100)
