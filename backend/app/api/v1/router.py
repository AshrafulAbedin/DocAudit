"""Aggregates every `/api/v1` resource router. Add each new resource router here."""

from fastapi import APIRouter

from app.api.v1 import documents

api_router = APIRouter()
api_router.include_router(documents.router)
