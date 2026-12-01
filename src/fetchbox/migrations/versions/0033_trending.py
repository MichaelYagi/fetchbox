"""trending: releases seen in indexers' newest-releases feeds (most people seen on each),
and what each group of them was matched to; new tables, nothing else changes

Revision ID: 0033_trending
Revises: 0032_session_remember
Create Date: 2026-12-01 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_trending"
down_revision: str | None = "0032_session_remember"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trending_release",
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("key", sa.String(length=300), nullable=False),
        sa.Column("source_id", sa.String(length=40), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("quality", sa.String(length=60), nullable=True),
        sa.Column("leechers", sa.Integer(), nullable=False),
        sa.Column("seeders", sa.Integer(), nullable=False),
        sa.Column("grabs", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "source_id", "name", name="uq_trending_release"),
    )
    op.create_index("ix_trending_release_kind_key", "trending_release", ["kind", "key"])
    op.create_table(
        "trending_match",
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("key", sa.String(length=300), nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("found", sa.JSON(), nullable=True),
        sa.Column("tried_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "key", name="uq_trending_match"),
    )


def downgrade() -> None:
    op.drop_table("trending_match")
    op.drop_index("ix_trending_release_kind_key", table_name="trending_release")
    op.drop_table("trending_release")
