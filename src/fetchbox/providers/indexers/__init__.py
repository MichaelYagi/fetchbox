"""Indexer providers: search for torrents (Torznab first, YAML definitions later)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from fetchbox.core.providers import Provider, ProviderCategory


class IndexerError(Exception):
    """A request to an indexer failed. ``kind`` decides backoff and how it's reported."""

    def __init__(
        self,
        kind: Literal["auth", "rate_limited", "unavailable", "invalid_response", "config"],
        message: str,
        *,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True)
class SearchQuery:
    """What an indexer is asked for; indexers ignore the fields they can't use."""

    kind: str  # movie, series, music, or a plugin's media kind (comics)
    terms: tuple[str, ...]  # music: "artist album"
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    absolute: int | None = None
    air_date: date | None = None
    ids: dict[str, str] = field(default_factory=dict)  # tmdb / imdb / tvdb
    categories: tuple[int, ...] = ()  # a plugin's media kind: the Newznab categories to ask


class ReleaseCandidate(BaseModel):
    """One search result as an indexer reported it."""

    model_config = ConfigDict(frozen=True)

    title: str
    source_id: str = ""  # filled in by the sources module
    source_name: str = ""
    priority: int = 25  # indexer priority; lower wins
    guid: str | None = None
    info_hash: str | None = None
    download_url: str | None = None  # .torrent (may redirect to a magnet)
    magnet_url: str | None = None
    info_url: str | None = None  # the indexer's details page
    size: int | None = None  # bytes
    seeders: int | None = None
    leechers: int | None = None
    published_at: datetime | None = None
    categories: tuple[int, ...] = ()
    indexer_flags: frozenset[str] = frozenset()
    # torrent (magnet / .torrent) or usenet (an NZB, for SABnzbd or NZBGet)
    protocol: Literal["torrent", "usenet"] = "torrent"
    grabs: int | None = None  # usenet: how often it was downloaded (its "seeders")
    # what the indexer says it is, when it says (Torznab's imdbid / tmdbid / tvdbid)
    imdb_id: str | None = None  # "tt0133093"
    tmdb_id: int | None = None
    tvdb_id: int | None = None


@dataclass(frozen=True)
class TorrentSource:
    """What a download client is given: a magnet link or .torrent bytes, a direct HTTP(S)
    file (``url``, fetched by the built-in ``direct`` client into ``name``/), or an NZB
    (``nzb``, for a Usenet client)."""

    @property
    def protocol(self) -> Literal["torrent", "usenet", "direct"]:
        return "usenet" if self.nzb is not None else "direct" if self.url else "torrent"

    magnet: str | None = None
    torrent: bytes | None = None
    url: str | None = None
    nzb: bytes | None = None  # usenet: the NZB file, for a Usenet client
    name: str | None = None  # direct downloads: folder name; usenet: the job's name
    size: int | None = None  # direct downloads: expected bytes, if known


# Newznab's top-level categories for the built-in kinds
DEFAULT_CATEGORIES: dict[str, tuple[int, ...]] = {
    "movie": (2000,), "series": (5000,), "music": (3000,),
}  # fmt: skip


def in_categories(got: tuple[int, ...], wanted: set[int]) -> bool:
    """A release in one of ``wanted``: exactly, or within a top-level one (2000: 2000-2999)."""
    return any(c in wanted or (c // 1000 * 1000) in wanted for c in got)


class IndexerProvider(Provider):
    category: ClassVar[ProviderCategory] = "indexer"

    async def search(self, q: SearchQuery) -> list[ReleaseCandidate]:
        raise NotImplementedError

    async def rss(self) -> list[ReleaseCandidate]:
        raise NotImplementedError

    async def feed(self, kind: str, categories: tuple[int, ...] = ()) -> list[ReleaseCandidate]:
        """The newest releases of one kind (movie, series, music; a plugin's kind with its
        ``categories``), for Trending. By default: the RSS feed, kept to those categories
        (a whole range: 2000 takes 2040 too); an indexer that can ask by category does."""
        cats = set(categories) or set(DEFAULT_CATEGORIES.get(kind, ()))
        # no categories at all: movies and TV still (their names tell one from the other)
        video = kind in ("movie", "series")
        return [
            c for c in await self.rss()
            if in_categories(c.categories, cats) or (video and not c.categories)
        ]  # fmt: skip

    async def resolve(self, c: ReleaseCandidate) -> TorrentSource:
        raise NotImplementedError

    async def aclose(self) -> None:
        """Release connections. Safe to call more than once."""
