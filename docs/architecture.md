# DocAudit architecture (as built)

Three diagrams: the running system, the processing pipeline, and the database. They show what
the code does today. [DESIGN.md](../DESIGN.md) holds the original design and lists where the build
departed from it. The full DDL is in [schema.sql](schema.sql).

The diagrams are Mermaid: GitHub renders them on this page. PNG copies for slides and the README are
in [images/](images/).

---

## 1. System

![System architecture](images/architecture.png)

```mermaid
flowchart LR
    B([Browser]) -->|HTTP| WEB

    subgraph compose ["Docker Compose: ports bound to 127.0.0.1 only"]
        WEB["web: Next.js :3000<br/>review UI; proxies /api"]
        API["api: FastAPI :8000<br/>REST + SSE progress<br/>JWT, roles, rate limits<br/>embeds search queries"]
        R[("redis<br/>Celery broker")]
        W["worker: Celery<br/>queues ingest, ocr, llm, default<br/>Tesseract OCR, embeddings"]
        PG[("postgres 16<br/>pgvector, pg_trgm")]
        FS[("storage volume<br/>files under UUID keys")]
        FL["flower :5555<br/>task monitor"]
        MIG["migrate, one-shot<br/>alembic upgrade head"]
    end

    LLM["Claude API<br/>only via LLMClient"]

    WEB -->|"/api/*"| API
    API -->|send_task| R
    R --> W
    API --> PG
    W --> PG
    API --> FS
    W --> FS
    W -->|"segment, extract"| LLM
    FL -.- R
    MIG --> PG
```

| Part | Role |
| --- | --- |
| **web** | Next.js App Router UI (TanStack Query, shadcn/ui). It proxies `/api` and `/healthz` to the api, so there is no CORS and the API address never reaches the browser. |
| **api** | Thin routers over `services/`. Validates uploads by magic bytes, stores them, enqueues work, serves results, corrections, search, CSV export and live progress (SSE). |
| **worker** | Runs `process_document` and `cross_verify`. OCR uses Tesseract (in the worker image). Embeddings use all-MiniLM-L6-v2 through ONNX on the CPU, downloaded once from Hugging Face on first use; document text never leaves the machine for them. The api loads the same model to embed search queries. It never crashes on bad input: a failure ends as `documents.status = failed` + `error_code` + a `processing_events` row. Retryable LLM errors (429, 5xx, timeouts) re-queue the task, which resumes at extraction. |
| **postgres** | All data. Money is `NUMERIC(18,4)`, never float. Full-text search (`tsvector`), fuzzy matching (`pg_trgm`), vector search (`pgvector`, HNSW). |
| **redis** | Celery broker only. Progress is read from Postgres. |
| **Claude API** | The only external call. Document text is sent as delimited, untrusted data, and the reply must match a JSON schema. |

---

## 2. Processing pipeline

![Processing pipeline](images/pipeline.png)

```mermaid
flowchart TD
    UP["POST /api/v1/documents<br/>magic bytes, size limit, sha256,<br/>store under a UUID key"] --> Q["documents: queued<br/>task sent to Redis"]
    Q --> ING["ingesting<br/>PDF text layer · image frames · every spreadsheet sheet"]
    ING --> OCR{"pages without<br/>usable text?"}
    OCR -->|yes| O["ocr<br/>OpenCV clean-up → Tesseract,<br/>confidence per page"]
    OCR -->|no| KIND
    O --> KIND{"spreadsheet?"}
    KIND -->|yes| COLS["map columns<br/>synonyms → fuzzy → LLM (headers only)"]
    KIND -->|no| SEG["segment into invoices<br/>heuristics → LLM for unsure pages"]
    SEG --> EXT["extracting: LLM extraction<br/>value + confidence + evidence quote"]
    EXT --> EV["evidence check<br/>value not found where quoted → null<br/>+ UNVERIFIED_EVIDENCE"]
    EV --> NORM["normalize<br/>Decimal, dates, ISO currency;<br/>ambiguous → flagged, never guessed"]
    COLS --> NORM
    NORM --> VAL["validating<br/>rules: line math, sums, tax, dates, missing fields<br/>+ duplicate detection"]
    VAL --> SAVE["save invoices, line items, issues<br/>(delete-then-insert: re-runs are idempotent)"]
    SAVE --> IDX["search index<br/>page chunks + embeddings<br/>(skipped, not failed, if the model is unavailable)"]
    IDX --> DONE{"any error? a warning on a<br/>required field? possible duplicate,<br/>unsure page split, low confidence?"}
    DONE -->|no| C(["completed"])
    DONE -->|yes| NR(["needs_review"])

    ING -.->|"corrupted, encrypted, unreadable"| F(["failed + error_code"])
    EXT -.->|"LLM error, not retryable"| F
    EXT -.->|"429 / 5xx / timeout"| RT["retry later<br/>(resumes at extraction)"]
    RT -.-> EXT
```

Every stage writes a `processing_events` row (timings, page counts, token usage; IDs only, never
document text). The review screen and `GET /documents/{id}/events` show that timeline.

