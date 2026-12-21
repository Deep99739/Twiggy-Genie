"""Let users turn off Genie's memory of their usual order

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-22 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # On by default, for existing profiles too.
    op.add_column(
        "profiles",
        sa.Column("memory_enabled", sa.Boolean(), server_default="true", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("profiles", "memory_enabled")
