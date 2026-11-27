"""Declarative base and shared column helpers for all models."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Enum, MetaData, Numeric, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint names, so Alembic migrations can refer to (and drop) them.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    # Python type -> SQL type defaults. Money is Decimal -> NUMERIC(18,4), never float.
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads this class attribute)
        # none_as_null: Python None is stored as SQL NULL. SQLAlchemy's default writes the
        # JSON value `null`, which `IS NULL` doesn't match and jsonb operators reject.
        dict[str, Any]: JSONB(none_as_null=True),
        Decimal: Numeric(18, 4),
        datetime: DateTime(timezone=True),
    }


def pg_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """Native Postgres enum that stores the member *values* ('queued'), not names ('QUEUED')."""
    return Enum(
        enum_cls,
        name=name,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class UUIDPkMixin:
    # Python-side default (applied at flush; set id= explicitly if you need it sooner),
    # plus a server default for raw SQL inserts.
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
        sort_order=-10,  # first column in the table
    )


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=10)


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), sort_order=11
    )
