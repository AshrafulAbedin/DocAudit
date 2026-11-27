"""document processing attempts

Counts how often a worker started on a document, so a file that kills the worker process
every time (and is redelivered forever because of acks_late) is eventually marked failed.

Revision ID: f72056efd64a
Revises: 0e2ca1fb4137
Create Date: 2026-11-27 20:58:21.979194

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f72056efd64a"
down_revision: str | Sequence[str] | None = "0e2ca1fb4137"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "documents",
        sa.Column("processing_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    # Added by hand: autogenerate does not detect check constraints.
    op.create_check_constraint(
        op.f("ck_documents_processing_attempts_non_negative"),
        "documents",
        "processing_attempts >= 0",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f("ck_documents_processing_attempts_non_negative"), "documents", type_="check"
    )
    op.drop_column("documents", "processing_attempts")
