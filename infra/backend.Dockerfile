# syntax=docker/dockerfile:1
# DocAudit backend image. One file, two targets that share every layer except the last:
#   api     FastAPI (uvicorn)
#   worker  Celery worker; adds Tesseract OCR
# Build context: backend/  (see infra/docker-compose.yml)

ARG PYTHON_IMAGE=python:3.12-slim-trixie

# --- dependencies (cached until pyproject.toml / uv.lock change) ---------------------------
FROM ${PYTHON_IMAGE} AS base

COPY --from=ghcr.io/astral-sh/uv:0.12.2 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Locked, production-only dependencies: the image gets exactly what uv.lock says.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=.python-version,target=.python-version \
    uv sync --locked --no-dev --no-install-project

# Unprivileged user; uploads live on a volume mounted at /data/storage.
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin docaudit \
    && mkdir -p /data/storage \
    && chown docaudit:docaudit /data/storage

COPY alembic.ini ./
COPY app ./app

ENV STORAGE_DIR=/data/storage \
    # The embedding model goes to STORAGE_DIR/models, but Hugging Face's downloader also
    # keeps its own cache under HF_HOME (default $HOME/.cache, and $HOME=/app is read-only
    # for this user): without this, the model download fails with "Permission denied".
    HF_HOME=/tmp/huggingface

# --- api ---------------------------------------------------------------------------------
FROM base AS api
USER docaudit
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status != 200)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]

# --- worker ------------------------------------------------------------------------------
FROM base AS worker
# tesseract-ocr pulls in English and orientation (osd); -ben adds Bengali. Debian ships
# quantized `tessdata_fast` (836 KB for Bengali), which struggles with Bengali conjuncts
# and vowel signs, so we replace eng and ben with full float32 `tessdata_best` (pinned
# to tag 4.1.0: ~15.4 MB eng, ~11.0 MB ben).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ben \
    && rm -rf /var/lib/apt/lists/* \
    && python -c "import pathlib, urllib.request; \
base = 'https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0'; \
dest = pathlib.Path('/usr/share/tesseract-ocr/5/tessdata'); \
[urllib.request.urlretrieve(f'{base}/{lang}.traineddata', dest / f'{lang}.traineddata') for lang in ('eng', 'ben')]; \
assert all((dest / f'{lang}.traineddata').stat().st_size > 4_000_000 for lang in ('eng', 'ben'))"
# Parallelism comes from Celery processes; one thread per Tesseract call avoids
# oversubscribing the CPU (Tesseract's own advice for parallel runs).
ENV OMP_THREAD_LIMIT=1 \
    TESSERACT_CMD=tesseract
USER docaudit
CMD ["celery", "-A", "app.workers.celery_app", "worker", "--loglevel=INFO", "--queues=ingest,ocr,llm,default"]
