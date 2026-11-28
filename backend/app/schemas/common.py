"""Shared response shapes. Money is `Decimal` in Python and a string in JSON, never a float."""

from decimal import Decimal
from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, PlainSerializer

from app.core.money import money_text, plain_number

MAX_PAGE_SIZE = 200


class Page[T](BaseModel):
    items: list[T]
    total: int  # matching rows, not just this page
    limit: int
    offset: int


class Pagination(BaseModel):
    limit: int
    offset: int


def pagination(
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Pagination:
    return Pagination(limit=limit, offset=offset)


# Money and quantities are strings in JSON, the same however the value was read.
Money = Annotated[Decimal, PlainSerializer(money_text, return_type=str, when_used="json")]
Number = Annotated[Decimal, PlainSerializer(plain_number, return_type=str, when_used="json")]
