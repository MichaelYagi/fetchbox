"""Music API: find and add artists, their albums with tracks, and album editions.

Artists are titles (kind ``music``): listing, monitoring, deleting and history use the
same /titles and /wanted endpoints as movies and series. Each album is one wanted item.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from fetchbox.core.db import utcnow
from fetchbox.core.errors import ProblemError
from fetchbox.core.errors import problem_responses as pr
from fetchbox.modules.auth.deps import CurrentPrincipal, require
from fetchbox.modules.media.adding import BACKGROUND, NAME, QUEUED_RESPONSE, queued
from fetchbox.modules.media.music import MusicService
from fetchbox.modules.media.router import (
    AboutText,
    TitleOut,
    WantedOut,
    _folder,
    _one,
    _user,
    about_out,
    own_folder,
)
from fetchbox.modules.releases.rules import default_profile_id
from fetchbox.providers.metadata import MetadataError
from fetchbox.providers.metadata.musicbrainz import MusicBrainzError

router = APIRouter(tags=["music"])
_read = [Depends(require("media:read"))]
_write = [Depends(require("media:write"))]

AlbumKind = Literal["album", "ep", "single", "live", "compilation", "other"]


def _music(request: Request) -> MusicService:
    svc: MusicService = request.app.state.music
    return svc


class ArtistHit(BaseModel):
    mbid: str
    name: str
    sort_name: str
    type: str | None = Field(description="Person, Group, Orchestra, ...")
    country: str | None
    disambiguation: str = Field(description='What tells same-named artists apart: "UK band"')
    begin_year: int | None
    in_library: str | None = Field(description="The title id, when already added")


@router.get("/music/search", response_model=list[ArtistHit], dependencies=_read, responses=pr(409))
async def search_artists(
    request: Request, q: str = Query(min_length=1, max_length=200)
) -> list[ArtistHit]:
    """Find an artist on MusicBrainz."""
    music = _music(request)
    have = {t.mbid: t.id for t in await music.artists()}
    return [
        ArtistHit(
            mbid=a.id,
            name=a.name,
            sort_name=a.sort_name,
            type=a.type,
            country=a.country,
            disambiguation=a.disambiguation,
            begin_year=a.begin_year,
            in_library=have.get(a.id),
        )
        for a in await music.search(q)
    ]


class AboutOut(BaseModel):
    artist: dict[str, AboutText] = Field(description="The artist's, by language")
    album: dict[str, AboutText] = Field(description="The album's, by language")
    photo: str | None = Field(description="The artist's picture on Wikimedia Commons")


@router.get("/music/about", response_model=AboutOut, dependencies=_read, responses=pr(409))
async def music_about(
    request: Request,
    artist: str | None = Query(default=None, min_length=36, max_length=36,
                               description="MusicBrainz artist id"),
    album: str | None = Query(default=None, min_length=36, max_length=36,
                              description="MusicBrainz release group id"),
) -> AboutOut:  # fmt: skip
    """What Wikipedia says about an artist and an album, by language (Add's dialog: one not
    in the library yet)."""
    try:
        got = await _music(request).about(artist, album)
    except (MusicBrainzError, MetadataError) as exc:
        raise ProblemError(409, "Conflict", exc.message) from None
    return AboutOut(artist=about_out(got["artist"]), album=about_out(got["album"]),
                    photo=got["photo"])  # fmt: skip


class ArtistIn(BaseModel):
    mbid: str = Field(min_length=36, max_length=36, description="MusicBrainz artist id")
    profile_id: str | None = Field(
        default=None, description="Empty: the default quality in Settings > Download rules"
    )
    monitor_mode: Literal["all", "future", "latest", "none"] = Field(
        default="all",
        description="all; future: released after adding; latest: the newest and future ones",
    )
    album_kinds: list[AlbumKind] | None = Field(
        default=None,
        description="Which kinds are wanted; empty: the Download rules' (studio albums at first)",
    )
    search: bool | None = Field(
        default=None, description="Search for wanted albums now; empty: the Download rules'"
    )
    folder: str | None = Field(
        default=None,
        max_length=4000,
        description="Its own library folder. Empty, or the default folder for its kind: "
        "the one set in Settings (and it follows that). An existing folder is reused; "
        "another path becomes a new library folder",
    )
    title_folder: str | None = Field(
        default=None,
        max_length=255,
        description="Its own folder inside the library folder (an existing one: new files "
        "join it). Empty: the naming decides, when the first file is filed",
    )


@router.post(
    "/music/artists",
    status_code=201,
    response_model=TitleOut,
    dependencies=_write,
    responses={**pr(409, 422), **QUEUED_RESPONSE},
)
async def add_artist(
    body: ArtistIn, request: Request, response: Response, p: CurrentPrincipal,
    background: bool = BACKGROUND, name: str | None = NAME,
) -> Any:  # fmt: skip
    """Add an artist with all their albums; the chosen kinds are wanted per the mode."""
    music = _music(request)
    cfg = request.app.state.config.current
    rules = cfg.rules.music  # Settings > Download rules fills in what wasn't given
    profile_id = body.profile_id or await default_profile_id(
        request.app.state.profiles, cfg.rules, "music"
    )
    if profile_id is None:
        raise ProblemError(422, "Validation Failed", "no quality profile for music")
    search = rules.search_on_add if body.search is None else body.search
    later = None if search else utcnow() + timedelta(hours=cfg.search.missing_every_hours)
    if background:
        args: dict[str, Any] = {
            "mbid": body.mbid, "profile_id": profile_id, "monitor_mode": body.monitor_mode,
            "album_kinds": list(body.album_kinds if body.album_kinds is not None
                                else rules.album_kinds),
            "search_after": later.isoformat() if later else None,
            "title_folder": own_folder(body.title_folder),
        }  # fmt: skip
        adds = request.app.state.adds
        await adds.check("artist", args)
        resolve = _folder(request, "music", body.folder, p)
        args["destination_id"] = await resolve() if resolve else None
        return queued(await adds.queue("artist", args, name=name or body.mbid, actor=p.actor(),
                                       user=_user(p)))  # fmt: skip
    t = await music.add_artist(
        body.mbid,
        profile_id=profile_id,
        monitor_mode=body.monitor_mode,
        album_kinds=list(body.album_kinds if body.album_kinds is not None else rules.album_kinds),
        actor=p.actor(),
        search_after=later,
        folder=_folder(request, "music", body.folder, p),
        title_folder=own_folder(body.title_folder),
    )
    response.status_code = 201
    return await _one(request.app.state.media, t, response)


class TrackOut(BaseModel):
    id: str
    disc: int
    number: int
    name: str
    length_ms: int | None


class AlbumOut(BaseModel):
    id: str
    mbid: str
    name: str
    kind: AlbumKind
    secondary_types: list[str]
    release_date: date | None
    cover_url: str | None
    edition_mbid: str | None = Field(description="The edition whose track list is wanted")
    editions: int = Field(description="How many editions MusicBrainz knows (0: not looked up)")
    wanted: WantedOut
    tracks: list[TrackOut]
    songs: list[str] | None = Field(
        default=None, description="Only these songs of it are wanted (added on their own)"
    )
    about: dict[str, AboutText] = Field(
        default={}, description="What Wikipedia says about it, by language; empty where none"
    )


@router.get(
    "/titles/{title_id}/albums",
    response_model=list[AlbumOut],
    dependencies=_read,
    responses=pr(404),
)
async def list_albums(title_id: str, request: Request) -> list[AlbumOut]:
    """An artist's albums, newest first, each with its wanted item and tracks."""
    return [
        AlbumOut(
            id=a.id,
            mbid=a.mbid,
            name=a.name,
            kind=a.kind,
            secondary_types=a.secondary_types or [],
            release_date=a.release_date,
            cover_url=(a.meta or {}).get("cover"),
            edition_mbid=a.edition_mbid,
            editions=len((a.meta or {}).get("editions") or []),
            wanted=WantedOut.model_validate(w),
            tracks=[
                TrackOut(id=t.id, disc=t.disc, number=t.number, name=t.name, length_ms=t.length_ms)
                for t in tracks
            ],
            songs=[str(x.get("title") or "") for x in a.songs] if a.songs else None,
            about=about_out((a.meta or {}).get("about")),
        )
        for a, w, tracks in await _music(request).albums(title_id)
    ]


