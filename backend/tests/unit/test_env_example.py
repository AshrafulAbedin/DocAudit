"""Keep .env.example loadable and in sync with Settings."""

import re

import pytest

from app.core.config import REPO_DIR, Settings

ENV_EXAMPLE = REPO_DIR / ".env.example"


def documented_keys() -> set[str]:
    """Keys set or shown commented-out (`# KEY=...`) in .env.example."""
    pattern = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.MULTILINE)
    return set(pattern.findall(ENV_EXAMPLE.read_text(encoding="utf-8")))


def test_every_setting_is_documented() -> None:
    expected = {name.upper() for name in Settings.model_fields}

    missing = expected - documented_keys()

    assert not missing, f"add these to .env.example: {sorted(missing)}"


def test_env_example_loads_with_inline_comments(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in documented_keys():
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=ENV_EXAMPLE)

    assert settings.app_env == "development"  # not "development   # development | ..."
    assert settings.log_level == "INFO"
    assert settings.max_upload_mb == 200
    assert settings.database_url.endswith("@127.0.0.1:5433/docaudit")
    assert settings.anthropic_api_key is None  # empty value means "not configured"
    assert settings.jwt_secret.get_secret_value() == "change-me"
