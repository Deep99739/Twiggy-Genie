"""Allow at most one default address per user

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21 23:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The code never makes a second default, but if a race ever did, keep the lowest id
    # as the default so the index can be built.
    op.execute(
        sa.text(
            """
            UPDATE addresses a SET is_default = false
            WHERE a.is_default AND EXISTS (
                SELECT 1 FROM addresses b
                WHERE b.user_id = a.user_id AND b.is_default AND b.id < a.id
            )
            """
        )
    )
    op.create_index(
        "uq_addresses_user_id_default",
        "addresses",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )


def downgrade() -> None:
    op.drop_index("uq_addresses_user_id_default", table_name="addresses")
