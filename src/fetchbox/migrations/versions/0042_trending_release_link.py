"""trending release link: what's needed to download a release Trending saw (its indexer's
link or magnet), so one Fetchbox couldn't identify can still be downloaded. A new
nullable column; rows already there have none (their next read fills it in).

Revision ID: 0042_trending_release_link
Revises: 0041_title_text
Create Date: 2026-12-04 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_trending_release_link"
down_revision: str | None = "0041_title_text"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("trending_release") as batch_op:
        batch_op.add_column(sa.Column("release", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("trending_release") as batch_op:
        batch_op.drop_column("release")
