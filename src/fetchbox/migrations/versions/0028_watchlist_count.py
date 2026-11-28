"""watchlist count: how many titles each followed watchlist had at its last read

Revision ID: 0028_watchlist_count
Revises: 0027_trakt_watchlist
Create Date: 2026-11-28 14:38:39.573155
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_watchlist_count"
down_revision: str | None = "0027_trakt_watchlist"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("plex_account", schema=None) as batch_op:
        batch_op.add_column(sa.Column("last_count", sa.Integer(), nullable=True))

    with op.batch_alter_table("trakt_user", schema=None) as batch_op:
        batch_op.add_column(sa.Column("last_count", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("trakt_user", schema=None) as batch_op:
        batch_op.drop_column("last_count")

    with op.batch_alter_table("plex_account", schema=None) as batch_op:
        batch_op.drop_column("last_count")
