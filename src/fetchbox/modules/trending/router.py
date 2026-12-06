"""/trending: the Add page's Trending lists. Popular: what the world is watching or
listening to (popular.py). Most downloaded: what people are downloading, from your
indexers' newest releases (service.py). Reading only: adding goes through Add as usual."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from fetchbox.core.errors import ProblemError
from fetchbox.modules.auth.deps import CurrentPrincipal, require
from fetchbox.modules.releases.offered import OfferedOut, offered
from fetchbox.modules.releases.service import ReleasesService
from fetchbox.modules.trending.names import search_text
from fetchbox.modules.trending.popular import PopularLists
from fetchbox.modules.trending.service import MATCH_TOP, TRENDING_JOB, TrendingService, best
from fetchbox.providers.indexers import ReleaseCandidate
from fetchbox.providers.metadata import TitleSummary, summary_of

router = APIRouter(prefix="/trending", tags=["trending"])
_read = [Depends(require("discovery:read"))]
_write = [Depends(require("automation:write"))]


class TrendingArtist(BaseModel):
    """As the music search gives it (Add's artist dialog takes it as is)."""

    mbid: str
    name: str
    sort_name: str
    type: str | None
    country: str | None
    disambiguation: str
    begin_year: int | None
    in_library: str | None


class TrendingAlbum(BaseModel):
    mbid: str
    name: str
    year: int | None = None


class TrendingHit(BaseModel):
    """A plugin kind's title, as its search gives it (Add for that kind takes it)."""

    ref: str
    name: str
    year: int | None
    overview: str
    poster_url: str | None
    title_id: str | None = Field(None, description="Already in the library: its title")
    byline: str = Field("", description="Who made it (plugin API 1.5)")
    facts: list[str] = Field([], description="Short facts about it (plugin API 1.5)")


class TrendingItem(BaseModel):
    key: str = Field(description="The title's key (stable between reads)")
    name: str
    year: int | None = None
    detail: str | None = Field(None, description="The busiest episode, or the album")
    downloading: int = Field(description="People seen downloading its releases (leechers)")
    sharing: int = Field(description="People seen sharing them (seeders)")
    grabs: int = Field(description="Usenet: times its releases were fetched")
    releases: int
    qualities: list[str] = Field(description="Its commonest qualities, most first")
    newest_at: datetime | None = None
    poster_url: str | None = None
    title_id: str | None = Field(None, description="Already in the library: its title")
    summary: TitleSummary | None = Field(None, description="Movies and TV: Add's search result")
    artist: TrendingArtist | None = Field(None, description="Music: the artist to add")
    album: TrendingAlbum | None = None
    hit: TrendingHit | None = Field(None, description="A plugin's kind: its search result")
    search: str = Field(description="Not matched: what to search for on Add")
    kind: str = Field("", description="Which list it's of (POST /trending/match takes it)")
    guesses: list[TitleSummary] = Field(
        default_factory=list,
        description="Not identified: the titles it may be, closest first (confirm one with "
        "POST /trending/match)",
    )
    anime: bool = Field(
        False,
        description="Shows: anime (most of its releases are in the indexers' anime category, "
        "or TMDB has it as Japanese animation). Comics: manga (its match says Manga, Manhwa "
        "or Manhua, or its releases have Japanese names)",
    )
    unidentified: bool = Field(
        False,
        description="Tried, and no title found: download one of its releases as it is "
        "(GET /trending/releases), not added to the library",
    )


class FoundItem(TrendingItem):
    offered: list[OfferedOut] = Field(description="Its releases, best (busiest) first")


class TrendingOut(BaseModel):
    kind: str
    window: Literal["day", "week"]
    updated_at: datetime | None = Field(description="When the feeds were last read")
    reading: bool = Field(description="The feeds are being read now")
    items: list[TrendingItem]


class OfferedList(BaseModel):
    folder: str | None = Field(description="Where Other downloads go (None: the client's own)")
    releases: list[OfferedOut] = Field(description="Busiest first: the first is the best")


class TrendingKind(BaseModel):
    id: str
    name: str
    popular: str = Field("", description="A plugin kind's own list beside Most downloaded, by "
                         "its name (\"New this week\"); empty: none (movies, TV and music "
                         "always have Popular)")  # fmt: skip
    popular_windows: bool = Field(True, description="Its list differs today and this week")


def _svc(request: Request) -> TrendingService:
    svc: TrendingService = request.app.state.trending
    return svc


@router.get(
    "/releases", response_model=OfferedList, dependencies=[Depends(require("releases:read"))]
)
async def trending_releases(
    request: Request,
    kind: str = Query("movie", max_length=40),
    key: str = Query(min_length=1, max_length=300),
    window: Literal["day", "week"] = "week",
) -> OfferedList:
    """A title's releases from Most downloaded, to download one as it is (one Fetchbox
    couldn't identify): busiest first."""
    svc: ReleasesService = request.app.state.releases
    cats = next((c for k, _, c in _svc(request).kinds() if k == kind), ())

    async def find(name: str) -> list[ReleaseCandidate]:
        _n, found, _failures = await svc.find_text(name, kind, tuple(cats))
        return found

    found = await _svc(request).releases_of(kind, key, window, find=find)
    return OfferedList(
        folder=await request.app.state.downloads.other_folder(),
        releases=[offered(svc, c, kind) for c in found],
    )


class ChosenAlbum(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    artist: str = Field(min_length=1, max_length=500)


class ChosenHit(BaseModel):
    """A plugin kind's search result, as its search gave it."""

    ref: str = Field(min_length=1, max_length=300)
    name: str = Field(min_length=1, max_length=500)
    year: int | None = None
    overview: str = Field("", max_length=5000)
    poster_url: str | None = Field(None, max_length=2000)
    byline: str = Field("", max_length=500)
    facts: list[str] = Field([], max_length=10)


class TrendingChoiceIn(BaseModel):
    kind: str = Field(
        min_length=1, max_length=40, description="movie, series, music, a plugin kind"
    )
    key: str = Field(min_length=1, max_length=300, description="The card's key")
    tmdb_id: int | None = Field(None, description="Movies, TV: the title it is")
    album: ChosenAlbum | None = Field(None, description="Music: the album it is (looked up on "
                                      "MusicBrainz by its name and artist)")  # fmt: skip
    hit: ChosenHit | None = Field(None, description="A plugin kind: its search result it is")
    to_kind: str | None = Field(
        None, max_length=40, description="A plugin kind's card that's another plugin kind's "
        "(a manga volume filed as a book): that kind, `hit` being its search result. The "
        "card moves there and stays there."
    )  # fmt: skip
    # (none of them: none, not identified)


@router.post("/match", status_code=204, dependencies=_write)
async def choose_title(body: TrendingChoiceIn, request: Request) -> Response:
    """ "Not this? Choose the title": what a Most downloaded card (or an indexer search's)
    is, chosen by hand. Kept for that name; matching again doesn't change it."""
    chosen: TitleSummary | dict[str, Any] | None = None
    if body.kind in ("movie", "series") and body.tmdb_id is not None:
        discovery = request.app.state.discovery
        d = await (discovery.movie(body.tmdb_id) if body.kind == "movie"
                   else discovery.series(body.tmdb_id))  # fmt: skip
        chosen = summary_of(d)
    elif body.kind == "music" and body.album is not None:
        got = await request.app.state.music.find_album(title=body.album.title,
                                                       artist=body.album.artist)  # fmt: skip
        if got is None:
            raise ProblemError(404, "Not Found", f"{body.album.title} by {body.album.artist} "
                               "isn't on MusicBrainz")  # fmt: skip
        a, g = got
        chosen = {
            "artist": {"mbid": a.id, "name": a.name, "sort_name": a.sort_name, "type": a.type,
                       "country": a.country, "disambiguation": a.disambiguation,
                       "begin_year": a.begin_year},
            "album": {"mbid": g.id, "name": g.title,
                      "year": g.release_date.year if g.release_date else None},
            "cover_url": f"https://coverartarchive.org/release-group/{g.id}/front-250",
        }  # fmt: skip
    elif body.hit is not None:
        chosen = {"hit": body.hit.model_dump()}
    svc = _svc(request)
    if body.to_kind and body.to_kind != body.kind:
        plugin_kinds = {k for k, _, _ in svc.kinds()} - {"movie", "series", "music"}
        if body.kind not in plugin_kinds or body.to_kind not in plugin_kinds or body.hit is None:
            raise ProblemError(422, "Unprocessable Entity", "Only a plugin kind's card moves, "
                               "to another plugin kind, with that kind's title")  # fmt: skip
        await svc.move(body.kind, body.key, body.to_kind, {"hit": body.hit.model_dump()})
        return Response(status_code=204)
    await svc.choose(body.kind, body.key, chosen)
    return Response(status_code=204)


@router.get("/kinds", response_model=list[TrendingKind], dependencies=_read)
async def trending_kinds(request: Request) -> list[TrendingKind]:
    """The media types Most downloaded reads: movies, TV, music and each running plugin's
    media kind with indexer categories."""
    lists: PopularLists = request.app.state.popular
    return [
        TrendingKind(
            id=k, name=n, popular=lists.plugin_list(k),
            popular_windows=k in ("movie", "series") or (k != "music" and lists.plugin_windows(k)),
        )
        for k, n, _ in _svc(request).kinds()
    ]  # fmt: skip


# Comics' manga: what its match says it is (AniList's "Manga", a manga publisher's), or a
# release name in Japanese; one not identified, a volume's ("Flashlight v01 (Digital)",
# "… vol 01-11.rar": manga come in volumes, comics in issues)
MANGA_FACTS = {"manga", "manhwa", "manhua"}
JAPANESE = re.compile(r"[\u3040-\u30ff]|第\s*\d{1,3}\s*巻|\bmanga\b", re.I)
VOLUMES = re.compile(r"(?:^|\s)v(?:ol(?:ume)?)?\.?\s*\d{1,3}(?:\s*-\s*v?\d{1,3})?\b", re.I)


def is_manga(facts: list[str] | None, name: str = "", *, identified: bool = True) -> bool:
    if {f.lower() for f in facts or []} & MANGA_FACTS or JAPANESE.search(name):
        return True
    return not identified and bool(VOLUMES.search(name))


def trending_item(
    g: Any, m: dict[str, Any], owned: dict[str, str], *, unidentified: bool = False, kind: str = ""
) -> TrendingItem:
    """A group of releases as a title: what it was matched to, else as its name says."""
    item = TrendingItem(
        key=g.key, name=g.label, year=g.year, detail=best(g.details, 1)[0] if g.details
        else None, downloading=g.leechers, sharing=g.seeders, grabs=g.grabs,
        releases=g.releases, qualities=best(g.qualities), newest_at=g.newest,
        search=search_text(g.label), unidentified=unidentified, kind=kind,
        anime=kind == "series" and g.anime * 2 >= max(g.releases, 1) and g.anime > 0,
    )  # fmt: skip
    if "summary" in m:
        item.summary = TitleSummary.model_validate(m["summary"])
        if kind == "series" and item.summary.animation and item.summary.original_language == "ja":
            item.anime = True
        item.name, item.year = item.summary.name, item.summary.year or item.year
        item.poster_url = item.summary.poster_url
        item.title_id = owned.get(str(item.summary.tmdb_id))
    elif "artist" in m:
        item.artist = TrendingArtist.model_validate({"in_library": None, **m["artist"]})
        item.album = TrendingAlbum.model_validate(m["album"])
        item.name, item.detail = item.artist.name, item.album.name
        item.year = item.album.year or item.year
        item.poster_url = m.get("cover_url")
        item.title_id = item.artist.in_library = owned.get(item.artist.mbid)
    elif "hit" in m:
        item.hit = TrendingHit.model_validate(
            {"year": None, "overview": "", "poster_url": None, **m["hit"]}
        )
        item.name, item.year = item.hit.name, item.hit.year or item.year
        item.poster_url = item.hit.poster_url
        item.title_id = item.hit.title_id = owned.get(item.hit.ref)
    if kind == "comics":
        item.anime = is_manga(item.hit.facts if item.hit else None, g.sample or g.label or "",
                              identified=item.hit is not None)  # fmt: skip
    return item


def _which(i: TrendingItem) -> str | None:
    """The title a card is (None: not identified)."""
    if i.summary is not None:
        return f"{i.summary.kind}:{i.summary.tmdb_id}"
    if i.album is not None and i.album.mbid:
        return f"album:{i.album.mbid}"
    if i.artist is not None:
        return f"artist:{i.artist.mbid}"
    return f"hit:{i.hit.ref}" if i.hit is not None else None


def _busy(i: TrendingItem) -> int:
    return i.downloading + i.sharing + i.grabs


def merge_same[T: TrendingItem](items: list[T]) -> list[T]:
    """Cards that are the same title are one: releases named in English and in romaji
    ("The Apothecary Diaries", "Kusuriya no Hitorigoto") are two groups of one show. Their
    people are added up, and the list ranked again."""
    out: list[T] = []
    by: dict[str, T] = {}
    for i in items:
        which = _which(i)
        first = by.get(which) if which else None
        if first is None:
            if which:
                by[which] = i
            out.append(i)
            continue
        first.downloading += i.downloading
        first.sharing += i.sharing
        first.grabs += i.grabs
        first.releases += i.releases
        first.anime = first.anime or i.anime  # (romaji releases in the anime category)
        first.qualities = list(dict.fromkeys([*first.qualities, *i.qualities]))[:3]
        if i.newest_at and (first.newest_at is None or i.newest_at > first.newest_at):
            first.newest_at = i.newest_at
        if isinstance(first, FoundItem) and isinstance(i, FoundItem):
            first.offered = sorted(
                [*first.offered, *i.offered],
                key=lambda o: -((o.downloading or 0) + (o.sharing or 0) + (o.grabs or 0)),
            )
    return sorted(out, key=lambda i: -_busy(i))


@router.get("", response_model=TrendingOut, dependencies=_read)
async def most_downloaded(
    request: Request,
    p: CurrentPrincipal,
    kind: str = Query("movie", max_length=40),
    window: Literal["day", "week"] = "week",
    limit: int = Query(40, ge=1, le=100),
    anime: Literal["only", "exclude"] | None = Query(
        None, description="Shows: only anime (its own list), or without it. Comics: manga"
    ),
) -> TrendingOut:
    """Most downloaded: the titles whose releases had the most people on them over the
    last day or week, busiest first. The first look starts the first read."""
    svc = _svc(request)
    updated = await svc.last_read()
    reading = await _reading(request)
    if updated is None and not reading:
        await svc.start()
        reading = True
    # (a few more than shown: one not tried yet is left out, and the list stays full)
    groups = (await svc.groups(kind, window))[: max(limit, MATCH_TOP)]
    found = await svc.matches(kind, [g.key for g in groups])
    owned = await svc.owned(kind)
    tried = await svc.tried(kind, [g.key for g in groups]) if kind != "music" else set()
    download = p.has("releases:write")  # (a requester can't download: not shown to them)
    items = []
    for g in groups:
        m: dict[str, Any] = found.get(g.key) or {}
        if not m and kind == "music":
            continue  # music: only what was confirmed (an artist's name alone is a guess)
        if not m and (g.key not in tried or not download):
            continue  # not tried yet: shown once it is; not found: download only
        items.append(trending_item(g, m, owned, unidentified=not m, kind=kind))
    maybe = await svc.guesses(kind, [i.key for i in items if i.unidentified])
    for i in items:
        i.guesses = maybe.get(i.key, [])
    items = merge_same(items)
    if anime is not None and kind in ("series", "comics"):
        items = [i for i in items if i.anime == (anime == "only")]
    items = items[:limit]
    return TrendingOut(kind=kind, window=window, updated_at=updated, reading=reading,
                       items=items)  # fmt: skip


class ReadOut(BaseModel):
    job_id: str | None = Field(description="The read's job (none: one is already running)")


@router.post("/read", response_model=ReadOut, status_code=202, dependencies=_write)
async def read_now(request: Request) -> ReadOut:
    """Read the feeds now, rather than at the next hour."""
    job = await _svc(request).start()
    return ReadOut(job_id=job.id if job else None)


async def _reading(request: Request) -> bool:
    from sqlalchemy import select

    from fetchbox.core.jobs import Job

    svc = _svc(request)
    async with svc.db.sessionmaker() as s:
        busy = await s.scalar(
            select(Job.id).where(Job.type == TRENDING_JOB, Job.status.in_(("pending", "running")))
        )
    return busy is not None


class PopularItem(BaseModel):
    name: str
    year: int | None = None
    detail: str | None = Field(None, description="Music: the album")
    stat: str | None = Field(None, description='"1.2k watching now", "45k listens this week"')
    poster_url: str | None = None
    title_id: str | None = Field(None, description="Already in the library: its title")
    summary: TitleSummary | None = Field(None, description="Movies and TV: Add's search result")
    artist: TrendingArtist | None = Field(None, description="Music: the artist to add")
    album: TrendingAlbum | None = None
    hit: TrendingHit | None = Field(None, description="A plugin's kind: its search result")


class PopularOut(BaseModel):
    kind: str
    name: str = Field("", description="A plugin kind's list's name (\"New this week\")")
    window: Literal["day", "week"]
    source: str = Field(description="TMDB, Trakt or ListenBrainz; empty: none set up")
    note: str = Field(description="What to set up for a list, or why it's empty")
    items: list[PopularItem]


@router.get("/popular", response_model=PopularOut, dependencies=_read)
async def popular(
    request: Request,
    kind: str = Query("movie", max_length=40),
    window: Literal["day", "week"] = "week",
    anime: Literal["only", "exclude"] | None = Query(
        None, description="Comics: only manga (the Manga list's), or without it"
    ),
) -> PopularOut:
    """What the world is watching or listening to: TMDB's or Trakt's trending movies and
    shows, ListenBrainz's most-listened albums (this week). None for plugins' kinds."""
    lists: PopularLists = request.app.state.popular
    got = await lists.get(kind, window)
    owned = await lists.owned(kind)
    items = []
    for m in got.items:
        if (h := m.get("hit")) is not None:  # a plugin kind's: as its search results
            if anime is not None and kind == "comics":
                manga = is_manga(list(getattr(h, "facts", None) or []), h.name)
                if manga != (anime == "only"):
                    continue
            mine = owned.get(str(h.ref))
            items.append(PopularItem(
                name=h.name, year=h.year, stat=m["stat"], poster_url=h.poster_url, title_id=mine,
                hit=TrendingHit(ref=h.ref, name=h.name, year=h.year, overview=h.overview,
                                poster_url=h.poster_url, title_id=mine,
                                byline=getattr(h, "byline", "") or "",
                                facts=list(getattr(h, "facts", None) or [])),
            ))  # fmt: skip
        elif (s := m.get("summary")) is not None:
            items.append(PopularItem(name=s.name, year=s.year, stat=m["stat"],
                                     poster_url=s.poster_url, summary=s,
                                     title_id=owned.get(str(s.tmdb_id))))  # fmt: skip
        else:
            artist = TrendingArtist.model_validate(m["artist"])
            artist.in_library = owned.get(artist.mbid)
            items.append(PopularItem(name=artist.name, detail=m["album"]["name"],
                                     stat=m["stat"], poster_url=m["cover_url"], artist=artist,
                                     album=TrendingAlbum.model_validate(m["album"]),
                                     title_id=artist.in_library))  # fmt: skip
    return PopularOut(kind=kind, window=window if kind != "music" else "week",
                      source=got.source, note=got.note, items=items,
                      name=lists.plugin_list(kind))  # fmt: skip
