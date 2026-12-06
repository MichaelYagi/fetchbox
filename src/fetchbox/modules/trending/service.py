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
import re
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

import structlog
from sqlalchemy import delete, or_, select

from fetchbox.core.db import Database, utcnow
from fetchbox.core.jobs import JobContext, JobRunner
from fetchbox.modules.releases.decision import title_key
from fetchbox.modules.releases.music import match_album, norm
from fetchbox.modules.releases.parser import latin, names_in, normalize_title
from fetchbox.modules.trending.models import TrendingMatch, TrendingRelease
from fetchbox.modules.trending.names import Read, read_music, read_video
from fetchbox.modules.trending.score import best as best_fit
from fetchbox.modules.trending.score import fit
from fetchbox.providers.indexers import IndexerError, ReleaseCandidate
from fetchbox.providers.metadata import TitleSummary, summary_of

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
MATCH_TOP = 100  # titles matched per type each run (the 40 shown, and more to fill in:
# TV's anime is its own list, the rest another)
MATCH_MUSIC = 25  # MusicBrainz allows one request a second
RETRY_UNMATCHED = timedelta(days=1)
ANIME_CATEGORY = 5070  # Newznab's TV/Anime
FIND_UNLINKED = 2  # releases read before their links were kept: looked for by name, at most
LIVE_MATCHES = 8  # an indexer search's busiest titles not matched yet: matched as it's shown
ALT_CHECKS = 3  # search hits whose other names (TMDB's alternative titles) are checked
LABELS = 3  # a group's names tried: its own and its releases' commonest others
GUESSES = 3  # an unidentified title's guesses, at most
QUERIES = 8  # searches at most, per title
WINDOWS = {"day": timedelta(days=1), "week": timedelta(days=7)}


class PluginKinds(Protocol):
    """The running plugins' media kinds, for Trending (given by the app: modules don't
    import plugins)."""

    def kinds(self) -> list[tuple[str, str, tuple[int, ...]]]:
        """(kind id, name, indexer categories) of each running plugin kind."""
        ...

    def parse(self, kind: str, name: str) -> Read | None: ...

    def claims(self, kind: str, name: str) -> bool:
        """The kind says a release in another kind's categories is surely its own."""
        ...

    async def find(
        self, kind: str, label: str, year: int | None, numbered: bool = False
    ) -> dict[str, Any] | None:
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
    # every name its releases use ("Romaji" in one, "中文 / Romaji" in another), most first
    labels: Counter[str] = field(default_factory=Counter)
    anime: int = 0  # its releases in the indexers' anime category

    @property
    def score(self) -> int:
        return self.leechers + self.seeders + self.grabs


MATCHER = 16  # 2: indexers' ids, TMDB's other names, one-word names need their year;
# 3: names in two scripts, bracketed episodes, a film's subtitle; 4: every name the
# releases use, names in their own script, a show's season year; 5: another name in brackets;
# 6: a daily show by its host's name; 7: TMDB's times sign read as x;
# 8: the fit of names (score.py) instead of rules for each way of naming; 9: what's
# out over what isn't yet; 10: TMDB's translated titles, and guesses kept;
# 11: a film's year a year apart on TMDB; 12: a plugin kind's newest of a name (no year
# said), and its names' fit; 13: a plugin kind's matches by an earlier matcher, again;
# 14: an issue's year its own (not its series'), a series' other names, Comics' manga on
# AniList (those it couldn't identify looked at again); 15: plugin kinds' matches again,
# for what they say now (a manga publisher's series: "Manga"); 16: again, ComicVine's
# series AniList has as manga saying so
PLUGIN_MATCHER = 16  # plugin kinds' matches by an earlier matcher: matched again, once


def _is_match(found: Any) -> bool:
    """What a lookup found is a title (not just guesses at one)."""
    return isinstance(found, dict) and any(k in found for k in ("summary", "artist", "hit"))


def _chosen(m: TrendingMatch) -> bool:
    """Chosen by hand ("Not this? Choose the title"): kept, never matched again."""
    return bool((m.found or {}).get("chosen"))


