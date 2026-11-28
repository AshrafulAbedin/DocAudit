# DocAudit

DocAudit reads invoices from PDFs, scans and spreadsheets, extracts their fields with an LLM, and
checks the numbers with deterministic rules, so a human reviews only what looks wrong.

It is built around one rule: **never invent a value.** Every extracted field comes with the page
and the exact quote it was read from. A value the source doesn't contain stays empty, and a
computed number is never stored as an extracted one.

> **Status:** work in progress. Ingestion, OCR, background processing and the UI shell work today.
> LLM extraction is being built now. Validation, cross-verification, search and the review screens
> come next. See [What works today](#what-works-today).

---

## Contents
- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Quick start (Docker)](#quick-start-docker)
- [Local development](#local-development)
- [Running the tests](#running-the-tests)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [What works today](#what-works-today)
- [Troubleshooting](#troubleshooting)
- [More documentation](#more-documentation)

---

## What it does

| Input | How it is read |
|---|---|
| PDF (up to ~1000 pages) | Text layer per page. Scanned pages are detected and sent to OCR |
| JPG / PNG / TIFF (multi-page) | OpenCV clean-up (deskew, denoise, rotation), then Tesseract OCR with confidence |
| XLSX / XLS / CSV | Every sheet, header-row detection, values kept exactly as stored |

Then, per invoice:
1. **Extract** the invoice number, dates, supplier, customer, amounts, currency and line items
   with Claude, using a strict JSON schema. Each value comes with confidence and evidence
   (page + quote).
2. **Verify** every quote against the source text. Unproven values are set to null and flagged.
3. **Validate** with plain Python rules: line math, subtotal + tax = total, dates, currency,
   duplicates.
4. **Review** in the web UI: anything uncertain goes to a review queue, and every correction is
   recorded in an audit trail.

Bad files never crash the system: corrupted, encrypted, empty or mislabelled files end as
`failed` with an error code, and the worker moves on.

## How it works

```
Browser (Next.js :3000)
   │  /api/*  (proxied, no CORS)
   ▼
FastAPI (:8000) ──► PostgreSQL + pgvector   (documents, pages, events, invoices…)
   │  enqueue
   ▼
Redis ──► Celery worker: detect type → PDF text / OCR / spreadsheet → LLM extract → validate
                                    Flower (:5555) shows the queues
```

- **API** (FastAPI, async): uploads are checked by magic bytes, not by file extension, and
  stored under UUID names.
- **Worker** (Celery): does the heavy work. Tasks can be re-run safely without duplicating
  data, and every stage writes a `processing_events` row.
- **LLM**: Claude (`claude-opus-5-5`) behind an `LLMClient` interface. Tests use a fake, so they
  never call the real API.

Details: [DESIGN.md](DESIGN.md) (architecture and database schema) and [PLAN.md](PLAN.md).

---

## Quick start (Docker)

The easiest way to run everything. You only need **Docker Desktop**, and it must be running.

**1. Create your settings file** (in the repo root, **first time only**):
```powershell
if (-not (Test-Path .env)) { copy .env.example .env }
```
This only creates `.env` if it doesn't exist. A plain `copy` would overwrite your existing
settings (API key, Tesseract path...) without asking.
Open `.env` and set at least `POSTGRES_PASSWORD` and `JWT_SECRET`.
`ANTHROPIC_API_KEY` is only needed once LLM extraction is switched on.

**2. Start the stack:**
```powershell
docker compose --env-file .env -f infra/docker-compose.yml up -d --build
```
The first build takes a few minutes. Database migrations run automatically.

**3. Create your login** (there is no sign-up page; the password is asked for, hidden):
```powershell
docker compose -f infra/docker-compose.yml exec api python -m app.cli create-user --email you@example.com --role admin
```
Roles: `viewer` (read only), `reviewer` (also upload, correct, reprocess), `admin`.

**4. Open it:**

| What | URL |
|---|---|
| Web UI | http://127.0.0.1:3000 |
| API docs (Swagger) | http://127.0.0.1:8000/docs |
| Health check | http://127.0.0.1:8000/healthz |
| Flower (task queues) | http://127.0.0.1:5555 |

**Upload:** log in at http://127.0.0.1:3000/login, then go to **Upload**. From a script, get a
token first (every API call except `/healthz` and `/readyz` needs one):
```powershell
$token = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/auth/login `
  -ContentType "application/json" -Body '{"email":"you@example.com","password":"..."}').access_token
curl.exe -H "Authorization: Bearer $token" -F "files=@C:\path\to\invoice.pdf" http://127.0.0.1:8000/api/v1/documents
```

**Stop it:**
```powershell
docker compose -f infra/docker-compose.yml down        # keep the data
docker compose -f infra/docker-compose.yml down -v     # also delete database and uploads
```

---

## Local development

For faster iteration, run Postgres and Redis in Docker and the API, worker and frontend on your
machine.

**You need:** Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 20+, Docker Desktop,
and [Tesseract 5](https://github.com/UB-Mannheim/tesseract/wiki) (for OCR).

> **Before you start:** if the full Docker stack is running, stop it first
> (`docker compose -f infra/docker-compose.yml down`). The API and web containers use the same
> ports (8000, 3000), and two workers would compete for the same jobs.

You will use **three terminals**. Each command block below says which one, and starts with a `cd`
using the full path, so it works no matter where the terminal opened.

**Once, in any terminal: start the databases and install dependencies**
```powershell
cd C:\Users\ASUS\Desktop\MyProjects\DocAudit
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres redis

cd backend
uv sync
uv run alembic upgrade head

cd ..\frontend
npm install
```

**Terminal 1: API**
```powershell
cd C:\Users\ASUS\Desktop\MyProjects\DocAudit\backend
uv run uvicorn app.main:app
```

**Terminal 2: worker**
```powershell
cd C:\Users\ASUS\Desktop\MyProjects\DocAudit\backend
uv run celery -A app.workers.celery_app worker -l info -Q ingest,ocr,llm,default --pool=solo
```
`--pool=solo` is required on Windows. On Linux/macOS you can leave it out.

**Terminal 3: frontend**
```powershell
cd C:\Users\ASUS\Desktop\MyProjects\DocAudit\frontend
npm run dev
```

Open http://127.0.0.1:3000. The frontend forwards `/api` calls to `API_URL`
(default `http://127.0.0.1:8000`).

Stop each process with `Ctrl+C`. Stop the databases with
`docker compose -f infra/docker-compose.yml stop postgres redis`.

> Your clone lives somewhere else? Replace `C:\Users\ASUS\Desktop\MyProjects\DocAudit` with your
> own path. Run `pwd` to see where you are.

---

## Running the tests

Postgres and Redis must be running (see the first step of local development).

```powershell
# Backend: fast loop
cd C:\Users\ASUS\Desktop\MyProjects\DocAudit\backend
uv run pytest -m "not slow and not live_llm"

# Backend: lint and type checks
uv run ruff check app tests
uv run ruff format --check app tests
uv run mypy

# Frontend
cd ..\frontend
npm test
npx eslint .
npx tsc --noEmit
```

Tests that call the **real Claude API** are skipped by default and guarded against accidental
calls. Run them on purpose with `uv run pytest tests/live --live-llm`. They need
`ANTHROPIC_API_KEY` and **cost money**.

---

## Configuration

All settings come from `.env` (never committed). `.env.example` lists every variable with
comments, and a test keeps it in sync with the code.

| Variable | What it is |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | Connection strings (defaults point at the Docker containers) |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Database credentials for the container |
| `ANTHROPIC_API_KEY` | Claude API key, used for extraction |
| `LLM_MODEL`, `LLM_EFFORT` | Model (`claude-opus-5-5`) and reasoning effort (`high`) |
| `JWT_SECRET` | Signing key for login tokens |
| `MAX_UPLOAD_MB`, `MAX_FILES_PER_UPLOAD` | Upload limits |
| `OCR_LANGUAGES` | Tesseract languages, e.g. `eng` |
| `TESSERACT_CMD` | Path to `tesseract.exe` if it isn't on your PATH (Windows) |
| `*_HOST_PORT` | Change if 5433 / 6379 / 8000 / 3000 / 5555 are already in use |

---

## Project layout

```
backend/
  app/
    api/v1/          HTTP routes (thin, no business logic)
    core/            settings, logging, errors
    db/              SQLAlchemy models, Alembic migrations
    services/        business logic shared by API and workers
    pipeline/
      ingest/        file type detection, PDF, images, spreadsheets
      ocr/           image clean-up + Tesseract
      extract/       LLM client, versioned prompts, extraction schema
      validate/      rules, duplicates            (coming)
      crossverify/   PDF↔PDF, PDF↔Excel           (coming)
      search/        full-text + semantic search   (coming)
    workers/         Celery app and tasks
  tests/             unit, integration, api, live (real LLM)
frontend/            Next.js 16, TypeScript, Tailwind, shadcn/ui, TanStack Query
infra/               docker-compose.yml, Dockerfiles
eval/                dataset generator and accuracy evaluation (coming)
docs/                prompts, UI style guide, AI disclosure
```

---

## What works today

| Area | Status |
|---|---|
| Multi-file upload, magic-byte detection, size limits, duplicate-file detection | ✅ |
| Background processing with Celery: retries, time limits, poison-message guard | ✅ |
| PDF text extraction + scanned-page detection | ✅ |
| OCR with preprocessing and per-page confidence | ✅ |
| Spreadsheets (XLSX, XLS, CSV, all sheets) | ✅ |
| Failure handling (corrupted, encrypted, empty, wrong type) | ✅ |
| Full Docker stack | ✅ |
| Web UI shell with light/dark theme and live API status | ✅ |
| LLM client + extraction prompt v1 with evidence | ✅ (not yet connected to the worker) |
| Normalizers: amounts → Decimal (incl. Bangladeshi taka, lakh/crore), dates (day/month ambiguity flagged), currency → ISO. English only | ✅ |
| Evidence verification: every value must be found in the document, or it is removed | ✅ |
| Invoice segmentation, spreadsheet column mapping | ✅ |
| Validation rules, duplicates, cross-verification | ✅ |
| REST API: documents, invoices, corrections (audited), reprocessing, export, stats | ✅ |
| Login (JWT, roles), rate limiting | ✅ |
| Keyword, semantic and hybrid search; live progress (SSE) | ✅ |
| Web: login, upload with progress, documents list, document results | ✅ |
| Review screen (page preview, evidence, corrections), search page, evaluation | 🚧 next |

The full checklist is in [TODO.md](TODO.md).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot find path ...\backend\backend` | You're already in `backend`. Use the full-path `cd` lines above, or check with `pwd` |
| `failed to connect to the docker API` | Docker Desktop isn't running. Start it and wait until it says "Engine running" |
| Slow or hanging connections to the database | Use `127.0.0.1` instead of `localhost` (localhost may try IPv6 first) |
| Port 5432 already in use | A local PostgreSQL is running. DocAudit's Postgres uses **5433** for this reason |
| Port 8000 or 3000 already in use | The Docker `api`/`web` containers are running. Stop them, or the local processes |
| Celery hangs or errors on Windows | Add `--pool=solo` |
| `TesseractNotFoundError` | Install Tesseract, or set `TESSERACT_CMD` in `.env` to the full path of `tesseract.exe` |
| API changes don't show up | Restart uvicorn (`--reload` can hang on Windows and keep serving old code) |

---

## More documentation

- [DESIGN.md](DESIGN.md): architecture, database schema, validation rules, API surface
- [PLAN.md](PLAN.md): goals, technology choices and why
- [TODO.md](TODO.md): progress checklist
- [docs/PROMPTS.md](docs/PROMPTS.md): every LLM prompt and its versions
- [docs/UI_STYLE.md](docs/UI_STYLE.md): design tokens for the frontend
- [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md): where AI assistance was used
- [AGENTS.md](AGENTS.md): rules for AI coding agents working in this repo

## License

[MIT](LICENSE)
