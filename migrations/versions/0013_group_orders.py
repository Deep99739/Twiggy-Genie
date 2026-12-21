"""Group orders: groups, their guests and items, and per-line profiles on cart lines

A cart line a locked group order put there carries the guest's name (`added_for`) and the
diet and allergens it is checked against (`policy_profile`). The old one-line-per-dish rule
now holds for the owner's own lines; guest lines are one per dish and guest.

Revision ID: 0013
Revises: 0011
Create Date: 2026-12-22 14:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_orders",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("host_user_id", sa.Text(), nullable=False),
        sa.Column("restaurant_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("per_person_cap", sa.Integer(), nullable=True),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("cart_id", sa.Text(), nullable=True),
        sa.Column("order_id", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'locked', 'ordered', 'cancelled')",
            name=op.f("ck_group_orders_status"),
        ),
        sa.CheckConstraint(
            "per_person_cap > 0", name=op.f("ck_group_orders_per_person_cap_positive")
        ),
        sa.ForeignKeyConstraint(
            ["host_user_id"],
            ["users.id"],
            name=op.f("fk_group_orders_host_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_group_orders_restaurant_id_restaurants"),
        ),
        sa.ForeignKeyConstraint(
            ["cart_id"],
            ["carts.id"],
            name=op.f("fk_group_orders_cart_id_carts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_group_orders_order_id_orders"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_orders")),
        sa.UniqueConstraint("code", name=op.f("uq_group_orders_code")),
    )
    op.create_index(
        op.f("ix_group_orders_host_user_id"), "group_orders", ["host_user_id"], unique=False
    )
    op.create_index(op.f("ix_group_orders_cart_id"), "group_orders", ["cart_id"], unique=False)
    op.create_index(op.f("ix_group_orders_order_id"), "group_orders", ["order_id"], unique=False)
    # One open group per host.
    op.create_index(
        "uq_group_orders_host_user_id_open",
        "group_orders",
        ["host_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        "group_members",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("group_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("diet", sa.Text(), nullable=False),
        sa.Column("allergens", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column(
            "allergens_untracked",
            postgresql.ARRAY(sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')", name=op.f("ck_group_members_diet")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["group_orders.id"],
            name=op.f("fk_group_members_group_id_group_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_members")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_group_members_token_hash")),
    )
    op.create_index(op.f("ix_group_members_group_id"), "group_members", ["group_id"], unique=False)
    op.create_index(
        "uq_group_members_group_id_name",
        "group_members",
        ["group_id", sa.literal_column("lower(name)")],
        unique=True,
    )

    op.create_table(
        "group_items",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("group_id", sa.Text(), nullable=False),
        sa.Column("member_id", sa.Text(), nullable=False),
        sa.Column("dish_id", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_group_items_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["group_orders.id"],
            name=op.f("fk_group_items_group_id_group_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["group_members.id"],
            name=op.f("fk_group_items_member_id_group_members"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dish_id"], ["dishes.id"], name=op.f("fk_group_items_dish_id_dishes")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_items")),
        sa.UniqueConstraint("member_id", "dish_id", name=op.f("uq_group_items_member_id_dish_id")),
    )
    op.create_index(op.f("ix_group_items_group_id"), "group_items", ["group_id"], unique=False)

    op.add_column("cart_lines", sa.Column("added_for", sa.Text(), nullable=True))
    op.add_column(
        "cart_lines",
        sa.Column("policy_profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.drop_constraint(op.f("uq_cart_lines_cart_id_dish_id"), "cart_lines", type_="unique")
    op.create_index(
        "uq_cart_lines_cart_id_dish_id_own",
        "cart_lines",
        ["cart_id", "dish_id"],
        unique=True,
        postgresql_where=sa.text("added_for IS NULL"),
    )
    op.create_unique_constraint(
        op.f("uq_cart_lines_cart_id_dish_id_added_for"),
        "cart_lines",
        ["cart_id", "dish_id", "added_for"],
    )
    # A guest line always carries its guest's profile; an owner's line never does.
    op.create_check_constraint(
        op.f("ck_cart_lines_guest_line_has_profile"),
        "cart_lines",
        "(added_for IS NULL) = (policy_profile IS NULL)",
    )


def downgrade() -> None:
    # Guest lines have no place in the old one-line-per-dish cart; drop them first.
    op.execute("DELETE FROM cart_lines WHERE added_for IS NOT NULL")
    op.drop_constraint(op.f("ck_cart_lines_guest_line_has_profile"), "cart_lines", type_="check")
    op.drop_constraint(
        op.f("uq_cart_lines_cart_id_dish_id_added_for"), "cart_lines", type_="unique"
    )
    op.drop_index("uq_cart_lines_cart_id_dish_id_own", table_name="cart_lines")
    op.create_unique_constraint(
        op.f("uq_cart_lines_cart_id_dish_id"), "cart_lines", ["cart_id", "dish_id"]
    )
    op.drop_column("cart_lines", "policy_profile")
    op.drop_column("cart_lines", "added_for")
    op.drop_table("group_items")
    op.drop_table("group_members")
    op.drop_table("group_orders")