def _before_ids(m: TrendingMatch) -> bool:
    """Unmatched by an earlier matcher: tried again, once (the matcher's improved)."""
    return not m.matched and not _chosen(m) and (m.found or {}).get("matcher") != MATCHER


def _before_picking(m: TrendingMatch) -> bool:
    """A plugin kind's title matched (not chosen) before the matcher picked the newest of
    a name and read a bare year as one (12, 13: "Dracula 1982" was 1974's): matched again,
    once."""
    found = m.found or {}
    return m.matched and "hit" in found and not _chosen(m) and \
        int(found.get("matcher") or 0) < PLUGIN_MATCHER  # fmt: skip


def _before_ratings(m: TrendingMatch) -> bool:
    """A movie or show matched before ratings (0.10.36), or whether it's animation (for the
    anime list), were kept: matched again, once."""
    summary = (m.found or {}).get("summary")
    if not isinstance(summary, dict) or _chosen(m):
        return False
    return "rating" not in summary or (m.kind == "series" and summary.get("animation") is None)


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

    def _plugin_kinds(self) -> list[str]:
        return [k for k, _, _ in self.plugins.kinds()] if self.plugins else []

    def _read_any(self, kind: str, name: str) -> tuple[str, Read] | None:
        """A plugin kind's release read by its kind, else by another plugin kind that says
        it's surely its own (a manga volume an indexer files under Books is Comics'): its
        kind and reading."""
        if (r := self._read(kind, name)) is not None:
            return kind, r
        if kind in ("movie", "series", "music") or self.plugins is None:
            return None
        for other in self._plugin_kinds():
            if other == kind or not self.plugins.claims(other, name):
                continue
            if (r := self._read(other, name)) is not None:
                return other, r
        return None

    async def _moved(self) -> dict[tuple[str, str], str]:
        """Cards moved to another kind by hand ("Choose the title" there): (kind, key) ->
        the kind they're in now, so a release read again goes on being that kind's."""
        async with self.db.sessionmaker() as s:
            rows = (await s.execute(select(TrendingMatch).where(
                TrendingMatch.found["moved"].as_string().is_not(None)))).scalars()  # fmt: skip
            return {(m.kind, m.key): str((m.found or {})["moved"]) for m in rows}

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
        moved = await self._moved()
        elsewhere: dict[str, dict[tuple[str, str], tuple[ReleaseCandidate, Read]]] = {}
        for n, (kind, name, cats) in enumerate(kinds, 1):
            found = await asyncio.gather(*(self._feed(s, kind, cats) for s in sources))
            rows: dict[tuple[str, str], tuple[ReleaseCandidate, Read]] = {}
            for src, releases in zip(sources, found, strict=True):
                for c in releases:
                    if (got := self._read_any(kind, c.title)) is None:
                        continue
                    into, r = got
                    into = moved.get((into, r.key[:300]), into)
                    if into == kind:
                        rows[(src.id, c.title)] = (c, r)
                    else:  # another kind's (read as one, or moved there by hand)
                        elsewhere.setdefault(into, {})[(src.id, c.title)] = (c, r)
            await self._store(kind, rows, now)
            seen[kind] = len(rows)
            if progress:
                await progress(n / (len(kinds) + 1), f"{name}: {len(rows)} releases")
        async with self.db.sessionmaker() as s:
            await s.execute(delete(TrendingRelease).where(TrendingRelease.first_seen < now - KEEP))
            await s.commit()
        for into, rows in elsewhere.items():
            await self._store(into, rows, now)
            seen[into] = seen.get(into, 0) + len(rows)
        await self._reread()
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
                # what it takes to download it by hand (its indexer's link or magnet)
                row.release = c.model_copy(update={"source_id": source_id}).model_dump(
                    mode="json", exclude={"indexer_flags"}
                )
                row.imdb_id = row.imdb_id or c.imdb_id
                row.tmdb_id = row.tmdb_id or c.tmdb_id
                row.tvdb_id = row.tvdb_id or c.tvdb_id
                row.leechers = max(row.leechers or 0, c.leechers or 0)
                row.seeders = max(row.seeders or 0, c.seeders or 0)
                row.grabs = max(row.grabs or 0, c.grabs or 0)
                row.last_seen = now
            await s.commit()

    async def _reread(self) -> None:
        """Movies' and shows' releases read again as names are read now: one read before as
        a film ("Name [08]") is the show's episode, under the show's name."""
        async with self.db.sessionmaker() as s:
            rows = list(
                (
                    await s.execute(
                        select(TrendingRelease).where(TrendingRelease.kind.in_(("movie", "series")))
                    )
                ).scalars()
            )
            have = {(r.kind, r.source_id, r.name) for r in rows}
            for row in rows:
                r = read_video(row.kind, row.name)
                if r is not None:
                    if (row.key, row.label, row.year) != (r.key[:300], r.label, r.year):
                        row.key, row.label, row.year = r.key[:300], r.label, r.year
                        row.detail, row.quality = r.detail, r.quality
                    continue
                other = "series" if row.kind == "movie" else "movie"
                r = read_video(other, row.name)
                if r is None or (other, row.source_id, row.name) in have:
                    await s.delete(row)  # not one of either any more (or there already)
                    continue
                have.add((other, row.source_id, row.name))
                row.kind, row.key, row.label, row.year = other, r.key[:300], r.label, r.year
                row.detail, row.quality = r.detail, r.quality
            await s.commit()
        await self._reread_plugins()

    async def _reread_plugins(self) -> None:
        """Plugin kinds' releases read again as their plugins read names now: one its kind
        no longer reads is another plugin kind's that does (a manga volume once read as a
        book), or gone. Cards moved by hand stay where they were moved."""
        kinds = self._plugin_kinds()
        if not kinds:
            return
        moved = await self._moved()
        async with self.db.sessionmaker() as s:
            kept = {
                (m.kind, m.key)
                for m in (await s.execute(select(TrendingMatch).where(
                    TrendingMatch.kind.in_(kinds),
                    TrendingMatch.found["chosen"].as_boolean().is_(True)))).scalars()
            }  # fmt: skip
            rows = list(
                (
                    await s.execute(select(TrendingRelease).where(TrendingRelease.kind.in_(kinds)))
                ).scalars()
            )
            have = {(r.kind, r.source_id, r.name) for r in rows}
            for row in rows:
                if (row.kind, row.key) in kept:
                    continue  # (chosen, or moved here, by hand)
                got = self._read_any(row.kind, row.name)
                if got is None:
                    have.discard((row.kind, row.source_id, row.name))
                    await s.delete(row)  # no kind's any more
                    continue
                into, r = got
                into = moved.get((into, r.key[:300]), into)
                if into != row.kind:
                    if (into, row.source_id, row.name) in have:
                        await s.delete(row)  # (there already)
                        continue
                    have.discard((row.kind, row.source_id, row.name))
                    have.add((into, row.source_id, row.name))
                    row.kind = into
                if (row.key, row.label, row.year, row.detail) != (r.key[:300], r.label, r.year,
                                                                  r.detail):  # fmt: skip
                    row.key, row.label, row.year = r.key[:300], r.label, r.year
                    row.detail, row.quality = r.detail, r.quality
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
            g.labels[r.label] += r.leechers + r.seeders + r.grabs + 1
            g.anime += ANIME_CATEGORY in ((r.release or {}).get("categories") or ())
            if (busy := r.leechers + r.seeders + r.grabs) > g._busiest:
                g._busiest, g.sample = busy, r.name
            when = _when(r)
            g.newest = when if g.newest is None or when > g.newest else g.newest
        return sorted(out.values(), key=lambda g: (-g.score, -(g.newest or since).timestamp()))

    # ---- matching -----------------------------------------------------------------------------

    async def _shown(self, kind: str) -> list[Group]:
        """What the lists show: the week's top and the day's (Today can show a title that
        isn't among the week's busiest)."""
        n = MATCH_MUSIC if kind == "music" else MATCH_TOP
        out = {g.key: g for g in (await self.groups(kind, "week"))[:n]}
        for g in (await self.groups(kind, "day"))[:n]:
            out.setdefault(g.key, g)
        return list(out.values())

    async def _match(self, kind: str) -> int:
        top = await self._shown(kind)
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
            or (not done[g.key].matched and not _chosen(done[g.key])
                and done[g.key].tried_at < now - RETRY_UNMATCHED)
            or _before_ratings(done[g.key])
            or _before_ids(done[g.key])
            or _before_picking(done[g.key])
        ]  # fmt: skip
        matched = 0
        for g in todo:
            found = await self._try(kind, g)
            if found is not False:
                matched += _is_match(found)
        return matched

    async def _try(self, kind: str, g: Group) -> dict[str, Any] | Literal[False] | None:
        """Match one group and remember it: what it is, None (nothing found, tried again
        later), or False (the lookup failed: tried again next run)."""
        found = await self._lookup(kind, g)
        if found is not False:
            await self._remember(kind, g, found)
        return found

    async def _lookup(self, kind: str, g: Group) -> dict[str, Any] | Literal[False] | None:
        try:
            return await self._find(kind, g)
        except Exception as exc:  # a lookup that fails: tried again next run
            log.info("trending.match_failed", kind=kind, title=g.label, error=str(exc))
            return False

    async def _remember(self, kind: str, g: Group, found: dict[str, Any] | None) -> None:
        async with self.db.sessionmaker() as s:
            row = (
                await s.execute(
                    select(TrendingMatch).where(
                        TrendingMatch.kind == kind, TrendingMatch.key == g.key
                    )
                )
            ).scalar_one_or_none() or TrendingMatch(kind=kind, key=g.key)
            # (an unmatched one notes it was tried by this matcher: see _before_ids; and
            # keeps its guesses, if any)
            matched = _is_match(found)
            row.matched, row.tried_at = matched, utcnow()
            # (which matcher found it too: one found by an earlier one may be looked at again)
            row.found = {**(found or {}), "matcher": MATCHER}
            s.add(row)
            await s.commit()

    async def _find(self, kind: str, g: Group) -> dict[str, Any] | None:
        if kind in ("movie", "series"):
            video: Literal["movie", "series"] = "movie" if kind == "movie" else "series"
            guesses: list[TitleSummary] = []
            title = await self._by_ids(video, g) or await self._by_name(video, g, guesses)
            if title:
                return {"summary": title.model_dump(mode="json")}
            if guesses:  # not identified, but close: "Maybe Tony (2025)?"
                return {"guesses": [h.model_dump(mode="json") for h in guesses]}
            return None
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
        # (an issue's or volume's year is its own, not when its series started)
        hit = await self.plugins.find(kind, g.label, g.year, bool(g.details))
        return {"hit": hit} if hit else None

    async def _by_ids(self, video: Literal["movie", "series"], g: Group) -> TitleSummary | None:
        """Which title the indexers said its releases are (their ids): no guessing."""
        for tag_id, _n in g.ids.most_common():
            tag, _, value = tag_id.partition(":")
            try:
                if tag == "tmdb":
                    d = await (self.discovery.movie(int(value)) if video == "movie"
                               else self.discovery.series(int(value)))  # fmt: skip
                    hit: TitleSummary | None = summary_of(d)
                else:
                    hit = await self.discovery.provider().find_by_external_id(tag, value)  # type: ignore[arg-type]
            except Exception as exc:  # not found, not answered: the next id, then names
                log.info("trending.id_lookup_failed", id=tag_id, error=str(exc))
                continue
            if hit is not None and hit.kind == video:
                return hit
        return None

    async def _by_name(
        self, video: Literal["movie", "series"], g: Group, guesses: list[TitleSummary] | None = None
    ) -> TitleSummary | None:
        """By its name. First exactly: the title, its original title or one of TMDB's other
        names for it (Kokurojo is The Samurai and the Prisoner); a one-word name needs its
        year and a single title of that name. Then, of what was found, the title its name
        fits best by a clear margin (score.py: "JoJo's Bizarre Adventure (JoJo no Kimyou na
        Bouken)" is JoJo's Bizarre Adventure). Else unmatched: never a guess.

        Every name its releases use is tried (one names it in romaji, another in Chinese),
        and each part of a name in two scripts ("殭屍搜尋中 / Zombie Sagashitemasu"); a name
        in another script is compared whole, in its own script. A show's year in a release
        is its season's (it began then, or before)."""
        labels = list(dict.fromkeys([g.label, *(lb for lb, _ in g.labels.most_common(LABELS))]))
        names: list[str] = []
        for lb in labels:
            parts = names_in(lb)
            names += parts if len(parts) > 1 else _script_runs(lb) or [lb]
        names = list(dict.fromkeys(n.strip(" /|") for n in names if n.strip(" /|")))
        keys = {title_key(n) for n in names if latin(n)}
        if not latin(g.label) and len(names_in(g.label)) == 1 and not _script_runs(g.label):
            keys.add(title_key(g.label))  # (as before: a name in one script, read as it was)
        keys.discard("")
        natives = {k for n in names if not latin(n) and len(k := _native(n)) >= 2}
        latin_names = [n for n in names if latin(n)] or [g.label]
        one_word = all(" " not in n.strip() for n in latin_names)
        queries = list(
            dict.fromkeys([*labels, *names, *(v for n in latin_names for v in _variants(n))])
        )
        queries = queries[:QUERIES]

        def year_ok(h: TitleSummary) -> bool:
            if not (g.year and h.year):
                return not (one_word and video == "movie")  # a one-word movie: its year
            if video == "series":  # the season's year: the show began then, or before
                return h.year <= g.year + 1
            return abs(h.year - g.year) <= 1

        def same_name(names_of: list[str]) -> bool:
            return bool(
                keys & {title_key(n) for n in names_of} or natives & {_native(n) for n in names_of}
            )

        pool: dict[int, tuple[TitleSummary, list[str]]] = {}  # what was found, with its names
        asked: set[int] = set()  # whose other names were asked for
        for q in queries:
            hits = await self.discovery.search(q, video, g.year if video == "movie" else None)
            if not hits and video == "movie" and g.year:
                # TMDB has it a year apart (a festival year, another country's release):
                # without the year, and the year check still holds it to one apart
                hits = await self.discovery.search(q, video, None)
            named = [h for h in hits if same_name([h.name, h.original_name or ""]) and year_ok(h)]
            if named:
                if g.year:  # of two of the name: its year (a show: the closer start)
                    named.sort(key=lambda h: abs((h.year or g.year or 0) - (g.year or 0)))
                return named[0] if not one_word or len(named) == 1 else None
            for h in hits:
                if h.tmdb_id not in pool and year_ok(h):
                    pool[h.tmdb_id] = (h, [h.name, h.original_name or ""])
            # TMDB's other names for the closest few (a release in another language)
            for h in hits[:ALT_CHECKS]:
                if h.tmdb_id not in pool or h.tmdb_id in asked:
                    continue
                asked.add(h.tmdb_id)
                try:
                    d = await (self.discovery.movie(h.tmdb_id) if video == "movie"
                               else self.discovery.series(h.tmdb_id))  # fmt: skip
                except Exception:
                    continue
                alts = [*(d.alt_titles or []), *(getattr(d, "translated_titles", None) or [])]
                pool[h.tmdb_id] = (h, [h.name, h.original_name or "", *alts])
                if same_name(alts):
                    return h
        # what's out (has a year) over what isn't yet: releases mean it has come out
        found = list(pool.values())
        if any(h.year for h, _ in found):
            found = [(h, n) for h, n in found if h.year]
        if fitting := best_fit(latin_names, found):
            return fitting
        daily_show = video == "series" and any(_DATE.fullmatch(d) for d in g.details)
        if daily_show and (daily := await self._daily(g, latin_names)):
            return daily
        if guesses is not None:  # unsure: what was found for its names, the closest first

            def closeness(h: TitleSummary, names: list[str]) -> float:
                return max((f for r in latin_names for t in names if t
                            and (f := fit(r, t)) is not None), default=0.0)  # fmt: skip

            ranked = sorted(found, key=lambda x: -closeness(*x))
            guesses += [h for h, _ in ranked[:GUESSES]]
        return None

    async def _daily(self, g: Group, names: list[str]) -> TitleSummary | None:
        """A daily show's release by its host's name ("Jimmy Fallon 2026 12 03"): the one
        talk or news show whose name has it, word for word, that's still airing (else
        unsure: nothing)."""
        words = [f" {normalize_title(n)} " for n in names if len(normalize_title(n).split()) >= 2]
        if not words:
            return None
        fits = []
        for h in (await self.discovery.search(names[0], "series", None))[: ALT_CHECKS + 2]:
            if not any(w in f" {normalize_title(h.name)} " for w in words):
                continue
            try:
                d = await self.discovery.series(h.tmdb_id)
            except Exception:
                continue
            airing = str(getattr(d, "status", "") or "") not in ("Ended", "Canceled")
            if airing and set(getattr(d, "genres", None) or []) & {"Talk", "News"}:
                fits.append(h)
        return fits[0] if len(fits) == 1 else None

    async def releases_of(
        self,
        kind: str,
        key: str,
        window: str = "week",
        find: Callable[[str], Awaitable[list[ReleaseCandidate]]] | None = None,
    ) -> list[ReleaseCandidate]:
        """A title's releases Trending saw (to download one by hand), busiest first. One read
        before its link was kept is looked for by its exact name (``find``: the indexers)."""
        since = utcnow() - WINDOWS.get(window, WINDOWS["week"])
        async with self.db.sessionmaker() as s:
            rows = list(
                (
                    await s.execute(
                        select(TrendingRelease).where(
                            TrendingRelease.kind == kind,
                            TrendingRelease.key == key,
                            TrendingRelease.last_seen >= since,
                        )
                    )
                ).scalars()
            )
        out: list[ReleaseCandidate] = []
        unlinked = sorted(
            (r for r in rows if r.release is None), key=lambda r: -(r.leechers + r.seeders)
        )
        if unlinked and find is not None:
            names = {r.name for r in unlinked}
            seen: set[str] = set()
            for r in unlinked[:FIND_UNLINKED]:
                if r.label in seen:
                    continue
                seen.add(r.label)
                try:
                    out += [c for c in await find(r.name) if c.title in names]
                except Exception as exc:  # the indexers didn't answer: what's linked still shows
                    log.info("trending.find_release_failed", name=r.name, error=str(exc))
            out = list({(c.source_id, c.title): c for c in out}.values())
        for r in rows:
            if r.release is None:
                continue
            try:
                c = ReleaseCandidate.model_validate(r.release)
            except Exception:
                continue
            out.append(c.model_copy(update={
                "leechers": max(c.leechers or 0, r.leechers) or c.leechers,
                "seeders": max(c.seeders or 0, r.seeders) or c.seeders,
            }))  # fmt: skip
        return sorted(out, key=busy, reverse=True)

    async def identify(
        self, kind: str, candidates: list[ReleaseCandidate], *, live: int = LIVE_MATCHES
    ) -> list[tuple[Group, list[ReleaseCandidate], dict[str, Any] | None, str]]:
        """Releases (an indexer search's) as titles: grouped by the title they're of, the
        busiest first, each with what it was matched to and its kind (a show's episode found
        searching movies is the show's), the busiest few not tried yet matched now and
        remembered. A name that can't be read is its own group."""
        groups: dict[str, Group] = {}
        kinds: dict[str, str] = {}
        members: dict[str, list[ReleaseCandidate]] = {}
        for c in candidates:
            gk, r = kind, self._read(kind, c.title)
            if r is None and kind in ("movie", "series"):
                gk = "series" if kind == "movie" else "movie"
                r = self._read(gk, c.title)
            key = r.key if r is not None else f"name:{c.title.strip().lower()}"
            g = groups.setdefault(key, Group(key, r.label if r else c.title, r.year if r else None))
            kinds.setdefault(key, gk if r is not None else kind)
            g.leechers += c.leechers or 0
            g.seeders += c.seeders or 0
            g.grabs += c.grabs or 0
            g.releases += 1
            if r is not None and r.quality:
                g.qualities[r.quality] += 1
            if r is not None and r.detail:
                g.details[r.detail] += busy(c) + 1
            g.year = g.year or (r.year if r else None)
            for tag, v in (("tmdb", c.tmdb_id), ("imdb", c.imdb_id), ("tvdb", c.tvdb_id)):
                if v:
                    g.ids[f"{tag}:{v}"] += 1
            if busy(c) > g._busiest:
                g._busiest, g.sample = busy(c), c.title
            g.labels[r.label if r else c.title] += busy(c) + 1
            g.anime += ANIME_CATEGORY in c.categories
            members.setdefault(key, []).append(c)
        ranked = sorted(groups.values(), key=lambda g: -g.score)
        found: dict[str, dict[str, Any]] = {}
        todo: list[Group] = []
        for k in dict.fromkeys(kinds.values()):
            mine = [g.key for g in ranked if kinds[g.key] == k and not g.key.startswith("name:")]
            found.update(await self.matches(k, mine))
            tried = await self.tried(k, mine)
            todo += [g for g in ranked if g.key in mine and g.key not in tried]
        todo = todo[:live]
        hits = await asyncio.gather(*(self._lookup(kinds[g.key], g) for g in todo))  # (at once)
        for g, hit in zip(todo, hits, strict=True):
            if hit is not False:
                await self._remember(kinds[g.key], g, hit)
            if isinstance(hit, dict) and _is_match(hit):
                found[g.key] = hit
        return [
            (g, sorted(members[g.key], key=busy, reverse=True), found.get(g.key), kinds[g.key])
            for g in ranked
        ]

    async def move(self, kind: str, key: str, into: str, hit: dict[str, Any]) -> None:
        """A card that's another kind's, chosen by hand ("Choose the title", searching that
        kind): its releases move there, with the title chosen, and stay there (reading
        them again, the move is kept for that name)."""
        async with self.db.sessionmaker() as s:
            rows = list((await s.execute(select(TrendingRelease).where(
                TrendingRelease.kind == kind, TrendingRelease.key == key))).scalars())  # fmt: skip
            there = {
                (r.source_id, r.name)
                for r in (await s.execute(select(TrendingRelease).where(
                    TrendingRelease.kind == into,
                    TrendingRelease.name.in_([r.name for r in rows])))).scalars()
            }  # fmt: skip
            for r in rows:
                if (r.source_id, r.name) in there:
                    await s.delete(r)
                else:
                    r.kind = into
            row = (
                await s.execute(
                    select(TrendingMatch).where(
                        TrendingMatch.kind == kind, TrendingMatch.key == key
                    )
                )
            ).scalar_one_or_none() or TrendingMatch(kind=kind, key=key)
            row.matched, row.tried_at = False, utcnow()
            row.found = {"moved": into, "chosen": True, "matcher": MATCHER}
            s.add(row)
            await s.commit()
        await self.choose(into, key, hit)

    async def choose(
        self, kind: str, key: str, summary: TitleSummary | dict[str, Any] | None
    ) -> None:
        """What a title is, chosen by hand: the one picked (a movie's or show's summary; a
        music album's or a plugin kind's match as matching keeps it), or none (not
        identified). Kept for that name: reading again, and matching again, leave it."""
        if isinstance(summary, TitleSummary):
            found: dict[str, Any] = {"summary": summary.model_dump(mode="json"), "chosen": True}
        elif summary:
            found = {**summary, "chosen": True}
        else:
            found = {"matcher": MATCHER, "chosen": True}
        async with self.db.sessionmaker() as s:
            row = (
                await s.execute(
                    select(TrendingMatch).where(
                        TrendingMatch.kind == kind, TrendingMatch.key == key
                    )
                )
            ).scalar_one_or_none() or TrendingMatch(kind=kind, key=key)
            row.matched, row.tried_at, row.found = summary is not None, utcnow(), found
            s.add(row)
            await s.commit()

    async def tried(self, kind: str, keys: list[str]) -> set[str]:
        """Which of these have been matched (found or not): a title not tried yet isn't
        shown, rather than shown as not identified."""
        if not keys:
            return set()
        async with self.db.sessionmaker() as s:
            return set(
                (
                    await s.execute(
                        select(TrendingMatch.key).where(
                            TrendingMatch.kind == kind,
                            TrendingMatch.key.in_(keys),
                            or_(
                                TrendingMatch.matched.is_(True),
                                TrendingMatch.found["matcher"].as_integer() == MATCHER,
                                TrendingMatch.found["chosen"].as_boolean().is_(True),
                            ),
                        )
                    )
                ).scalars()
            )

    async def guesses(self, kind: str, keys: list[str]) -> dict[str, list[TitleSummary]]:
        """What Fetchbox guessed the titles it couldn't identify are (closest first)."""
        if not keys:
            return {}
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(TrendingMatch).where(
                        TrendingMatch.kind == kind,
                        TrendingMatch.key.in_(keys),
                        TrendingMatch.matched.is_(False),
                    )
                )
            ).scalars()
            out: dict[str, list[TitleSummary]] = {}
            for m in rows:
                found = m.found or {}
                if found.get("chosen") or not found.get("guesses"):
                    continue  # ("None of these": not asked again)
                out[m.key] = [TitleSummary.model_validate(h) for h in found["guesses"]]
            return out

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


