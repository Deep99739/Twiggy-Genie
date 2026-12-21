"""Re-read every profile's allergens through the current normaliser

Profiles saved before the alias table grew can hold spellings such as "nut" or
"cashew nuts" in allergens_untracked, which the dish check never reads. This moves every
name the normaliser now recognises into the tracked tags. Running it again changes
nothing, so it is safe to repeat whenever the normaliser learns new names.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-22 09:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

from twiggy.core.policy import normalize_allergens

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Written out rather than taken from the models, so the SQL means the same thing whatever
# the models later become. The normaliser is imported on purpose: the point is to apply
# whichever one is current.
_PROFILES = sa.table(
    "profiles",
    sa.column("user_id", sa.Text),
    sa.column("allergens", sa.ARRAY(sa.Text)),
    sa.column("allergens_untracked", sa.ARRAY(sa.Text)),
)


def renormalised(allergens: list[str], untracked: list[str]) -> tuple[list[str], list[str]]:
    """The (tracked, untracked) pair the current normaliser makes of a stored profile."""
    tracked, still_untracked = normalize_allergens([*allergens, *untracked])
    return list(tracked), still_untracked


def renormalise(conn: Connection) -> int:
    """Rewrite every profile whose allergens the normaliser now reads differently.

    Returns how many rows changed.
    """
    rows = conn.execute(
        sa.select(_PROFILES.c.user_id, _PROFILES.c.allergens, _PROFILES.c.allergens_untracked)
    ).all()
    changed = 0
    for user_id, allergens, untracked in rows:
        before = (list(allergens or []), list(untracked or []))
        after = renormalised(*before)
        if after == before:
            continue
        conn.execute(
            sa.update(_PROFILES)
            .where(_PROFILES.c.user_id == user_id)
            .values(allergens=after[0], allergens_untracked=after[1])
        )
        changed += 1
    return changed


def upgrade() -> None:
    renormalise(op.get_bind())


def downgrade() -> None:
    # Nothing to undo: the old split only hid allergens from the dish check.
    pass
