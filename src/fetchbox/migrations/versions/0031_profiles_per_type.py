"""profiles per type: each media type has its own quality profiles

Movies and TV shared one list. Each video profile now belongs to Movies, and TV gets a
copy of each (same name); every show moves to its copy, and TV's default (Download rules,
the watchlist) follows. A File sizes multiplier set per type (Download rules, 0.10.24) is
built into that type's sizes, so nothing anyone gets changes: TV's copies keep 1.5 x (its
default) without storing anything. Music's profiles are Music's.

Revision ID: 0031_profiles_per_type
Revises: 0030_title_sizes_and_refusals
Create Date: 2026-11-30 05:00:00
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0031_profiles_per_type"
down_revision: str | None = "0030_title_sizes_and_refusals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_ALLOWANCE = {"movie": 1.0, "series": 1.5, "music": 1.0}  # as 0.10.24 had them


def _json(raw: Any, empty: Any) -> Any:
    if raw is None:
        return empty
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return empty
    return raw


def _scaled(v: dict[str, Any], k: float) -> dict[str, Any]:
    def by(x: Any) -> Any:
        return x * k if isinstance(x, int | float) else x

    return {
        "min": by(v.get("min", 0)),
        "preferred": by(v.get("preferred")),
        "max": by(v.get("max")),
    }


def _sizes_for(
    sizes: dict[str, Any], ladder: list[Any], kind: str, allowance: float
) -> dict[str, Any]:
    """The type's own sizes, so that what it gets doesn't change. Before: a size was the
    profile's (or the default) times the type's multiplier. Now: the profile's own, else
    the default times the type's default multiplier (TV 1.5). So a stored size takes the
    multiplier; and where nothing was stored, the default times it is written out unless
    the multiplier was the type's default anyway."""
    from fetchbox.modules.profiles.qualities import default_size  # this release's defaults

    out = {q: _scaled(v, allowance) for q, v in sizes.items() if isinstance(v, dict)}
    if allowance != DEFAULT_ALLOWANCE[kind]:
        for tier in ladder:
            for q in tier.get("qualities", []) if isinstance(tier, dict) else []:
                if q not in out:
                    d = default_size(q)
                    out[q] = _scaled({"min": d.min, "preferred": d.preferred, "max": d.max},
                                     allowance)  # fmt: skip
    return out


def upgrade() -> None:
    with op.batch_alter_table("quality_profile", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("kind", sa.String(length=10), server_default="movie", nullable=False)
        )
        batch_op.drop_constraint("uq_quality_profile_name", type_="unique")
        batch_op.create_unique_constraint("uq_quality_profile_kind", ["kind", "name"])

    conn = op.get_bind()
    conn.execute(sa.text("UPDATE quality_profile SET kind = 'music' WHERE media = 'music'"))

    row = conn.execute(sa.text("SELECT data FROM app_config WHERE id = 'system'")).first()
    cfg = _json(row[0], {}) if row else {}
    rules = cfg.get("rules") or {}

    def allowance(kind: str) -> float:
        v = (rules.get(kind) or {}).get("size_allowance")
        return float(v) if isinstance(v, int | float) and v > 0 else DEFAULT_ALLOWANCE[kind]

    now = datetime.now(UTC).replace(tzinfo=None)
    cols = [c["name"] for c in sa.inspect(conn).get_columns("quality_profile")]
    profiles = conn.execute(sa.text("SELECT * FROM quality_profile")).mappings().all()
    copies: dict[str, str] = {}
    from ulid import ULID

    for p in profiles:
        ladder = _json(p["ladder"], [])
        sizes = _json(p["sizes"], {})
        if p["media"] == "music":
            kind_sizes = _sizes_for(sizes, ladder, "music", allowance("music"))
            if kind_sizes != sizes:
                conn.execute(sa.text("UPDATE quality_profile SET sizes = :s WHERE id = :id"),
                             {"s": json.dumps(kind_sizes), "id": p["id"]})  # fmt: skip
            continue
        movie = _sizes_for(sizes, ladder, "movie", allowance("movie"))
        if movie != sizes:
            conn.execute(sa.text("UPDATE quality_profile SET sizes = :s WHERE id = :id"),
                         {"s": json.dumps(movie), "id": p["id"]})  # fmt: skip
        # TV's copy: the same profile as TV had it (x its multiplier)
        tv = _sizes_for(sizes, ladder, "series", allowance("series"))
        new = str(ULID())
        values = {c: p[c] for c in cols}
        values.update(id=new, kind="series", sizes=json.dumps(tv), version=1,
                      created_at=now, updated_at=now)  # fmt: skip
        names = ", ".join(values)
        params = ", ".join(f":{c}" for c in values)
        conn.execute(sa.text(f"INSERT INTO quality_profile ({names}) VALUES ({params})"), values)
        copies[p["id"]] = new

    for old, new in copies.items():
        conn.execute(
            sa.text(
                "UPDATE title SET profile_id = :new WHERE profile_id = :old AND kind = 'series'"
            ),
            {"new": new, "old": old},
        )

    # TV's defaults follow; the per-type multiplier is built in now
    changed = False
    series = rules.get("series")
    if isinstance(series, dict) and series.get("default_profile_id") in copies:
        series["default_profile_id"] = copies[series["default_profile_id"]]
        changed = True
    watch = cfg.get("watchlist")
    if isinstance(watch, dict) and watch.get("series_profile_id") in copies:
        watch["series_profile_id"] = copies[watch["series_profile_id"]]
        changed = True
    for kind_rules in [*(rules.get(k) for k in ("movie", "series", "music")),
                       *(rules.get("kinds") or {}).values()]:  # fmt: skip
        if isinstance(kind_rules, dict) and kind_rules.get("size_allowance") is not None:
            kind_rules["size_allowance"] = None
            changed = True
    if changed and row:
        conn.execute(sa.text("UPDATE app_config SET data = :d WHERE id = 'system'"),
                     {"d": json.dumps(cfg)})  # fmt: skip


def downgrade() -> None:
    """Back to one list for Movies and TV: shows move to the movie profile of the same name
    and TV's copies go (their own changes with them). Sizes stay as they are."""
    conn = op.get_bind()
    tv = conn.execute(sa.text("SELECT id, name FROM quality_profile WHERE kind = 'series'")).all()
    for pid, name in tv:
        movie = conn.execute(
            sa.text("SELECT id FROM quality_profile WHERE kind = 'movie' AND name = :n"),
            {"n": name},
        ).scalar()
        if movie is None:  # TV-only: it becomes the shared one
            conn.execute(sa.text("UPDATE quality_profile SET kind = 'movie' WHERE id = :id"),
                         {"id": pid})  # fmt: skip
            continue
        conn.execute(sa.text("UPDATE title SET profile_id = :m WHERE profile_id = :t"),
                     {"m": movie, "t": pid})  # fmt: skip
        conn.execute(sa.text("DELETE FROM quality_profile WHERE id = :id"), {"id": pid})
    with op.batch_alter_table("quality_profile", schema=None) as batch_op:
        batch_op.drop_constraint("uq_quality_profile_kind", type_="unique")
        batch_op.create_unique_constraint("uq_quality_profile_name", ["name"])
        batch_op.drop_column("kind")