---

## 3. Database

![Entity-relationship diagram](images/er-diagram.png)

```mermaid
erDiagram
    users |o--o{ upload_batches : "uploads"
    upload_batches |o--o{ documents : "contains"
    documents ||--o{ pages : "has"
    documents ||--o{ invoices : "yields"
    documents ||--o{ processing_events : "logs"
    documents ||--o{ chunks : "indexed as"
    pages |o--o{ chunks : "split into"
    invoices |o--o{ chunks : "linked to"
    invoices ||--o{ line_items : "has"
    invoices ||--o{ validation_issues : "has"
    invoices ||--o{ corrections : "audited by"
    users |o--o{ corrections : "made"
    users |o--o{ validation_issues : "resolved"
    documents ||--o{ cross_verifications : "left / right"
    users |o--o{ cross_verifications : "started"
    cross_verifications ||--o{ cross_verification_results : "has"
    invoices |o--o{ cross_verification_results : "left / right"

    users {
        uuid id PK
        citext email UK
        text password_hash "Argon2id"
        user_role role "admin, reviewer, viewer"
        boolean is_active
    }
    upload_batches {
        uuid id PK
        uuid user_id FK
        integer file_count
    }
    documents {
        uuid id PK
        uuid batch_id FK
        text original_filename "display only"
        text storage_key UK "UUID path"
        char64 sha256 "duplicate files"
        file_type file_type "from magic bytes"
        bigint size_bytes
        integer page_count
        integer pages_done "progress"
        document_status status
        text error_code
        integer processing_attempts
    }
    pages {
        uuid id PK
        uuid document_id FK
        integer page_no
        text sheet_name
        text text
        page_method method "text_layer, ocr, spreadsheet"
        numeric ocr_confidence
        tsvector tsv "full-text"
    }
    chunks {
        uuid id PK
        uuid document_id FK
        uuid page_id FK
        uuid invoice_id FK
        text content
        vector384 embedding "HNSW cosine"
    }
    invoices {
        uuid id PK
        uuid document_id FK
        integer seq
        integer page_start
        integer page_end
        text source_sheet
        integer source_row
        text invoice_number
        text invoice_number_norm "duplicate key, trigram"
        date invoice_date
        text supplier_name
        text supplier_norm "duplicate key, trigram"
        text customer_name
        numeric subtotal "18,4"
        numeric tax "18,4"
        numeric discount "18,4"
        numeric shipping "18,4"
        numeric total "18,4"
        char3 currency "ISO 4217"
        jsonb raw_values "as printed"
        jsonb field_confidence
        jsonb evidence "page + quote per field"
        extraction_method extraction_method
        text model_name
        text prompt_version
        invoice_status status
        integer version "optimistic locking"
    }
    line_items {
        uuid id PK
        uuid invoice_id FK
        integer line_no
        text description
        numeric quantity "20,6"
        numeric unit_price "20,6"
        numeric amount "18,4"
        jsonb evidence
    }
    validation_issues {
        uuid id PK
        uuid invoice_id FK
        text rule_code
        issue_severity severity
        text field
        text expected "computed values live here only"
        text actual
        boolean resolved
        uuid resolved_by FK
    }
    corrections {
        uuid id PK
        uuid invoice_id FK
        text field_path
        jsonb old_value
        jsonb new_value
        text reason
        uuid user_id FK
        integer invoice_version
    }
    processing_events {
        bigint id PK
        uuid document_id FK
        text stage
        event_level level
        text message
        jsonb meta "IDs, timings, token usage"
    }
    cross_verifications {
        uuid id PK
        uuid left_document_id FK
        uuid right_document_id FK
        cross_verification_kind kind
        cross_verification_status status
        jsonb summary
        uuid created_by FK
    }
    cross_verification_results {
        uuid id PK
        uuid cross_verification_id FK
        integer position
        uuid left_invoice_id FK
        uuid right_invoice_id FK
        match_method match_method "exact_key, fuzzy"
        match_outcome outcome
        jsonb diffs
    }
```

Every table also has `created_at` (and most an `updated_at`), left out above for space.

**Deletes:** removing a document cascades to its pages, invoices, events, chunks and
cross-verifications; removing an invoice cascades to its line items, issues and corrections.
Removing a user never deletes data: their references become `NULL`.

**Unique constraints:** `users.email`, `documents.storage_key`, `invoices (document_id, seq)`,
`line_items (invoice_id, line_no)`, `pages (document_id, page_no, sheet_name)`.

**Rules the schema enforces:**

- **Money:** `NUMERIC(18,4)`. Line quantity and unit price are `NUMERIC(20,6)`, for prices like
  0.00125. A value that doesn't fit is left empty and flagged, never rounded.
- **Never invented:** extracted fields are nullable. A computed number (qty × price, a sum) is
  stored only in `validation_issues.expected`, never in an extracted column.
- **Audit trail:** `corrections` is append-only. Each correction records the invoice `version` it
  was made against, and the API rejects a correction made against a stale version
  (`If-Match` → 412).
