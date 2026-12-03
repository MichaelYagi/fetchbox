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

from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, NotFoundError
from fetchbox.core.events import Actor, EventBus
from fetchbox.core.jobs import JobContext, JobRunner
from fetchbox.core.schedules import ScheduleDef, Scheduler
from fetchbox.modules.media.models import ALBUM_KINDS, Album, Title, Track, WantedItem
from fetchbox.modules.media.service import MediaService, _invalid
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

log = structlog.get_logger(__name__)


def _key(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "", text.casefold())


ArtistMode = Literal["all", "future", "latest", "none"]
ARTIST_MODES: tuple[str, ...] = ("all", "future", "latest", "none")
DEFAULT_KINDS = ["album"]
EDITIONS_JOB = "music.editions"
REFRESH_JOB = "music.refresh"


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


def _poster(albums: list[AlbumResult]) -> str | None:
    """An artist's picture: the cover of their newest studio album (MusicBrainz has no
    artist images)."""
    studio = [a for a in albums if a.kind == "album" and a.release_date]
    newest = max(studio, key=lambda a: a.release_date or date.min, default=None)
    return cover_url(newest.id, 500) if newest else None


class MusicService:
    def __init__(self, db: Database, bus: EventBus, jobs: JobRunner, media: MediaService) -> None:
        self.db = db
        self.bus = bus
        self.jobs = jobs
        self.media = media
        self.transport: Any = None  # tests: a fake MusicBrainz
        self.deezer_transport: Any = None  # tests: a fake Deezer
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
            raise ConflictError(exc.message) from None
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
            raise ConflictError(exc.message) from None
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
    ) -> Title:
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
            albums = await mb.albums(mbid)
        except MusicBrainzError as exc:
            raise ConflictError(exc.message) from None
        finally:
            await mb.aclose()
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
                "poster_url": _poster(albums),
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
        await self.jobs.enqueue(EDITIONS_JOB, {}, dedupe_key=EDITIONS_JOB)
        return title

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
    ) -> tuple[Title, Album]:
        """One album, or one song of it (``{"recording", "title"}``), and nothing else of the
        artist's: the artist is added first when new, with nothing else wanted."""
        async with self.db.sessionmaker() as s:
            title = (
                await s.execute(
                    select(Title).where(Title.kind == "music", Title.mbid == artist_mbid)
                )
            ).scalar_one_or_none()
        added = title is None
        if title is None:
            try:
                title = await self.add_artist(
                    artist_mbid, profile_id=profile_id, monitor_mode="none", actor=actor,
                    search_after=search_after, folder=folder, title_folder=title_folder,
                )  # fmt: skip
            except ConflictError:  # added meanwhile
                async with self.db.sessionmaker() as s:
                    title = (
                        await s.execute(
                            select(Title).where(Title.kind == "music", Title.mbid == artist_mbid)
                        )
                    ).scalar_one()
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
                raise ConflictError(exc.message) from None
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
        if added:  # added for this: its picture is this album's (not the newest one's)
            async with self.db.sessionmaker() as s:
                row = await s.get(Title, title.id)
                if row is not None:
                    row.meta = {**(row.meta or {}), "poster_url": cover_url(album_mbid, 500)}
                    await s.commit()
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
            meta={"cover": cover_url(a.id), "primary_type": a.primary_type},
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
