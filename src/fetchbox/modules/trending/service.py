"""Most downloaded: what people are downloading, by media type, from your indexers.

Every hour each indexer's newest releases are read, per type (movies, TV, music, and each
plugin's kind in its own categories), and each release's people are kept: the most seen
downloading it (leechers), sharing it (seeders) and, on Usenet, having fetched it (grabs).
Releases are grouped into the title they're of and ranked by those people over the last
day or week. The top titles are matched to what Add shows for them (TMDB/TVmaze,
MusicBrainz, the plugin's own search), once, so a card opens Add's usual dialog.

It only reads feeds: nothing is ever added or downloaded from here."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

import structlog
from sqlalchemy import delete, select

from fetchbox.core.db import Database, utcnow
from fetchbox.core.jobs import JobContext, JobRunner
from fetchbox.modules.releases.decision import title_key
from fetchbox.modules.releases.music import match_album, norm
from fetchbox.modules.trending.models import TrendingMatch, TrendingRelease
from fetchbox.modules.trending.names import Read, read_music, read_video
from fetchbox.providers.indexers import IndexerError, ReleaseCandidate
from fetchbox.providers.metadata import TitleSummary

if TYPE_CHECKING:
    from fetchbox.modules.discovery.service import DiscoveryService
    from fetchbox.modules.media.music import MusicService
    from fetchbox.modules.media.service import MediaService
    from fetchbox.modules.sources.service import IndexerSource, SourcesService

log = structlog.get_logger(__name__)

TRENDING_JOB = "trending.sync"
EVERY = timedelta(hours=1)
KEEP = timedelta(days=8)  # releases kept: a week's ranking, and a day's margin
FEED_TIMEOUT = 60.0
MATCH_TOP = 40  # titles matched per type each run (the ones shown)
MATCH_MUSIC = 25  # MusicBrainz allows one request a second
RETRY_UNMATCHED = timedelta(days=1)
ALT_CHECKS = 3  # search hits whose other names (TMDB's alternative titles) are checked
WINDOWS = {"day": timedelta(days=1), "week": timedelta(days=7)}


class PluginKinds(Protocol):
    """The running plugins' media kinds, for Trending (given by the app: modules don't
    import plugins)."""

    def kinds(self) -> list[tuple[str, str, tuple[int, ...]]]:
        """(kind id, name, indexer categories) of each running plugin kind."""
        ...

    def parse(self, kind: str, name: str) -> Read | None: ...

    async def find(self, kind: str, label: str, year: int | None) -> dict[str, Any] | None:
        """The kind's own search: the best hit for this title ({ref, name, year,
        overview, poster_url}), or None."""
        ...


@dataclass
class Group:
    key: str
    label: str
    year: int | None = None
    leechers: int = 0
    seeders: int = 0
    grabs: int = 0
    releases: int = 0
    qualities: Counter[str] = field(default_factory=Counter)
    details: Counter[str] = field(default_factory=Counter)
    newest: datetime | None = None
    sample: str = ""  # its busiest release's name
    _busiest: int = -1
    # the ids indexers gave its releases ("tmdb:603", "imdb:tt0133093"), most given first
    ids: Counter[str] = field(default_factory=Counter)

    @property
    def score(self) -> int:
        return self.leechers + self.seeders + self.grabs


MATCHER = 2  # 2: indexers' ids, TMDB's other names, one-word names need their year


def _before_ids(m: TrendingMatch) -> bool:
    """Unmatched by the matcher before ids and other names (0.10.41): tried again, once."""
    return not m.matched and (m.found or {}).get("matcher") != MATCHER


def _before_ratings(m: TrendingMatch) -> bool:
    """A movie or show matched before ratings were kept (0.10.36): matched again, once."""
    summary = (m.found or {}).get("summary")
    return isinstance(summary, dict) and "rating" not in summary


def _when(r: TrendingRelease) -> datetime:
    return r.published_at or r.first_seen


class TrendingService:
    def __init__(
        self,
        db: Database,
        jobs: JobRunner,
        sources: SourcesService,
        discovery: DiscoveryService,
        media: MediaService,
        music: MusicService,
    ) -> None:
        self.db = db
        self.jobs = jobs
        self.sources = sources
        self.discovery = discovery
        self.media = media
        self.music = music
        self.plugins: PluginKinds | None = None  # set by the app when plugins run
        self.updated_at: datetime | None = None

    def register_jobs(self, scheduler: Any = None) -> None:
        @self.jobs.handler(TRENDING_JOB, queue="net", max_attempts=1)
        async def run(ctx: JobContext) -> dict[str, Any]:
            return await self.sync(progress=ctx.progress)

        if scheduler is not None:
            from fetchbox.core.schedules import ScheduleDef

            scheduler.define(
                ScheduleDef(
                    "trending", TRENDING_JOB, EVERY,
                    "Read every indexer's newest releases for Trending's Most downloaded "
                    "(what people are downloading); nothing is added or downloaded",
                )
            )  # fmt: skip

    async def start(self) -> Any:
        """Read the feeds now (a job; only one at a time)."""
        return await self.jobs.enqueue(TRENDING_JOB, {}, dedupe_key="trending")

    # ---- the kinds ----------------------------------------------------------------------------

    def kinds(self) -> list[tuple[str, str, tuple[int, ...]]]:
        core = [("movie", "Movies", ()), ("series", "TV", ()), ("music", "Music", ())]
        return core + (self.plugins.kinds() if self.plugins else [])

    def _read(self, kind: str, name: str) -> Read | None:
        if kind in ("movie", "series"):
            return read_video(kind, name)
        if kind == "music":
            return read_music(name)
        return self.plugins.parse(kind, name) if self.plugins else None

    # ---- reading the feeds --------------------------------------------------------------------

    async def _feed(
        self, src: IndexerSource, kind: str, cats: tuple[int, ...]
    ) -> list[ReleaseCandidate]:
        try:
            return await asyncio.wait_for(src.provider.feed(kind, cats), FEED_TIMEOUT)
        except (NotImplementedError, TimeoutError, IndexerError) as exc:
            log.info("trending.feed_skipped", source=src.name, kind=kind, error=str(exc))
        except Exception as exc:  # one broken feed mustn't stop the others
            log.warning("trending.feed_failed", source=src.name, kind=kind, error=str(exc))
        return []

    async def sync(
        self, *, progress: Callable[[float, str], Awaitable[None]] | None = None
    ) -> dict[str, Any]:
        sources = await self.sources.release_sources()
        kinds = self.kinds()
        seen: dict[str, int] = {}
        now = utcnow()
        for n, (kind, name, cats) in enumerate(kinds, 1):
            found = await asyncio.gather(*(self._feed(s, kind, cats) for s in sources))
            rows: dict[tuple[str, str], tuple[ReleaseCandidate, Read]] = {}
            for src, releases in zip(sources, found, strict=True):
                for c in releases:
                    if (r := self._read(kind, c.title)) is not None:
                        rows[(src.id, c.title)] = (c, r)
            await self._store(kind, rows, now)
            seen[kind] = len(rows)
            if progress:
                await progress(n / (len(kinds) + 1), f"{name}: {len(rows)} releases")
        async with self.db.sessionmaker() as s:
            await s.execute(delete(TrendingRelease).where(TrendingRelease.first_seen < now - KEEP))
            await s.commit()
        matched = 0
        for kind, _name, _cats in kinds:
            matched += await self._match(kind)
        self.updated_at = utcnow()
        log.info("trending.synced", releases=seen, matched=matched, indexers=len(sources))
        return {"releases": seen, "matched": matched, "indexers": len(sources)}

    async def _store(
        self, kind: str, rows: dict[tuple[str, str], tuple[ReleaseCandidate, Read]], now: datetime
    ) -> None:
        if not rows:
            return
        async with self.db.sessionmaker() as s:
            have = {
                (r.source_id, r.name): r
                for r in (
                    await s.execute(
                        select(TrendingRelease).where(
                            TrendingRelease.kind == kind,
                            TrendingRelease.name.in_([name for _, name in rows]),
                        )
                    )
                ).scalars()
            }
            for (source_id, name), (c, r) in rows.items():
                row = have.get((source_id, name))
                if row is None:
                    row = TrendingRelease(
                        kind=kind, key=r.key[:300], source_id=source_id, name=name,
                        label=r.label, year=r.year, detail=r.detail, quality=r.quality,
                        published_at=c.published_at, first_seen=now,
                    )  # fmt: skip
                    s.add(row)
                row.imdb_id = row.imdb_id or c.imdb_id
                row.tmdb_id = row.tmdb_id or c.tmdb_id
                row.tvdb_id = row.tvdb_id or c.tvdb_id
                row.leechers = max(row.leechers or 0, c.leechers or 0)
                row.seeders = max(row.seeders or 0, c.seeders or 0)
                row.grabs = max(row.grabs or 0, c.grabs or 0)
                row.last_seen = now
            await s.commit()

    # ---- ranking ------------------------------------------------------------------------------

    async def groups(self, kind: str, window: str = "week") -> list[Group]:
        since = utcnow() - WINDOWS.get(window, WINDOWS["week"])
        async with self.db.sessionmaker() as s:
            rows = list(
                (
                    await s.execute(
                        select(TrendingRelease).where(
                            TrendingRelease.kind == kind, TrendingRelease.last_seen >= since
                        )
                    )
                ).scalars()
            )
        out: dict[str, Group] = {}
        for r in rows:
            if _when(r) < since:
                continue  # out before the window: what's new in it ranks
            g = out.setdefault(r.key, Group(r.key, r.label, r.year))
            g.leechers += r.leechers
            g.seeders += r.seeders
            g.grabs += r.grabs
            g.releases += 1
            if r.quality:
                g.qualities[r.quality] += 1
            if r.detail:
                g.details[r.detail] += r.leechers + r.seeders + r.grabs + 1
            g.year = g.year or r.year
            for tag, v in (("tmdb", r.tmdb_id), ("imdb", r.imdb_id), ("tvdb", r.tvdb_id)):
                if v:
                    g.ids[f"{tag}:{v}"] += 1
            if (busy := r.leechers + r.seeders + r.grabs) > g._busiest:
                g._busiest, g.sample = busy, r.name
            when = _when(r)
            g.newest = when if g.newest is None or when > g.newest else g.newest
        return sorted(out.values(), key=lambda g: (-g.score, -(g.newest or since).timestamp()))

    # ---- matching -----------------------------------------------------------------------------

    async def _match(self, kind: str) -> int:
        top = (await self.groups(kind, "week"))[: MATCH_MUSIC if kind == "music" else MATCH_TOP]
        if not top:
            return 0
        now = utcnow()
        async with self.db.sessionmaker() as s:
            done = {
                m.key: m
                for m in (
                    await s.execute(
                        select(TrendingMatch).where(
                            TrendingMatch.kind == kind,
                            TrendingMatch.key.in_([g.key for g in top]),
                        )
                    )
                ).scalars()
            }
        todo = [
            g for g in top
            if g.key not in done
            or (not done[g.key].matched and done[g.key].tried_at < now - RETRY_UNMATCHED)
            or _before_ratings(done[g.key])
            or _before_ids(done[g.key])
        ]  # fmt: skip
        matched = 0
        for g in todo:
            try:
                found = await self._find(kind, g)
            except Exception as exc:  # a lookup that fails: tried again next run
                log.info("trending.match_failed", kind=kind, title=g.label, error=str(exc))
                continue
            async with self.db.sessionmaker() as s:
                row = (
                    await s.execute(
                        select(TrendingMatch).where(
                            TrendingMatch.kind == kind, TrendingMatch.key == g.key
                        )
                    )
                ).scalar_one_or_none() or TrendingMatch(kind=kind, key=g.key)
                # (an unmatched one notes it was tried by this matcher: see _before_ids)
                row.matched, row.tried_at = found is not None, utcnow()
                row.found = found if found is not None else {"matcher": MATCHER}
                s.add(row)
                await s.commit()
            matched += found is not None
        return matched

    async def _find(self, kind: str, g: Group) -> dict[str, Any] | None:
        if kind in ("movie", "series"):
            video: Literal["movie", "series"] = "movie" if kind == "movie" else "series"
            title = await self._by_ids(video, g) or await self._by_name(video, g)
            return {"summary": title.model_dump(mode="json")} if title else None
        if kind == "music":
            album_name = g.details.most_common(1)[0][0] if g.details else ""
            mb = self.music.client()
            try:
                found = await mb.find_album(g.label, album_name)
            finally:
                await mb.aclose()
            if found is None:
                return None
            artist, album = found
            if norm(artist.name).removeprefix("the ") != norm(g.label).removeprefix("the "):
                return None
            if not match_album(g.sample, artist.name, album.title).ok:
                return None
            return {
                "artist": {
                    "mbid": artist.id, "name": artist.name, "sort_name": artist.sort_name,
                    "type": artist.type, "country": artist.country,
                    "disambiguation": artist.disambiguation, "begin_year": artist.begin_year,
                },
                "album": {"mbid": album.id, "name": album.title,
                          "year": album.release_date.year if album.release_date else None},
                "cover_url": f"https://coverartarchive.org/release-group/{album.id}/front-250",
            }  # fmt: skip
        if self.plugins is None:
            return None
        hit = await self.plugins.find(kind, g.label, g.year)
        return {"hit": hit} if hit else None

    async def _by_ids(self, video: Literal["movie", "series"], g: Group) -> TitleSummary | None:
        """Which title the indexers said its releases are (their ids): no guessing."""
        for tag_id, _n in g.ids.most_common():
            tag, _, value = tag_id.partition(":")
            try:
                if tag == "tmdb":
                    d = await (self.discovery.movie(int(value)) if video == "movie"
                               else self.discovery.series(int(value)))  # fmt: skip
                    hit: TitleSummary | None = TitleSummary.model_validate(
                        d.model_dump(include=set(TitleSummary.model_fields))
                    )
                else:
                    hit = await self.discovery.provider().find_by_external_id(tag, value)  # type: ignore[arg-type]
            except Exception as exc:  # not found, not answered: the next id, then names
                log.info("trending.id_lookup_failed", id=tag_id, error=str(exc))
                continue
            if hit is not None and hit.kind == video:
                return hit
        return None

    async def _by_name(self, video: Literal["movie", "series"], g: Group) -> TitleSummary | None:
        """By its name: the title, its original title or one of TMDB's other names for it
        (Kokurojo is The Samurai and the Prisoner); a one-word name needs its year and a
        single title of that name (else unmatched, never a guess)."""
        key = title_key(g.label)
        one_word = " " not in g.label.strip()
        hits = await self.discovery.search(g.label, video, g.year if video == "movie" else None)

        def year_ok(h: TitleSummary) -> bool:
            if not (g.year and h.year):
                return not (one_word and video == "movie")  # a one-word movie: its year
            return abs(h.year - g.year) <= 1

        def same(h: TitleSummary) -> bool:
            return key in {title_key(h.name), title_key(h.original_name or "")}

        named = [h for h in hits if same(h) and year_ok(h)]
        if named:
            return named[0] if not one_word or len(named) == 1 else None
        # TMDB's other names for the closest few (a release in another language)
        for h in hits[:ALT_CHECKS]:
            if not year_ok(h):
                continue
            try:
                d = await (self.discovery.movie(h.tmdb_id) if video == "movie"
                           else self.discovery.series(h.tmdb_id))  # fmt: skip
            except Exception:
                continue
            if key in {title_key(a) for a in d.alt_titles or []}:
                return h
        return None

    async def matches(self, kind: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        if not keys:
            return {}
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(TrendingMatch).where(
                        TrendingMatch.kind == kind,
                        TrendingMatch.key.in_(keys),
                        TrendingMatch.matched.is_(True),
                    )
                )
            ).scalars()
            return {m.key: m.found for m in rows if m.found}

    async def last_read(self) -> datetime | None:
        """When the feeds were last read (this run, else the newest release kept)."""
        if self.updated_at is not None:
            return self.updated_at
        async with self.db.sessionmaker() as s:
            newest = await s.scalar(
                select(TrendingRelease.last_seen).order_by(TrendingRelease.last_seen.desc())
            )
        return newest

    async def owned(self, kind: str) -> dict[str, str]:
        """What's in the library already: {tmdb id, artist mbid or plugin ref: title id}."""
        out: dict[str, str] = {}
        for t in await self.media.all_titles():
            if t.kind != kind:
                continue
            ref = (
                str(t.tmdb_id) if kind in ("movie", "series") and t.tmdb_id
                else t.mbid if kind == "music"
                else (t.meta or {}).get("ref")
            )  # fmt: skip
            if ref:
                out[str(ref)] = t.id
        return out


def best(counter: Counter[str], n: int = 3) -> list[str]:
    return [k for k, _ in counter.most_common(n)]
