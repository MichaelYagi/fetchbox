"""notification target language: the language a target's messages are written in ("ja");
null, English. A new nullable column.

Revision ID: 0040_target_language
Revises: 0039_user_language
Create Date: 2026-12-04 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_target_language"
down_revision: str | None = "0039_user_language"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("notification_target", schema=None) as batch_op:
        batch_op.add_column(sa.Column("language", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("notification_target", schema=None) as batch_op:
        batch_op.drop_column("language")
