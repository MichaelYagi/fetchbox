"""/sonarr/api/v3 and /radarr/api/v3: enough of Sonarr's and Radarr's APIs for the tools
and apps built for them (Bazarr, nzb360, LunaSea, Home Assistant).

Signed in with a Fetchbox API key, sent the way those tools do: the X-Api-Key header, or
``?apikey=`` in the address. Reading needs the key's media:read scope; adding, deleting
and searching media:write.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy import select

import fetchbox
from fetchbox.core.errors import ConflictError, NotFoundError, ProblemError
from fetchbox.modules.auth.deps import Require, client_ip, get_auth
from fetchbox.modules.auth.service import Principal, unauthorized
from fetchbox.modules.compat.service import Compat
from fetchbox.modules.downloads.models import Download
from fetchbox.modules.media.models import Title


class _Key(Require):
    """A Fetchbox API key in the header, or ``?apikey=`` (how these tools often send it)."""

    async def __call__(  # type: ignore[override]
        self, request: Request, apikey: str | None = Query(None, include_in_schema=False)
    ) -> Principal | None:
        headers = request.headers
        if apikey and "x-api-key" not in headers and "authorization" not in headers:
            p = await get_auth(request).resolve_api_key(apikey, ip=client_ip(request))
            if p is None:
                raise unauthorized("Invalid, expired or revoked API key")
            if self.scope and not p.has(self.scope):
                raise ProblemError(403, "Forbidden", f"requires scope {self.scope!r}",
                                   slug="missing-scope")  # fmt: skip
            request.state.principal = dataclasses.replace(p, ip=client_ip(request))
            return p
        return await super().__call__(request)


JsonBody = Annotated[dict[str, Any], Body()]
_read = [Depends(_Key("media:read"))]
_write = [Depends(_Key("media:write"))]

sonarr = APIRouter(prefix="/sonarr/api/v3", tags=["compat"], include_in_schema=False)
radarr = APIRouter(prefix="/radarr/api/v3", tags=["compat"], include_in_schema=False)


def _c(request: Request) -> Compat:
    c: Compat = request.app.state.compat
    return c


async def _profiles(request: Request) -> dict[str, int]:
    c = _c(request)
    rows = await request.app.state.profiles.list_profiles()
    return await c.nums("profile", [p.id for p in rows])


def _status(app_name: str, version: str) -> dict[str, Any]:
    import platform

    return {"appName": app_name, "instanceName": "Fetchbox", "version": version,
            "buildTime": None, "isDebug": False, "isProduction": True, "isAdmin": False,
            "isUserInteractive": False, "startupPath": "", "appData": "", "osName":
            platform.system().lower(), "isLinux": platform.system() == "Linux",
            "isOsx": platform.system() == "Darwin", "isWindows": platform.system() == "Windows",
            "branch": "main", "authentication": "apiKey", "urlBase": f"/{app_name.lower()}",
            "runtimeName": "fetchbox", "runtimeVersion": fetchbox.__version__}  # fmt: skip


async def _quality_profiles(request: Request, media: str) -> list[dict[str, Any]]:
    c = _c(request)
    rows = [p for p in await request.app.state.profiles.list_profiles() if p.media == media]
    return [{"id": await c.num("profile", p.id), "name": p.name, "upgradeAllowed": True,
             "cutoff": 0, "items": []} for p in rows]  # fmt: skip


async def _root_folders(request: Request, kind: str) -> list[dict[str, Any]]:
    import shutil

    c = _c(request)
    out = []
    for d in await request.app.state.storage.destinations(kind):
        try:
            free = shutil.disk_usage(d.path).free
        except OSError:
            free = 0
        out.append({"id": await c.num("folder", d.id), "path": d.path, "accessible": True,
                    "freeSpace": free, "unmappedFolders": []})  # fmt: skip
    return out


def _page(records: list[dict[str, Any]], page: int, size: int) -> dict[str, Any]:
    start = (page - 1) * size
    return {"page": page, "pageSize": size, "sortKey": "timeleft", "sortDirection": "ascending",
            "totalRecords": len(records), "records": records[start : start + size]}  # fmt: skip


async def _queue(request: Request, kind: str) -> list[dict[str, Any]]:
    """Downloads in progress, as their queue lists them (with the series or movie)."""
    from fetchbox.modules.media.models import WantedItem
    from fetchbox.modules.releases.models import GrabItem

    c = _c(request)
    async with c.db.sessionmaker() as s:
        rows = (
            await s.execute(
                select(Download, WantedItem.title_id)
                .outerjoin(GrabItem, GrabItem.grab_id == Download.grab_id)
                .outerjoin(WantedItem, WantedItem.id == GrabItem.wanted_item_id)
                .where(Download.status.in_(("queued", "downloading", "paused")))
            )
        ).all()
    first: dict[str, tuple[Download, str | None]] = {}
    for d, t in rows:  # (one row per download: its first item's title)
        first.setdefault(d.id, (d, t))
    out = []
    for d, title_id in first.values():
        if d.media_kind != kind:
            continue
        size = d.size or 0
        rec = {"id": await c.num("download", d.id), "title": d.name, "size": size,
               "sizeleft": int(size * (1 - (d.progress or 0))), "status": d.status,
               "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading",
               "protocol": "torrent", "downloadId": d.client_ref,
               "timeleft": None, "estimatedCompletionTime": None}  # fmt: skip
        if title_id:
            key = "seriesId" if kind == "series" else "movieId"
            rec[key] = await c.num("series" if kind == "series" else "movie", title_id)
        out.append(rec)
    return out


async def _title(request: Request, kind: str, num: int) -> Title:
    c = _c(request)
    ref = await c.ref("series" if kind == "series" else "movie", num)
    if ref is None:
        raise NotFoundError("series" if kind == "series" else "movie", str(num))
    got: Title = await request.app.state.media.get_title(ref)
    return got


async def _add(request: Request, kind: str, body: dict[str, Any], principal: Any) -> Title:
    """Add a series (by TMDB, else TVDB id) or a movie (TMDB id), with the quality profile
    and root folder the tool chose (by number), searched for when it says so."""
    from datetime import datetime as dt

    from fetchbox.core.db import utcnow

    c = _c(request)
    media = request.app.state.media
    tmdb = int(body.get("tmdbId") or 0)
    if not tmdb and kind == "series" and body.get("tvdbId"):
        found = await request.app.state.discovery.provider().find_by_external_id(
            "tvdb", str(body["tvdbId"])
        )
        tmdb = found.tmdb_id if found is not None else 0
    if not tmdb:
        raise ProblemError(422, "Validation Failed", "a tmdbId (or tvdbId for a series)")
    profile = await c.ref("profile", int(body.get("qualityProfileId") or 0))
    if profile is None:
        from fetchbox.modules.releases.rules import default_profile_id

        cfg = request.app.state.config.current
        profile = await default_profile_id(request.app.state.profiles, cfg.rules, kind)
    root = str(body.get("rootFolderPath") or "")
    folder_id = None
    for d in await request.app.state.storage.destinations(kind):
        if root and d.path.rstrip("/\\") == root.rstrip("/\\"):
            folder_id = d.id

    async def folder() -> str | None:
        return folder_id

    opts = body.get("addOptions") or {}
    search = bool(opts.get("searchForMissingEpisodes") or opts.get("searchForMovie"))
    later: dt | None = None if search else utcnow() + timedelta(days=1)
    actor = principal.actor()
    try:
        if kind == "series":
            mode = "all" if body.get("monitored", True) else "none"
            series: Title = await media.add_series(tmdb, profile_id=profile, monitor_mode=mode,
                                          actor=actor, search_after=later,
                                          folder=folder if folder_id else None)  # fmt: skip
            return series
        movie: Title = await media.add_movie(tmdb, profile_id=profile,
                                     monitored=bool(body.get("monitored", True)), actor=actor,
                                     search_after=later,
                                     folder=folder if folder_id else None)  # fmt: skip
        return movie
    except ConflictError:
        raise ProblemError(400, "Bad Request", "This has already been added",
                           slug="exists") from None  # fmt: skip


async def _lookup(request: Request, kind: str, term: str) -> list[dict[str, Any]]:
    disc = request.app.state.discovery
    hits = await disc.search(term, "series" if kind == "series" else "movie", None)
    out = []
    for h in hits[:20]:
        img = [{"coverType": "poster", "url": h.poster_url, "remoteUrl": h.poster_url}] \
            if h.poster_url else []  # fmt: skip
        out.append({"title": h.name, "year": h.year or 0, "overview": h.overview or "",
                    "tmdbId": h.tmdb_id, "tvdbId": getattr(h, "tvdb_id", None) or 0,
                    "imdbId": getattr(h, "imdb_id", None), "images": img,
                    "titleSlug": str(h.tmdb_id), "remotePoster": h.poster_url})  # fmt: skip
    return out


async def _search(request: Request, title_ids: list[str], wanted_ids: list[str]) -> None:
    auto = request.app.state.autosearch
    for t in title_ids:
        try:
            await auto.request_title(t)
        except (ConflictError, NotFoundError):
            continue
    for w in wanted_ids:
        try:
            await auto.request(w)
        except (ConflictError, NotFoundError):
            continue


def _command(name: str) -> dict[str, Any]:
    from fetchbox.core.db import utcnow

    now = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"id": 1, "name": name, "commandName": name, "status": "queued", "queued": now,
            "started": now, "trigger": "manual", "priority": "normal"}  # fmt: skip


# ---- shared: status, profiles, folders, tags, health ------------------------------------------


def _common(r: APIRouter, app_name: str, version: str, kind: str, media: str) -> None:
    @r.get("/system/status", dependencies=_read)
    async def status() -> dict[str, Any]:
        return _status(app_name, version)

    @r.get("/qualityprofile", dependencies=_read)
    async def qualityprofile(request: Request) -> list[dict[str, Any]]:
        return await _quality_profiles(request, media)

    @r.get("/rootfolder", dependencies=_read)
    async def rootfolder(request: Request) -> list[dict[str, Any]]:
        return await _root_folders(request, kind)

    @r.get("/tag", dependencies=_read)
    async def tags() -> list[dict[str, Any]]:
        return []

    @r.get("/health", dependencies=_read)
    async def health() -> list[dict[str, Any]]:
        return []

    @r.get("/diskspace", dependencies=_read)
    async def diskspace(request: Request) -> list[dict[str, Any]]:
        return [{"path": f["path"], "label": f["path"], "freeSpace": f["freeSpace"],
                 "totalSpace": 0} for f in await _root_folders(request, kind)]  # fmt: skip

    @r.get("/queue", dependencies=_read)
    async def queue(request: Request, page: int = 1, pageSize: int = 20) -> dict[str, Any]:
        return _page(await _queue(request, kind), page, pageSize)

    @r.get("/queue/details", dependencies=_read)
    async def queue_details(request: Request) -> list[dict[str, Any]]:
        return await _queue(request, kind)

    @r.get("/history", dependencies=_read)
    async def history(page: int = 1, pageSize: int = 20) -> dict[str, Any]:
        return _page([], page, pageSize)


_common(sonarr, "Sonarr", "4.0.0.0", "series", "video")
_common(radarr, "Radarr", "5.0.0.0", "movie", "video")


@sonarr.get("/languageprofile", dependencies=_read)
async def language_profiles() -> list[dict[str, Any]]:
    return [{"id": 1, "name": "English", "upgradeAllowed": False}]


# ---- Sonarr: series, episodes, files, calendar, commands --------------------------------------


@sonarr.get("/series", dependencies=_read)
async def list_series(request: Request) -> list[dict[str, Any]]:
    c = _c(request)
    folders, profiles = await c.folders(), await _profiles(request)
    return [await c.series_json(t, folders, profiles) for t in await c.titles("series")]


@sonarr.get("/series/lookup", dependencies=_read)
async def lookup_series(request: Request, term: str) -> list[dict[str, Any]]:
    return await _lookup(request, "series", term)


@sonarr.get("/series/{series_id}", dependencies=_read)
async def get_series(series_id: int, request: Request) -> dict[str, Any]:
    c = _c(request)
    t = await _title(request, "series", series_id)
    return await c.series_json(t, await c.folders(), await _profiles(request))


@sonarr.post("/series", status_code=201, dependencies=_write)
async def add_series(request: Request, body: JsonBody) -> dict[str, Any]:
    c = _c(request)
    t = await _add(request, "series", body, request.state.principal)
    return await c.series_json(t, await c.folders(), await _profiles(request))


@sonarr.delete("/series/{series_id}", dependencies=_write)
async def delete_series(series_id: int, request: Request) -> dict[str, Any]:
    t = await _title(request, "series", series_id)
    await request.app.state.media.delete_title(t.id, if_match=None,
                                               actor=request.state.principal.actor())  # fmt: skip
    return {}


async def _episodes(request: Request, series_id: int) -> list[dict[str, Any]]:
    c = _c(request)
    t = await _title(request, "series", series_id)
    files = {e: f for f, _, e in await c.files_of([t.id]) if e}
    out = []
    for e, s, w in await c.episodes_of([t.id]):
        f = files.get(e.id)
        out.append(await c.episode_json(e, s, w, series_id,
                                        await c.num("file", f.id) if f else None))  # fmt: skip
    return out


@sonarr.get("/episode", dependencies=_read)
async def list_episodes(request: Request, seriesId: int) -> list[dict[str, Any]]:
    return await _episodes(request, seriesId)


@sonarr.get("/episode/{episode_id}", dependencies=_read)
async def get_episode(episode_id: int, request: Request) -> dict[str, Any]:
    from fetchbox.modules.media.models import Episode, Season

    c = _c(request)
    ref = await c.ref("episode", episode_id)
    if ref is None:
        raise NotFoundError("episode", str(episode_id))
    async with c.db.sessionmaker() as s:
        e = await s.get(Episode, ref)
        season = await s.get(Season, e.season_id) if e else None
    if e is None or season is None:
        raise NotFoundError("episode", str(episode_id))
    series_num = await c.num("series", season.title_id)
    for x in await _episodes(request, series_num):
        if x["id"] == episode_id:
            return x
    raise NotFoundError("episode", str(episode_id))


@sonarr.get("/episodefile", dependencies=_read)
async def list_episode_files(request: Request, seriesId: int) -> list[dict[str, Any]]:
    c = _c(request)
    t = await _title(request, "series", seriesId)
    folders = await c.folders()
    seasons = {e.id: s.number for e, s, _ in await c.episodes_of([t.id])}
    out, seen = [], set()
    for f, _, ep in await c.files_of([t.id]):
        if f.id in seen:
            continue
        seen.add(f.id)
        out.append(await c.file_json(f, folders, "seriesId", seriesId,
                                     season=seasons.get(ep or "")))  # fmt: skip
    return out


@sonarr.get("/episodefile/{file_id}", dependencies=_read)
async def get_episode_file(file_id: int, request: Request) -> dict[str, Any]:
    c = _c(request)
    ref = await c.ref("file", file_id)
    for t in await c.titles("series"):
        for f, _, ep in await c.files_of([t.id]):
            if f.id == ref:
                seasons = {e.id: s.number for e, s, _ in await c.episodes_of([t.id])}
                return await c.file_json(f, await c.folders(), "seriesId",
                                         await c.num("series", t.id),
                                         season=seasons.get(ep or ""))  # fmt: skip
    raise NotFoundError("episode file", str(file_id))


@sonarr.get("/calendar", dependencies=_read)
async def sonarr_calendar(
    request: Request, start: date | None = None, end: date | None = None,
    includeSeries: bool = False,
) -> list[dict[str, Any]]:  # fmt: skip
    c = _c(request)
    start = start or date.today()
    end = end or start + timedelta(days=7)
    folders, profiles = await c.folders(), await _profiles(request)
    out = []
    for t in await c.titles("series"):
        num = await c.num("series", t.id)
        files = {e: f for f, _, e in await c.files_of([t.id]) if e}
        series = None
        for e, s, w in await c.episodes_of([t.id]):
            if e.air_date is None or not (start <= e.air_date <= end):
                continue
            f = files.get(e.id)
            x = await c.episode_json(e, s, w, num, await c.num("file", f.id) if f else None)
            if includeSeries:
                series = series or await c.series_json(t, folders, profiles)
                x["series"] = series
            out.append(x)
    return sorted(out, key=lambda x: x["airDate"] or "")


@sonarr.post("/command", status_code=201, dependencies=_write)
async def sonarr_command(request: Request, body: JsonBody) -> dict[str, Any]:
    """SeriesSearch (seriesId), EpisodeSearch (episodeIds), MissingEpisodeSearch."""
    c = _c(request)
    name = str(body.get("name") or "")
    titles: list[str] = []
    wanted: list[str] = []
    if name == "SeriesSearch" and body.get("seriesId"):
        if ref := await c.ref("series", int(body["seriesId"])):
            titles.append(ref)
    elif name == "EpisodeSearch":
        from fetchbox.modules.media.models import WantedItem

        for n in body.get("episodeIds") or []:
            if ep := await c.ref("episode", int(n)):
                async with c.db.sessionmaker() as s:
                    w = (await s.execute(select(WantedItem.id).where(
                        WantedItem.episode_id == ep))).scalar()  # fmt: skip
                if w:
                    wanted.append(w)
    elif name == "MissingEpisodeSearch":
        titles = [t.id for t in await c.titles("series")]
    await _search(request, titles, wanted)
    return _command(name)


# ---- Radarr: movies, files, calendar, commands ------------------------------------------------


@radarr.get("/movie", dependencies=_read)
async def list_movies(request: Request, tmdbId: int | None = None) -> list[dict[str, Any]]:
    c = _c(request)
    folders, profiles = await c.folders(), await _profiles(request)
    titles = [t for t in await c.titles("movie") if tmdbId is None or t.tmdb_id == tmdbId]
    files: dict[str, list[Any]] = {}
    for f, tid, _ in await c.files_of([t.id for t in titles]):
        files.setdefault(tid, []).append(f)
    return [await c.movie_json(t, folders, profiles, files.get(t.id, [])) for t in titles]


@radarr.get("/movie/lookup", dependencies=_read)
async def lookup_movie(request: Request, term: str) -> list[dict[str, Any]]:
    return await _lookup(request, "movie", term)


@radarr.get("/movie/{movie_id}", dependencies=_read)
async def get_movie(movie_id: int, request: Request) -> dict[str, Any]:
    c = _c(request)
    t = await _title(request, "movie", movie_id)
    return await c.movie_json(t, await c.folders(), await _profiles(request))


@radarr.post("/movie", status_code=201, dependencies=_write)
async def add_movie(request: Request, body: JsonBody) -> dict[str, Any]:
    c = _c(request)
    t = await _add(request, "movie", body, request.state.principal)
    return await c.movie_json(t, await c.folders(), await _profiles(request))


@radarr.delete("/movie/{movie_id}", dependencies=_write)
async def delete_movie(movie_id: int, request: Request) -> dict[str, Any]:
    t = await _title(request, "movie", movie_id)
    await request.app.state.media.delete_title(t.id, if_match=None,
                                               actor=request.state.principal.actor())  # fmt: skip
    return {}


@radarr.get("/moviefile", dependencies=_read)
async def list_movie_files(request: Request, movieId: int) -> list[dict[str, Any]]:
    c = _c(request)
    t = await _title(request, "movie", movieId)
    folders = await c.folders()
    return [await c.file_json(f, folders, "movieId", movieId)
            for f, _, _ in await c.files_of([t.id])]  # fmt: skip


@radarr.get("/moviefile/{file_id}", dependencies=_read)
async def get_movie_file(file_id: int, request: Request) -> dict[str, Any]:
    c = _c(request)
    ref = await c.ref("file", file_id)
    for t in await c.titles("movie"):
        for f, _, _ in await c.files_of([t.id]):
            if f.id == ref:
                return await c.file_json(f, await c.folders(), "movieId",
                                         await c.num("movie", t.id))  # fmt: skip
    raise NotFoundError("movie file", str(file_id))


@radarr.get("/calendar", dependencies=_read)
async def radarr_calendar(
    request: Request, start: date | None = None, end: date | None = None
) -> list[dict[str, Any]]:
    c = _c(request)
    start = start or date.today()
    end = end or start + timedelta(days=30)
    folders, profiles = await c.folders(), await _profiles(request)
    out = []
    for t in await c.titles("movie"):
        meta = t.meta or {}
        days = [meta.get(k) for k in ("theatrical_date", "digital_date", "physical_date")]
        if any(d and start.isoformat() <= str(d)[:10] <= end.isoformat() for d in days):
            out.append(await c.movie_json(t, folders, profiles))
    return out


@radarr.post("/command", status_code=201, dependencies=_write)
async def radarr_command(request: Request, body: JsonBody) -> dict[str, Any]:
    """MoviesSearch (movieIds), MissingMoviesSearch."""
    c = _c(request)
    name = str(body.get("name") or "")
    titles: list[str] = []
    if name == "MoviesSearch":
        for n in body.get("movieIds") or []:
            if ref := await c.ref("movie", int(n)):
                titles.append(ref)
    elif name == "MissingMoviesSearch":
        titles = [t.id for t in await c.titles("movie")]
    await _search(request, titles, [])
    return _command(name)
