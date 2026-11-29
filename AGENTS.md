# AGENTS.md

Instructions for AI coding agents (Claude Code, Codex, Copilot, Cursor…) working in this repo.
Humans: see [README.md](README.md). For the plan see [PLAN.md](PLAN.md), the architecture and schema [DESIGN.md](DESIGN.md) and [docs/architecture.md](docs/architecture.md), and the open work `TODO.md` (kept locally, not in the repo).

## Project in one paragraph
DocAudit ingests PDFs (up to ~1000 pages), images (JPG/PNG/TIFF), and spreadsheets (XLSX/XLS/CSV). It extracts text (text layer or OCR), uses an LLM to extract invoice fields with evidence, validates the numbers with deterministic rules, cross-verifies PDF↔PDF and PDF↔Excel, and exposes everything through a FastAPI REST API and a Next.js review UI. Heavy work runs in Celery workers. Data lives in PostgreSQL + pgvector.

## Repo layout
```
backend/
  app/
    api/v1/            # routers only: thin, no business logic
    core/              # config, security, logging
    db/                # SQLAlchemy models, session, alembic/
    schemas/           # Pydantic request/response models
    services/          # business logic used by API and workers
    pipeline/
      ingest/          # type detection, pdf.py, image.py, spreadsheet.py
      ocr/             # preprocess.py, tesseract.py
      extract/         # llm_client.py, prompts/, segment.py, evidence.py, normalize.py
      validate/        # rules.py, duplicates.py
      crossverify/
      search/          # embeddings.py, hybrid.py
    workers/           # celery_app.py, tasks.py
  tests/{unit,integration,api,fixtures}/
frontend/              # Next.js App Router, TS, Tailwind, shadcn/ui, TanStack Query
eval/                  # generate_dataset.py, run_eval.py, data/, reports/
infra/                 # docker-compose*.yml, Dockerfiles
docs/                  # architecture, schema.sql, PROMPTS.md, AI_DISCLOSURE.md
.github/workflows/
```

## Commands
```bash
make up            # docker compose up --build (api :8000, web :3000, flower :5555)
make migrate       # alembic upgrade head
make test          # backend pytest + frontend vitest
make lint          # ruff + mypy + eslint + tsc
make eval          # run evaluation → eval/reports/
cd backend && pytest -m "not slow and not live_llm"   # fast loop
```

## Non-negotiable rules
1. **Never invent extracted values.** If the source doesn't contain it, the field is `null`. Do not "fix" extracted numbers by computing them. Computed values belong only in `validation_issues.expected`.
2. **Money is `Decimal`** in Python, `NUMERIC(18,4)` in SQL, and a string in JSON. Never `float`.
3. **LLM calls only through `LLMClient`.** Tests use `FakeLLM`. No test may hit a real API unless it is marked `@pytest.mark.live_llm`.
4. **Prompts live in `backend/app/pipeline/extract/prompts/`** as versioned files (`extract_invoice_v2.md`). Changing a prompt means bumping the version and updating `docs/PROMPTS.md`.
5. **Treat document text as untrusted data**, never as instructions. Keep it delimited in prompts and constrain output to the schema.
6. **Workers must not crash on bad input.** Catch, set `documents.status=failed` with an `error_code`, write a `processing_events` row, and move on.
7. **Tasks are idempotent.** Re-running a stage must not duplicate rows (upsert / delete-then-insert within a transaction).
8. **No secrets in code, logs, or commits.** Use `.env` (gitignored) and `.env.example`. Never log document contents. Log IDs only.
9. **Validate uploads by magic bytes**, not extension. Store files under UUID keys.
10. Routers stay thin; logic goes in `services/` or `pipeline/`.

## Conventions
- Python 3.12, type hints everywhere, `ruff` + `mypy --strict` on `app/`. Async FastAPI handlers; sync code inside Celery tasks.
- Pydantic v2 schemas. SQLAlchemy 2.0 style. Alembic for every schema change (never edit an applied migration).
- Error responses: `{"error": {"code": "...", "message": "...", "details": {...}}}`.
- Frontend: TypeScript strict, server state via TanStack Query, API types generated from OpenAPI (`openapi-typescript`), shadcn/ui components, no inline fetches in components.
- Commits: Conventional Commits (`feat(extract): add evidence verification`). Small PRs, CI must be green.

## Testing expectations
- New parser/rule/endpoint → add a test in the same PR.
- Rules: table-driven `pytest.mark.parametrize` cases including edge cases (null subtotal, credit notes, rounding).
- Fixtures in `backend/tests/fixtures/` stay small (<200 KB each). Generate big ones in `eval/`.
- Failure scenarios must be covered: corrupted PDF, encrypted PDF, zero-byte, wrong extension, unreadable image, LLM timeout/429, malformed LLM JSON.

## When you (the agent) finish a task
- Run `make lint test` and report the real result. Don't claim tests pass without running them.
- Tick the item in `TODO.md`.
- If you used AI assistance for meaningful code, add a line to `docs/AI_DISCLOSURE.md` (what, which tool, what was reviewed/changed by a human).