class EditionOut(BaseModel):
    mbid: str
    title: str
    date: date | None
    country: str | None
    formats: list[str]
    tracks: int
    length_ms: int


@router.get(
    "/albums/{album_id}/editions",
    response_model=list[EditionOut],
    dependencies=_read,
    responses=pr(404, 409),
)
async def list_editions(album_id: str, request: Request) -> list[EditionOut]:
    """The album's official editions (asks MusicBrainz)."""
    return [
        EditionOut(
            mbid=e.id,
            title=e.title,
            date=e.date,
            country=e.country,
            formats=e.formats,
            tracks=e.track_count,
            length_ms=e.length_ms,
        )
        for e in await _music(request).editions(album_id)
    ]


class EditionIn(BaseModel):
    edition_mbid: str = Field(min_length=36, max_length=36)


@router.put(
    "/albums/{album_id}/edition", status_code=204, dependencies=_write,
    responses={**pr(404, 422), **QUEUED_RESPONSE},
)  # fmt: skip
async def choose_edition(
    album_id: str, body: EditionIn, request: Request, p: CurrentPrincipal,
    background: bool = BACKGROUND,
) -> Response:  # fmt: skip
    """Want this edition's track list (e.g. the deluxe one); ``background``: its track list
    fetched as a job (202)."""
    if background:
        album = await _music(request)._album(album_id)  # (404 now)
        return queued(await request.app.state.adds.queue(
            "edition", {"album_id": album_id, "edition_mbid": body.edition_mbid},
            name=album.name, actor=p.actor(), user=_user(p)))  # fmt: skip
    await _music(request).choose_edition(album_id, body.edition_mbid)
    return Response(status_code=204)


