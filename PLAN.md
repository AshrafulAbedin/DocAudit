# DocAudit — Project Plan

> AI-Powered Document Intelligence System (Care Guide — AI Engineer assessment, 5-day deadline)

> This is the plan written before the build, kept as written. A few choices changed along the
> way: Next.js 16 instead of 15, `fastembed` with all-MiniLM-L6-v2 (ONNX) instead of
> `sentence-transformers`, no Celery Beat or page-batch chord yet, a seeded generator instead of
> Faker. The system as built: [docs/architecture.md](docs/architecture.md); the deviations and
> their reasons: [DESIGN.md](DESIGN.md) §5.

## 1. What the company actually wants

Strip away the wording and the brief asks for **one pipeline plus four surfaces**:

| They said | What it really means | Where it's judged |
|---|---|---|
| Thousands of docs/day, PDFs ~1000 pages | Must be **async, page-parallel, horizontally scalable**. A 1000-page PDF cannot be one synchronous request or one LLM call. | Architecture, Task 4 |
| PDF, JPG, PNG, TIFF, XLSX, XLS, CSV | Format router → text-layer extraction / OCR / spreadsheet parser | Task 1 |
| Poor image quality, corrupted files | Image preprocessing + **graceful failure** with clear error codes (never crash the worker) | Task 1, Task 7 |
| Extract invoice fields + line items | LLM structured extraction with a strict JSON schema | Task 2 |
| "Without inventing values" | `null` + confidence + **evidence (source quote + page)**, verified against source text | Task 2 — *the most important sentence in the brief* |
| Verify financial calculations | Deterministic rule engine: line sums, subtotal + tax = total, duplicates | Task 3 |
| PDF–PDF and PDF–Excel cross verification | Match the same invoice across two sources and diff the fields | Scenario (easy to miss — do it!) |
| Enter into internal systems | REST API + export (CSV/JSON) | Task 4 |
| Searchable | Keyword filters + full-text + semantic (vector) search | Task 5 |
| Humans fix mistakes | Review queue, manual corrections with audit trail, re-validation | Task 6 |
| Prove it works | Tests + labeled dataset + **real measured numbers** | Task 7 |
| Performance, scalability, reliability, security | Queue + workers, retries, idempotency, auth, file-safety, CI security scans | Everything |

The reviewers will be checking **honesty** (real metrics, no invented values, AI-use disclosure) as much as features.

## 2. Tech stack and why

| Layer | Choice | Why (put this reasoning in the README) |
|---|---|---|
| API | **Python 3.12 + FastAPI** | OCR, pandas and LLM tooling are all Python. One language for API and workers means less glue. The brief allows alternatives if explained. |
| Background jobs | **Celery + Redis** | Mature retries, chords for page fan-out, rate limits. (The Python counterpart of BullMQ.) |
| DB | **PostgreSQL 16 + pgvector** | Relational data (invoices ↔ line items ↔ issues) plus JSONB plus vectors in one database. Fewer moving parts than a separate vector DB, and still a "vector database". |
| Keyword search | Postgres `tsvector` + GIN + `pg_trgm` | Full-text and fuzzy supplier/invoice-number match with no extra service |
| Digital PDF | **pypdfium2** (PDFium) | Fast, gives the text layer per page, renders pages to images for OCR. Apache-2.0/BSD; PyMuPDF was dropped because it is AGPL-3.0 |
| OCR | **Tesseract (pytesseract)** + OpenCV preprocessing; optional PaddleOCR | Free, runs locally, gives per-word confidence. Preprocessing handles poor quality. |
| Spreadsheets | **openpyxl (xlsx) + xlrd (xls) + csv**, `charset-normalizer` for non-Latin CSV encodings, `defusedxml` | Multi-sheet, encoding/delimiter sniffing. No pandas for reading: it turns money into float and "00123" into 123 |
| LLM | **Claude API** (`claude-opus-5-5`, structured outputs = JSON-schema-constrained replies; forced tool use is rejected on this model), provider-abstracted | Strong at structured extraction. Wrapped behind an interface so it can be swapped or mocked. |
| Embeddings | Local `sentence-transformers` (e.g. `bge-small-en-v1.5`, 384-dim) | No extra API key, no document data sent out for embeddings, cheap |
| Frontend | **Next.js 15 (App Router) + TypeScript + Tailwind + shadcn/ui + TanStack Query** | Fast to build, looks professional |
| Infra | Docker Compose (api, worker, beat, postgres, redis, frontend, flower) | `docker compose up` runs the whole system |
| CI/CD | GitHub Actions → GHCR images → optional deploy | See §8 |

