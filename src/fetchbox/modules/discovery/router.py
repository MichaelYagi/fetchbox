from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from fetchbox.core.errors import problem_responses as pr
from fetchbox.modules.auth.deps import require
from fetchbox.modules.discovery.service import DiscoveryService
from fetchbox.providers.metadata import MediaKind, MovieDetail, SeriesDetail, TitleSummary

router = APIRouter(prefix="/discovery", tags=["discovery"])
_read = [Depends(require("discovery:read"))]
_errors = pr(404, 502, 503)


def _svc(request: Request) -> DiscoveryService:
    svc: DiscoveryService = request.app.state.discovery
    return svc


@router.get("/search", response_model=list[TitleSummary], dependencies=_read, responses=_errors)
async def search(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    kind: MediaKind = "movie",
    year: int | None = Query(None, ge=1870, le=2200),
) -> list[TitleSummary]:
    """Search for movies or shows: TMDB with a key, else TVmaze (shows) and Wikidata
    (movies), no key needed."""
    return await _svc(request).search(q, kind, year)


_LANG = Query(None, pattern=r"^[a-z]{2}(-[A-Z]{2})?$",
              description="For someone reading Fetchbox in another language (ja, pt-BR): "
              "what TMDB has in it in place of the English (a TMDB key needed; English "
              "where none)")  # fmt: skip


@router.get("/movies/{tmdb_id}", response_model=MovieDetail, dependencies=_read, responses=_errors)
async def movie(tmdb_id: int, request: Request, language: str | None = _LANG) -> MovieDetail:
    if language and language != "en":
        return await _svc(request).local_detail("movie", tmdb_id, language)  # type: ignore[return-value]
    return await _svc(request).movie(tmdb_id)


@router.get("/series/{tmdb_id}", response_model=SeriesDetail, dependencies=_read, responses=_errors)
async def series(tmdb_id: int, request: Request, language: str | None = _LANG) -> SeriesDetail:
    if language and language != "en":
        return await _svc(request).local_detail("series", tmdb_id, language)  # type: ignore[return-value]
    return await _svc(request).series(tmdb_id)


class LocalSummary(BaseModel):
    name: str | None = None
    overview: str | None = None
    poster_url: str | None = None


@router.get("/local", response_model=dict[str, LocalSummary], dependencies=_read)
async def local(
    request: Request,
    language: str = Query(pattern=r"^[a-z]{2}(-[A-Z]{2})?$"),
    ids: str = Query(max_length=2000, description='"movie:603,series:95396", at most 60'),
) -> dict[str, LocalSummary]:
    """Search results' and trending titles' names, overviews and posters in
    ``language``, where TMDB has them (a TMDB key needed): "movie:603" -> them."""
    wanted: list[tuple[MediaKind, int]] = []
    for part in ids.split(",")[:60]:
        kind, _, num = part.partition(":")
        if kind in ("movie", "series") and num.isdigit():
            wanted.append((kind, int(num)))  # type: ignore[arg-type]
    found = await _svc(request).local_summaries(language, wanted)
    return {k: LocalSummary(name=t.name, overview=t.overview, poster_url=t.poster_url)
            for k, t in found.items()}  # fmt: skip
