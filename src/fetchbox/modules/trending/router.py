"""/trending: the Add page's Trending lists. Popular: what the world is watching or
listening to (popular.py). Most downloaded: what people are downloading, from your
indexers' newest releases (service.py). Reading only: adding goes through Add as usual."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from fetchbox.modules.auth.deps import require
from fetchbox.modules.trending.popular import PopularLists
from fetchbox.modules.trending.service import TRENDING_JOB, TrendingService, best
from fetchbox.providers.metadata import TitleSummary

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


class TrendingOut(BaseModel):
    kind: str
    window: Literal["day", "week"]
    updated_at: datetime | None = Field(description="When the feeds were last read")
    reading: bool = Field(description="The feeds are being read now")
    items: list[TrendingItem]


class TrendingKind(BaseModel):
    id: str
    name: str


def _svc(request: Request) -> TrendingService:
    svc: TrendingService = request.app.state.trending
    return svc


@router.get("/kinds", response_model=list[TrendingKind], dependencies=_read)
async def trending_kinds(request: Request) -> list[TrendingKind]:
    """The media types Most downloaded reads: movies, TV, music and each running plugin's
    media kind with indexer categories."""
    return [TrendingKind(id=k, name=n) for k, n, _ in _svc(request).kinds()]


@router.get("", response_model=TrendingOut, dependencies=_read)
async def most_downloaded(
    request: Request,
    kind: str = Query("movie", max_length=40),
    window: Literal["day", "week"] = "week",
    limit: int = Query(40, ge=1, le=100),
) -> TrendingOut:
    """Most downloaded: the titles whose releases had the most people on them over the
    last day or week, busiest first. The first look starts the first read."""
    svc = _svc(request)
    updated = await svc.last_read()
    reading = await _reading(request)
    if updated is None and not reading:
        await svc.start()
        reading = True
    groups = (await svc.groups(kind, window))[:limit]
    found = await svc.matches(kind, [g.key for g in groups])
    owned = await svc.owned(kind)
    items = []
    for g in groups:
        m: dict[str, Any] = found.get(g.key) or {}
        item = TrendingItem(
            key=g.key, name=g.label, year=g.year, detail=best(g.details, 1)[0] if g.details
            else None, downloading=g.leechers, sharing=g.seeders, grabs=g.grabs,
            releases=g.releases, qualities=best(g.qualities), newest_at=g.newest,
            search=g.label,
        )  # fmt: skip
        if "summary" in m:
            item.summary = TitleSummary.model_validate(m["summary"])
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
        elif kind not in ("movie", "series"):
            continue  # music and plugins' kinds: only what was confirmed (names are a guess)
        items.append(item)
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


class PopularOut(BaseModel):
    kind: str
    window: Literal["day", "week"]
    source: str = Field(description="TMDB, Trakt or ListenBrainz; empty: none set up")
    note: str = Field(description="What to set up for a list, or why it's empty")
    items: list[PopularItem]


@router.get("/popular", response_model=PopularOut, dependencies=_read)
async def popular(
    request: Request,
    kind: str = Query("movie", max_length=40),
    window: Literal["day", "week"] = "week",
) -> PopularOut:
    """What the world is watching or listening to: TMDB's or Trakt's trending movies and
    shows, ListenBrainz's most-listened albums (this week). None for plugins' kinds."""
    lists: PopularLists = request.app.state.popular
    got = await lists.get(kind, window)
    owned = await lists.owned(kind)
    items = []
    for m in got.items:
        if (s := m.get("summary")) is not None:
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
                      source=got.source, note=got.note, items=items)  # fmt: skip
