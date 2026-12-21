"""Check constraints on the status-like columns

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21 23:45:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, allowed values). Written out rather than imported from the models, so
# this migration means the same thing whatever the models later become.
CHECKS = [
    ("carts", "status", ("active", "ordered")),
    ("quotes", "status", ("active", "superseded", "consumed")),
    ("profiles", "diet", ("veg", "jain", "eggetarian", "nonveg")),
    ("api_tokens", "kind", ("eval", "personal")),
    ("audit_events", "outcome", ("ok", "blocked", "error")),
]


def upgrade() -> None:
    for table, column, values in CHECKS:
        allowed = ", ".join(f"'{v}'" for v in values)
        op.create_check_constraint(op.f(f"ck_{table}_{column}"), table, f"{column} IN ({allowed})")


def downgrade() -> None:
    for table, column, _ in reversed(CHECKS):
        op.drop_constraint(op.f(f"ck_{table}_{column}"), table, type_="check")
