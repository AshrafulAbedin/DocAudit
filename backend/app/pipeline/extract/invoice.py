"""LLM extraction of one invoice segment (prompt `extract_invoice_v1`).

    pages of one invoice ──render──► <document><page number=..>..</page></document>
                         ──LLMClient──► JSON matching INVOICE_SCHEMA
                         ──parse──► InvoiceFields (raw strings, as printed)

Document text is untrusted (AGENTS.md rule 5): it only ever appears inside the `<document>`
delimiters of the user message, and any text that could close or fake those tags is
defused first. The model can only answer through the schema, and every value it returns is
checked against the page text later (evidence.py) before anything is stored as extracted.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from pydantic import ValidationError

from app.pipeline.extract.llm_client import (
    LLMClient,
    LLMOutputError,
    LLMRequest,
    LLMUsage,
)
from app.pipeline.extract.prompts import Prompt, load_prompt
from app.pipeline.extract.schema import INVOICE_SCHEMA, InvoiceFields

PROMPT: Final[Prompt] = load_prompt("extract_invoice", 1)

# ~100k tokens of text. An invoice segment is a few pages; anything near this means
# segmentation went wrong, and sending it would be slow and costly for a useless answer.
MAX_INPUT_CHARS: Final = 400_000

# `<page`, `</page`, `<document`, `</document` (any case, optional spaces) inside the text
# could end the data block early and make what follows look like instructions.
_TAG_LIKE = re.compile(r"<(?=\s*/?\s*(?:document|previous_page|page)\b)", re.IGNORECASE)
_TAG_STANDIN: Final = chr(0x2039)  # single left angle quote: readable, opens no tag


class SourcePage(Protocol):
    """A page of text: `PageResult` from ingestion and the `pages` table row both fit."""

    @property
    def page_no(self) -> int: ...

    @property
    def text(self) -> str: ...


class ExtractionInputError(ValueError):
    """The pages can't be sent for extraction. `reason`: "no_text" or "too_large"."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class InvoiceExtraction:
    fields: InvoiceFields
    raw_output: dict[str, Any]  # the reply as received, for `invoices.raw_output` (audit)
    prompt_version: str  # e.g. "extract_invoice_v1"
    model: str
    usage: LLMUsage
    request_id: str | None
    latency_ms: float


def defuse_tags(text: str) -> str:
    """Make `<page`, `</document` and the like inside document text harmless."""
    return _TAG_LIKE.sub(_TAG_STANDIN, text)


def render_document(pages: Sequence[SourcePage]) -> str:
    parts = ["<document>"]
    for page in pages:
        text = defuse_tags(page.text)
        parts.append(f'<page number="{int(page.page_no)}">\n{text}\n</page>')
    parts.append("</document>")
    return "\n".join(parts)


def build_request(pages: Sequence[SourcePage]) -> LLMRequest:
    if not any(page.text.strip() for page in pages):
        raise ExtractionInputError("no_text", "The pages contain no text to extract from")
    document = render_document(pages)
    if len(document) > MAX_INPUT_CHARS:
        raise ExtractionInputError(
            "too_large",
            f"Segment text is {len(document)} characters (limit {MAX_INPUT_CHARS})",
        )
    return LLMRequest(
        system=PROMPT.text,
        user=f"Extract the invoice in this document.\n\n{document}",
        schema=INVOICE_SCHEMA,
        purpose=PROMPT.id,
    )


def parse_reply(data: dict[str, Any]) -> InvoiceFields:
    """Raises ValidationError if the reply doesn't match the contract."""
    return InvoiceFields.model_validate(data)


def extract_invoice(llm: LLMClient, pages: Sequence[SourcePage]) -> InvoiceExtraction:
    """One LLM call for one invoice segment. Raises `ExtractionInputError` (nothing sent)
    or `LLMError` (the call failed, or the reply breaks the contract)."""
    result = llm.complete_json(build_request(pages))
    try:
        fields = parse_reply(result.data)
    except ValidationError:
        # Not the error text: it can quote values from the document (rule 8).
        raise LLMOutputError(
            "The reply does not match the invoice extraction schema",
            request_id=result.request_id,
            usage=result.usage,
        ) from None
    return InvoiceExtraction(
        fields=fields,
        raw_output=result.data,
        prompt_version=PROMPT.id,
        model=result.model,
        usage=result.usage,
        request_id=result.request_id,
        latency_ms=result.latency_ms,
    )
