"""user delivery: a person's notifications (the bell) can also be emailed to them, or
pushed to their ntfy topic; a removed request keeps what Restore needs. New
nullable/defaulted columns; public lists (IMDb, Letterboxd, TMDB) followed like
watchlists; numbers for the Sonarr/Radarr-compatible APIs

Revision ID: 0036_user_delivery
Revises: 0035_requests
Create Date: 2026-12-02 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036_user_delivery"
down_revision: str | None = "0035_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("app_user", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("notify_email", sa.Boolean(), server_default="0", nullable=False)
        )
        batch_op.add_column(sa.Column("ntfy_url", sa.String(length=500), nullable=True))
    with op.batch_alter_table("media_request", schema=None) as batch_op:
        batch_op.add_column(sa.Column("restore", sa.JSON(), nullable=True))
    op.create_table(
        "compat_id",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "ref", name="uq_compat_id_kind_ref"),
    )
    op.create_table(
        "followed_list",
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("ref", sa.String(length=200), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("known", sa.JSON(), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "ref", name="uq_followed_list_kind_ref"),
    )
    with op.batch_alter_table("watchlist_item", schema=None) as batch_op:
        batch_op.add_column(sa.Column("list_id", sa.String(length=26), nullable=True))
        batch_op.create_foreign_key(
            "fk_watchlist_item_list_id_followed_list", "followed_list", ["list_id"], ["id"],
            ondelete="CASCADE",
        )  # fmt: skip
        batch_op.create_unique_constraint(
            "uq_watchlist_item_list_id_plex_key", ["list_id", "plex_key"]
        )


def downgrade() -> None:
    with op.batch_alter_table("watchlist_item", schema=None) as batch_op:
        batch_op.drop_constraint("uq_watchlist_item_list_id_plex_key", type_="unique")
        batch_op.drop_constraint("fk_watchlist_item_list_id_followed_list", type_="foreignkey")
        batch_op.drop_column("list_id")
    op.drop_table("followed_list")
    op.drop_table("compat_id")
    with op.batch_alter_table("media_request", schema=None) as batch_op:
        batch_op.drop_column("restore")
    with op.batch_alter_table("app_user", schema=None) as batch_op:
        batch_op.drop_column("ntfy_url")
        batch_op.drop_column("notify_email")
