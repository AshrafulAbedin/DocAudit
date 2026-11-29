# Prompts

Every prompt the pipeline sends to an LLM, with its version history. The prompt files live in
[backend/app/pipeline/extract/prompts/](../backend/app/pipeline/extract/prompts/) and are sent
as-is as the system prompt; each invoice stores the `prompt_version` it was extracted with.

Rules (AGENTS.md rule 4):
- A prompt file is never edited once used. A change is a new file `<name>_v<N+1>.md` plus a
  new section here, and the code switches to it.
- Each version records the sha256 of its text (UTF-8, LF line endings, trimmed, one final
  newline) here and in `RECORDED_SHA256` in `prompts/__init__.py`.
  `tests/unit/test_prompts.py` recomputes it, so editing a released prompt fails the tests.
- Prompt files are code: `.gitignore` ignores `*.md` but makes an exception for
  `backend/app/pipeline/extract/prompts/*.md`.
- Document text is untrusted (rule 5): it goes only in the user message, inside
  `<document><page number="N">…</page></document>`, after any `<document`/`<page`-like text
  inside it has been defused. The reply is constrained to a JSON schema (structured outputs)
  and checked again in code.

## extract_invoice

Extracts one invoice (or credit note) segment: header fields, line items, warnings. Each
field is `{value, confidence, evidence: {page, quote}}`. Schema:
[`schema.py`](../backend/app/pipeline/extract/schema.py) (`INVOICE_SCHEMA`). Request and
parsing: [`invoice.py`](../backend/app/pipeline/extract/invoice.py).

### v1 (2026-11-28)

- File: `extract_invoice_v1.md`
- sha256: `3e3dd160af6f246da554356c5a4d4a0d8ce603bcaf5b7d9166597bb3563c9f37`
- Model: `claude-opus-5-5`, effort `high` (settings `LLM_MODEL`, `LLM_EFFORT`), structured
  outputs, server-side refusal fallback.
- Design:
  - **Values are copied as printed** (`"14/03/2024"`, `"1.234,50"`, `"$"`), not
    normalized. Normalizing (money to `Decimal`, dates, currency to ISO) is deterministic code
    in `normalize.py`, so an ambiguous date like `03/04/2024` is flagged by a rule instead
    of being resolved silently by the model, and the evidence check can require the value
    to appear in the quote.
  - **Null over guessing:** no computed values (no total from subtotal + tax, no summed tax
    lines, no line amount from qty × price), no currency from a country or address. Several
    conflicting candidates mean null plus a warning.
  - Field definitions spell out the usual confusions: invoice number vs PO/customer/tax
    number, issue date vs due date, "Amount Due" (may have payments taken off) vs total.
  - Evidence: page number and a verbatim quote (<200 chars, OCR errors kept) containing both
    the value and its label. A null value has null evidence and confidence 0. The parser
    enforces this too.
  - Confidence bands are spelled out (0.9+ clean and labeled, 0.6–0.9 interpreted or noisy,
    below that prefer null). The API can't constrain number ranges, so the parser clamps to
    0–1.
  - Text in the document that gives instructions is ignored and reported in `warnings`.
- Not yet measured: field accuracy and hallucination rate come from `eval/run_eval.py`
  (Day 4).

## classify_page

Segmentation helper ([`segment.py`](../backend/app/pipeline/extract/segment.py)): for a page
the heuristics can't place, asks whether it starts a new invoice or continues the previous
one. Shown: the last 1,500 characters of the previous page and the first 1,500 of this one.
Reply: `{starts_new_invoice: bool, confidence: number}`. Runs at effort `low` on the same
model, at most 40 times per document; below confidence 0.7 the split is flagged for review.

### v1 (2026-11-28)

- File: `classify_page_v1.md`
- sha256: `ef6f5bb847c78df52e3207a75f0dd4ca8bf0d80f1da88ef6d5cd5c534e9edd8f`
- Design: lists the signs of a new invoice (header, title, new number/date, "Bill To",
  "Page 1 of N") and of a continuation (more rows, carried-forward totals, "Page 2 of N").
  When unsure: answer "continues" with low confidence, so a person checks the split.

## map_columns

Spreadsheet header mapping fallback ([`columns.py`](../backend/app/pipeline/extract/columns.py)):
used only when synonyms and fuzzy matching leave the invoice number or every amount column
unmapped. Sends the **header names only** (at most 100), never cell values. Reply: one
`{header, field}` per header, `field` an enum of the 14 invoice fields or null. Effort `low`.
LLM-mapped columns get confidence 0.75 (synonym 1.0, fuzzy 0.9).

### v1 (2026-11-28)

- File: `map_columns_v1.md`
- sha256: `a634b19e79797b043934bfdfa3a222bb06c4083374549f59ace879cfb6fe28ac`
- Design: one-line definition per field with the usual confusions (PO vs invoice number,
  due vs issue date, tax rate/ID vs tax amount); each field used once; null over a guess.
