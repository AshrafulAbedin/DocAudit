"""Spreadsheet invoices: map a sheet's columns to invoice fields, group its rows into
invoices, and produce the same `InvoiceFields` the LLM extraction produces.

Each value's evidence is the row it came from (`quote` = that row's line of the page text),
so the evidence check, normalizing and the validation rules all run unchanged. Values stay
exactly as stored in the file; nothing is computed.

Header → field:
  1. synonyms ("Inv No", "Invoice #", "Bill No" → invoice_number), after normalizing the
     header (case, punctuation, "no"/"#"/"nr" → "number", "qty" → "quantity"...)
  2. fuzzy match on the synonyms (typos, "Invoice Numbr")
  3. only if the invoice number or an amount column is still missing: one LLM call with the
     header names (never the data), low effort; its mappings get a lower confidence
  An "Amount" column is the line amount when the sheet has line columns, else the total.

Rows → invoices:
  * no line columns (description / quantity / unit price): one row = one invoice
  * line columns: consecutive rows with the same invoice number (or an empty one, which
    continues the previous invoice) = one invoice with one line item per row
  Summary rows ("Total", "Grand total" with no invoice number) and empty rows are skipped.

`source_row` is the row's line in the sheet's page text (1-based, empty rows not counted).
"""

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from rapidfuzz import fuzz, process

from app.pipeline.extract.invoice import defuse_tags
from app.pipeline.extract.llm_client import LLMClient, LLMError, LLMRequest, LLMUsage
from app.pipeline.extract.prompts import Prompt, load_prompt
from app.pipeline.extract.schema import (
    HEADER_FIELDS,
    LINE_ITEM_FIELDS,
    Evidence,
    ExtractedField,
    ExtractedLineItem,
    InvoiceFields,
)
from app.pipeline.ingest.table import detect_header

logger = logging.getLogger(__name__)

MAP_PROMPT: Final[Prompt] = load_prompt("map_columns", 1)
FIELDS: Final = (*HEADER_FIELDS, *LINE_ITEM_FIELDS)
LINE_COLUMNS: Final = frozenset({"description", "quantity", "unit_price"})
FUZZY_CUTOFF: Final = 88.0
CONFIDENCE: Final = {"synonym": 1.0, "fuzzy": 0.9, "llm": 0.75}
MAX_HEADERS_FOR_LLM: Final = 100

_TOKEN_ALIASES: Final = {
    "no": "number",
    "nr": "number",
    "num": "number",
    "inv": "invoice",
    "qty": "quantity",
    "amt": "amount",
    "desc": "description",
    "cust": "customer",
    "vat": "tax",
    "gst": "tax",
}
# Written in the normalized vocabulary of `header_key`.
SYNONYMS: Final[dict[str, tuple[str, ...]]] = {
    "invoice_number": (
        "invoice number",
        "invoice",
        "invoice id",
        "invoice ref",
        "invoice reference",
        "bill number",
        "document number",
        "doc number",
        "reference",
    ),
    "invoice_date": ("invoice date", "date", "bill date", "issue date", "document date", "issued"),
    "supplier_name": (
        "supplier",
        "supplier name",
        "vendor",
        "vendor name",
        "seller",
        "from",
        "issuer",
        "payee",
    ),
    "customer_name": (
        "customer",
        "customer name",
        "client",
        "client name",
        "buyer",
        "bill to",
        "sold to",
    ),
    "subtotal": (
        "subtotal",
        "sub total",
        "net",
        "net amount",
        "amount before tax",
        "taxable amount",
    ),
    "tax": ("tax", "tax amount", "sales tax", "tax total"),
    "discount": ("discount", "discount amount"),
    "shipping": ("shipping", "freight", "delivery", "delivery charge", "shipping cost"),
    "total": (
        "total",
        "grand total",
        "invoice total",
        "total amount",
        "gross amount",
        "total due",
        "amount due",
        "invoice amount",
    ),
    "currency": ("currency", "ccy", "cur", "currency code"),
    "description": ("description", "item", "item description", "product", "details", "service"),
    "quantity": ("quantity", "units", "pcs"),
    "unit_price": ("unit price", "price", "rate", "unit cost", "price per unit"),
    "amount": ("amount", "line total", "line amount", "value", "line value"),
}
_SYNONYM_TO_FIELD: Final = {syn: name for name, syns in SYNONYMS.items() for syn in syns}
_SUMMARY_ROW = re.compile(r"^\s*(?:grand\s+)?(?:sub\s*)?totals?\s*:?\s*$", re.IGNORECASE)

