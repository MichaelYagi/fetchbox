"""subtitle languages: one list, Fetchbox's (Settings > Library > Subtitles), which the
Subtitles plugin now reads. The languages chosen in the plugin's settings move there (when
Fetchbox has none chosen yet), and leave the plugin's settings (its new version refuses
fields it doesn't have). Data only.

Revision ID: 0038_subtitle_languages
Revises: 0037_album_songs
Create Date: 2026-12-03 18:00:00
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0038_subtitle_languages"
down_revision: str | None = "0037_album_songs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_plugin = sa.table("plugin", sa.column("id", sa.String), sa.column("settings", sa.JSON))
_config = sa.table(
    "app_config",
    sa.column("id", sa.String),
    sa.column("data", sa.JSON),
    sa.column("version", sa.Integer),
    sa.column("updated_at", sa.DateTime),
)


def upgrade() -> None:
    from fetchbox.core.languages import is_code

    bind = op.get_bind()
    row = bind.execute(sa.select(_plugin.c.settings).where(_plugin.c.id == "subtitles")).first()
    if row is None or not isinstance(row.settings, dict):
        return
    settings: dict[str, Any] = dict(row.settings)
    part = dict(settings.get("subtitles") or {})
    if "languages" not in part:
        return
    chosen = [x for x in part.pop("languages") or [] if isinstance(x, str) and is_code(x)]
    settings["subtitles"] = part
    bind.execute(sa.update(_plugin).where(_plugin.c.id == "subtitles").values(settings=settings))
    if not chosen:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    q = sa.select(_config.c.data, _config.c.version).where(_config.c.id == "system")
    cfg = bind.execute(q).first()
    if cfg is None:
        bind.execute(
            sa.insert(_config).values(
                id="system",
                data={"subtitles": {"keep": True, "languages": chosen}},
                version=1,
                updated_at=now,
            )
        )
        return
    data: dict[str, Any] = dict(cfg.data or {})
    if (data.get("subtitles") or {}).get("languages"):
        return  # Fetchbox has its own already
    data["subtitles"] = {**(data.get("subtitles") or {}), "keep": True, "languages": chosen}
    bind.execute(
        sa.update(_config)
        .where(_config.c.id == "system")
        .values(data=data, version=cfg.version + 1, updated_at=now)
    )


def downgrade() -> None:
    """The languages go back to the plugin's settings."""
    bind = op.get_bind()
    cfg = bind.execute(sa.select(_config.c.data).where(_config.c.id == "system")).first()
    row = bind.execute(sa.select(_plugin.c.settings).where(_plugin.c.id == "subtitles")).first()
    if cfg is None or row is None or not isinstance(row.settings, dict):
        return
    chosen = ((cfg.data or {}).get("subtitles") or {}).get("languages")
    if not chosen:
        return
    settings = dict(row.settings)
    settings["subtitles"] = {**(settings.get("subtitles") or {}), "languages": chosen}
    bind.execute(sa.update(_plugin).where(_plugin.c.id == "subtitles").values(settings=settings))
