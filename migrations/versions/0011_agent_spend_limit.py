"""Add the agent spend limit to profiles

A per-order ceiling, in whole rupees from 1 to 100,000, above which preview_order refuses.
NULL (every existing row) means no limit.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-22 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("profiles", sa.Column("agent_spend_limit", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_profiles_agent_spend_limit_range"),
        "profiles",
        "agent_spend_limit BETWEEN 1 AND 100000",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_profiles_agent_spend_limit_range"), "profiles", type_="check")
    op.drop_column("profiles", "agent_spend_limit")
