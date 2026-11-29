# DocAudit evaluation

- **Run:** 2026-11-28T18:38:46+00:00
- **Extractor:** rules extractor rules-v1 (no LLM)
- **Machine:** Windows-11-10.0.26300-SP0, 16 CPUs (Intel64 Family 6 Model 154 Stepping 3, GenuineIntel), Python 3.12.13, Tesseract 5.4.0.20240606
- **Dataset:** 71 files, 96 invoices (seed 7, `eval/generate_dataset.py`)

Measured by `eval/run_eval.py` on the production pipeline. Numbers are from this run only.

## Headline

| Metric | Value |
|---|---|
| Field accuracy (all fields, nulls included) | 99.4% |
| Hallucination rate (value returned where the document has none) | 0.0% |
| Miss rate (null where the document has a value) | 0.9% |
| Line items: precision / recall / F1 | 100.0% / 100.0% / 100.0% |
| Documents with the expected outcome | 100.0% |
| Invoices found / expected | 96 / 96 (matched 96) |
| Document time p50 / p95 | 0.33 s / 5.38 s |
| LLM tokens (in / out) | 0 / 0 |
| Estimated LLM cost (total / per invoice) | — / — USD |

## Fields

| Field | Accuracy | Correct | Correct null | Wrong | Missed | Hallucinated |
|---|---|---|---|---|---|---|
| invoice_number | 100.0% | 96 | 0 | 0 | 0 | 0 |
| invoice_date | 100.0% | 96 | 0 | 0 | 0 | 0 |
| supplier_name | 100.0% | 96 | 0 | 0 | 0 | 0 |
| customer_name | 100.0% | 58 | 38 | 0 | 0 | 0 |
| subtotal | 100.0% | 76 | 20 | 0 | 0 | 0 |
| tax | 100.0% | 54 | 42 | 0 | 0 | 0 |
| discount | 100.0% | 10 | 86 | 0 | 0 | 0 |
| shipping | 100.0% | 18 | 78 | 0 | 0 | 0 |
| total | 96.9% | 93 | 0 | 0 | 3 | 0 |
| currency | 96.9% | 93 | 0 | 0 | 3 | 0 |

## Validation on injected errors

| Rule | Precision | Recall | TP | FP | FN |
|---|---|---|---|---|---|
| TOTAL_MISMATCH | 100.0% | 100.0% | 6 | 0 | 0 |
| LINE_AMOUNT_MISMATCH | 100.0% | 100.0% | 3 | 0 | 0 |
| DUPLICATE_INVOICE | 100.0% | 100.0% | 13 | 0 | 0 |

## Documents and timing

- Processed: 67; failed by code: {'CORRUPTED_FILE': 1, 'ENCRYPTED_PDF': 1, 'EMPTY_FILE': 1, 'UNSUPPORTED_TYPE': 1}
- Per page, text layer p50: 0.21 s; OCR p50 / p95: 3.45 s / 6.71 s
- Throughput: 48.6 pages/min over 96.37 s (one process, sequential)

## How to read this

- Accuracy compares the final typed values (after the evidence check and normalizing) with the ground truth: money within 0.01, dates exact, names after normalizing.
- A value the evidence check removed counts as *missed*, never as correct.
- The rules extractor reads labels it lists (generic invoice wording, not this dataset's): on real invoices with other wording, expect more nulls than here.
- Synthetic data: real invoices are messier. Treat these as regression numbers.
