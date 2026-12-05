"""item text: what an episode, or a plugin kind's item (a comic's issue), is about, and its
picture (a still, a cover), for its title's list. New nullable columns; episodes and items
already there get theirs at their title's next refresh.

Revision ID: 0043_item_text
Revises: 0042_trending_release_link
Create Date: 2026-12-05 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043_item_text"
down_revision: str | None = "0042_trending_release_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_item") as batch_op:
        batch_op.add_column(sa.Column("overview", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("poster_url", sa.String(length=1000), nullable=True))
    with op.batch_alter_table("episode") as batch_op:
        batch_op.add_column(sa.Column("overview", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("still_url", sa.String(length=1000), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("episode") as batch_op:
        batch_op.drop_column("still_url")
        batch_op.drop_column("overview")
    with op.batch_alter_table("plugin_item") as batch_op:
        batch_op.drop_column("poster_url")
        batch_op.drop_column("overview")