# ---- songs and albums on their own ----------------------------------------------------------


class SongHit(BaseModel):
    title: str
    artist: str
    album: str = Field(description="An album it's on (Deezer's), to tell versions apart")
    isrc: str | None = Field(description="The recording's code: which recording it is")
    cover: str | None
    seconds: int | None


class RecordHit(BaseModel):
    title: str
    artist: str
    kind: str = Field(description="album, ep, single or compile (Deezer's word)")
    tracks: int | None
    cover: str | None


class ArtistFound(ArtistHit):
    picture: str | None = Field(description="A photo (Deezer's), when there is one")


class MusicFound(BaseModel):
    songs: list[SongHit]
    albums: list[RecordHit]
    artists: list[ArtistFound]
    first: Literal["songs", "albums", "artists"] = Field(
        description="Which group answers the search best (shown first)"
    )
    problem: str | None = Field(description="A source that didn't answer (the rest still did)")


@router.get("/music/find", response_model=MusicFound, dependencies=_read)
async def find_music(request: Request, q: str = Query(min_length=1, max_length=200)) -> MusicFound:
    """Songs, albums and artists: songs and albums from Deezer (popular first, with
    covers), artists from MusicBrainz with photos."""
    music = _music(request)
    got = await music.find(q)
    have = {t.mbid: t.id for t in await music.artists()}
    return MusicFound(
        songs=[SongHit(**vars(s)) for s in got["songs"]],
        albums=[RecordHit(**vars(r)) for r in got["albums"]],
        artists=[
            ArtistFound(
                mbid=a.id,
                name=a.name,
                sort_name=a.sort_name,
                type=a.type,
                country=a.country,
                disambiguation=a.disambiguation,
                begin_year=a.begin_year,
                in_library=have.get(a.id),
                picture=pic,
            )
            for a, pic in got["artists"]
        ],
        first=got["first"],
        problem=got["problem"],
    )


