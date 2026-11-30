"""Found but not taken: when a search for something missing finds well-seeded releases and
takes none for a reason a setting could change (too large, too small, a quality the title
doesn't take, a Download rules word), the title keeps a short summary of it. The title
page shows it, with a way to allow bigger files for that title, and a notification says
so once (not again until the reasons change).

Every media type gets the same: movies, TV and music from the decision engine's
rejections, a plugin's type from its own size check."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update

from fetchbox.core.db import Database, utcnow
from fetchbox.core.events import Actor, EventBus, Subject

# What a setting can change; anything else (the wrong title, a sample, too few seeders,
# blocklisted) isn't worth telling anyone about
FIXABLE = frozenset({"size_too_large", "size_too_small", "quality_not_allowed", "rule"})
MIN_SEEDERS = 5  # well-seeded: a torrent with fewer isn't worth an override (Usenet: any)


@dataclass(frozen=True)
class Refused:
    title: str
    size: int | None
    seeders: int | None  # None: Usenet
    quality: str | None
    reasons: tuple[str, ...]  # FIXABLE codes
    message: str = ""
    # too large: the size allowance that would take it (this title's, rounded up)
    allowance_needed: float | None = None


def summarize(what: str, refused: list[Refused], accepted: int) -> dict[str, Any] | None:
    """The summary a title keeps, or None (one was taken, or nothing worth telling)."""
    if accepted:
        return None
    worth = [
        r for r in refused
        if r.reasons and set(r.reasons) <= FIXABLE
        and (r.seeders is None or r.seeders >= MIN_SEEDERS)
    ]  # fmt: skip
    if not worth:
        return None
    reasons = Counter(r.reasons[0] for r in worth)
    best = max(worth, key=lambda r: (r.seeders if r.seeders is not None else 10**6, r.size or 0))
    needed = [r.allowance_needed for r in worth if r.allowance_needed]
    return {
        "what": what,
        "at": utcnow().isoformat(),
        "found": len(worth),
        "reasons": dict(reasons.most_common()),
        "best": {
            "title": best.title,
            "size": best.size,
            "seeders": best.seeders,
            "quality": best.quality,
            "reason": best.reasons[0],
            "message": best.message,
        },
        # the smallest allowance that takes at least one of them (too large)
        "allowance_needed": min(needed) if needed else None,
    }


def round_up(allowance: float) -> float:
    """To the next half: 1.37 -> 1.5, 2.1 -> 2.5."""
    return math.ceil(allowance * 2 - 1e-9) / 2


def _key(summary: dict[str, Any] | None) -> Any:
    return None if summary is None else (summary["what"], sorted(summary["reasons"]))


async def record(
    db: Database, bus: EventBus, title_id: str, name: str, summary: dict[str, Any] | None
) -> None:
    """Keep it on the title (or clear it); tell once when it's new or its reasons change."""
    from fetchbox.modules.media.models import Title

    async with db.sessionmaker() as s:
        old = (await s.execute(select(Title.refused).where(Title.id == title_id))).scalar()
        if old == summary or (old is None and summary is None):
            return
        # a plain update: not a change someone made, so the title's version (ETag) stays
        await s.execute(update(Title).where(Title.id == title_id).values(refused=summary))
        await s.commit()
    if summary is not None and _key(old) != _key(summary):
        reasons = summary["reasons"]
        await bus.emit(
            "search.refused",
            subject=Subject(type="title", id=title_id),
            actor=Actor(type="system", id="search", name="Search"),
            name=name,
            what=summary["what"],
            found=summary["found"],
            reasons=reasons,
            text=describe(summary),
        )


LABELS = {
    "size_too_large": "too large",
    "size_too_small": "too small",
    "quality_not_allowed": "not an allowed quality",
    "rule": "ruled out by Download rules",
}


def describe(summary: dict[str, Any]) -> str:
    """ "6 too large (best: 18.2 GB, 230 seeders) · 3 not an allowed quality"."""
    best = summary["best"]
    parts = []
    for code, n in summary["reasons"].items():
        part = f"{n} {LABELS.get(code, code)}"
        if code == best["reason"]:
            bits = []
            if best.get("size"):
                bits.append(f"{best['size'] / 1024**3:.1f} GB")
            if best.get("seeders") is not None:
                bits.append(f"{best['seeders']} seeders")
            got = ", ".join(bits)
            if got:
                part += f" (best: {got})"
        parts.append(part)
    return " · ".join(parts)
