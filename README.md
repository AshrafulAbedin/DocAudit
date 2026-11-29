# DocAudit

[![CI](https://github.com/AshrafulAbedin/DocAudit/actions/workflows/ci.yml/badge.svg)](https://github.com/AshrafulAbedin/DocAudit/actions/workflows/ci.yml)
![tests](docs/test-results/tests-badge.svg)
![coverage](docs/test-results/coverage-badge.svg)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

DocAudit reads invoices from PDFs, scans and spreadsheets. It extracts their fields with an LLM,
checks the numbers with deterministic rules, and puts only what looks wrong in front of a human.

It is built around one rule: **never invent a value.** Every extracted field carries the page and
the exact quote it was read from, and the quote is checked against the document before the value
is kept. A value the source doesn't contain stays empty. A computed number (a sum, qty × price) is
shown next to the printed one, never stored in its place.

![DocAudit demo: overview and upload, review screen, review queue, compare, search, dashboard, dark mode](docs/images/demo.gif)

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Tour of the UI](#tour-of-the-ui)
- [Architecture](#architecture)
- [Design decisions](#design-decisions)
- [Evaluation](#evaluation)
- [API](#api)
- [Configuration](#configuration)
- [Local development](#local-development)
- [Tests and CI](#tests-and-ci)
- [Limitations and what's next](#limitations-and-whats-next)
- [Troubleshooting](#troubleshooting)
- [More documentation](#more-documentation)

---

## What it does

| Input | How it is read |
| --- | --- |
| PDF (up to ~1000 pages) | Text layer per page. Pages without usable text are rendered and sent to OCR |
| JPG / PNG / TIFF (multi-page) | OpenCV clean-up (deskew, denoise, rotation), then Tesseract with per-page confidence |
| XLSX / XLS / CSV | Every sheet, header-row detection, values kept exactly as stored (no float conversion) |

Then, for every invoice in the file:

1. **Segment.** A PDF can hold many invoices. Cheap heuristics ("Page 1 of 3", invoice numbers,
   totals) split it, and the LLM is asked only about pages they can't place.
2. **Extract** the number, dates, supplier, customer, amounts, currency and line items with Claude,
   through a strict JSON schema. Each value comes with a confidence and its evidence (page + quote).
   Spreadsheet columns are mapped by name, with the LLM as a fallback for unusual headers.
3. **Verify** every quote against the page text. A value that isn't really there is removed and
   flagged `UNVERIFIED_EVIDENCE`.
4. **Normalize** amounts to `Decimal`, dates to ISO and currency symbols to ISO 4217, in plain
   code. Ambiguity (is `03/04` March or April? is `$` USD?) is flagged, never guessed. Bangladeshi
   taka formats work: `৳`, `Tk.`, `1,00,000/-`, "only".
5. **Validate** with deterministic rules: line math, lines vs subtotal, subtotal + tax − discount +
   shipping vs total, unusual tax, future dates, missing fields, duplicates.
6. **Review** in the web UI. Anything uncertain goes to a queue. Corrections are audited and
   re-validated.
7. **Cross-verify** two documents, PDF↔PDF or PDF↔Excel: invoices are matched and every field
   that differs is listed.
8. **Search** page text by keyword, by meaning (local embeddings), or both, and filter invoices by
   supplier, number, date, amount or failed check. Export to CSV.

Bad files never crash the system. Corrupted, encrypted, empty or mislabelled files end as
`failed` with an error code, the worker moves on, and the reason is in the document's history.

---

## Quick start

You need **Docker** (Docker Desktop on Windows/macOS), running.

**1. Create your settings file** (repo root, first time only; never overwrites an existing one):

```bash
[ -f .env ] || cp .env.example .env                       # bash, macOS, Linux, Git Bash
if (-not (Test-Path .env)) { copy .env.example .env }     # Windows PowerShell
```

The defaults work for a local trial. Before exposing it anywhere, set `POSTGRES_PASSWORD` and a
random `JWT_SECRET`. To extract PDFs and images, either set `ANTHROPIC_API_KEY` (Claude, billed
per call) or set `LLM_PROVIDER=rules` (free label rules, no key: see
[Free mode](#free-mode-no-api-key)). Spreadsheets (XLSX, XLS, CSV) are processed fully without
either.

**2. Start the stack** (the first build takes a few minutes; migrations run automatically):

```bash
docker compose --env-file .env -f infra/docker-compose.yml up -d --build
```

**3. Create your login** (there is no sign-up page; the password is asked for, hidden):

```bash
docker compose -f infra/docker-compose.yml exec api python -m app.cli create-user --email you@example.com --role admin
```

Roles: `viewer` (read only), `reviewer` (also upload, correct, reprocess, compare), `admin`.

**4. Open it and upload something:**

| What | URL |
| --- | --- |
| Web UI | <http://127.0.0.1:3000> (landing page; the workspace is at `/overview`) |
| API docs (Swagger) | <http://127.0.0.1:8000/docs> |
| Flower (task queues) | <http://127.0.0.1:5555> |

Sign in and drop a batch on the **Overview** (`/overview`, the upload page). Spreadsheets (XLSX,
XLS, CSV) are processed end to end
without an API key. Their columns are mapped by name: invoice number, date, supplier, customer,
subtotal, tax, total, currency, and optional line columns (description, quantity, unit price,
amount). Anything uncertain or inconsistent lands in **Review**.

**Stop:** `docker compose -f infra/docker-compose.yml down` keeps the data; add `-v` to delete it.

With GNU make (Linux, macOS, WSL, Git Bash), step 2 is `make up` and step 3 is
`make user EMAIL=you@example.com ROLE=admin`. Run `make` to list every target.

---

## Tour of the UI

An editorial, glass-card interface in light and dark, with one accent colour: the highlighter
green that marks evidence. The design system is described in [docs/UI_STYLE.md](docs/UI_STYLE.md).

**Landing page.** The public front page at `/`: what DocAudit does, the pipeline as a short
animation, and one way in. No workspace navigation until you sign in.

![Landing page](docs/images/screens/landing.png)

**Overview.** The workspace home (`/overview`) is the upload page: drop PDFs, scans or
spreadsheets, see each file's progress through the pipeline, and see what is waiting for review
in the card beside it.

![Overview with the upload drop zone](docs/images/screens/overview.png)

**Review screen.** The page on the left, the fields on the right. "Evidence" marks where a value was
read. A failed check shows what the rule expected next to what is printed. Here the total doesn't
add up: 569.40 + 42.71 is 612.11, but the invoice says 622.11.

![Review screen](docs/images/screens/review-screen.png)

**Compare.** Two invoice registers side by side. Four invoices match, one total differs by 27.00,
and each side has one invoice the other doesn't.

![Compare](docs/images/screens/compare.png)

There are also these screens:

- [**Review queue**](docs/images/screens/review-queue.png): filter by failed check or supplier.
- [**Search**](docs/images/screens/search.png): "furniture for the office" finds the "Office chair"
  lines by meaning.
- [**Dashboard**](docs/images/screens/dashboard.png): processing times, success rate and open issues
  by check.
- **Documents:** every upload with its status and processing history; reviewers can retry or
  delete a document.
- [**Sign in**](docs/images/screens/login.png): email and password, next
  to a short animation of the pipeline.
- [**Dark mode**](docs/images/screens/review-screen-dark.png): one click in the header; the new
  theme opens from the button.

Motion is kept to what explains something: buttons and tabs move on springs, counters run up to
their value, and three moments (an upload finishing, an invoice saved, an invoice marked reviewed)
get a short drawn effect from [sakuga-vfx](https://github.com/finktheartist/sakuga-vfx) (MIT). All
of it is switched off when the system asks for reduced motion.

---

## Architecture

![System architecture](docs/images/architecture.png)

- **web**: Next.js 16 (App Router, TypeScript, TanStack Query, shadcn/ui). It proxies `/api`, so the
  browser only talks to one origin.
- **api**: FastAPI, async. Routers are thin; logic lives in `services/` and `pipeline/`.
- **worker**: Celery. It runs ingestion, OCR, extraction, validation, indexing and comparisons.
  Every stage writes a `processing_events` row (timings, token usage, IDs only, never document text).
- **PostgreSQL 16** holds everything: relational data, JSONB evidence, full-text search,
  trigram matching (`pg_trgm`) and vectors (`pgvector`, HNSW).
- **Claude** (`claude-opus-5-5`) is the only external call. It sits behind an `LLMClient` interface;
  tests use a fake.

The diagrams (system, pipeline and database) are in [docs/architecture.md](docs/architecture.md).
The full schema is in [docs/schema.sql](docs/schema.sql), and the original design and its
deviations in [DESIGN.md](DESIGN.md).

---

## Design decisions

| Decision | Why |
| --- | --- |
| The LLM copies values **as printed**; code normalizes them | LLMs quietly "fix" numbers and reformat dates. Copying keeps the model's job checkable, and parsing `1.234,56` or `03/04/2026` is deterministic code that flags ambiguity instead of guessing. |
| **Evidence check** on every value | The quote must be found in the page text, and the value must be inside the quote at that place. Otherwise the value is removed and flagged. This is what makes "never invent" enforceable rather than a prompt instruction. |
| Computed numbers live only in `validation_issues.expected` | An extracted field always means "this is printed". A reviewer sees both numbers and decides. |
| Money is `Decimal` / `NUMERIC(18,4)` / a JSON string | No float anywhere. Line quantities and unit prices are `NUMERIC(20,6)`; a value that doesn't fit is flagged, never rounded. |
| Rounding tolerance per printed figure, not a percentage | A first design allowed 0.5% of the amount. The evaluation showed that let a 1,100 BDT error on a 284,900 line pass. Now it is half a cent per rounded figure. |
| **One PostgreSQL** for data, search and vectors | Fewer moving parts than a separate search engine and vector database, with transactions across all of it. |
| Celery + Redis, **idempotent stages** | Each stage replaces its own rows (delete-then-insert), so a retry or reprocess never duplicates data. `acks_late` plus a poison-message guard. A 429 or 5xx from the LLM re-queues the task, and it resumes at extraction without redoing OCR. |
| Segment with heuristics first | One extraction call per invoice, not per page. The LLM sees only the pages heuristics can't place, at low effort. |
| Prompts are versioned files | `extract_invoice_v1.md` and so on; the version is stored on every invoice, and the file's sha256 is pinned in code and tests. Document text goes in delimited `<document>` tags with tag-like text defused (prompt-injection hygiene), and the reply must match a JSON schema. |
| Duplicates only **within the same kind of source** | An accounting export listing the invoices you also uploaded as PDFs isn't a duplicate; comparing those two is what cross-verification is for. (Also found by the evaluation.) |
| Local embeddings (all-MiniLM-L6-v2, ONNX) | Semantic search sends no document text to any API, and costs nothing per query. |
| `pypdfium2` instead of PyMuPDF; no pandas | PyMuPDF is AGPL. pandas turns money into floats and `00123` into `123`. |
| Uploads checked by **magic bytes** | The extension is ignored: a PNG named `.pdf` is read as an image, and an unknown binary is refused. Files are stored under UUID keys, never under the user's file name. |
| Corrections need `If-Match` | Optimistic locking: two reviewers can't silently overwrite each other (412). Every change is kept in an append-only audit trail, and the invoice is re-validated. |

**Security:**

- **Login:** Argon2id password hashes. JWT (HS256) with the user re-read on every request, so a
  deactivated user is locked out immediately.
- **Abuse limits:** rate limits on login and on every endpoint. Upload size and file-count limits.
- **Isolation:** security headers. Docker ports are bound to 127.0.0.1. Containers run as non-root.
- **Secrets and logs:** secrets only from `.env`. Logs carry IDs, never document content.

---

## Evaluation

`eval/generate_dataset.py` builds a deterministic synthetic dataset: **71 files and 96 invoices**
with exact ground truth.

- **Documents:** text PDFs, degraded JPEG/TIFF scans, scanned PDFs and a 12-invoice PDF.
- **Spreadsheets:** XLSX and CSV registers.
- **Duplicates and broken files:** duplicates, plus corrupted, encrypted, empty and mislabelled
  files.
- **Planted calculation errors:** wrong totals and wrong line amounts.

`eval/run_eval.py` runs it through the production pipeline and scores the result.

This project was built and evaluated at zero API cost, so the evaluation reported here uses the
**free rules extractor** (`LLM_PROVIDER=rules`, see [Free mode](#free-mode-no-api-key)) in place
of the LLM. It reads generic invoice labels, not this dataset's, and never sees the ground truth.
The run also measures the rest of the pipeline: OCR, the evidence check, normalizing, validation,
duplicates and the failure handling. The invoices are synthetic and use clean `Label: value`
layouts, so treat the extraction numbers as a regression floor, not as accuracy on real invoices.

| Metric (rules extractor, [full report](eval/reports/EVALUATION_rules_baseline.md)) | Value |
| --- | --- |
| Field accuracy, nulls included | 99.4% |
| Hallucination rate (a value where the document has none) | 0.0% |
| Line items precision / recall | 100% / 100% |
| Planted errors caught (total, line amount, duplicate) | 22 / 22, no false alarms |
| Files ending as expected (processed, or the right error code) | 71 / 71 |
| OCR time per page, p50 / p95 | 2.43 s / 3.05 s (text layer: 0.14 s) |

The misses are 3 totals and currencies on low-quality JPEG scans, where OCR read the taka sign as
`8` or `&` (`Grand Total: 8 29,913.22`). Those fields were left empty instead of guessed.

Run it yourself:

```bash
cd backend
uv run python ../eval/generate_dataset.py
uv run python ../eval/run_eval.py --llm rules             # free
uv run python ../eval/run_eval.py --llm claude --yes      # real Claude calls: costs money
```

---

## API

Swagger UI with every schema: <http://127.0.0.1:8000/docs>. Everything under `/api/v1` needs a
token. Errors always look like `{"error": {"code", "message", "details"}}`.

| Method and path | What |
| --- | --- |
| `POST /auth/login`, `GET /auth/me` | Log in (returns a bearer token), current user |
| `POST /documents` | Upload one or more files (multipart `files`); 202 with the new document IDs |
| `GET /documents`, `GET /documents/{id}` | List, status and progress |
| `GET /documents/{id}/events`, `/events/stream` | Processing history; live progress (Server-Sent Events) |
| `GET /documents/{id}/results` | Invoices, line items and validation issues |
| `GET /documents/{id}/pages/{n}`, `/pages/{n}/image` | Page text; page preview (PNG) |
| `POST /documents/{id}/reprocess`, `POST /jobs/reprocess-failed` | Run again |
| `DELETE /documents/{id}` | Delete a document with its pages, invoices, history and stored file |
| `GET /invoices` | Find invoices: `supplier`, `number`, `q`, `date_from`, `date_to`, `amount_min`, `amount_max`, `currency`, `status`, `rule_code`, `sort` |
| `GET /invoices/{id}`, `GET /invoices/{id}/corrections` | Detail (with an `ETag`), audit trail |
| `PATCH /invoices/{id}` | Correct fields and/or mark reviewed; needs `If-Match: <version>` |
| `POST /validation-issues/{id}/resolve` | Mark an issue as checked |
| `POST /cross-verifications`, `GET /cross-verifications/{id}` | Compare two documents; matches and field differences |
| `GET /search?q=...&mode=keyword\|semantic\|hybrid` | Search page text |
| `GET /export/invoices.csv` | Invoices as CSV (same filters as `/invoices`) |
| `GET /stats` | Dashboard counters |

A full round trip with `curl` (bash; in PowerShell use `curl.exe` and `$env:` variables):

```bash
API=http://127.0.0.1:8000/api/v1
TOKEN=$(curl -s -X POST $API/auth/login -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"..."}' | python -c "import sys,json; print(json.load(sys.stdin)['access_token'])")
AUTH="Authorization: Bearer $TOKEN"

curl -s -H "$AUTH" -F "files=@invoice.pdf" -F "files=@ledger.xlsx" $API/documents   # 202
curl -s -H "$AUTH" $API/documents/<document_id>              # status, pages_done / page_count
curl -s -H "$AUTH" $API/documents/<document_id>/results      # invoices + evidence + issues

curl -s -H "$AUTH" "$API/invoices?status=needs_review&rule_code=AMBIGUOUS_DATE"
curl -s -H "$AUTH" -X PATCH $API/invoices/<invoice_id> -H 'If-Match: "1"' \
  -H "Content-Type: application/json" \
  -d '{"changes": {"invoice_date": "2026-04-03"}, "reason": "supplier confirmed day/month", "status": "reviewed"}'

curl -s -H "$AUTH" -X POST $API/cross-verifications -H "Content-Type: application/json" \
  -d '{"left_document_id": "<pdf_id>", "right_document_id": "<xlsx_id>"}'
curl -s -H "$AUTH" "$API/search?q=office+chair&mode=hybrid"
curl -s -H "$AUTH" "$API/export/invoices.csv?status=reviewed" -o invoices.csv
```

---

## Configuration

All settings come from `.env`, which is never committed. [`.env.example`](.env.example) lists every
variable with a comment, and a test keeps it in sync with the code. The ones you are most likely to
change:

| Variable | What it is |
| --- | --- |
| `LLM_PROVIDER` | `claude` (default) or `rules`: free extraction without an API key |
| `ANTHROPIC_API_KEY` | Claude API key, used for extraction when `LLM_PROVIDER=claude` |
| `LLM_MODEL`, `LLM_EFFORT` | Model (`claude-opus-5-5`) and reasoning effort (`high`) |
| `JWT_SECRET`, `ACCESS_TOKEN_MINUTES` | Signing key and lifetime of login tokens |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Database credentials for the container |
| `DATABASE_URL`, `REDIS_URL` | Connection strings for running outside Docker |
| `MAX_UPLOAD_MB`, `MAX_FILES_PER_UPLOAD` | Upload limits (200 MB per file, 50 files by default) |
| `TASK_SOFT_TIME_LIMIT_S` | Time limit per document (900 s), then `failed` with `TIMEOUT` |
| `OCR_LANGUAGES`, `TESSERACT_CMD` | Tesseract languages (`eng+ben`: English and Bangla; one that isn't installed is skipped with a warning); path to `tesseract` if it isn't on PATH |
| `DATE_ORDER_DEFAULT` | `DMY` or `MDY`, for dates the document itself doesn't settle |
| `CURRENCY_DEFAULTS` | What a shared symbol means when nothing printed settles it (`$=USD`; e.g. `$=USD,¥=JPY,Rs=INR`). Stored and flagged `AMBIGUOUS_CURRENCY` for review |
| `SEMANTIC_SEARCH_ENABLED` | Local embeddings (a ~90 MB model download on first use) |
| `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_LOGIN` | Requests per minute per user; login attempts |
| `*_HOST_PORT` | Change if 5433 / 6379 / 8000 / 3000 / 5555 are taken |

### Free mode (no API key)

Set `LLM_PROVIDER=rules` in `.env` and restart (`make up`). PDFs and images are then read by
label rules ([`rules_client.py`](backend/app/pipeline/extract/rules_client.py)) instead of
Claude, at no cost and in milliseconds per invoice. OCR (OpenCV + Tesseract), the evidence
check, normalizing and validation run exactly as with Claude. Invoices show
`extraction_method: rules` and model `rules-v1`.

It reads:

- labels with their value on the same line (`Total Due: 1,150.00 USD`, `VAT 15%: 150.00`,
  `Total ..... 99.00`), several per line (`Invoice No: 42   Date: 01/03/2026`)
- a value on the line under its label (`Bill To:` or `To:` then `Globex Corp`)
- a row of labels over a row of values (`Subtotal  VAT  Total` then `100.00  15.00  115.00`)
- line-item tables under a header such as `Description  Qty  Unit Price  Amount`, with number
  columns before or after the description (`Hrs/Qty  Service  Rate  Adjust  Sub Total`), extra
  columns such as discounts read past, and a description that wraps onto a second line
- English and Bangla labels (`মোট`, `তারিখ`, `চালান নং`, `প্রেরকের নাম`, `প্রাপকের নাম`), Bangla
  digits (০-৯), lakh amounts (`Tk. 1,00,000/-`), taka as `৳`, `Tk`, `Taka`, `টাকা` or `BDT`
- delivery challans (title "Delivery Challan" / "ডেলিভারি চালান", even with OCR typos): the
  challan number, date, sender (প্রেরক) and receiver (প্রাপক). Truck, D.O., phone and licence
  numbers are told apart from the challan number. A challan needs no total or currency; one
  whose values are all handwritten and unreadable is still kept, empty, to fill in from the
  photo in Review
- the currency printed with the amounts. A symbol several currencies share (`$`) is settled by
  a code printed elsewhere on the invoice (`All amounts in AUD`), otherwise by
  `CURRENCY_DEFAULTS` (flagged for review)

What it doesn't read stays empty and the invoice goes to review. That includes wording it
doesn't list, values placed only by position, and descriptions that wrap onto more than two
lines. It never guesses or computes a value. The supplier is the one unlabelled read: the
first line at the top that looks like a name, never on a challan (its letterhead is often the
carrier) and never when the page has no invoice number, date or amount.

**Handwriting.** Tesseract reads print. Handwritten numbers, dates and names on challans and
cash memos are mostly unreadable to it, so they come back empty for review (a number with a
digit read as `]` is rejected rather than kept short). Reading handwriting needs a vision
model looking at the page image, which this project does not include yet.

---

## Local development

For a faster edit loop, run Postgres and Redis in Docker and the rest on your machine. You need
Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 20+, Docker, and
[Tesseract 5](https://tesseract-ocr.github.io/tessdoc/Installation.html).

> If the full Docker stack is running, stop it first: the API and web containers use the same
> ports, and two workers would take jobs from the same queue.

From the repo root, once:

```bash
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres redis
cd backend && uv sync && uv run alembic upgrade head && cd ..
cd frontend && npm install && cd ..
```

Then one terminal each, from the repo root:

```bash
cd backend && uv run uvicorn app.main:app                                     # API :8000
cd backend && uv run celery -A app.workers.celery_app worker -l info \
  -Q ingest,ocr,llm,default --pool=solo                                       # worker
cd frontend && npm run dev                                                    # web :3000
```

`--pool=solo` is needed on Windows only. The frontend forwards `/api` to `API_URL` (default
`http://127.0.0.1:8000`).

---

## Tests and CI

![tests](docs/test-results/tests-badge.svg) ![coverage](docs/test-results/coverage-badge.svg)

**1,332 tests, all passing (2026-11-29).** Coverage is from the last full report in
[docs/test-results/](docs/test-results/README.md), with the environment, counts by area and
coverage per package.

| Suite | Tests | Coverage (last full report) |
| --- | ---: | ---: |
| Backend: unit, integration (real Postgres), API (fast suite) | 1,227 | 91.5% (statements + branches) |
| Frontend: components and client logic | 105 | 37.5% lines |

The tests cover:

- **Every parser and rule**, with table-driven cases: credit notes, rounding, taka formats.
- **Every failure scenario:** corrupted, encrypted and zero-byte files, wrong extensions,
  unreadable images, LLM timeouts and 429s, malformed LLM JSON.
- **Idempotent re-runs, the API contract, and the migrations** both ways.

No test calls the real Claude API unless it is run with `--live-llm`.

```bash
make lint test       # ruff, mypy --strict, eslint, tsc + fast tests (Postgres must be up: make db)
make test-report     # everything with coverage -> docs/test-results/
```

Without make: `cd backend && uv run pytest -m "not slow and not live_llm"` and
`cd frontend && npm test`.

[**CI**](.github/workflows/ci.yml) runs on every push and pull request. It runs the same `make`
targets against real Postgres (pgvector), Redis and Tesseract, then the frontend production build,
and checks the Compose file.

---

## Limitations and what's next

- **Scanned 1000-page PDFs:** OCR costs ~1–3 s per page, so a fully scanned 1000-page PDF exceeds
  the 15-minute task limit and ends as `TIMEOUT`. Text-layer PDFs of that size are fine
  (~0.25 s/page). The fix is designed but not built: fan out page batches with a Celery chord.
- **No measured LLM accuracy yet.** The evaluation above uses the free rules extractor on
  synthetic data, and real invoices are messier. With an API key, `run_eval.py --llm claude --yes` measures
  Claude on the same dataset (about 100 calls, roughly $5–10).
- **Bangla: print yes, handwriting no.** Printed Bangla text, labels and digits are read
  (Tesseract `ben`); English month names only; handwriting is not read reliably (see Free mode).
- **No periodic sweeper:** a document queued while Redis was down stays `queued` until it is
  reprocessed.
- **Local file storage** (a Docker volume) only, and no S3 adapter. Single tenant, no SSO.
- **Spreadsheet formulas** saved without a cached result (files written by scripts, not by Excel)
  read as empty.
- **Frontend tests:** the review, search and compare screens need more component tests (37% line
  coverage).
- **Possible extra cross-check:** regex pre-extractors to check the LLM independently.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `failed to connect to the docker API` | Docker isn't running. Start it and wait for "Engine running" |
| Docker build fails with `input/output error`, or Docker Desktop "is unable to start" | The drive holding Docker's disk image is full. Free space, or move the image to another drive: Docker Desktop → Settings → Resources → Advanced → *Disk image location* |
| Slow or hanging database connections | Use `127.0.0.1`, not `localhost` (localhost may try IPv6 first) |
| Port 5432 in use | A local PostgreSQL. DocAudit's is published on **5433** for this reason |
| Port 8000 or 3000 in use | The Docker `api`/`web` containers, or a local process: stop one |
| PDFs fail with `LLM_FAILED` | `ANTHROPIC_API_KEY` is missing or invalid (the event says which) |
| Celery hangs on Windows | Add `--pool=solo` |
| `TesseractNotFoundError` | Install Tesseract, or set `TESSERACT_CMD` to its full path |
| `make: command not found` on Windows | `winget install ezwinports.make`, run from Git Bash, or use the plain commands |

---

## More documentation

- [docs/architecture.md](docs/architecture.md): system, pipeline and database diagrams
- [docs/UI_STYLE.md](docs/UI_STYLE.md): the UI design system: colours, type, glass, motion
- [docs/schema.sql](docs/schema.sql): the database DDL, generated from the migrations
- [DESIGN.md](DESIGN.md): the design: schema, validation rules, API, deviations
- [PLAN.md](PLAN.md): the plan, the technology choices and why
- [docs/PROMPTS.md](docs/PROMPTS.md): every LLM prompt, versioned
- [docs/test-results/](docs/test-results/README.md): the latest full test run
- [eval/reports/](eval/reports/EVALUATION_rules_baseline.md): evaluation reports
- [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md): where AI assistance was used, and what was reviewed
- [docs/UI_STYLE.md](docs/UI_STYLE.md): design tokens for the frontend
- [AGENTS.md](AGENTS.md): rules for AI coding agents working in this repo

## License

[MIT](LICENSE)
