"""Store a chat turn before it runs: its status, message id, lease and trace

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-23 17:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Until now a turn was stored only once it had ended, so every row there is is done.
    op.add_column(
        "chat_turns", sa.Column("status", sa.Text(), server_default="done", nullable=False)
    )
    op.add_column("chat_turns", sa.Column("message_id", sa.Text(), nullable=True))
    op.add_column("chat_turns", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_turns", sa.Column("trace_id", sa.Text(), nullable=True))
    op.add_column(
        "chat_turns",
        sa.Column("trace", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_chat_turns_status"),
        "chat_turns",
        "status IN ('running', 'done', 'failed', 'interrupted')",
    )
    op.create_index(
        "uq_chat_turns_user_id_chat_id_running",
        "chat_turns",
        ["user_id", "chat_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "uq_chat_turns_user_id_message_id", "chat_turns", ["user_id", "message_id"], unique=True
    )
    op.create_index("uq_chat_turns_trace_id", "chat_turns", ["trace_id"], unique=True)


def downgrade() -> None:
    # Every message is kept. The code before this reads one that never finished as a turn
    # with nothing but what it holds: no preview, and no history for the model.
    op.drop_index("uq_chat_turns_trace_id", table_name="chat_turns")
    op.drop_index("uq_chat_turns_user_id_message_id", table_name="chat_turns")
    op.drop_index("uq_chat_turns_user_id_chat_id_running", table_name="chat_turns")
    op.drop_constraint(op.f("ck_chat_turns_status"), "chat_turns", type_="check")
    op.drop_column("chat_turns", "trace")
    op.drop_column("chat_turns", "trace_id")
    op.drop_column("chat_turns", "lease_until")
    op.drop_column("chat_turns", "message_id")
    op.drop_column("chat_turns", "status")
