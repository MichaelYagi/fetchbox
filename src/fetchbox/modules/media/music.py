"""Music: artists (titles of kind ``music``), their albums and the tracks of each album.

An artist is added from MusicBrainz with all of its albums (release groups). Each album
is one wanted item, the same unit as a movie or an episode, so music goes through the
same states, queue, import, history and "download again" as video.

Which albums are wanted is the artist's monitor mode (``all``, ``future``: released
after adding, ``latest``: the newest one and future ones, ``none``) applied to the album
types chosen for the artist (studio albums only, by default: no singles, live records
or compilations). An album's track list comes from one edition (a MusicBrainz release),
picked automatically and changeable; it's fetched in the background, at MusicBrainz's
pace, only for albums that are wanted.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any, Literal

import structlog
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, NotFoundError
from fetchbox.core.events import Actor, EventBus
from fetchbox.core.jobs import JobContext, JobRunner
from fetchbox.core.reading import UI_LANGUAGES
from fetchbox.core.schedules import ScheduleDef, Scheduler
from fetchbox.modules.media.models import ALBUM_KINDS, Album, Title, Track, WantedItem
from fetchbox.modules.media.service import MediaService, _invalid
from fetchbox.providers.metadata import MetadataError
from fetchbox.providers.metadata.musicbrainz import (
    AlbumResult,
    ArtistResult,
    EditionResult,
    MusicBrainzClient,
    MusicBrainzError,
    _group,
    _same,
    cover_url,
    pick_edition,
)
from fetchbox.providers.metadata.open import _commons
from fetchbox.providers.metadata.wiki import About, Wiki

log = structlog.get_logger(__name__)


class MusicUnavailable(ConflictError):
    """MusicBrainz didn't answer (busy, down, unreachable): asking again later may work."""


def _problem(exc: MusicBrainzError) -> ConflictError:
    """MusicBrainz's answer as the API's 409: it has no such thing, or it didn't answer."""
    return ConflictError(exc.message) if exc.missing else MusicUnavailable(exc.message)


ABOUT_CACHE = 200  # Add's lookups kept


def _key(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "", text.casefold())


ArtistMode = Literal["all", "future", "latest", "none"]
ARTIST_MODES: tuple[str, ...] = ("all", "future", "latest", "none")
DEFAULT_KINDS = ["album"]
EDITIONS_JOB = "music.editions"
REFRESH_JOB = "music.refresh"
DESCRIBE_JOB = "music.describe"
CATALOGUE_JOB = "music.catalogue"  # an artist's albums, after their page has opened
CATALOGUE_ATTEMPTS = 12  # (MusicBrainz busy: asked again, longer between, for hours)
# what the bell says of one that couldn't be added (fetchbox.core.lang words them)
NOT_FOUND = (
    "{name} by {artist} isn't on MusicBrainz, so it wasn't added: search the indexers for it on Add"
)
NO_ANSWER = (
    "{name} by {artist} wasn't added: MusicBrainz didn't answer for hours. Add it again later"
)
DESCRIBE_EVERY = timedelta(days=30)  # an artist's words and photos are fetched again after
DESCRIBE_BATCH = 20  # artists a run (MusicBrainz: a request a second); the next run goes on


def monitor_flags(
    mode: str, kinds: list[str], albums: list[tuple[str, str, date | None]], today: date
) -> dict[str, bool]:
    """(id, kind, release date) per album -> monitored, for an artist's mode and kinds."""
    chosen = [a for a in albums if a[1] in kinds]
    released = [a for a in chosen if a[2] is not None and a[2] <= today]
    latest = max(released, key=lambda a: a[2] or date.min, default=None)
    out = {}
    for aid, kind, released_on in albums:
        future = released_on is None or released_on > today
        out[aid] = kind in kinds and (
            mode == "all"
            or (mode == "future" and future)
            or (mode == "latest" and (future or (latest is not None and aid == latest[0])))
        )
    return out


def wanted_flags(
    mode: str, kinds: list[str], albums: list[AlbumResult], today: date
) -> dict[str, bool]:
    """Album id -> monitored, for a newly added artist."""
    return monitor_flags(mode, kinds, [(a.id, a.kind, a.release_date) for a in albums], today)


def _about(a: About | None) -> dict[str, dict[str, str]]:
    """Wikipedia's summaries, as kept in a title's or album's details: language -> text
    and the article's address."""
    return {lang: {"text": t, "url": u} for lang, (t, u) in (a.text if a else {}).items()}


