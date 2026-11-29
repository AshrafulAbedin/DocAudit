# DocAudit — Architecture & Database Schema

> This is the design written before the build. **As built**, with diagrams generated from the
> real schema: [docs/architecture.md](docs/architecture.md), full DDL in
> [docs/schema.sql](docs/schema.sql). Where the two differ, the deviations are listed in §5.

## 1. Architecture

```mermaid
flowchart LR
    U[User / Browser] -->|HTTPS| FE[Next.js Frontend]
    FE -->|REST + SSE, JWT| API[FastAPI API]
    EXT[Internal systems] -->|REST, API key| API

    API -->|metadata, results, search| PG[(PostgreSQL 16<br/>+ pgvector + pg_trgm)]
    API -->|enqueue| R[(Redis<br/>broker + progress)]
    API -->|write files| FS[(File storage<br/>local volume / S3)]

    R --> W1[Celery Worker: ingest/OCR<br/>CPU-bound, autoscale]
    R --> W2[Celery Worker: LLM/extract<br/>IO-bound, rate-limited]
    BEAT[Celery Beat] -->|retry stale / cleanup| R

    W1 --> FS
    W1 --> PG
    W2 -->|structured outputs / JSON schema| LLM[LLM API]
    W2 --> EMB[Local embedding model]
    W2 --> PG
    FLOWER[Flower monitoring] --- R
```

### Processing sequence

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Q as Redis/Celery
    participant W as Worker
    participant DB as Postgres
    UI->>API: POST /documents (files[])
    API->>API: magic-byte check, size limit, sha256
    API->>DB: insert documents (status=queued)
    API->>Q: process_document(id)
    API-->>UI: 202 {document_ids}
    Q->>W: process_document
    W->>DB: pages via text layer / OCR (chord over page batches)
    W->>W: segment → extract (LLM) → verify evidence → normalize
    W->>DB: invoices, line_items, validation_issues, chunks(embeddings)
    W->>DB: processing_events per stage
    UI->>API: GET /documents/{id}/events (SSE)
    API-->>UI: progress %, stage, status
```

### Worker queues

| Queue | Tasks | Concurrency |
|---|---|---|
| `ingest` | file type detection, PDF split, text-layer extraction, spreadsheet parsing | prefork, = CPU cores |
| `ocr` | preprocessing + Tesseract per page batch | prefork, = CPU cores |
| `llm` | segmentation, extraction, embeddings | higher concurrency, rate-limited |
| `default` | validation, cross-verification, reindex | small |

**Reliability:** `acks_late=True`, `task_reject_on_worker_lost=True`, max 3 retries with exponential backoff, a per-task time limit, and idempotent tasks keyed by `(document_id, stage, page_range)`. Poison files end as `failed` with an `error_code`, never as an infinite retry loop.

### Document state machine

```
queued → ingesting → ocr → extracting → validating → completed
                                                   ↘ needs_review
