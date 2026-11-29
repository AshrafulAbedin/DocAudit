"""invoice document kind

What an extracted record is: an invoice, or a delivery challan (goods sent, no prices), for
which validation expects no total or currency. Existing rows are invoices.

Revision ID: 7fbb4f3a339f
Revises: 6b17097b129b
Create Date: 2026-11-28 23:01:09.776403

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7fbb4f3a339f"
down_revision: str | Sequence[str] | None = "6b17097b129b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

document_kind = postgresql.ENUM("invoice", "delivery_challan", name="document_kind")


def upgrade() -> None:
    """Upgrade schema."""
    # add_column does not create the enum type on its own.
    document_kind.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "invoices",
        sa.Column(
            "document_kind",
            postgresql.ENUM(name="document_kind", create_type=False),
            server_default="invoice",
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("invoices", "document_kind")
    document_kind.drop(op.get_bind(), checkfirst=True)
