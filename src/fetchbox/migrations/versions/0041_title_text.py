"""title text: a title's name, overview, tagline, genres, episode names and poster in another
language (for people reading Fetchbox in it). A new table; nothing existing changes.

Revision ID: 0041_title_text
Revises: 0040_target_language
Create Date: 2026-12-03 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_title_text"
down_revision: str | None = "0040_target_language"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "title_text",
        sa.Column("title_id", sa.String(length=26), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=True),
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("tagline", sa.String(length=500), nullable=True),
        sa.Column("genres", sa.JSON(), nullable=False),
        sa.Column("episodes", sa.JSON(), nullable=False),
        sa.Column("poster_url", sa.String(length=500), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.ForeignKeyConstraint(
            ["title_id"], ["title.id"], name="fk_title_text_title_id_title", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("title_id", "language", name="uq_title_text_title_id_language"),
    )


def downgrade() -> None:
    op.drop_table("title_text")