def _native(name: str) -> str:
    """A name in its own script, to compare whole: letters and digits only, any case."""
    return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


def _script_runs(name: str) -> list[str]:
    """A name in two scripts with no " / " between ("被放逐的…第二人生。 Chiifuyo"): each run of
    words in one script. A run in Latin letters needs a word of letters (a number is part of
    the name it follows: "Брат 2" is one)."""
    if latin(name):
        return []
    runs: list[tuple[bool, list[str]]] = []
    for word in name.split():
        script = latin(word) if any(c.isalpha() for c in word) else None
        if script is None or (runs and runs[-1][0] == script):
            if runs:
                runs[-1][1].append(word)
            else:
                runs.append((False, [word]))
            continue
        runs.append((script, [word]))
    return [" ".join(w) for _, w in runs] if len(runs) > 1 else []


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")  # a daily show's episode (its air date)


def _variants(name: str) -> list[str]:
    """Other ways to search for a name TMDB doesn't find whole: before a bracket or a dash
    ("JoJo's Bizarre Adventure (…)"), after a dash ("… Movie 29 - Fallen Angel of the
    Highway"), and without a season's number at its end ("… Sekai o Suberu II")."""
    out = []
    head = re.split(r"\s+(?:\(|-\s|:\s)", name, maxsplit=1)[0]
    if head != name:
        out.append(head)
    if " - " in name:
        out.append(name.rsplit(" - ", 1)[1])
    if (bare := re.sub(r"\s+(?:\d{1,2}|I{2,3}|IV|VI{0,3}|IX)$", "", name)) != name:
        out.append(bare)
    return [v.strip() for v in out if len(v.split()) >= 2]


def busy(c: ReleaseCandidate) -> int:
    """How many people are on a release: downloading, sharing, or (Usenet) have fetched it."""
    return (c.leechers or 0) + (c.seeders or 0) + (c.grabs or 0)


def best(counter: Counter[str], n: int = 3) -> list[str]:
    return [k for k, _ in counter.most_common(n)]
