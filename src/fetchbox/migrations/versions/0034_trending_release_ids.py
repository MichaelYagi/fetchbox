"""trending release ids: the IMDb / TMDB / TVDB id an indexer gives a release, so Most
downloaded knows which title it is without guessing from its name; new nullable columns

Revision ID: 0034_trending_release_ids
Revises: 0033_trending
Create Date: 2026-12-01 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_trending_release_ids"
down_revision: str | None = "0033_trending"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("trending_release", schema=None) as batch_op:
        batch_op.add_column(sa.Column("imdb_id", sa.String(length=12), nullable=True))
        batch_op.add_column(sa.Column("tmdb_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("tvdb_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("trending_release", schema=None) as batch_op:
        batch_op.drop_column("tvdb_id")
        batch_op.drop_column("tmdb_id")
        batch_op.drop_column("imdb_id")