MAP_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "columns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "header": {"type": "string"},
                    "field": {
                        "anyOf": [{"type": "string", "enum": list(FIELDS)}, {"type": "null"}]
                    },
                },
                "required": ["header", "field"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["columns"],
    "additionalProperties": False,
}


def header_key(header: str) -> str:
    text = unicodedata.normalize("NFKC", header).casefold().replace("#", " number ")
    words = re.sub(r"[^\w]+", " ", text).split()
    return " ".join(_TOKEN_ALIASES.get(word, word) for word in words)


# --- header mapping ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ColumnMap:
    columns: dict[int, str]  # column index → field
    methods: dict[str, str]  # field → "synonym" | "fuzzy" | "llm"
    unmapped: tuple[str, ...]  # headers that hold none of the fields

    def confidence(self, name: str) -> float:
        return CONFIDENCE[self.methods[name]]


HeaderMapper = Callable[[Sequence[str]], dict[str, str | None] | None]


class LLMHeaderMapper:
    """One LLM call per sheet, header names only. Errors are not fatal (no mapping)."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm
        self.calls = 0
        self.usage = LLMUsage()

    def __call__(self, headers: Sequence[str]) -> dict[str, str | None] | None:
        listed = "\n".join(defuse_tags(h).replace("\n", " ") for h in headers)
        request = LLMRequest(
            system=MAP_PROMPT.text,
            user=f"Map these column headers.\n\n<headers>\n{listed}\n</headers>",
            schema=MAP_SCHEMA,
            purpose=MAP_PROMPT.id,
            max_output_tokens=4000,
            effort="low",
        )
        self.calls += 1
        try:
            result = self.llm.complete_json(request)
        except LLMError as exc:
            self.usage += exc.usage
            logger.warning("column mapping failed", extra={"reason": exc.reason})
            return None
        self.usage += result.usage
        mapping: dict[str, str | None] = {}
        for entry in result.data.get("columns", []):
            if isinstance(entry, dict) and isinstance(entry.get("header"), str):
                value = entry.get("field")
                mapping[entry["header"]] = value if value in FIELDS else None
        return mapping


def map_headers(headers: Sequence[str], mapper: HeaderMapper | None = None) -> ColumnMap:
    columns: dict[int, str] = {}
    methods: dict[str, str] = {}

    def assign(index: int, name: str, method: str) -> None:
        if index not in columns and name not in methods:
            columns[index] = name
            methods[name] = method

    keys = [header_key(h) for h in headers]
    for index, key in enumerate(keys):
        if (name := _SYNONYM_TO_FIELD.get(key)) is not None:
            assign(index, name, "synonym")
    for index, key in enumerate(keys):
        if index in columns or not key:
            continue
        match = process.extractOne(
            key, list(_SYNONYM_TO_FIELD), scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF
        )
        if match is not None:
            assign(index, _SYNONYM_TO_FIELD[match[0]], "fuzzy")

    lacking = "invoice_number" not in methods or not {"total", "amount"} & methods.keys()
    open_headers = [
        (index, headers[index]) for index in range(len(headers)) if index not in columns
    ]
    if lacking and mapper is not None and open_headers:
        answer = mapper([h for _, h in open_headers][:MAX_HEADERS_FOR_LLM]) or {}
        for index, header in open_headers:
            name = answer.get(header)
            if name is not None:
                assign(index, name, "llm")

    has_line_columns = bool(LINE_COLUMNS & methods.keys())
    if "amount" in methods and "total" not in methods and not has_line_columns:
        index = next(i for i, name in columns.items() if name == "amount")
        columns[index] = "total"  # a register's "Amount" column is the invoice amount
        methods["total"] = methods.pop("amount")

    unmapped = tuple(h for i, h in enumerate(headers) if i not in columns and h.strip())
    return ColumnMap(columns, methods, unmapped)


# --- rows → invoices ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SheetInvoice:
    fields: InvoiceFields
    row_start: int  # line in the sheet's page text, 1-based
    row_end: int


@dataclass(frozen=True, slots=True)
class SheetResult:
    invoices: list[SheetInvoice]
    column_map: ColumnMap | None  # None: no header row found
    skipped_rows: int = 0


@dataclass(slots=True)
class _Group:
    rows: list[tuple[int, str, list[str]]] = field(default_factory=list)  # (line, text, cells)


def _cell(cells: Sequence[str], index: int) -> str:
    return cells[index].strip() if index < len(cells) else ""


def _is_summary(cells: Sequence[str], number_index: int | None) -> bool:
    number = _cell(cells, number_index) if number_index is not None else ""
    if number and not _SUMMARY_ROW.match(number):  # "Total" in the number column isn't one
        return False
    return any(_SUMMARY_ROW.match(cell) for cell in cells if cell.strip())


def _field(value: str, page_no: int, quote: str, confidence: float) -> ExtractedField:
    return ExtractedField(
        value=value, confidence=confidence, evidence=Evidence(page=page_no, quote=quote)
    )


def _absent() -> ExtractedField:
    return ExtractedField(value=None, confidence=0.0, evidence=None)


def _build(group: _Group, cmap: ColumnMap, page_no: int, line_mode: bool) -> SheetInvoice:
    index_of = {name: index for index, name in cmap.columns.items()}
    header: dict[str, ExtractedField] = {}
    warnings: list[str] = []
    for name in HEADER_FIELDS:
        if name not in index_of:
            header[name] = _absent()
            continue
        seen = [(_cell(cells, index_of[name]), text) for _, text, cells in group.rows]
        filled = [(value, text) for value, text in seen if value]
        if not filled:
            header[name] = _absent()
            continue
        value, text = filled[0]
        if any(other != value for other, _ in filled[1:]):
            warnings.append(f"rows of this invoice disagree on {name}; the first row was used")
        header[name] = _field(value, page_no, text, cmap.confidence(name))

    items: list[ExtractedLineItem] = []
    if line_mode:
        for _, text, cells in group.rows:
            values = {
                name: (_cell(cells, index_of[name]) or None) if name in index_of else None
                for name in LINE_ITEM_FIELDS
            }
            if not any(values.values()):
                continue
            used = [name for name in LINE_ITEM_FIELDS if name in cmap.methods]
            confidence = min((cmap.confidence(name) for name in used), default=1.0)
            items.append(
                ExtractedLineItem(
                    **values,
                    confidence=confidence,
                    evidence=Evidence(page=page_no, quote=text),
                )
            )
    fields = InvoiceFields(**header, line_items=items, warnings=warnings)
    return SheetInvoice(fields, group.rows[0][0], group.rows[-1][0])


def sheet_invoices(page_no: int, text: str, mapper: HeaderMapper | None = None) -> SheetResult:
    """Invoices in one sheet (one `pages` row of a spreadsheet document)."""
    lines = text.split("\n")
    rows = [(i, line.split("\t")) for i, line in enumerate(lines, start=1) if line.strip()]
    header_line = detect_header(rows)
    if header_line is None:
        return SheetResult([], None)
    headers = next(cells for i, cells in rows if i == header_line)
    cmap = map_headers(headers, mapper)
    if not {"total", "invoice_number"} & cmap.methods.keys():
        return SheetResult([], cmap)  # not an invoice table (a lookup sheet, notes...)

    index_of = {name: index for index, name in cmap.columns.items()}
    number_index = index_of.get("invoice_number")
    line_mode = bool(LINE_COLUMNS & cmap.methods.keys())
    groups: list[_Group] = []
    skipped = 0
    current_number: str | None = None
    for line_no, cells in rows:
        if line_no <= header_line:
            continue
        mapped = [_cell(cells, index) for index in cmap.columns]
        if not any(mapped) or _is_summary(cells, number_index):
            skipped += 1
            continue
        number = _cell(cells, number_index) if number_index is not None else ""
        starts = not line_mode or not groups or (number and number != current_number)
        if starts:
            groups.append(_Group())
            current_number = number or None
        groups[-1].rows.append((line_no, lines[line_no - 1], cells))

    invoices = [_build(group, cmap, page_no, line_mode) for group in groups]
    return SheetResult(invoices, cmap, skipped)
