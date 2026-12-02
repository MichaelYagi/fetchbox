"""user delivery: a person's notifications (the bell) can also be emailed to them, or
pushed to their ntfy topic; a removed request keeps what Restore needs. New
nullable/defaulted columns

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


def downgrade() -> None:
    with op.batch_alter_table("media_request", schema=None) as batch_op:
        batch_op.drop_column("restore")
    with op.batch_alter_table("app_user", schema=None) as batch_op:
        batch_op.drop_column("ntfy_url")
        batch_op.drop_column("notify_email")
