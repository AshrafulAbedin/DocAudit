"""Aggregates every `/api/v1` resource router. Add each new resource router here."""

from fastapi import APIRouter

from app.api.v1 import auth, documents, invoices, operations

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(documents.router)
api_router.include_router(invoices.router)
api_router.include_router(operations.router)