## 3. Processing pipeline (high level)

```
upload ─► validate & store (sha256 dedupe) ─► detect type ─┬─ PDF  ─► split pages ─► per-page: text layer? ── yes ─► text
                                                           │                                   └─ no ─► render 300dpi ─► preprocess ─► OCR
                                                           ├─ IMG/TIFF ─► per-frame preprocess ─► OCR
                                                           └─ XLS/XLSX/CSV ─► per-sheet parse ─► header detect ─► column mapping
             ─► segment pages into invoices (1 PDF may contain many invoices)
             ─► LLM extraction (per invoice segment, JSON schema, evidence)
             ─► evidence verification (drop/flag values not found in source)
             ─► normalize (dates, money → Decimal, currency ISO-4217)
             ─► validation rules ─► needs_review flag
             ─► embeddings + search index
             ─► (optional) cross-verification against another doc/spreadsheet
```

Each stage writes a `processing_events` row, so the UI can show live progress and the history is kept.

## 4. Handling the 1000-page PDF (the scale question)

1. **Never load the whole thing into one task.** Split it into page batches of 25 and fan out with a Celery `chord`. Workers scale horizontally.
2. **OCR only the pages that need it.** If a page's text layer has fewer than ~30 meaningful characters, it's a scan and gets OCR. Otherwise the text layer is used (orders of magnitude faster).
3. **Segment before calling the LLM.** Find invoice boundaries with cheap heuristics first ("Invoice No", "Page 1 of N", a new supplier header). Use a small/cheap LLM classification only for ambiguous pages. Then make one extraction call per invoice, not per document.
4. **Bounded concurrency to the LLM** (Celery rate limit plus a semaphore), with retries and exponential backoff on 429/5xx.
5. **Idempotent and resumable.** Page results are persisted, so a reprocess after a crash skips finished pages.
6. **Streaming progress.** `pages_done / page_count` is pushed via SSE or polling.

## 5. "Don't invent values" strategy (Task 2)

- The JSON schema allows `null` for every field. The prompt says explicitly: *return null if not present; never compute or guess*.
- Every field returns `{value, confidence, evidence: {page, quote}}`.
- **Post-check:** the `quote` must fuzzily appear in that page's source text, and the value must be derivable from the quote. If not, set it to null and raise a `LOW_CONFIDENCE` / `UNVERIFIED_EVIDENCE` issue.
- Regex/rule pre-extractors (invoice no, dates, totals) cross-check the LLM. Disagreement means flag for review.
- Computed values (e.g. subtotal from line sums) are **never written into extracted fields**. They live only in validation `expected` columns.
- Prompts are versioned (`prompt_version` is stored on each invoice) and listed in `docs/PROMPTS.md`.

## 6. Validation and cross-verification (Task 3 + scenario)

