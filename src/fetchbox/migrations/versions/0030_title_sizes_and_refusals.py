"""title sizes and refusals: a title's own size allowance (or any size), and why the last
search for something missing took nothing; notification targets still on the defaults get
the new "found but not taken" notification (on by default)

Revision ID: 0030_title_sizes_and_refusals
Revises: 0029_sizes_follow_defaults
Create Date: 2026-11-30 03:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_title_sizes_and_refusals"
down_revision: str | None = "0029_sizes_follow_defaults"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# the events chosen by default before this one
OLD_DEFAULTS = {
    "import.completed", "file.upgraded", "download.failed", "import.failed",
    "storage.offline", "storage.low_space",
}  # fmt: skip
NEW = "search.refused"


def _events(raw: object) -> list[str] | None:
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None
    return v if isinstance(v, list) else None


def _retarget(add: bool) -> None:
    conn = op.get_bind()
    for tid, raw in conn.execute(sa.text("SELECT id, events FROM notification_target")).all():
        events = _events(raw)
        if events is None:
            continue
        if add and set(events) >= OLD_DEFAULTS and NEW not in events:
            new = [*events, NEW]
        elif not add and NEW in events:
            new = [e for e in events if e != NEW]
        else:
            continue
        conn.execute(
            sa.text("UPDATE notification_target SET events = :e WHERE id = :id"),
            {"e": json.dumps(new), "id": tid},
        )


def upgrade() -> None:
    with op.batch_alter_table("title", schema=None) as batch_op:
        batch_op.add_column(sa.Column("size_allowance", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("any_size", sa.Boolean(), server_default="0", nullable=False))
        batch_op.add_column(sa.Column("refused", sa.JSON(), nullable=True))
    _retarget(add=True)


def downgrade() -> None:
    _retarget(add=False)
    with op.batch_alter_table("title", schema=None) as batch_op:
        batch_op.drop_column("refused")
        batch_op.drop_column("any_size")
        batch_op.drop_column("size_allowance")
