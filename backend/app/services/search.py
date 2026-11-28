"""Search: indexing (worker, sync) and queries (API, async).

    keyword   Postgres full-text search on page text (english stemming), ranked by
              ts_rank_cd, with highlighted snippets
    semantic  cosine distance between the query's embedding and the page chunks' (pgvector
              HNSW index)
    hybrid    both, merged per page with Reciprocal Rank Fusion

Results are pages (document + page number), with the invoice that page belongs to. Indexing
is best effort: if the model can't load, the document still completes and keyword search
works; the event says why semantic search is missing for it.
"""

import logging
import uuid
from dataclasses import dataclass, field
from typing import Final, Literal

import anyio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import EventLevel
from app.db.models import Chunk, Document, Invoice, Page
from app.db.session import SessionFactory, session_scope
from app.pipeline.search.embeddings import Embedder, EmbeddingUnavailableError, chunk_text
from app.pipeline.search.hybrid import reciprocal_rank_fusion
from app.services.events import new_event

logger = logging.getLogger(__name__)

INDEX_STAGE = "index"
MAX_CHUNKS_PER_DOCUMENT: Final = 2000  # a 1000-page PDF; huge sheets are cut off here
CANDIDATES: Final = 50  # per method, before fusion
_START, _STOP = "\x02", "\x03"  # ts_headline markers, turned into offsets
HEADLINE_OPTIONS: Final = (
    f"StartSel={_START}, StopSel={_STOP}, MaxWords=35, MinWords=12, MaxFragments=2, "
    "FragmentDelimiter= … "
)
Mode = Literal["keyword", "semantic", "hybrid"]


# --- indexing (worker) -----------------------------------------------------------------------


def index_document(
    document_id: uuid.UUID, factory: SessionFactory | None, embedder: Embedder | None
) -> int:
    """Rebuild the document's chunks (delete-then-insert). Returns the number of chunks;
    0 with a warning event when semantic search is off or the model is unavailable."""
    with session_scope(factory) as session:
        pages = session.execute(
            select(Page.id, Page.page_no, Page.text)
            .where(Page.document_id == document_id)
            .order_by(Page.page_no)
        ).all()
        ranges = session.execute(
            select(Invoice.id, Invoice.page_start, Invoice.page_end).where(
                Invoice.document_id == document_id
            )
        ).all()

    pieces: list[tuple[uuid.UUID, int, int, str]] = []  # page id, page no, chunk no, text
    for page_id, page_no, text in pages:
        for chunk_no, piece in enumerate(chunk_text(text), start=1):
            pieces.append((page_id, page_no, chunk_no, piece))
    truncated = len(pieces) > MAX_CHUNKS_PER_DOCUMENT
    pieces = pieces[:MAX_CHUNKS_PER_DOCUMENT]

    if embedder is None or not pieces:
        vectors: list[list[float]] = []
        reason = "semantic search is off" if embedder is None else None
    else:
        try:
            vectors = embedder.embed([piece[3] for piece in pieces])
            reason = None
        except EmbeddingUnavailableError:
            vectors, reason = [], "embedding model unavailable"

    def invoice_for(page_no: int) -> uuid.UUID | None:
        for invoice_id, start, end in ranges:
            if start is not None and end is not None and start <= page_no <= end:
                return invoice_id
        return None

    with session_scope(factory) as session:
        session.execute(delete(Chunk).where(Chunk.document_id == document_id))
        session.add_all(
            Chunk(
                document_id=document_id,
                page_id=page_id,
                page_no=page_no,
                invoice_id=invoice_for(page_no),
                chunk_no=chunk_no,
                content=piece,
                embedding=vector,
            )
            for (page_id, page_no, chunk_no, piece), vector in zip(pieces, vectors, strict=False)
        )
        if reason is not None:
            session.add(
                new_event(
                    document_id,
                    INDEX_STAGE,
                    "semantic index skipped",
                    level=EventLevel.WARN,
                    meta={"reason": reason},
                )
            )
        else:
            session.add(
                new_event(
                    document_id,
                    INDEX_STAGE,
                    "search index built",
                    meta={"chunks": len(vectors), "truncated": truncated},
                )
            )
    return len(vectors)


# --- queries (API) ---------------------------------------------------------------------------


@dataclass(slots=True)
class Hit:
    document_id: uuid.UUID
    page_no: int
    score: float
    snippet: str = ""
    highlights: list[tuple[int, int]] = field(default_factory=list)  # offsets in `snippet`
    sources: list[str] = field(default_factory=list)  # "keyword", "semantic"
    original_filename: str = ""
    invoice_id: uuid.UUID | None = None


