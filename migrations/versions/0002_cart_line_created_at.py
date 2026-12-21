"""Record when each cart line was added

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21 20:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # clock_timestamp(), not now(): lines added in one transaction still get distinct,
    # increasing times, so a cart lists them in the order they were added.
    op.add_column(
        "cart_lines",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("cart_lines", "created_at")
