"""Plugins' media kinds for Trending's Most downloaded: their indexer categories, how they
read a release name (``parse``) and their own search (to match a title), each guarded:
a plugin that fails or is slow leaves its kind's list empty, nothing else. Only plugins
that add a media kind with indexer categories take part (not, say, Subtitles)."""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from fetchbox.modules.releases.decision import title_key
from fetchbox.modules.trending.names import Read
from fetchbox.modules.trending.score import best as best_fit
from fetchbox.plugin.titles import PluginTitles

log = structlog.get_logger(__name__)
FIND_SECONDS = 20.0


class PluginTrending:
    def __init__(self, titles: PluginTitles) -> None:
        self.titles = titles

    def kinds(self) -> list[tuple[str, str, tuple[int, ...]]]:
        return [
            (kid, k.name, tuple(getattr(k, "categories", ()) or ()))
            for kid, k, _ in self.titles.running()
            if getattr(k, "categories", ())
        ]  # a kind without categories: its releases can't be told apart in a feed

    def parse(self, kind: str, name: str) -> Read | None:
        try:
            k, _ = self.titles.kind(kind)
            p = k.parse(name)
        except Exception as exc:  # the plugin's parse failing: not its kind's
            log.debug("trending.plugin_parse_failed", kind=kind, error=str(exc))
            return None
        if p is None or not (key := title_key(p.title)):
            return None
        detail = None
        if p.numbers:
            first = p.numbers[0]
            detail = f"#{first:g}" if len(p.numbers) == 1 else f"#{first:g}-{p.numbers[-1]:g}"
        return Read(f"{key}|{p.year or ''}", p.title, p.year, detail, p.quality)

    def claims(self, kind: str, name: str) -> bool:
        """Whether the kind says a release in another kind's categories is surely its own
        (API 1.7; a kind that doesn't say claims none)."""
        try:
            k, _ = self.titles.kind(kind)
            return bool(getattr(k, "claims", lambda _n: False)(name))
        except Exception as exc:
            log.debug("trending.plugin_claims_failed", kind=kind, error=str(exc))
            return False

    async def find(
        self, kind: str, label: str, year: int | None, numbered: bool = False
    ) -> dict[str, Any] | None:
        try:
            async with asyncio.timeout(FIND_SECONDS):
                hits = await self.titles.search(kind, label)
        except Exception as exc:
            log.info("trending.plugin_find_failed", kind=kind, title=label, error=str(exc))
            return None
        h = pick(label, year, hits, numbered=numbered)
        if h is None:
            return None
        return {"ref": h.ref, "name": h.name, "year": h.year, "overview": h.overview,
                "poster_url": h.poster_url, "byline": getattr(h, "byline", "") or "",
                "facts": list(getattr(h, "facts", None) or [])}  # (API 1.5)  # fmt: skip


def _names(h: Any) -> list[str]:
    """A hit's name and the others it's known by (API 1.7)."""
    return [h.name, *[str(a) for a in getattr(h, "aliases", None) or [] if a]]


def pick(label: str, year: int | None, hits: list[Any], *, numbered: bool = False) -> Any | None:
    """The title a release's name is, of the kind's search results for it: one of that very
    name (its year, or a year apart; no year said: the newest of them, as what's out this
    week is of the series running now, not a 1974 one of the same name); else the one its
    name fits best by a clear margin (score.py, as movies and shows are matched).

    `numbered`: the release is an issue or volume of it ("Saga 061 (2023)", "v05 (2028)"),
    so its year is that issue's, not the series': the series started then or before (the
    latest to have started by then, of that very name)."""
    if numbered and year:
        near = [h for h in hits if not (h.year and h.year > year + 1)]
    else:
        near = [h for h in hits if not (year and h.year and abs(h.year - year) > 1)]
    want = title_key(label)
    same = [h for h in near if want in {title_key(n) for n in _names(h)}]
    if same:
        if numbered and year:
            return max(same, key=lambda h: h.year or 0)
        if year:
            return min(same, key=lambda h: abs((h.year or year) - year))
        return max(same, key=lambda h: h.year or 0)
    return best_fit([label], [(h, _names(h)) for h in near])
