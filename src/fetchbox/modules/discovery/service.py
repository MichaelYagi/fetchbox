"""Metadata lookup through the configured provider (TMDB), with a small TTL cache."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable
from typing import Any

import httpx
import structlog

from fetchbox.core.errors import ProblemError
from fetchbox.core.providers import HealthStatus
from fetchbox.modules.system.config import ConfigService, SystemConfig
from fetchbox.providers.metadata import (
    SOURCE_LANGUAGES,
    LocalText,
    MediaKind,
    MetadataError,
    MetadataProvider,
    MovieDetail,
    SeriesDetail,
    TitleSummary,
    episode_name,
)
from fetchbox.providers.metadata.open import OpenProvider
from fetchbox.providers.metadata.tmdb import TmdbProvider, TmdbSettings
from fetchbox.providers.metadata.tvdb import TvdbClient, TvdbError

DETAIL_TTL = 3600.0
log = structlog.get_logger(__name__)
SEARCH_TTL = 300.0
CACHE_SIZE = 512
FIX_URL = "/settings/sources#tmdb"


class _TTLCache:
    def __init__(self, size: int) -> None:
        self.size = size
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Any | None:
        hit = self._data.get(key)
        if hit is None or hit[0] < time.monotonic():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return hit[1]

    def put(self, key: Any, value: Any, ttl: float) -> None:
        self._data[key] = (time.monotonic() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self.size:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()


def problem(exc: MetadataError) -> ProblemError:
    status, title = {
        "not_found": (404, "Not Found"),
        "rate_limited": (503, "Service Unavailable"),
        "auth": (502, "Bad Gateway"),
        "unavailable": (502, "Bad Gateway"),
    }[exc.kind]
    return ProblemError(status, title, exc.message, slug=f"metadata-{exc.kind.replace('_', '-')}")


async def _or_none[T](work: Awaitable[T]) -> T | None:
    """What ``work`` gives, None when the source fails (MetadataError)."""
    try:
        return await work
    except MetadataError:
        return None


class DiscoveryService:
    def __init__(self, config: ConfigService) -> None:
        self.config = config
        self._transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock
        self._provider: MetadataProvider | None = None
        self._tvdb: TvdbClient | None = None
        self._local: dict[str, TmdbProvider] = {}  # TMDB in another language, by language
        self._cache = _TTLCache(CACHE_SIZE)
        config.on_change(self._reset)

    @property
    def transport(self) -> httpx.AsyncBaseTransport | None:
        return self._transport

    @transport.setter
    def transport(self, value: httpx.AsyncBaseTransport | None) -> None:
        """A new transport (tests): the clients made with the old one are dropped, and what
        they found, so the next request goes through the new one."""
        self._transport = value
        self._provider = None
        self._tvdb = None
        self._local = {}
        self._cache.clear()

    async def _reset(self, _cfg: SystemConfig) -> None:
        await self.aclose()
        self._cache.clear()  # language may have changed

    async def aclose(self) -> None:
        if self._provider is not None:
            await self._provider.aclose()
            self._provider = None
        if self._tvdb is not None:
            await self._tvdb.aclose()
            self._tvdb = None
        for p in self._local.values():
            await p.aclose()
        self._local = {}

    def tvdb(self) -> TvdbClient | None:
        """The TVDB client when a TVDB key is set (optional), else None."""
        cfg = self.config.current.tvdb
        if cfg.api_key is None:
            return None
        if self._tvdb is None:
            self._tvdb = TvdbClient(
                cfg.api_key.get_secret_value(),
                cfg.pin.get_secret_value() if cfg.pin else None,
                transport=self.transport,
            )
        return self._tvdb

    async def absolute_numbers(self, tvdb_id: int | None) -> dict[tuple[int, int], int]:
        """Absolute episode numbers from TVDB; empty without a key, an id, or on errors
        (logged: a refresh never fails over this)."""
        client = self.tvdb()
        if client is None or not tvdb_id:
            return {}
        key = ("absolute", tvdb_id)
        if (hit := self._cache.get(key)) is not None:
            return dict(hit)
        try:
            out = await client.absolute_numbers(tvdb_id)
        except TvdbError as exc:
            log.warning("tvdb.failed", tvdb_id=tvdb_id, error=exc.message)
            return {}
        self._cache.put(key, out, DETAIL_TTL)
        return out

    @property
    def configured(self) -> bool:
        """Movies and shows can be looked up: always (TMDB with a key, else key-free)."""
        return True

    @property
    def tmdb_key(self) -> bool:
        """A TMDB key is set: TMDB, the fuller experience (else TVmaze and Wikidata)."""
        return self.config.current.tmdb.api_key is not None

    def provider(self) -> MetadataProvider:
        if self._provider is None:
            tmdb = self.config.current.tmdb
            if tmdb.api_key is None:  # the default: no key needed
                self._provider = OpenProvider(transport=self.transport)
            else:
                settings = TmdbSettings(
                    api_key=tmdb.api_key, language=tmdb.language, include_adult=tmdb.include_adult
                )
                self._provider = TmdbProvider(settings, transport=self.transport)
        return self._provider

    async def search(self, q: str, kind: MediaKind, year: int | None) -> list[TitleSummary]:
        key = ("search", kind, q.strip().lower(), year)
        if (hit := self._cache.get(key)) is not None:
            return list(hit)
        try:
            out = await self.provider().search(q, kind, year)
        except MetadataError as exc:
            raise problem(exc) from None
        self._cache.put(key, out, SEARCH_TTL)
        return out

    async def movie(self, tmdb_id: int, *, fresh: bool = False) -> MovieDetail:
        key = ("movie", tmdb_id)
        if not fresh and (hit := self._cache.get(key)) is not None:
            return hit  # type: ignore[no-any-return]
        try:
            out = await self.provider().get_movie(str(tmdb_id))
        except MetadataError as exc:
            raise problem(exc) from None
        self._cache.put(key, out, DETAIL_TTL)
        return out

    async def series(self, tmdb_id: int, *, fresh: bool = False) -> SeriesDetail:
        key = ("series", tmdb_id)
        if not fresh and (hit := self._cache.get(key)) is not None:
            return hit  # type: ignore[no-any-return]
        try:
            out = await self.provider().get_series(str(tmdb_id))
        except MetadataError as exc:
            raise problem(exc) from None
        self._cache.put(key, out, DETAIL_TTL)
        return out

    async def series_quick(self, tmdb_id: int) -> SeriesDetail:
        """The show without its episodes, from one request where its source can (TMDB);
        else as ``series``."""
        provider = self.provider()
        if not isinstance(provider, TmdbProvider):
            return await self.series(tmdb_id)
        try:
            return await provider.get_series(str(tmdb_id), episodes=False)
        except MetadataError as exc:
            raise problem(exc) from None

    # ---- for people reading Fetchbox in another language (display only) ------------------

    def local_provider(self, lang: str | None) -> TmdbProvider | None:
        """TMDB asked in ``lang`` (with a key; none for English or a language it can't)."""
        tmdb = self.config.current.tmdb
        if not lang or lang not in SOURCE_LANGUAGES or tmdb.api_key is None:
            return None
        if lang not in self._local:
            self._local[lang] = TmdbProvider(TmdbSettings(
                api_key=tmdb.api_key, language=SOURCE_LANGUAGES[lang].tmdb,
                include_adult=tmdb.include_adult,
            ), transport=self.transport)  # fmt: skip
        return self._local[lang]

    async def local_summaries(
        self, lang: str, wanted: list[tuple[MediaKind, int]]
    ) -> dict[str, LocalText]:
        """Titles' names, overviews and posters in ``lang`` ("movie:603" -> them), for
        search results and trending; none without a TMDB key, or where nothing is."""
        local = self.local_provider(lang)
        if local is None:
            return {}
        gate = asyncio.Semaphore(6)

        async def one(kind: MediaKind, tmdb_id: int) -> tuple[str, LocalText | None]:
            key = ("local", lang, kind, tmdb_id)
            if (hit := self._cache.get(key)) is None:
                async with gate:
                    try:
                        hit = await local.local_text(kind, tmdb_id, lang, episodes=False)
                    except MetadataError:
                        return f"{kind}:{tmdb_id}", None
                self._cache.put(key, hit, DETAIL_TTL)
            return f"{kind}:{tmdb_id}", hit

        found = await asyncio.gather(*(one(k, i) for k, i in dict.fromkeys(wanted)))
        return {key: t for key, t in found
                if t is not None and (t.name or t.overview or t.poster_url)}  # fmt: skip

    async def local_detail(
        self, kind: MediaKind, tmdb_id: int, lang: str
    ) -> MovieDetail | SeriesDetail:
        """A title's details for showing to someone reading in ``lang``: the English ones,
        with what TMDB has in that language in their place (name, overview, tagline,
        genres, poster, cast's characters and names, trailer, seasons' and episodes'
        names)."""
        local = self.local_provider(lang)
        key = ("local-detail", lang, kind, tmdb_id)
        if local is not None and (hit := self._cache.get(key)) is not None:
            return hit  # type: ignore[no-any-return]
        english: Awaitable[MovieDetail | SeriesDetail] = (
            self.movie(tmdb_id) if kind == "movie" else self.series(tmdb_id)
        )
        if local is None:
            return await english
        theirs_detail: Awaitable[MovieDetail | SeriesDetail] = (
            local.get_movie(str(tmdb_id)) if kind == "movie" else local.get_series(str(tmdb_id))
        )
        # the English and that language's at once (each its own requests to TMDB); English
        # only, should that language's fail
        en, text, other = await asyncio.gather(
            english,
            _or_none(local.local_text(kind, tmdb_id, lang, episodes=False)),
            _or_none(theirs_detail),
        )  # fmt: skip
        if text is None or other is None:
            return en
        theirs = {c.tmdb_id: c for c in other.cast if c.tmdb_id}
        # people's names: as TMDB's cast in that language writes them, else as they're
        # also known (TMDB's person page), else as they are
        named = {i: c.name for i, c in theirs.items() if local.written_in(lang, c.name)}
        rest = [c.tmdb_id for c in en.cast if c.tmdb_id and c.tmdb_id not in named]
        for i, n in zip(rest, await asyncio.gather(*(local.person_name(i, lang) for i in rest)),
                        strict=True):  # fmt: skip
            if n:
                named[i] = n
        cast = [
            c.model_copy(update={
                "name": named.get(c.tmdb_id or 0) or c.name,
                "character": (theirs[c.tmdb_id].character if c.tmdb_id in theirs else None)
                or c.character,
            })
            for c in en.cast
        ]  # fmt: skip
        update: dict[str, Any] = {
            "name": text.name or en.name,
            "overview": text.overview or en.overview,
            "tagline": text.tagline or en.tagline,
            "genres": text.genres or en.genres,
            "poster_url": text.poster_url or en.poster_url,
            "cast": cast,
            "trailer_url": other.trailer_url or en.trailer_url,
        }
        if isinstance(en, SeriesDetail) and isinstance(other, SeriesDetail):
            seasons = {s.number: s for s in other.seasons}
            update["seasons"] = [
                s.model_copy(update={
                    "name": (seasons[s.number].name if s.number in seasons else None) or s.name,
                    "episodes": [
                        e.model_copy(update={"name": episode_name(next((x.name for x in
                            seasons[s.number].episodes if x.number == e.number), None)
                            if s.number in seasons else None) or e.name})
                        for e in s.episodes
                    ],
                })
                for s in en.seasons
            ]  # fmt: skip
        out = en.model_copy(update=update)
        self._cache.put(key, out, DETAIL_TTL)
        return out

    async def health(self) -> HealthStatus:
        res = await self.provider().test()
        if not res.ok:
            return HealthStatus(status="error", message=res.message)
        if not self.tmdb_key:
            return HealthStatus(status="ok", message=f"{res.message}; a TMDB key adds posters "
                                "for every movie, backdrops and release dates by kind")  # fmt: skip
        return HealthStatus(status="ok", message=res.message)