@dataclass(slots=True)
class SearchResult:
    mode: Mode  # what actually ran
    semantic_available: bool
    hits: list[Hit]


def parse_headline(marked: str) -> tuple[str, list[tuple[int, int]]]:
    """ "a \\x02word\\x03 b" → ("a word b", [(2, 6)])."""
    text: list[str] = []
    spans: list[tuple[int, int]] = []
    position, start = 0, None
    for ch in marked:
        if ch == _START:
            start = position
        elif ch == _STOP and start is not None:
            spans.append((start, position))
            start = None
        else:
            text.append(ch)
            position += 1
    return "".join(text), spans


async def _keyword(db: AsyncSession, q: str) -> list[Hit]:
    query = func.websearch_to_tsquery("english", q)
    rank = func.ts_rank_cd(Page.tsv, query)
    rows = await db.execute(
        select(
            Page.document_id,
            Page.page_no,
            rank.label("rank"),
            func.ts_headline("english", Page.text, query, HEADLINE_OPTIONS).label("headline"),
        )
        .where(Page.tsv.op("@@")(query))
        .order_by(rank.desc(), Page.document_id, Page.page_no)
        .limit(CANDIDATES)
    )
    hits = []
    for document_id, page_no, score, headline in rows:
        snippet, spans = parse_headline(headline or "")
        hits.append(Hit(document_id, page_no, float(score), snippet, spans, ["keyword"]))
    return hits


async def _semantic(db: AsyncSession, vector: list[float]) -> list[Hit]:
    distance = Chunk.embedding.cosine_distance(vector)
    rows = await db.execute(
        select(Chunk.document_id, Chunk.page_no, Chunk.content, distance.label("distance"))
        .where(Chunk.page_no.is_not(None))
        .order_by(distance)
        .limit(CANDIDATES * 2)
    )
    best: dict[tuple[uuid.UUID, int], Hit] = {}
    for document_id, page_no, content, dist in rows:
        key = (document_id, page_no)
        if key not in best:  # rows come closest first: keep each page's best chunk
            snippet = content if len(content) <= 300 else content[:300].rsplit(" ", 1)[0] + " …"
            best[key] = Hit(document_id, page_no, 1.0 - float(dist), snippet, [], ["semantic"])
    return list(best.values())[:CANDIDATES]


async def _decorate(db: AsyncSession, hits: list[Hit]) -> None:
    if not hits:
        return
    ids = {h.document_id for h in hits}
    names = dict(
        (
            await db.execute(
                select(Document.id, Document.original_filename).where(Document.id.in_(ids))
            )
        ).all()
    )
    ranges = (
        await db.execute(
            select(Invoice.id, Invoice.document_id, Invoice.page_start, Invoice.page_end).where(
                Invoice.document_id.in_(ids)
            )
        )
    ).all()
    for hit in hits:
        hit.original_filename = names.get(hit.document_id, "")
        hit.invoice_id = next(
            (
                inv_id
                for inv_id, doc_id, start, end in ranges
                if doc_id == hit.document_id
                and start is not None
                and end is not None
                and start <= hit.page_no <= end
            ),
            None,
        )


async def search(
    db: AsyncSession, q: str, mode: Mode, limit: int, embedder: Embedder | None
) -> SearchResult:
    semantic_available = embedder is not None
    vector: list[float] | None = None
    if mode != "keyword" and embedder is not None:
        try:
            (vector,) = await anyio.to_thread.run_sync(embedder.embed, [q])
        except EmbeddingUnavailableError:
            semantic_available = False

    if mode == "semantic" and vector is None:
        return SearchResult("semantic", False, [])
    keyword = await _keyword(db, q) if mode != "semantic" else []
    semantic = await _semantic(db, vector) if vector is not None else []

    if mode == "keyword" or not semantic:
        hits, used = keyword, "keyword" if mode != "semantic" else "semantic"
    elif mode == "semantic":
        hits, used = semantic, "semantic"
    else:
        by_key = {(h.document_id, h.page_no): h for h in semantic}
        for h in keyword:  # keyword snippets (with highlights) win when both found a page
            if (key := (h.document_id, h.page_no)) in by_key:
                h.sources = ["keyword", "semantic"]
            by_key[key] = h
        fused = reciprocal_rank_fusion(
            [
                [(h.document_id, h.page_no) for h in keyword],
                [(h.document_id, h.page_no) for h in semantic],
            ]
        )
        hits = []
        for key, score in fused:
            hit = by_key[key]
            hit.score = round(score, 6)
            hits.append(hit)
        used = "hybrid"
    hits = hits[:limit]
    await _decorate(db, hits)
    return SearchResult(used, semantic_available, hits)  # type: ignore[arg-type]
