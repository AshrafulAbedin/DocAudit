"""Application settings.

All configuration comes from environment variables (or a `.env` file). This is the
only module that reads the environment: everything else calls `get_settings()`.
"""

import codecs
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Later files win: backend/.env overrides the repo-root .env.
        # Real environment variables override both.
        env_file=(REPO_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- app ---
    app_name: str = "DocAudit"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    api_v1_prefix: str = "/api/v1"

    @field_validator("log_level", mode="before")
    @classmethod
    def _uppercase_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    # --- infrastructure ---
    # Async driver for the API; workers derive a sync URL from it (see `sync_database_url`).
    # Port 5433 = the compose Postgres published on the host (infra/docker-compose.yml).
    # 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 ::1 first, and compose only
    # binds IPv4, so every connection would stall (2s for asyncpg/redis, 10s+ for psycopg).
    database_url: str = "postgresql+asyncpg://docaudit:docaudit@127.0.0.1:5433/docaudit"
    redis_url: str = "redis://127.0.0.1:6379/0"

    # --- background jobs (Celery) ---
    # Soft limit raises inside the task (we mark the document failed with TIMEOUT);
    # the hard limit kills the worker process if the task ignores that.
    task_soft_time_limit_s: int = Field(default=900, gt=0)
    task_time_limit_s: int = Field(default=960, gt=0)

    # --- OCR (Tesseract) ---
    # Name on PATH or full path to the binary (Windows installer doesn't add it to PATH).
    tesseract_cmd: str = "tesseract"
    ocr_languages: str = "eng"  # Tesseract language codes joined by "+", e.g. "eng+deu"
    ocr_page_timeout_s: int = Field(default=120, gt=0)  # one page; then that page fails

    # --- LLM (Claude, via app/pipeline/extract/llm_client.py only) ---
    llm_model: str = "claude-opus-5-5"
    # Thinking depth / token spend. "high" because extraction accuracy matters more than
    # cost here; tune with the evaluation set (eval/).
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    llm_max_output_tokens: int = Field(default=16000, gt=0)
    llm_timeout_s: float = Field(default=120.0, gt=0)  # per attempt
    llm_max_retries: int = Field(default=2, ge=0)  # SDK retries 429 / 5xx / connection errors
    # If the model declines a request, the API re-runs it on a fallback model in the same call.
    llm_refusal_fallback: bool = True

    # --- extraction ---
    # How "03/04/2024" is read when nothing in the invoice settles it (flagged AMBIGUOUS_DATE).
    date_order_default: Literal["DMY", "MDY"] = "DMY"

    # --- search ---
    # Semantic search embeds page text locally (all-MiniLM-L6-v2 via fastembed). Off: keyword
    # search only, and no model is downloaded.
    semantic_search_enabled: bool = True
    # Where the model (~90 MB, downloaded on first use) is kept. Default: <storage_dir>/models.
    embedding_cache_dir: Path | None = None

    # --- spreadsheets ---
    # Encoding for CSVs that are neither UTF-8 nor marked by a BOM, unless the file is clearly
    # in a non-Latin script (detected). cp1252 = Excel on Western-European Windows; use
    # cp1250 for Central-European data. Latin legacy encodings can't be told apart reliably.
    csv_fallback_encoding: str = "cp1252"

    @field_validator("csv_fallback_encoding")
    @classmethod
    def _known_encoding(cls, value: str) -> str:
        try:
            return codecs.lookup(value).name
        except LookupError:
            raise ValueError(f"unknown encoding: {value}") from None

    # --- storage / uploads ---
    storage_dir: Path = BACKEND_DIR / "storage"
    max_upload_mb: int = Field(default=200, gt=0)  # per file
    max_files_per_upload: int = Field(default=50, gt=0)
    # Whole HTTP request (all files + multipart overhead). Rejected with 413 while streaming,
    # before it fills the disk.
    max_request_mb: int = Field(default=1024, gt=0)

    # --- auth / API ---
    access_token_minutes: int = Field(default=60, gt=0)
    # Browser origins allowed to call the API directly (the web app normally goes through
    # its own /api proxy and needs none). Comma-separated.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    rate_limit_enabled: bool = True
    rate_limit_default: str = "300/minute"  # per client IP, every endpoint
    rate_limit_login: str = "10/minute"  # per client IP, on top of the default
    # Where the counters live: memory:// is per process; use the Redis URL with several
    # API processes so they share one count.
    rate_limit_storage_uri: str = "memory://"

    # --- secrets ---
    anthropic_api_key: SecretStr | None = None
    jwt_secret: SecretStr = SecretStr("change-me")

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def _empty_key_means_unset(cls, value: object) -> object:
        # `ANTHROPIC_API_KEY=` in .env means "not configured", not "the key is ''".
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _no_default_secrets_in_production(self) -> "Settings":
        if self.app_env == "production":
            secret = self.jwt_secret.get_secret_value()
            if secret == "change-me":  # noqa: S105 (the known placeholder, rejected here)
                raise ValueError("JWT_SECRET must be set to a real secret in production")
            if len(secret) < 32:  # HS256 key: at least 256 bits (RFC 7518 §3.2)
                raise ValueError("JWT_SECRET must be at least 32 characters in production")
        return self

    @model_validator(mode="after")
    def _hard_limit_after_soft_limit(self) -> "Settings":
        if self.task_time_limit_s <= self.task_soft_time_limit_s:
            raise ValueError("TASK_TIME_LIMIT_S must be greater than TASK_SOFT_TIME_LIMIT_S")
        return self

    @property
    def model_cache_dir(self) -> Path:
        return self.embedding_cache_dir or self.storage_dir / "models"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_request_bytes(self) -> int:
        return self.max_request_mb * 1024 * 1024

    @property
    def sync_database_url(self) -> str:
        """Same database, sync `psycopg` driver, for Celery workers and Alembic."""
        return self.database_url.replace("+asyncpg", "+psycopg", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