class PickOut(BaseModel):
    """A song or album found on MusicBrainz: what adding it downloads."""

    artist_mbid: str
    artist: str
    album_mbid: str
    album: str = Field(description="The release it's downloaded from (a song: its single, "
                       "else the album it first came out on)")  # fmt: skip
    album_kind: str = Field(description="album, ep, single, live, compilation or other")
    year: int | None
    cover: str
    recording: str | None = Field(description="A song: its MusicBrainz recording")
    title: str | None = Field(description="A song: its name")
    have: Literal["album", "song", "wanted"] | None = Field(
        description="Already in the library (all of the album, or this song), or on its way"
    )


@router.get("/music/song", response_model=PickOut, dependencies=_read, responses=pr(404, 409))
async def find_song(
    request: Request,
    title: str = Query(min_length=1, max_length=500),
    artist: str = Query(min_length=1, max_length=500),
    isrc: str | None = Query(default=None, max_length=20),
) -> PickOut:
    """A song (from /music/find) on MusicBrainz, and the release to download it from."""
    from fetchbox.providers.metadata.musicbrainz import cover_url

    music = _music(request)
    p = await music.find_song(title, artist, isrc)
    if p is None:
        raise ProblemError(
            404, "Not Found", f"{title} by {artist} isn't on MusicBrainz, so it can't be added"
        )
    return PickOut(
        artist_mbid=p.artist.id, artist=p.artist.name, album_mbid=p.album.id,
        album=p.album.title, album_kind=p.album.kind,
        year=p.album.release_date.year if p.album.release_date else None,
        cover=cover_url(p.album.id), recording=p.recording_id, title=p.title,
        have=await music.have(p.artist.id, p.album.id, p.recording_id, p.title),
    )  # fmt: skip


@router.get("/music/album", response_model=PickOut, dependencies=_read, responses=pr(404, 409, 422))
async def find_album(
    request: Request,
    mbid: str | None = Query(default=None, min_length=36, max_length=36),
    title: str | None = Query(default=None, max_length=500),
    artist: str | None = Query(default=None, max_length=500),
) -> PickOut:
    """An album on MusicBrainz: by its id (Trending's), or its name and artist (a search's)."""
    from fetchbox.providers.metadata.musicbrainz import cover_url

    if not mbid and not (title and artist):
        raise ProblemError(422, "Validation Failed", "an album's mbid, or its title and artist")
    music = _music(request)
    got = await music.find_album(mbid=mbid, title=title, artist=artist)
    if got is None:
        raise ProblemError(
            404, "Not Found", f"{title} by {artist} isn't on MusicBrainz, so it can't be added"
        )
    a, g = got
    return PickOut(
        artist_mbid=a.id, artist=a.name, album_mbid=g.id, album=g.title, album_kind=g.kind,
        year=g.release_date.year if g.release_date else None, cover=cover_url(g.id),
        recording=None, title=None, have=await music.have(a.id, g.id, None),
    )  # fmt: skip


class FindIn(BaseModel):
    title: str | None = Field(default=None, max_length=500, description="The song's or album's")
    artist: str | None = Field(default=None, max_length=500)
    isrc: str | None = Field(default=None, max_length=20, description="A song's code (Deezer's)")
    mbid: str | None = Field(default=None, min_length=36, max_length=36,
                             description="An album's MusicBrainz id, when known")  # fmt: skip


class PickIn(BaseModel):
    artist_mbid: str = Field(min_length=36, max_length=36)
    album_mbid: str = Field(min_length=36, max_length=36)
    song: SongIn | None = None


class WantLaterIn(BaseModel):
    what: Literal["song", "album"]
    find: FindIn = Field(description="How to find it on MusicBrainz (as /music/song, /music/album)")
    pick: PickIn | None = Field(default=None, description="Already found: what /music/want takes")
    profile_id: str | None = None
    search: bool | None = Field(
        default=None, description="Search once added; empty: the Download rules'"
    )
    folder: str | None = Field(default=None, max_length=4000)
    title_folder: str | None = Field(default=None, max_length=255)


