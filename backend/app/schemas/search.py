import uuid
from typing import Literal

from pydantic import BaseModel, Field


class SearchHit(BaseModel):
    document_id: uuid.UUID
    original_filename: str
    page_no: int
    invoice_id: uuid.UUID | None  # the invoice this page belongs to, if any
    score: float  # keyword: ts_rank, semantic: cosine similarity, hybrid: RRF score
    snippet: str
    highlights: list[tuple[int, int]] = Field(
        description="[start, end) offsets of the matched words in `snippet` (keyword hits)"
    )
    sources: list[Literal["keyword", "semantic"]]


class SearchResponse(BaseModel):
    query: str
    mode: Literal["keyword", "semantic", "hybrid"]  # what ran (hybrid falls back to keyword)
    semantic_available: bool
    hits: list[SearchHit]
