"""FastAPI application factory.

Run locally from `backend/`:  uv run uvicorn app.main:app --reload
"""

from fastapi import FastAPI

from app.api import health
from app.api.middleware import BodySizeLimitMiddleware
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.services.documents import DocumentQueue
from app.services.storage import LocalStorage
from app.workers.queue import CeleryDocumentQueue


def create_app(settings: Settings | None = None, queue: DocumentQueue | None = None) -> FastAPI:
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

    register_exception_handlers(app)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()