class WantLaterOut(BaseModel):
    job_id: str = Field(description="The job adding it (Activity shows it)")


class SongIn(BaseModel):
    recording: str = Field(min_length=36, max_length=36)
    title: str = Field(min_length=1, max_length=500)


class WantIn(BaseModel):
    artist_mbid: str = Field(min_length=36, max_length=36)
    album_mbid: str = Field(min_length=36, max_length=36)
    song: SongIn | None = Field(default=None, description="Just this song of it; empty: all of it")
    profile_id: str | None = None
    search: bool | None = Field(default=None, description="Search now; empty: the Download rules'")
    folder: str | None = Field(default=None, max_length=4000)
    title_folder: str | None = Field(default=None, max_length=255)


@router.post(
    "/music/want", status_code=201, response_model=TitleOut, dependencies=_write,
    responses=pr(409, 422),
)  # fmt: skip
async def want_music(
    body: WantIn, request: Request, response: Response, p: CurrentPrincipal
) -> TitleOut:
    """Download one album, or one song of it, and nothing else of the artist's (who is
    added first, wanting nothing more, when new). The artist is returned."""
    music = _music(request)
    cfg = request.app.state.config.current
    profile_id = body.profile_id or await default_profile_id(
        request.app.state.profiles, cfg.rules, "music"
    )
    if profile_id is None:
        raise ProblemError(422, "Validation Failed", "no quality profile for music")
    search = cfg.rules.music.search_on_add if body.search is None else body.search
    later = None if search else utcnow() + timedelta(hours=cfg.search.missing_every_hours)
    t, _ = await music.want(
        body.artist_mbid, body.album_mbid,
        song=body.song.model_dump() if body.song else None,
        profile_id=profile_id, actor=p.actor(), search_after=later,
        folder=_folder(request, "music", body.folder, p),
        title_folder=own_folder(body.title_folder),
    )  # fmt: skip
    response.status_code = 201
    return await _one(request.app.state.media, t, response)


@router.post(
    "/music/want-later", status_code=202, response_model=WantLaterOut, dependencies=_write,
    responses=pr(422),
)  # fmt: skip
async def want_music_later(
    body: WantLaterIn, request: Request, p: CurrentPrincipal
) -> WantLaterOut:
    """Add a song or an album as /music/want does, once MusicBrainz answers: for when it's
    busy or down. Tried again and again in the background (for hours); the song appears
    under its artist once added. One MusicBrainz doesn't have, or that couldn't be added in
    the end, is said in the bell of who added it."""
    f = body.find
    if not (body.pick or (body.what == "song" and f.title and f.artist)
            or (body.what == "album" and (f.mbid or (f.title and f.artist)))):  # fmt: skip
        raise ProblemError(422, "Validation Failed", "what to find: a title and artist, or an id")
    cfg = request.app.state.config.current
    profile_id = body.profile_id or await default_profile_id(
        request.app.state.profiles, cfg.rules, "music"
    )
    if profile_id is None:
        raise ProblemError(422, "Validation Failed", "no quality profile for music")
    search = cfg.rules.music.search_on_add if body.search is None else body.search
    later = None if search else utcnow() + timedelta(hours=cfg.search.missing_every_hours)
    adds = request.app.state.adds
    args: dict[str, Any] = {
        "what": body.what, "find": f.model_dump(),
        "pick": body.pick.model_dump() if body.pick else None,
        "profile_id": profile_id, "search_after": later.isoformat() if later else None,
        "title_folder": own_folder(body.title_folder),
        # (one job for the same song or album, added twice before it's done)
        "key": "|".join(str(x or "") for x in (body.what, f.title, f.artist, f.mbid)),
    }  # fmt: skip
    await adds.check("release", args)
    resolve = _folder(request, "music", body.folder, p)
    args["destination_id"] = await resolve() if resolve else None
    name = " by ".join(x for x in (f.title, f.artist) if x) or "it"
    return WantLaterOut(job_id=await adds.queue("release", args, name=name, actor=p.actor(),
                                                user=_user(p)))  # fmt: skip
