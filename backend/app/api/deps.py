"""Shared FastAPI dependencies. Settings, storage and queue live on `app.state` (create_app),
so tests can build an app with their own settings without touching globals."""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db
from app.services.documents import DocumentQueue
from app.services.storage import LocalStorage


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_storage(request: Request) -> LocalStorage:
    storage: LocalStorage = request.app.state.storage
    return storage


def get_queue(request: Request) -> DocumentQueue:
    queue: DocumentQueue = request.app.state.queue
    return queue


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
StorageDep = Annotated[LocalStorage, Depends(get_storage)]
DbSession = Annotated[AsyncSession, Depends(get_db)]
QueueDep = Annotated[DocumentQueue, Depends(get_queue)]
