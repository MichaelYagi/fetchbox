"""session remember: whether a sign-in is remembered (kept 14 days after its last use, its
cookie renewed) or ends with the browser; sessions from before count as remembered

Revision ID: 0032_session_remember
Revises: 0031_profiles_per_type
Create Date: 2026-11-30 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032_session_remember"
down_revision: str | None = "0031_profiles_per_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_session", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("persistent", sa.Boolean(), server_default="1", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("auth_session", schema=None) as batch_op:
        batch_op.drop_column("persistent")
