"""Liveness and readiness probes. Unversioned on purpose: load balancers and Docker hit them."""

import logging
from typing import Any

import redis.asyncio as redis
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import DbSession, SettingsDep

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the DB or Redis (that is `/readyz`)."""
    return {"status": "ok"}


@router.get("/readyz", responses={503: {"description": "A dependency is down"}})
async def readyz(db: DbSession, settings: SettingsDep) -> JSONResponse:
    """Readiness: the database answers and the queue broker (Redis) is reachable."""
    checks: dict[str, Any] = {}
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        logger.warning("readiness: database down", extra={"error_type": type(exc).__name__})
        checks["database"] = "unavailable"
    client = redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)
    try:
        await client.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        logger.warning("readiness: redis down", extra={"error_type": type(exc).__name__})
        checks["redis"] = "unavailable"
    finally:
        await client.aclose()
    ready = all(value == "ok" for value in checks.values())
    return JSONResponse(
        {"status": "ok" if ready else "unavailable", "checks": checks},
        status_code=200 if ready else 503,
    )
