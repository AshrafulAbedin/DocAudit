"""FastAPI application factory.

Run locally from `backend/`:  uv run uvicorn app.main:app --reload
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health
from app.api.middleware import BodySizeLimitMiddleware
from app.api.ratelimit import RateLimiter, RateLimitMiddleware, SecurityHeadersMiddleware
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.pipeline.search.embeddings import Embedder, FastEmbedder
from app.services.documents import DocumentQueue
from app.services.storage import LocalStorage
from app.workers.queue import CeleryDocumentQueue


def create_app(
    settings: Settings | None = None,
    queue: DocumentQueue | None = None,
    embedder: Embedder | None = None,
) -> FastAPI:
    """`embedder`: the query embedder for semantic search. Default: the local model, or
    none when SEMANTIC_SEARCH_ENABLED is off (then semantic search answers keyword only)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        openapi_url="/openapi.json",
        docs_url="/docs",
    )
    app.state.settings = settings
    app.state.storage = LocalStorage(settings.storage_dir)
    app.state.queue = queue or CeleryDocumentQueue()
    if not settings.semantic_search_enabled:
        embedder = None
    elif embedder is None:
        embedder = FastEmbedder(settings.model_cache_dir)  # loads the model on first use
    app.state.embedder = embedder

    app.state.rate_limiter = RateLimiter(settings)

    register_exception_handlers(app)
    # Added last = runs first: CORS answers preflights before anything else.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(RateLimitMiddleware, limiter=app.state.rate_limiter)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # bearer tokens, no cookies
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "If-Match"],
        expose_headers=["ETag", "Retry-After"],
    )
    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()
