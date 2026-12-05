"""Popular: what the world is watching or listening to, beside Trending's "downloading".

Movies and TV: TMDB's trending (with a TMDB key), else Trakt's (with the Trakt Client ID
set for watchlists): who's watching right now, or the most watched this week. Music:
ListenBrainz's most-listened albums this week (free, no key). Each list is kept an hour.
Plugins' kinds have none: their sources say nothing about popularity."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import structlog

from fetchbox.providers.media_servers.trakt import Trakt, TraktError
from fetchbox.providers.metadata import MetadataError, TitleSummary, score
from fetchbox.providers.metadata.listenbrainz import ListenBrainz, ListenBrainzError
from fetchbox.providers.metadata.tmdb import TmdbProvider

if TYPE_CHECKING:
    from fetchbox.modules.discovery.service import DiscoveryService
    from fetchbox.modules.media.service import MediaService
    from fetchbox.modules.system.config import ConfigService

log = structlog.get_logger(__name__)
KEEP_SECONDS = 3600.0
PLUGIN_SECONDS = 30  # a plugin's popular() that takes longer is stopped
PLUGIN_ITEMS = 40


@dataclass
class Popular:
    source: str  # TMDB, Trakt, ListenBrainz; "" when none is set up
    note: str = ""  # what to set up for one, or why it's empty
    items: list[dict[str, Any]] = field(default_factory=list)


class PopularLists:
    def __init__(
        self, config: ConfigService, discovery: DiscoveryService, media: MediaService
    ) -> None:
        self.config = config
        self.discovery = discovery
        self.media = media
        self.transport: Any = None  # tests: fake Trakt / ListenBrainz
        self.plugins: Any = None  # plugin kinds' titles (their popular(); set when plugins are on)
        self._kept: dict[tuple[str, str], tuple[float, Popular]] = {}

    async def owned(self, kind: str) -> dict[str, str]:
        """What's in the library already: {tmdb id, artist mbid or a plugin kind's ref:
        title id}."""
        out: dict[str, str] = {}
        for t in await self.media.all_titles():
            if t.kind != kind:
                continue
            ref = (str(t.tmdb_id) if kind in ("movie", "series") and t.tmdb_id
                   else t.mbid if kind == "music" else (t.meta or {}).get("ref"))  # fmt: skip
            if ref:
                out[str(ref)] = t.id
        return out

    def plugin_list(self, kind: str) -> str:
        """A plugin kind's popular list's name ("New this week"); empty: it has none."""
        if self.plugins is None:
            return ""
        try:
            k, _ = self.plugins.kind(kind)
        except Exception:
            return ""
        return str(getattr(k, "popular_name", "") or "")

    def plugin_windows(self, kind: str) -> bool:
        """A plugin kind's popular list differs today and this week."""
        try:
            k, _ = self.plugins.kind(kind)
        except Exception:
            return True
        return bool(getattr(k, "popular_windows", True))

    async def get(self, kind: str, window: Literal["day", "week"]) -> Popular:
        if kind not in ("movie", "series", "music"):
            if not self.plugin_list(kind):
                return Popular("", "")
            key = (kind, window)
            if (hit := self._kept.get(key)) and time.monotonic() - hit[0] < KEEP_SECONDS:
                return hit[1]
            got = await self._plugin(kind, window)
            if got.items:
                self._kept[key] = (time.monotonic(), got)
            return got
        key = (kind, window if kind != "music" else "week")
        if (hit := self._kept.get(key)) and time.monotonic() - hit[0] < KEEP_SECONDS:
            return hit[1]
        got = await (self._music() if kind == "music" else self._video(kind, window))
        if got.items:  # an empty answer (an error, nothing set up) is asked again next time
            self._kept[key] = (time.monotonic(), got)
        return got

    async def _video(self, kind: str, window: str) -> Popular:
        video: Literal["movie", "series"] = "movie" if kind == "movie" else "series"
        provider = self.discovery.provider()
        if isinstance(provider, TmdbProvider):
            try:
                found = await provider.trending(video, window)
            except MetadataError as exc:
                return Popular("TMDB", f"TMDB: {exc}")
            return Popular("TMDB", items=[{"summary": s, "stat": None} for s in found])
        client_id = self.config.current.watchlist.trakt_client_id
        if client_id is None:
            return Popular(
                "", "Add a TMDB key (Settings, Sources, API keys) or a Trakt "
                "Client ID (Settings, Watchlists) to see what's popular."
            )  # fmt: skip
        trakt = Trakt(client_id.get_secret_value(), transport=self.transport)
        try:
            rows = await trakt.popular(video, window)
        except TraktError as exc:
            return Popular("Trakt", f"Trakt: {exc.message}")
        finally:
            await trakt.aclose()
        verb = "watching now" if window == "day" else "watched this week"
        return Popular("Trakt", items=[
            {"summary": TitleSummary(kind=video, tmdb_id=r["tmdb_id"], name=r["name"],
                                     year=r["year"], rating=score(r["rating"], r["votes"]),
                                     votes=r["votes"] if isinstance(r["votes"], int) else None),
             "stat": f"{_count(r['people'])} {verb}" if r["people"] else None}
            for r in rows
        ])  # fmt: skip

    async def _plugin(self, kind: str, window: str) -> Popular:
        k, got = self.plugins.kind(kind)
        source = str(getattr(k, "popular_source", "") or k.name)
        try:
            async with asyncio.timeout(PLUGIN_SECONDS):
                hits = list(await k.popular(got.ctx, window))
        except Exception as exc:  # (a plugin's failing: said, not raised)
            return Popular(source, f"{source}: {exc or type(exc).__name__}")
        return Popular(source, items=[{"hit": h, "stat": None} for h in hits[:PLUGIN_ITEMS]])

    async def _music(self) -> Popular:
        lb = ListenBrainz(transport=self.transport)
        try:
            top = await lb.top_albums("week")
        except ListenBrainzError as exc:
            return Popular("ListenBrainz", f"ListenBrainz: {exc}")
        finally:
            await lb.aclose()
        return Popular("ListenBrainz", items=[
            {"artist": {"mbid": a.artist_mbid, "name": a.artist, "sort_name": a.artist,
                        "type": None, "country": None, "disambiguation": "",
                        "begin_year": None, "in_library": None},
             "album": {"mbid": a.album_mbid, "name": a.album, "year": None},
             "cover_url": f"https://coverartarchive.org/release-group/{a.album_mbid}/front-250",
             "stat": f"{_count(a.listens)} listens this week" if a.listens else None}
            for a in top
        ])  # fmt: skip


def _count(n: int) -> str:
    return (
        f"{n / 1000:.1f}k" if 1000 <= n < 10000 else f"{round(n / 1000)}k" if n >= 10000 else str(n)
    )
