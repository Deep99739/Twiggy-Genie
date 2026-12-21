"""Allow at most one active quote per user

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21 22:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # preview_order supersedes a user's active quotes before inserting a new one, so
    # this only fails if that rule is broken; the database then refuses, not trusts it.
    op.create_index(
        "uq_quotes_user_id_active",
        "quotes",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index("uq_quotes_user_id_active", table_name="quotes")
