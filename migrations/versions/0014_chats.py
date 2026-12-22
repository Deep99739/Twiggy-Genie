"""Keep each chat apart, so earlier ones can be opened again

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-22 20:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_turns", sa.Column("chat_id", sa.Text(), nullable=True))
    # Until now a user had one conversation: it becomes their first chat.
    op.execute("UPDATE chat_turns SET chat_id = 'chat_' || user_id")
    op.alter_column("chat_turns", "chat_id", nullable=False)
    # A turn reads its own chat's latest turns.
    op.create_index(
        "ix_chat_turns_user_id_chat_id_created_at",
        "chat_turns",
        ["user_id", "chat_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_chat_turns_user_id_chat_id_created_at", table_name="chat_turns")
    op.drop_column("chat_turns", "chat_id")
