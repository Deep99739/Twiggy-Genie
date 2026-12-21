"""Store a hash of the previewed delivery address on each quote

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-22 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable: quotes issued before this have none. Their quote_hash no longer matches
    # what place_order computes, so they are refused as stale and simply re-previewed.
    op.add_column("quotes", sa.Column("address_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("quotes", "address_hash")
