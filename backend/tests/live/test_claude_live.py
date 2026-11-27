"""Real Claude API calls. Skipped unless run with `pytest --live-llm` (costs money, needs
ANTHROPIC_API_KEY in .env or an `ant auth login` profile)."""

import pytest

from app.core.config import Settings
from app.pipeline.extract.llm_client import ClaudeClient, LLMRequest

pytestmark = pytest.mark.live_llm


def test_structured_extraction_round_trip() -> None:
    client = ClaudeClient.from_settings(Settings(llm_effort="low", llm_max_output_tokens=2000))
    request = LLMRequest(
        system="Extract the requested invoice fields from the document. Use null when absent.",
        user=(
            "<document>\nACME Supplies Ltd\nInvoice No: INV-2026-0042\n"
            "Total Due: 1,150.00 USD\n</document>"
        ),
        schema={
            "type": "object",
            "properties": {
                "invoice_number": {"type": ["string", "null"]},
                "total": {"type": ["string", "null"]},
                "due_date": {"type": ["string", "null"]},
            },
            "required": ["invoice_number", "total", "due_date"],
            "additionalProperties": False,
        },
        purpose="live_smoke_test",
    )

    result = client.complete_json(request)

    assert result.data["invoice_number"] == "INV-2026-0042"
    assert "1,150.00" in (result.data["total"] or "")
    assert result.data["due_date"] is None  # not in the document: must not be invented
    assert result.usage.input_tokens > 0