class MusicService:
    def __init__(self, db: Database, bus: EventBus, jobs: JobRunner, media: MediaService) -> None:
        self.db = db
        self.bus = bus
        self.jobs = jobs
        self.media = media
        self.transport: Any = None  # tests: a fake MusicBrainz
        self.deezer_transport: Any = None  # tests: a fake Deezer
        self.wiki_transport: Any = None  # tests: a fake Wikidata and Wikipedia
        # a line in someone's bell: (user ids, kind, text) (set at startup)
        self.notify: Callable[[list[str], str, str], Awaitable[None]] | None = None
        self._about_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self.interval: float | None = None  # tests: no 1 s spacing
        self._locks: dict[str, asyncio.Lock] = {}

    def client(self) -> MusicBrainzClient:
        kw: dict[str, Any] = {"transport": self.transport}
        if self.interval is not None:
            kw["interval"] = self.interval
        return MusicBrainzClient(**kw)

    def register_jobs(self, scheduler: Scheduler) -> None:
        @self.jobs.handler(EDITIONS_JOB, queue="net", max_attempts=3)
        async def editions(ctx: JobContext) -> dict[str, Any]:
            return await self.fill_editions(progress=ctx.progress)

        @self.jobs.handler(REFRESH_JOB, queue="net", max_attempts=1)
        async def refresh(ctx: JobContext) -> dict[str, Any]:
            added = 0
            for t in await self.artists():
                try:
                    added += await self.refresh_artist(t.id)
                except MusicBrainzError as exc:
                    log.warning("music.refresh_failed", artist=t.name, error=exc.message)
            await self.fill_editions()
            return {"albums_added": added}

        @self.jobs.handler(CATALOGUE_JOB, queue="net", max_attempts=CATALOGUE_ATTEMPTS)
        async def catalogue(ctx: JobContext) -> dict[str, Any]:
            p = ctx.payload
            later = p.get("search_after")
            when = datetime.fromisoformat(later) if later else None
            n = await self.fill_catalogue(p["title_id"], p["monitor_mode"], p["kinds"], when)
            return {"albums_added": n}

        @self.jobs.handler(DESCRIBE_JOB, queue="net", max_attempts=1)
        async def describe(ctx: JobContext) -> dict[str, Any]:
            if tid := (ctx.payload or {}).get("title_id"):
                await self.describe(tid)
                return {"artists": 1}
            return await self.describe_stale()

        scheduler.define(
            ScheduleDef(
                "music_describe", DESCRIBE_JOB, timedelta(hours=6),
                "Artists' and albums' descriptions (Wikipedia) and artists' photos (Deezer, "
                "Wikimedia Commons)", run_at_start=True,
            )
        )  # fmt: skip
        scheduler.define(
            ScheduleDef(
                "music_refresh",
                REFRESH_JOB,
                timedelta(days=1),
                "Look for new albums of the artists in the library (MusicBrainz)",
            )
        )

    # ---- lookups ------------------------------------------------------------------------------

    async def search(self, query: str) -> list[ArtistResult]:
        mb = self.client()
        try:
            return await mb.search_artists(query)
        finally:
            await mb.aclose()

    def deezer(self) -> Any:
        from fetchbox.providers.metadata.deezer import Deezer

        return Deezer(transport=self.deezer_transport)

    async def find(self, query: str) -> dict[str, Any]:
        """Songs, albums and artists for a search: songs and albums from Deezer (ranked by
        popularity, with covers), artists from MusicBrainz (what's added) with Deezer's
        photos. ``first``: which group answers the search best."""
        from fetchbox.providers.metadata.deezer import DeezerError

        dz = self.deezer()
        mb = self.client()

        async def deezer() -> Any:
            try:
                return await dz.search(query)
            except DeezerError as exc:
                return exc

        async def artists() -> Any:
            try:
                return await mb.search_artists(query)
            except MusicBrainzError as exc:
                return exc

        try:
            found, people = await asyncio.gather(deezer(), artists())
        finally:
            await dz.aclose()
            await mb.aclose()
        problems = []
        if isinstance(people, Exception):
            problems.append("MusicBrainz didn't answer, so no artists")
        if isinstance(found, Exception):
            problems.append("Deezer didn't answer, so no songs or albums")
        songs, records, dz_artists = ([], [], []) if isinstance(found, Exception) else found
        people = [] if isinstance(people, Exception) else people
        photos = {_key(a.name): a.picture for a in dz_artists if a.picture}
        # MusicBrainz's matches, the Deezer-known (popular) ones and exact names first
        known: dict[str, int] = {}
        for i, a in enumerate(dz_artists):
            known.setdefault(_key(a.name), i)  # (two of one name: the more popular one's place)
        people = [a for a in people if a.score >= 60]
        people.sort(key=lambda a: (_key(a.name) != _key(query), known.get(_key(a.name), 99),
                                   -a.score))  # fmt: skip
        q = _key(query)
        first = "songs"
        if people and _key(people[0].name) == q and known.get(q, 99) == 0:
            first = "artists"
        elif records and _key(records[0].title) == q and not (songs and _key(songs[0].title) == q):
            first = "albums"
        return {
            "songs": songs,
            "albums": records,
            "artists": [(a, photos.get(_key(a.name))) for a in people[:8]],
            "first": first,
            "problem": "; ".join(problems) or None,
        }

    async def find_song(self, title: str, artist: str, isrc: str | None) -> Any:
        from fetchbox.providers.metadata.musicbrainz import find_song

        mb = self.client()
        try:
            return await find_song(mb, title, artist, isrc)
        except MusicBrainzError as exc:
            raise _problem(exc) from None
        finally:
            await mb.aclose()

    async def find_album(
        self, *, mbid: str | None = None, title: str | None = None, artist: str | None = None
    ) -> tuple[ArtistResult, AlbumResult] | None:
        """An album (release group) and its artist: by its MusicBrainz id, or its name and
        the artist's (an edition's extras, "Deluxe", left out)."""
        from fetchbox.providers.metadata.deezer import plain

        mb = self.client()
        try:
            if mbid:
                g = await mb._get(f"/release-group/{mbid}", inc="artists")
                credit = [c.get("artist") for c in g.get("artist-credit") or [] if c.get("artist")]
                if not credit:
                    return None
                a = credit[0]
                return (ArtistResult(id=a["id"], name=a.get("name") or "?",
                                     sort_name=a.get("sort-name") or a.get("name") or "?",
                                     type=a.get("type"), country=a.get("country"),
                                     disambiguation=a.get("disambiguation") or "",
                                     begin_year=None), _group(g))  # fmt: skip
            if title and artist:
                return await mb.find_album(artist, plain(title), min_score=85)
            return None
        except MusicBrainzError as exc:
            raise _problem(exc) from None
        finally:
            await mb.aclose()

    async def have(self, artist_mbid: str, album_mbid: str, recording: str | None,
                   song_title: str | None = None) -> str | None:  # fmt: skip
        """What of it the library has or wants: "album" (all of it), "song" (that song),
        "wanted" (on its way), or None."""
        async with self.db.sessionmaker() as s:
            row = (
                await s.execute(
                    select(Album, WantedItem)
                    .join(Title, Title.id == Album.title_id)
                    .join(WantedItem, WantedItem.album_id == Album.id)
                    .where(
                        Title.kind == "music", Title.mbid == artist_mbid, Album.mbid == album_mbid
                    )
                )
            ).first()
        if row is None:
            return None
        album, w = row
        covered = album.songs is None or any(
            (recording is not None and x.get("recording") == recording)
            or (song_title is not None and _same(x.get("title") or "", song_title))
            for x in album.songs
        )
        if not w.monitored or not covered:
            return None
        if w.state != "acquired":
            return "wanted"
        return "album" if album.songs is None else "song"

    async def artists(self) -> list[Title]:
        async with self.db.sessionmaker() as s:
            return list((await s.execute(select(Title).where(Title.kind == "music"))).scalars())

    async def albums(self, title_id: str) -> list[tuple[Album, WantedItem, list[Track]]]:
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(Album, WantedItem)
                    .join(WantedItem, WantedItem.album_id == Album.id)
                    .where(Album.title_id == title_id)
                    .order_by(Album.release_date.desc().nulls_first(), Album.name)
                )
            ).all()
            tracks: dict[str, list[Track]] = {}
            ids = [a.id for a, _ in rows]
            if ids:
                for t in (
                    await s.execute(
                        select(Track)
                        .where(Track.album_id.in_(ids))
                        .order_by(Track.disc, Track.number)
                    )
                ).scalars():
                    tracks.setdefault(t.album_id, []).append(t)
        return [(a, w, tracks.get(a.id, [])) for a, w in rows]

    # ---- add / refresh -----------------------------------------------------------------------

    async def add_artist(
        self,
        mbid: str,
        *,
        profile_id: str,
        monitor_mode: str = "all",
        album_kinds: list[str] | None = None,
        actor: Actor,
        search_after: datetime | None = None,
        folder: Callable[[], Awaitable[str | None]] | None = None,
        title_folder: str | None = None,
        catalogue_later: bool = False,
        with_album: AlbumResult | None = None,
    ) -> Title:
        """The artist and all their albums, the chosen kinds wanted per ``monitor_mode``.
        ``catalogue_later``: the artist (and ``with_album``) now, so their page can open
        at once; the rest of their albums loaded by a job (many MusicBrainz requests)."""
        if monitor_mode not in ARTIST_MODES:
            raise _invalid("body.monitor_mode", f"one of {', '.join(ARTIST_MODES)}")
        kinds = list(album_kinds or DEFAULT_KINDS)
        if bad := [k for k in kinds if k not in ALBUM_KINDS]:
            raise _invalid("body.album_kinds", f"unknown: {', '.join(bad)}")
        profile_id = await self.media._check_profile(profile_id, "music")
        async with self.db.sessionmaker() as s:
            dup = (
                await s.execute(select(Title).where(Title.kind == "music", Title.mbid == mbid))
            ).scalar_one_or_none()
            if dup is not None:
                raise ConflictError(f"{dup.name} is already in the library: {dup.id}")
        mb = self.client()
        try:
            artist = await mb.artist(mbid)
            albums = [] if catalogue_later else await mb.albums(mbid)
        except MusicBrainzError as exc:
            raise _problem(exc) from None
        finally:
            await mb.aclose()
        if with_album is not None and all(a.id != with_album.id for a in albums):
            albums.append(with_album)
        flags = wanted_flags(monitor_mode, kinds, albums, utcnow().date())
        destination_id = await folder() if folder else None  # its own library folder
        title = Title(
            kind="music",
            destination_id=destination_id,
            folder=title_folder,
            mbid=artist.id,
            name=artist.name,
            sort_name=artist.sort_name,
            year=artist.begin_year,
            profile_id=profile_id,
            monitor_mode=monitor_mode,
            refreshed_at=utcnow(),
            meta={
                "poster_url": None,  # its photo, fetched next (describe); never an album's cover
                "album_kinds": kinds,
                "type": artist.type,
                "country": artist.country,
                "disambiguation": artist.disambiguation,
            },
        )
        async with self.db.sessionmaker() as s:
            s.add(title)
            await s.flush()
            for a in albums:
                await self._add_album(s, title, a, flags[a.id], search_after)
            try:
                await s.commit()
            except IntegrityError:
                await s.rollback()
                raise ConflictError(f"{artist.name} is already in the library") from None
        await self.media._emit("title.added", title, actor, albums=len(albums))
        if catalogue_later:
            await self.jobs.enqueue(CATALOGUE_JOB, {
                "title_id": title.id, "monitor_mode": monitor_mode, "kinds": kinds,
                "search_after": search_after.isoformat() if search_after else None,
            }, dedupe_key=f"{CATALOGUE_JOB}:{title.id}")  # fmt: skip
        await self.jobs.enqueue(EDITIONS_JOB, {}, dedupe_key=EDITIONS_JOB)
        await self.jobs.enqueue(DESCRIBE_JOB, {"title_id": title.id},
                                dedupe_key=f"{DESCRIBE_JOB}:{title.id}")  # fmt: skip
        return title

    async def fill_catalogue(
        self, title_id: str, monitor_mode: str, kinds: list[str], search_after: datetime | None
    ) -> int:
        """An artist added with ``catalogue_later``: the rest of their albums, wanted per
        the mode and kinds they were added with (as adding them all at once would)."""
        async with self.db.sessionmaker() as s:
            title = await s.get(Title, title_id)
            if title is None or not title.mbid:
                return 0
            mbid = title.mbid
        mb = self.client()
        try:
            albums = await mb.albums(mbid)
        except MusicBrainzError as exc:
            raise _problem(exc) from None  # (busy: the job tries again later)
        finally:
            await mb.aclose()
        flags = wanted_flags(monitor_mode, kinds, albums, utcnow().date())
        async with self.db.sessionmaker() as s:
            t = await s.get(Title, title_id)
            if t is None:
                return 0
            known = set(
                (await s.execute(select(Album.mbid).where(Album.title_id == title_id))).scalars()
            )
            new = [a for a in albums if a.id not in known]
            for a in new:
                await self._add_album(s, t, a, flags[a.id], search_after)
            t.refreshed_at = utcnow()
            await s.commit()
        await self.jobs.enqueue(EDITIONS_JOB, {}, dedupe_key=EDITIONS_JOB)
        return len(new)

    async def want(
        self,
        artist_mbid: str,
        album_mbid: str,
        *,
        song: dict[str, str] | None = None,
        profile_id: str,
        actor: Actor,
        search_after: datetime | None = None,
        folder: Callable[[], Awaitable[str | None]] | None = None,
        title_folder: str | None = None,
        catalogue_later: bool = False,
    ) -> tuple[Title, Album]:
        """One album, or one song of it (``{"recording", "title"}``), and nothing else of the
        artist's: the artist is added first when new, with nothing else wanted."""
        async with self.db.sessionmaker() as s:
            title = (
                await s.execute(
                    select(Title).where(Title.kind == "music", Title.mbid == artist_mbid)
                )
            ).scalar_one_or_none()
        if title is None:
            first = None
            if catalogue_later:  # just this album now: the rest loaded after its page opens
                mb = self.client()
                try:
                    first = _group(await mb._get(f"/release-group/{album_mbid}"))
                except MusicBrainzError as exc:
                    raise _problem(exc) from None
                finally:
                    await mb.aclose()
            try:
                title = await self.add_artist(
                    artist_mbid, profile_id=profile_id, monitor_mode="none", actor=actor,
                    search_after=search_after, folder=folder, title_folder=title_folder,
                    catalogue_later=catalogue_later, with_album=first,
                )  # fmt: skip
            except ConflictError:  # added meanwhile; else (MusicBrainz) as it is
                async with self.db.sessionmaker() as s:
                    found = (
                        await s.execute(
                            select(Title).where(Title.kind == "music", Title.mbid == artist_mbid)
                        )
                    ).scalar_one_or_none()
                if found is None:
                    raise
                title = found
        async with self.db.sessionmaker() as s:
            album = (
                await s.execute(
                    select(Album).where(Album.title_id == title.id, Album.mbid == album_mbid)
                )
            ).scalar_one_or_none()
        if album is None:  # (credited to someone else too: not in the artist's own list)
            mb = self.client()
            try:
                g = await mb._get(f"/release-group/{album_mbid}")
            except MusicBrainzError as exc:
                raise _problem(exc) from None
            finally:
                await mb.aclose()
            async with self.db.sessionmaker() as s:
                await self._add_album(s, title, _group(g), False, search_after)
                await s.commit()
                album = (
                    await s.execute(
                        select(Album).where(Album.title_id == title.id, Album.mbid == album_mbid)
                    )
                ).scalar_one()
        lock = self._locks.setdefault(album.id, asyncio.Lock())
        async with lock:
            async with self.db.sessionmaker() as s:
                album = await s.get(Album, album.id)
                assert album is not None
                w = (
                    await s.execute(select(WantedItem).where(WantedItem.album_id == album.id))
                ).scalar_one()
                whole_wanted = album.songs is None and w.monitored
                if song is None:
                    album.songs = None
                elif not whole_wanted:
                    have = list(album.songs or [])
                    if not any(x.get("recording") == song["recording"] for x in have):
                        have.append({"recording": song["recording"], "title": song["title"]})
                    album.songs = have
                    if w.state == "acquired" and w.lock == "acquired":
                        # another song of an album already here: downloaded again for it
                        w.state, w.lock = "missing", None
                w.monitored = True
                w.next_search_at = search_after
                await s.commit()
                songs = album.songs
                edition = album.edition_mbid
            if songs:
                await self._edition_with(album.id, songs, edition)
        if not songs and edition is None:
            await self.jobs.enqueue(EDITIONS_JOB, {}, dedupe_key=EDITIONS_JOB)
        await self.media._emit("album.wanted", title, actor, album=album.name,
                               album_id=album.id,
                               songs=[x["title"] for x in songs or []])  # fmt: skip
        return title, await self._album(album.id)

    async def skip_for(self, grab_id: str, paths: list[str]) -> list[str] | str:
        """A torrent's files to skip, for songs wanted from an album (else none)."""
        from fetchbox.modules.library import music_files as mfiles
        from fetchbox.modules.releases.models import GrabItem

        async with self.db.sessionmaker() as s:
            albums = list(
                (
                    await s.execute(
                        select(Album)
                        .join(WantedItem, WantedItem.album_id == Album.id)
                        .join(GrabItem, GrabItem.wanted_item_id == WantedItem.id)
                        .where(GrabItem.grab_id == grab_id)
                    )
                ).scalars()
            )
            if len(albums) != 1 or not albums[0].songs:
                return []
            album = albums[0]
            rows = list(
                (
                    await s.execute(
                        select(Track)
                        .where(Track.album_id == album.id)
                        .order_by(Track.disc, Track.number)
                    )
                ).scalars()
            )
        every = [mfiles.WantedTrack(t.id, t.disc, t.number, t.name, t.length_ms) for t in rows]
        songs = mfiles.only_songs(every, rows, album.songs)
        if not songs:
            return []
        return mfiles.files_to_skip(paths, every, songs)

    async def _edition_with(
        self, album_id: str, songs: list[dict[str, str]], edition: str | None
    ) -> None:
        """An edition whose track list has every wanted song (the chosen one if it does)."""

        def has(tracks: list[tuple[str | None, str]]) -> bool:
            return all(any(r == x["recording"] or _same(n, x["title"]) for r, n in tracks)
                       for x in songs)  # fmt: skip

        if edition is not None:
            async with self.db.sessionmaker() as s:
                rows = (
                    await s.execute(
                        select(Track.recording_mbid, Track.name).where(Track.album_id == album_id)
                    )
                ).all()
            if rows and has([(r, n) for r, n in rows]):
                return
        eds = await self.editions(album_id)
        fits = [e for e in eds if has([(t.recording_id, t.title) for t in e.tracks])]
        chosen = pick_edition(fits or eds)
        if chosen is not None:
            await self._choose(album_id, chosen.id, False)

    async def _add_album(
        self, s: Any, title: Title, a: AlbumResult, monitored: bool, search_after: datetime | None
    ) -> None:
        album = Album(
            title_id=title.id,
            mbid=a.id,
            name=a.title,
            kind=a.kind,
            secondary_types=a.secondary_types,
            release_date=a.release_date,
            meta={
                "cover": cover_url(a.id),
                "primary_type": a.primary_type,
                "wikidata": a.wikidata,
            },
        )
        s.add(album)
        await s.flush()
        s.add(
            WantedItem(
                title_id=title.id,
                album_id=album.id,
                monitored=monitored,
                next_search_at=search_after,
            )
        )

    # ---- added in the background ---------------------------------------------------------------

    async def add_later(self, payload: dict[str, Any], *, last: bool = False) -> dict[str, Any]:
        """A song or album (``what``) found on MusicBrainz by ``find`` (a song's title,
        artist and ISRC; an album's id, or its title and artist), or already known
        (``pick``), then added as ``want`` adds it. Nothing found: said to who added it
        (the bell). MusicBrainz not answering: raised, so the job tries again later; at the
        last try, said too."""
        what, f = payload.get("what"), payload.get("find") or {}
        name, artist = str(f.get("title") or ""), str(f.get("artist") or "")
        user = payload.get("user")
        try:
            pick = payload.get("pick")
            if not pick:
                pick = await self._pick(what, f)
                if pick is None:
                    await self._tell(
                        user, "music_not_found", NOT_FOUND.format(name=name, artist=artist)
                    )
                    return {"added": False, "why": "not on MusicBrainz"}
            later = payload.get("search_after")
            dest = payload.get("destination_id")

            async def folder() -> str | None:
                return str(dest) if dest else None

            t, _ = await self.want(
                pick["artist_mbid"], pick["album_mbid"], song=pick.get("song"),
                profile_id=payload["profile_id"], actor=Actor(**(payload.get("actor") or {})),
                search_after=datetime.fromisoformat(later) if later else None,
                folder=folder, title_folder=payload.get("title_folder"), catalogue_later=True,
            )  # fmt: skip
            return {"added": True, "title_id": t.id}
        except MusicUnavailable:
            if last:
                await self._tell(user, "music_failed", NO_ANSWER.format(name=name, artist=artist))
            raise
        except ConflictError as exc:  # MusicBrainz has no such thing (an id it doesn't know)
            await self._tell(user, "music_not_found", NOT_FOUND.format(name=name, artist=artist))
            return {"added": False, "why": exc.problem.detail}

    async def _pick(self, what: Any, f: dict[str, Any]) -> dict[str, Any] | None:
        if what == "song":
            p = await self.find_song(str(f.get("title") or ""), str(f.get("artist") or ""),
                                     f.get("isrc"))  # fmt: skip
            if p is None:
                return None
            return {"artist_mbid": p.artist.id, "album_mbid": p.album.id,
                    "song": {"recording": p.recording_id, "title": p.title}}  # fmt: skip
        got = await self.find_album(mbid=f.get("mbid"), title=f.get("title"),
                                    artist=f.get("artist"))  # fmt: skip
        if got is None:
            return None
        a, g = got
        return {"artist_mbid": a.id, "album_mbid": g.id, "song": None}

    async def _tell(self, user: Any, kind: str, text: str) -> None:
        """A line in the bell of who added it (none for an API key)."""
        if user and self.notify is not None:
            try:
                await self.notify([str(user)], kind, text)
            except Exception:
                log.warning("music.notice_failed", kind=kind)

    # ---- words and pictures -------------------------------------------------------------------

    def wiki(self) -> Wiki:
        return Wiki(transport=self.wiki_transport)

    async def describe(self, title_id: str) -> None:
        """The artist's and their albums' Wikipedia summaries (each language Fetchbox is
        read in), and the artist's photos: Deezer's (when that Deezer artist has one of
        their albums) and Wikimedia Commons'. The artist's picture is the photo, however
        they were added (an album's cover shows in their list); one chosen shows over it."""
        async with self.db.sessionmaker() as s:
            title = await s.get(Title, title_id)
            if title is None or title.kind != "music" or not title.mbid:
                return
            mbid, name = title.mbid, title.name
        mb = self.client()
        try:
            qid, commons = await mb.artist_links(mbid)
            groups = await mb.albums(mbid)
        finally:
            await mb.aclose()
        album_items = {g.id: g.wikidata for g in groups if g.wikidata}
        wiki = self.wiki()
        try:
            about = await wiki.about([q for q in [qid, *album_items.values()] if q],
                                     list(UI_LANGUAGES))  # fmt: skip
        except MetadataError as exc:
            log.info("music.describe_failed", artist=name, error=exc.message)
            return  # (tried again at the next run)
        finally:
            await wiki.aclose()
        dz = self.deezer()
        try:
            photo = await dz.artist_photo(name, [g.title for g in groups])
        finally:
            await dz.aclose()
        mine = about.get(qid or "")
        photos = {k: v for k, v in {
            "deezer": photo,
            "commons": _commons(commons) or (mine.image_url() if mine else None),
        }.items() if v}  # fmt: skip
        words = _about(mine)
        for attempt in range(3):
            try:
                async with self.db.sessionmaker() as s:
                    t = await s.get(Title, title_id)
                    if t is None:
                        return
                    meta = dict(t.meta or {})
                    meta.update(about=words, photos=photos, wikidata=qid,
                                described_at=utcnow().isoformat())  # fmt: skip
                    meta["overview"] = (words.get("en") or {}).get("text") or ""
                    # the artist's own picture, however they were added (a song's, an
                    # album's cover is in their list of albums); one chosen stays over it
                    meta.pop("picture_from", None)
                    meta["poster_url"] = photos.get("deezer") or photos.get("commons")
                    t.meta = meta
                    rows = await s.execute(select(Album).where(Album.title_id == title_id))
                    for a in rows.scalars():
                        item = album_items.get(a.mbid) or (a.meta or {}).get("wikidata")
                        a.meta = {**(a.meta or {}), "wikidata": item,
                                  "about": _about(about.get(item or ""))}  # fmt: skip
                    await s.commit()
                return
            except StaleDataError:  # changed meanwhile (a picture chosen): on the new version
                if attempt == 2:
                    raise

    async def describe_stale(self) -> dict[str, Any]:
        """Describe the artists never described, or not for a while (a batch a run)."""
        cutoff = (utcnow() - DESCRIBE_EVERY).isoformat()
        stale = [t for t in await self.artists()
                 if str((t.meta or {}).get("described_at") or "") < cutoff]  # fmt: skip
        done = 0
        for t in stale[:DESCRIBE_BATCH]:
            try:
                await self.describe(t.id)
                done += 1
            except MusicBrainzError as exc:
                log.info("music.describe_failed", artist=t.name, error=exc.message)
        if len(stale) > DESCRIBE_BATCH:
            await self.jobs.enqueue(DESCRIBE_JOB, {}, dedupe_key=DESCRIBE_JOB,
                                    run_after=utcnow() + timedelta(minutes=1))  # fmt: skip
        return {"artists": done, "left": max(0, len(stale) - DESCRIBE_BATCH)}

    async def about(self, artist_mbid: str | None, album_mbid: str | None) -> dict[str, Any]:
        """An artist's and an album's Wikipedia summaries, for one not in the library yet
        (Add's dialog); kept a while."""
        key = (artist_mbid or "", album_mbid or "")
        if (hit := self._about_cache.get(key)) is not None:
            return hit
        mb = self.client()
        try:
            qid, commons = await mb.artist_links(artist_mbid) if artist_mbid else (None, None)
            album_qid = await mb.album_wikidata(album_mbid) if album_mbid else None
        finally:
            await mb.aclose()
        wiki = self.wiki()
        try:
            got = await wiki.about([q for q in (qid, album_qid) if q], list(UI_LANGUAGES))
        finally:
            await wiki.aclose()
        mine = got.get(qid or "")
        out = {
            "artist": _about(mine),
            "album": _about(got.get(album_qid or "")),
            "photo": _commons(commons) or (mine.image_url() if mine else None),
        }
        if len(self._about_cache) >= ABOUT_CACHE:
            self._about_cache.pop(next(iter(self._about_cache)))
        self._about_cache[key] = out
        return out

    async def refresh_artist(self, title_id: str) -> int:
        """New albums of the artist; wanted when of a chosen type (mode not ``none``)."""
        async with self.db.sessionmaker() as s:
            title = await s.get(Title, title_id)
            if title is None or title.kind != "music" or not title.mbid:
                raise NotFoundError("artist", title_id)
            known = set(
                (await s.execute(select(Album.mbid).where(Album.title_id == title_id))).scalars()
            )
        mb = self.client()
        try:
            albums = await mb.albums(title.mbid)
        finally:
            await mb.aclose()
        kinds = (title.meta or {}).get("album_kinds") or DEFAULT_KINDS
        new = [a for a in albums if a.id not in known]
        async with self.db.sessionmaker() as s:
            t = await s.get(Title, title_id)
            assert t is not None
            for a in new:
                await self._add_album(
                    s, t, a, title.monitor_mode != "none" and a.kind in kinds, None
                )
            t.refreshed_at = utcnow()
            await s.commit()
        return len(new)

    # ---- editions ----------------------------------------------------------------------------

    async def fill_editions(self, *, progress: Any = None) -> dict[str, Any]:
        """Pick an edition (and so a track list) for wanted albums that have none yet."""
        async with self.db.sessionmaker() as s:
            todo = list(
                (
                    await s.execute(
                        select(Album.id)
                        .join(WantedItem, WantedItem.album_id == Album.id)
                        .where(WantedItem.monitored.is_(True), Album.edition_mbid.is_(None))
                    )
                ).scalars()
            )
        done = 0
        for n, album_id in enumerate(todo, 1):
            try:
                await self.choose_edition(album_id, only_if_unset=True)
                done += 1
            except MusicBrainzError as exc:
                log.warning("music.editions_failed", album_id=album_id, error=exc.message)
            if progress:
                await progress(n / len(todo), f"{n} of {len(todo)}")
        return {"albums": done}

    async def editions(self, album_id: str) -> list[EditionResult]:
        album = await self._album(album_id)
        mb = self.client()
        try:
            return await mb.editions(album.mbid)
        finally:
            await mb.aclose()

    async def choose_edition(
        self, album_id: str, edition_mbid: str | None = None, *, only_if_unset: bool = False
    ) -> Album:
        """Use ``edition_mbid`` (or the standard edition) as the album's track list.
        ``only_if_unset``: the background pick, which never replaces a chosen edition."""
        lock = self._locks.setdefault(album_id, asyncio.Lock())
        async with lock:  # one change at a time per album: track lists never interleave
            return await self._choose(album_id, edition_mbid, only_if_unset)

    async def _choose(self, album_id: str, edition_mbid: str | None, only_if_unset: bool) -> Album:
        if only_if_unset and (await self._album(album_id)).edition_mbid:
            return await self._album(album_id)
        eds = await self.editions(album_id)
        if edition_mbid is None:
            chosen = pick_edition(eds)
        else:
            chosen = next((e for e in eds if e.id == edition_mbid), None)
            if chosen is None:
                raise _invalid("body.edition", "not an edition of this album")
        async with self.db.sessionmaker() as s:
            album = await s.get(Album, album_id)
            assert album is not None
            if only_if_unset and album.edition_mbid:
                return album  # chosen meanwhile (by the user): keep it
            album.meta = {
                **(album.meta or {}),
                # every edition's shape, to tell which one a download is
                "editions": [
                    {
                        "id": e.id,
                        "tracks": e.track_count,
                        "length_ms": e.length_ms,
                        "country": e.country,
                        "date": e.date.isoformat() if e.date else None,
                        "formats": e.formats,
                    }
                    for e in eds
                ],
            }
            if chosen is not None:
                album.edition_mbid = chosen.id
                await s.execute(delete(Track).where(Track.album_id == album_id))
                for t in chosen.tracks:
                    s.add(
                        Track(
                            album_id=album_id,
                            disc=t.disc,
                            number=t.number,
                            name=t.title,
                            length_ms=t.length_ms,
                            recording_mbid=t.recording_id or None,
                        )
                    )
            await s.commit()
            await s.refresh(album)
            return album

    async def _album(self, album_id: str) -> Album:
        async with self.db.sessionmaker() as s:
            album = await s.get(Album, album_id)
        if album is None:
            raise NotFoundError("album", album_id)
        return album