Rules are deterministic Python, not the LLM. Full list in [DESIGN.md](DESIGN.md#validation-rules). They cover: missing required fields, unparseable or negative numbers, line math (`qty × unit_price ≈ amount`), `Σ lines ≈ subtotal`, `subtotal + tax (− discount + shipping) ≈ total`, unusual tax rate, invalid or future dates, unknown currency, exact and fuzzy duplicates, low OCR/LLM confidence.

**Cross verification:**
- **PDF ↔ PDF:** e.g. an invoice vs. a delivery note/PO, or two copies. Match by normalized `(supplier, invoice_number)`, falling back to `(supplier, total, date ± 3 days)`.
- **PDF ↔ Excel:** e.g. invoices vs. an accounts-payable ledger. Map spreadsheet rows to invoice records, match as above, then produce a field-level diff with tolerance. Report `matched`, `mismatched` (with diffs), `missing_in_left`, and `missing_in_right`.

## 7. Evaluation plan (Task 7)

**Dataset (`eval/`):**
- ~60 **synthetic invoices** generated by a script (Faker + ReportLab) with exact ground-truth JSON. They cover varied layouts, currencies, and missing fields.
- Degraded copies of a subset as **scanned images**: rotation, blur, noise, low DPI, JPEG artifacts.
- A **multi-invoice PDF** (e.g. 200+ pages) for throughput timing.
- **Spreadsheets:** multi-sheet XLSX, legacy XLS, CSVs with different delimiters and encodings.
- **Corrupted files:** truncated PDF, wrong extension, zero-byte file, password-protected PDF.
- **Injected errors:** wrong totals and duplicates, to measure validation precision and recall.
- Optional: a sample of a public dataset (SROIE / CORD / FATURA) for real-world receipts and invoices. Cite its license.

**Metrics reported (actual measured numbers, with the environment stated):**
- Field-level accuracy per field (exact match after normalization; money within 0.01)
- Line-item precision / recall / F1
- Null-handling: hallucination rate = fields returned non-null where ground truth is null
- Document success rate, failure rate (and failure reasons broken down)
- Processing time: p50/p95 per page (text vs OCR), per document, pages/min throughput
- Validation rule precision/recall on injected errors
- LLM tokens and estimated cost per invoice

The output is `eval/reports/EVALUATION.md` plus JSON, generated by `make eval`.

## 8. CI/CD (GitHub Actions)

| Workflow | Trigger | Jobs |
|---|---|---|
| `ci.yml` | PR + push | backend: ruff, mypy, pytest (Postgres+pgvector & Redis service containers, Tesseract via apt), coverage. frontend: eslint, `tsc --noEmit`, vitest, `next build` |
| `e2e.yml` | PR to main | `docker compose up`, then a Playwright smoke test (upload → processed → correct a value) |
| `security.yml` | PR + weekly | CodeQL, `pip-audit`, `npm audit`, gitleaks, Trivy image scan |
| `eval.yml` | manual + nightly | Run the eval set with the LLM **mocked** (deterministic) and, if the secret exists, live. Upload the report as an artifact. |
| `release.yml` | tag `v*` / main | Build and push images to GHCR. Optional deploy (Render/Railway/Fly.io or a VM via SSH + compose). |

Plus: Dependabot, PR template, branch protection on `main`, and README badges (CI, coverage, license).

## 9. 5-day schedule

| Day | Goal | Done when |
|---|---|---|
| **1** | Skeleton + ingestion | Compose stack runs. Upload → stored → Celery job → per-page text/OCR saved. Spreadsheet parsing works. CI green. |
| **2** | AI extraction + validation | LLM extraction with evidence + null handling. Rule engine. Duplicates. Cross-verification v1. Unit tests. |
| **3** | API + search + frontend core | All endpoints, keyword + semantic search, upload page with progress, document detail view |
| **4** | Review UX + eval | Correction form + audit trail, review queue, cross-verify UI. Dataset generator + eval script. Real metrics. |
| **5** | Polish + deliverables | README, diagrams, schema, security pass, e2e test, record walkthrough, AI disclosure, tag `v1.0.0`, submit |

Leave **day 5 afternoon** free for the video and buffer. Don't build new features on day 5.

## 10. Out of scope (state this honestly in the README)

- Multi-tenant org isolation, SSO
- Handwriting recognition beyond what Tesseract does
- Production-grade object storage (MinIO/S3 adapter stubbed; local volume used)
- Fine-tuned extraction models
