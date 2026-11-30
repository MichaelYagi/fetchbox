"""sizes follow the defaults: a profile's stored size that is just the old default is
cleared, so the new default sizes apply (saving a profile used to store every size,
changed or not); a size someone set is kept

Revision ID: 0029_sizes_follow_defaults
Revises: 0028_watchlist_count
Create Date: 2026-11-29 20:00:00
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0029_sizes_follow_defaults"
down_revision: str | None = "0028_watchlist_count"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# the defaults before this release, MB per minute (min, max): frozen here
OLD: dict[str, tuple[float, float | None]] = {
    "SDTV": (2, 100), "DVD": (2, 100), "Unknown-480p": (2, 100), "WEBRip-480p": (2, 100),
    "WEBDL-480p": (2, 100), "Bluray-480p": (2, 100), "Bluray-576p": (3, 100),
    "DVD-Remux": (2, None), "Unknown-720p": (3, 137), "HDTV-720p": (3, 125),
    "WEBRip-720p": (3, 137), "WEBDL-720p": (3, 137), "Bluray-720p": (4, 137),
    "Unknown-1080p": (4, 137), "HDTV-1080p": (4, 137), "WEBRip-1080p": (4, 137),
    "WEBDL-1080p": (4, 137), "Bluray-1080p": (4, 155), "Remux-1080p": (17, 400),
    "Unknown-2160p": (15, 400), "HDTV-2160p": (15, 400), "WEBRip-2160p": (15, 400),
    "WEBDL-2160p": (15, 400), "Bluray-2160p": (35, 400), "Remux-2160p": (35, None),
}  # fmt: skip


def _same(a: Any, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return isinstance(a, int | float) and abs(a - b) < 1e-6


def _is_old_default(quality: str, limit: Any) -> bool:
    old = OLD.get(quality)
    if old is None or not isinstance(limit, dict):
        return False
    return (
        _same(limit.get("min"), old[0])
        and _same(limit.get("max"), old[1])
        and limit.get("preferred") is None
    )


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, sizes FROM quality_profile")).all()
    for pid, raw in rows:
        try:
            sizes = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except ValueError:
            continue  # not sizes as Fetchbox writes them: left as it is
        if not isinstance(sizes, dict):
            continue
        kept = {q: v for q, v in sizes.items() if not _is_old_default(q, v)}
        if kept != sizes:
            conn.execute(
                sa.text("UPDATE quality_profile SET sizes = :s WHERE id = :id"),
                {"s": json.dumps(kept), "id": pid},
            )


def downgrade() -> None:
    """Nothing to undo: a cleared size is the default, which the older code reads as its
    own (old) default again."""
