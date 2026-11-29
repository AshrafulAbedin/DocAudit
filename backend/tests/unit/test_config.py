import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_defaults_load_without_env_file() -> None:
    settings = make_settings()

    assert settings.app_name == "DocAudit"
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.anthropic_api_key is None


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_UPLOAD_MB", "5")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/1")

    settings = make_settings()

    assert settings.max_upload_mb == 5
    assert settings.max_upload_bytes == 5 * 1024 * 1024
    assert settings.redis_url == "redis://redis:6379/1"


def test_sync_database_url_swaps_driver() -> None:
    settings = make_settings(database_url="postgresql+asyncpg://u:p@db:5432/x")

    assert settings.sync_database_url == "postgresql+psycopg://u:p@db:5432/x"


def test_secrets_are_masked_in_repr() -> None:
    settings = make_settings(
        anthropic_api_key="sk-real-key", gemini_api_key="AIza-real-key", jwt_secret="s3cret"
    )

    assert "sk-real-key" not in repr(settings)
    assert "AIza-real-key" not in repr(settings)
    assert "s3cret" not in repr(settings)


@pytest.mark.parametrize("value", ["0", "-1"])
def test_max_upload_mb_must_be_positive(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_UPLOAD_MB", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_log_level_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")

    assert make_settings().log_level == "DEBUG"


def test_unknown_log_level_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "LOUD")

    with pytest.raises(ValidationError):
        make_settings()


def test_production_rejects_default_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        make_settings(app_env="production")


def test_production_rejects_a_short_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        make_settings(app_env="production", jwt_secret="a-real-but-short-secret")


def test_production_accepts_real_jwt_secret() -> None:
    settings = make_settings(app_env="production", jwt_secret="x" * 48)

    assert settings.app_env == "production"


def test_currency_defaults_are_checked_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).currency_default_map == {"$": "USD"}
    monkeypatch.setenv("CURRENCY_DEFAULTS", "$=EUR")  # "$" never means EUR

    with pytest.raises(ValidationError, match="can't mean"):
        Settings(_env_file=None)