any → failed (error_code)     failed → queued (via reprocess)
```

## 2. Database schema

```mermaid
erDiagram
    users ||--o{ upload_batches : creates
    upload_batches ||--o{ documents : contains
    documents ||--o{ pages : has
    documents ||--o{ chunks : has
    documents ||--o{ invoices : yields
    documents ||--o{ processing_events : logs
    invoices ||--o{ line_items : has
    invoices ||--o{ validation_issues : has
    invoices ||--o{ corrections : audited_by
    cross_verifications ||--o{ cross_verification_results : has
    invoices ||--o{ cross_verification_results : matched_in
```

### Tables

**users**: `id uuid pk`, `email citext unique`, `password_hash`, `role enum(admin, reviewer, viewer)`, `created_at`

**upload_batches**: `id uuid pk`, `user_id fk`, `created_at`, `file_count`

**documents**
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| batch_id | uuid fk | |
| original_filename | text | display only, sanitized |
| storage_key | text | uuid-based path, never the user filename |
| sha256 | char(64) | index. Same file re-uploaded → reuse result / flag duplicate |
| mime_type | text | from magic bytes, not the extension |
| file_type | enum(pdf, image, tiff, xlsx, xls, csv) | |
| size_bytes | bigint | |
| page_count | int | pages, frames or sheets |
| pages_done | int | progress |
| status | enum (see state machine) | index |
| error_code | text null | `CORRUPTED_FILE`, `ENCRYPTED_PDF`, `UNSUPPORTED_TYPE`, `OCR_FAILED`, `LLM_FAILED`, `TIMEOUT` |
| error_message | text null | |
| created_at / updated_at / completed_at | timestamptz | |

**pages**: `id`, `document_id fk`, `page_no int`, `sheet_name text null`, `text text`, `method enum(text_layer, ocr, spreadsheet)`, `ocr_confidence numeric(5,2) null`, `preprocess jsonb` (deskew angle, dpi…), `tsv tsvector GENERATED`, `unique(document_id, page_no, sheet_name)`, GIN(tsv)

**chunks** (semantic search): `id`, `document_id fk`, `page_id fk`, `invoice_id fk null`, `content text`, `embedding vector(384)`, HNSW index `vector_cosine_ops`

**invoices**
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| document_id | uuid fk | |
| page_start, page_end | int null | segment within PDF |
| source_sheet, source_row | text/int null | for spreadsheet rows |
| invoice_number | text null | as extracted |
| invoice_number_norm | text null | upper case, letters and digits only (`INV-2024/0042` → `INV20240042`). Index |
| invoice_date | date null | |
| supplier_name / supplier_norm | text null | trigram index on norm |
| customer_name | text null | |
| subtotal, tax, discount, shipping, total | numeric(18,4) null | **never float** |
| currency | char(3) null | ISO-4217 |
| field_confidence | jsonb | `{"total": 0.97, ...}` |
| evidence | jsonb | `{"total": {"page": 3, "quote": "TOTAL USD 1,240.00"}}` |
| extraction_method | enum(llm, rules, spreadsheet, manual) | |
| document_kind | enum(invoice, delivery_challan) | from the printed title (`extract/kind.py`); a challan expects no total or currency |
| model_name, prompt_version | text | reproducibility |
| raw_output | jsonb | raw LLM response for audit |
| status | enum(ok, needs_review, reviewed, rejected) | index |
| version | int | optimistic locking for corrections |
| search_tsv | tsvector generated | number + supplier + customer |
| created_at / updated_at | timestamptz | |

Indexes: `(supplier_norm, invoice_number_norm)` for duplicate detection, `(invoice_date)`, `(total)`, `(status)`.

**line_items**: `id`, `invoice_id fk cascade`, `line_no`, `description`, `quantity numeric(18,4) null`, `unit_price numeric(18,4) null`, `amount numeric(18,4) null`, `confidence numeric`, `evidence jsonb`

**validation_issues**: `id`, `invoice_id fk`, `rule_code text`, `severity enum(error, warning, info)`, `field text null`, `message text`, `expected text null`, `actual text null`, `resolved bool default false`, `resolved_by fk null`, `created_at`

**corrections** (audit trail, append-only): `id`, `invoice_id fk`, `field_path text` (e.g. `total`, `line_items[2].amount`), `old_value jsonb`, `new_value jsonb`, `reason text null`, `user_id fk`, `created_at`

**processing_jobs** (*not built*: the `processing_events` timeline covers it, see §5): `id`, `document_id fk`, `job_type enum(process, reprocess, extract, cross_verify, reindex)`, `celery_task_id`, `status enum(pending, running, succeeded, failed)`, `attempt int`, `started_at`, `finished_at`, `duration_ms`, `error`

**processing_events** (history/timeline): `id bigserial`, `document_id fk`, `job_id fk null`, `stage text`, `level enum(info, warn, error)`, `message text`, `meta jsonb` (timings, page ranges, token usage), `created_at`

**cross_verifications**: `id`, `left_document_id fk`, `right_document_id fk`, `kind enum(pdf_pdf, pdf_excel, excel_excel)`, `status`, `summary jsonb` (counts), `created_by`, `created_at`

**cross_verification_results**: `id`, `cross_verification_id fk`, `left_invoice_id fk null`, `right_invoice_id fk null`, `match_method enum(exact_key, fuzzy)`, `outcome enum(matched, mismatched, missing_left, missing_right)`, `diffs jsonb` (`[{field, left, right, delta}]`)

Migrations: **Alembic**. The SQL is mirrored in [`docs/schema.sql`](docs/schema.sql) for
reviewers, generated from a migrated database by `make schema`.

## 3. Extraction output contract (JSON)

```json
{
  "invoice_number": {"value": "INV-2024-0042", "confidence": 0.98, "evidence": {"page": 1, "quote": "Invoice No: INV-2024-0042"}},
  "invoice_date":   {"value": "14/03/2024", "confidence": 0.95, "evidence": {"page": 1, "quote": "Date: 14/03/2024"}},
  "supplier_name":  {"value": "Acme Supplies Ltd", "confidence": 0.93, "evidence": {...}},
  "customer_name":  {"value": null, "confidence": 0.0, "evidence": null},
  "subtotal": {"value": "1,000.00", ...},
  "tax":      {"value": "150.00", ...},
  "discount": {"value": null, ...},
  "shipping": {"value": null, ...},
  "total":    {"value": "1,150.00", ...},
  "currency": {"value": "$", ...},
  "line_items": [
    {"description": "A4 Paper", "quantity": "10", "unit_price": "50.00", "amount": "500.00", "confidence": 0.9, "evidence": {...}}
  ],
  "warnings": ["customer name not present in document"]
}
```

This is what the LLM returns (schema: `backend/app/pipeline/extract/schema.py`, prompt history: [docs/PROMPTS.md](docs/PROMPTS.md)). **Values are copied as printed**, never reformatted by the model. Normalizing (`"1,150.00"` to `Decimal("1150.00")`, `"14/03/2024"` to a date with a DMY/MDY ambiguity flag, `"$"` to an ISO code or `UNKNOWN_CURRENCY`) is deterministic code in `extract/normalize.py`, and the evidence check can then require the value to appear inside its quote. The raw reply is kept in `invoices.raw_output`; the typed columns hold the normalized values.

Money is serialized as **strings** to keep it exact. The API serves both the raw extracted value and the corrected value.

## 4. Validation rules

| Code | Severity | Rule |
|---|---|---|
| `MISSING_REQUIRED_FIELD` | error | invoice_number, invoice_date, supplier_name, total, currency is null (a delivery challan: invoice_number, invoice_date, supplier_name) |
| `MISSING_OPTIONAL_FIELD` | info | customer_name, subtotal, tax is null (a delivery challan: customer_name) |
| `INVALID_NUMBER` | error | money or quantity not readable as printed (OCR noise, two numbers, contradictory signs, > NUMERIC(18,4)). Never repaired |
| `AMBIGUOUS_NUMBER` | warning | `1,234` / `1.234` with nothing in the document to say whether the separator is thousands or decimals; read as thousands |
| `NEGATIVE_AMOUNT` | warning | negative value (allowed for credit notes, so flagged rather than rejected) |
| `LINE_AMOUNT_MISMATCH` | error | `|qty × unit_price − amount| > tol` (credit notes: magnitudes, as they print negative amounts) |
| `LINE_SUM_MISMATCH` | error | `|Σ line.amount − subtotal| > tol` |
| `TOTAL_MISMATCH` | error | `|subtotal + tax − discount + shipping − total| > tol` |
| `TAX_RATE_UNUSUAL` | warning | tax / subtotal outside 0–30% |
| `INVALID_DATE` / `FUTURE_DATE` | error / warning | unparseable, not a real date, or missing day/year (none is made up) / later than today |
| `AMBIGUOUS_DATE` | warning | numeric date where day and month are both ≤ 12 and nothing in the document settles the order; read day-first by default |
| `UNKNOWN_CURRENCY` | warning | not ISO-4217, a symbol shared by several currencies (`$`, `¥`, `Rs`, `kr`) that the amounts don't settle and `CURRENCY_DEFAULTS` doesn't cover, or conflicting symbols |
| `AMBIGUOUS_CURRENCY` | warning | a shared symbol nothing printed settles, stored as its `CURRENCY_DEFAULTS` code (`$=USD`); the alternatives are listed for the reviewer |
| `DUPLICATE_INVOICE` | error | same `(supplier_norm, invoice_number_norm)` exists |
| `POSSIBLE_DUPLICATE` | warning | same supplier + total + date ±3d, different number |
| `DUPLICATE_FILE` | info | same sha256 already uploaded |
| `LOW_CONFIDENCE` | warning | any required field confidence < 0.7 or OCR confidence < 60 |
| `UNVERIFIED_EVIDENCE` | warning | LLM quote not found in source text (value was nulled) |

Codes come from `app/pipeline/validate/codes.py`. The normalizers (`extract/normalize.py`) report `INVALID_NUMBER`, `AMBIGUOUS_NUMBER`, `INVALID_DATE`, `AMBIGUOUS_DATE`, `UNKNOWN_CURRENCY` and `AMBIGUOUS_CURRENCY`; the rule engine reports the rest. `discount` keeps its printed sign, so `TOTAL_MISMATCH` uses its magnitude.

Tolerance absorbs rounding, which is per printed figure, not a share of the amount: line math `max(0.01, (|qty| + 1) × 0.005)`, sums `max(0.02, 0.01 × lines)`. (The first design, `max(0.01, 0.005 × total)`, let a 1,100 BDT error on a 284,900 line pass; the evaluation found it.) Any `error`, or any `warning` on a required field, sets `status = needs_review`.

## 5. API surface (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/login` | JWT (JSON); `/auth/token` = OAuth2 form for the docs' Authorize button |
| GET | `/auth/me` | the logged-in user |
| POST | `/documents` | multipart multi-file upload → 202 + ids |
| GET | `/documents` | list + filters (status, type, date, needs_review), pagination |
| GET | `/documents/{id}` | metadata + status + progress |
| GET | `/documents/{id}/events` | processing history (JSON, `?after_id=`) |
| GET | `/documents/{id}/events/stream` | live progress (SSE: `processing`, `status`, `done`; Last-Event-ID resume) |
| GET | `/documents/{id}/results` | invoices + line items + issues |
| GET | `/documents/{id}/pages/{n}` | page text |
| GET | `/documents/{id}/pages/{n}/image` | page preview (PNG, PDF pages and images) |
| POST | `/documents/{id}/reprocess` | re-run (optionally `from_stage`) |
| POST | `/jobs/reprocess-failed` | bulk retry of failed documents |
| GET | `/invoices` | keyword filtering: supplier, number, date range, amount range, currency, status |
| GET | `/invoices/{id}` | detail |
| PATCH | `/invoices/{id}` | manual correction (`If-Match: version`) → audit row → re-validate |
| GET | `/invoices/{id}/corrections` | audit trail |
| POST | `/validation-issues/{id}/resolve` | mark reviewed |
| GET | `/search?q=&mode=keyword\|semantic\|hybrid` | hybrid uses Reciprocal Rank Fusion |
| POST | `/cross-verifications` | `{left_document_id, right_document_id}` |
| GET | `/cross-verifications/{id}` | results + diffs |
| GET | `/export/invoices.csv` | hand-off to internal systems |
| GET | `/stats` | dashboard counters |
| GET | `/healthz`, `/readyz` | liveness/readiness (DB, Redis) |

OpenAPI docs are served automatically at `/docs`.

Roles: `viewer` reads; `reviewer` also uploads, corrects, resolves issues, reprocesses and
starts cross-verifications; `admin` everything. Every route except `/healthz`, `/readyz` and
login needs `Authorization: Bearer <token>`. Users are created with
`python -m app.cli create-user` (no sign-up).

### Deviations from the original plan (decided while building)

- **Rate limiting:** the `limits` library directly instead of `slowapi`, so the key can be the
  user id (or the login email) instead of the client IP: behind the web app's proxy every
  browser has the same IP.
- **Embeddings:** `fastembed` (ONNX Runtime) instead of `sentence-transformers`: the same
  all-MiniLM-L6-v2 model without PyTorch in the image. Semantic indexing is best effort.
- **Dates:** a strict parser instead of `dateparser`, which fills a missing day/year from
  today and reads "yesterday" (it would invent values).
- **`processing_jobs`:** not built; the `processing_events` timeline records every run.

## 6. Security design

- **Auth:** JWT (short-lived access token) for the UI, hashed API keys for system integrations. Role checks (viewer can't correct).
- **Upload safety:** allow-list by **magic bytes**, max file size and max page count, `PIL.Image.MAX_IMAGE_PIXELS` (decompression bombs), XLSX zip-bomb guard (uncompressed size check), `defusedxml`, files stored under random UUID outside any served path, filenames sanitized, encrypted PDFs rejected with a clear code.
- **Prompt injection:** document text is passed as clearly delimited data. The model can only answer through the extraction schema (structured outputs: the API constrains the reply to the JSON schema). Its outputs are verified against the source, never executed.
- **Data:** secrets only in env / GitHub Secrets. No document content in logs (IDs only). Postgres not exposed publicly in compose. Containers run as non-root.
- **API:** CORS allow-list, rate limiting (`slowapi`), Pydantic validation on every input, parameterized SQL (SQLAlchemy), security headers.
- **Supply chain:** pinned deps, Dependabot, pip-audit/npm audit, Trivy, CodeQL, gitleaks in CI.

## 7. Scalability notes

- API is stateless, so it scales behind a load balancer. Workers scale per queue (OCR is CPU-bound and LLM is IO-bound, so they scale differently).
- Page-level fan-out means one huge PDF uses all workers instead of blocking one.
- Storage is abstracted (`LocalStorage` / `S3Storage`), so it can move to S3/MinIO.
- Back-pressure: the queue length is visible in Flower and `/stats`. Upload returns 429 if the queue exceeds a threshold.
