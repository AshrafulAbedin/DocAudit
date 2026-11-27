"""Liveness probe. Unversioned on purpose: load balancers and Docker hit `/healthz`."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the DB or Redis (that is `/readyz`)."""
    return {"status": "ok"}
