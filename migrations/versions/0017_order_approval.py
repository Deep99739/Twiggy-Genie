"""Record how each order was approved, and who may place one

`orders.approved_by` is how the user's yes reached us (NULL on orders placed before it).
`api_tokens.can_order` false makes a token that can do everything but place and cancel
orders; `oauth_codes.can_order` carries that choice from the consent page to the token.
`profiles.approve_on_site` makes an assistant's order wait for the user's approval on the
Twiggy website, which stamps `quotes.approved_at`. The defaults keep every existing user
and token as they were.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-23 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("approved_by", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_orders_approved_by"),
        "orders",
        "approved_by IN ('web', 'genie', 'form', 'site', 'assistant')",
    )
    for table in ("api_tokens", "oauth_codes"):
        op.add_column(
            table, sa.Column("can_order", sa.Boolean(), server_default="true", nullable=False)
        )
    op.add_column(
        "profiles",
        sa.Column("approve_on_site", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("quotes", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("quotes", "approved_at")
    op.drop_column("profiles", "approve_on_site")
    op.drop_column("oauth_codes", "can_order")
    op.drop_column("api_tokens", "can_order")
    op.drop_constraint(op.f("ck_orders_approved_by"), "orders", type_="check")
    op.drop_column("orders", "approved_by")
