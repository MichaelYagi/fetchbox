"""album songs: an album wanted for some of its songs only (a song added on its own),
as [{"recording": MusicBrainz recording id, "title": its name}]; null, the whole album.
A new nullable column.

Revision ID: 0037_album_songs
Revises: 0036_user_delivery
Create Date: 2026-12-02 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_album_songs"
down_revision: str | None = "0036_user_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("album", schema=None) as batch_op:
        batch_op.add_column(sa.Column("songs", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("album", schema=None) as batch_op:
        batch_op.drop_column("songs")
