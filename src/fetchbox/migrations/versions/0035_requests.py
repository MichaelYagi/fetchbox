"""requests: users get a role (admin or requester) and their settings; requests from
friends and family, and each person's notifications; a Plex account can be a requester's

Every existing user stays an admin (the column's default). New tables only otherwise.

Revision ID: 0035_requests
Revises: 0034_trending_release_ids
Create Date: 2026-12-02 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035_requests"
down_revision: str | None = "0034_trending_release_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("app_user", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("role", sa.String(length=16), server_default="admin", nullable=False)
        )
        batch_op.add_column(sa.Column("display_name", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("enabled", sa.Boolean(), server_default="1", nullable=False))
        batch_op.add_column(
            sa.Column("auto_approve", sa.Boolean(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("keep_forever", sa.Boolean(), server_default="0", nullable=False)
        )
        batch_op.add_column(sa.Column("kinds", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("invite_hash", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("invite_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(sa.Column("media_kind", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("media_user_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("media_user_name", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("email", sa.String(length=320), nullable=True))
        batch_op.create_unique_constraint("uq_app_user_invite_hash", ["invite_hash"])

    with op.batch_alter_table("plex_account", schema=None) as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.String(length=26), nullable=True))
        batch_op.add_column(
            sa.Column("via", sa.String(length=10), server_default="own", nullable=False)
        )
        batch_op.create_foreign_key(
            "fk_plex_account_user_id_app_user", "app_user", ["user_id"], ["id"],
            ondelete="SET NULL",
        )  # fmt: skip

    op.create_table(
        "media_request",
        sa.Column("user_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("tmdb_id", sa.Integer(), nullable=True),
        sa.Column("mbid", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("poster_url", sa.Text(), nullable=True),
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("keep", sa.String(length=10), nullable=False),
        sa.Column("keep_days", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("title_id", sa.String(length=26), nullable=True),
        sa.Column("owned_before", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(length=100), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("watched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("warned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("keep_asked", sa.Boolean(), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name="fk_media_request_user_id_app_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_media_request_user_id", "media_request", ["user_id"])
    op.create_index("ix_media_request_title_id", "media_request", ["title_id"])
    op.create_index("ix_media_request_state", "media_request", ["state"])

    op.create_table(
        "user_login",
        sa.Column("user_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name="fk_user_login_user_id_app_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "external_id", name="uq_user_login_kind"),
    )
    op.create_index("ix_user_login_user_id", "user_login", ["user_id"])

    op.create_table(
        "user_notice",
        sa.Column("user_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("request_id", sa.String(length=26), nullable=True),
        sa.Column("title_id", sa.String(length=26), nullable=True),
        sa.Column("poster_url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name="fk_user_notice_user_id_app_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_notice_user_id", "user_notice", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_notice_user_id", table_name="user_notice")
    op.drop_table("user_notice")
    op.drop_index("ix_user_login_user_id", table_name="user_login")
    op.drop_table("user_login")
    op.drop_index("ix_media_request_state", table_name="media_request")
    op.drop_index("ix_media_request_title_id", table_name="media_request")
    op.drop_index("ix_media_request_user_id", table_name="media_request")
    op.drop_table("media_request")
    with op.batch_alter_table("plex_account", schema=None) as batch_op:
        batch_op.drop_constraint("fk_plex_account_user_id_app_user", type_="foreignkey")
        batch_op.drop_column("via")
        batch_op.drop_column("user_id")
    with op.batch_alter_table("app_user", schema=None) as batch_op:
        batch_op.drop_constraint("uq_app_user_invite_hash", type_="unique")
        for col in ("email", "media_user_name", "media_user_id", "media_kind", "invite_expires_at",
                    "invite_hash", "kinds", "keep_forever", "auto_approve", "enabled",
                    "display_name", "role"):  # fmt: skip
            batch_op.drop_column(col)
