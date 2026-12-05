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

    async def find(self, kind: str, label: str, year: int | None) -> dict[str, Any] | None:
        try:
            async with asyncio.timeout(FIND_SECONDS):
                hits = await self.titles.search(kind, label)
        except Exception as exc:
            log.info("trending.plugin_find_failed", kind=kind, title=label, error=str(exc))
            return None
        want = title_key(label)
        for h in hits:
            if title_key(h.name) != want:
                continue
            if year and h.year and abs(h.year - year) > 1:
                continue
            return {"ref": h.ref, "name": h.name, "year": h.year, "overview": h.overview,
                    "poster_url": h.poster_url, "byline": getattr(h, "byline", "") or "",
                    "facts": list(getattr(h, "facts", None) or [])}  # (API 1.5)  # fmt: skip
        return None
