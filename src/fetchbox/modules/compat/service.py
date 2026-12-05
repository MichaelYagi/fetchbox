"""Fetchbox's titles, episodes and files as Sonarr's and Radarr's v3 APIs describe theirs.

Only what tools ask for: Bazarr reads series, episodes, episode files, movies and movie
files (paths, quality, scene names); phone apps (nzb360, LunaSea) also read the calendar,
queue and history, look titles up, add them and start searches. Ids are numbers there, so
each Fetchbox id gets a number (``compat_id``) that never changes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy import select

from fetchbox.core.db import Database
from fetchbox.modules.compat.models import CompatId
from fetchbox.modules.library.models import MediaFile, MediaFileItem
from fetchbox.modules.media.models import Episode, Season, Title, WantedItem
from fetchbox.modules.media.service import poster_of
from fetchbox.modules.storage.models import Destination


def _iso(d: date | datetime | None) -> str | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return datetime.combine(d, time(0, 0), tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(name: str, year: int | None) -> str:
    import re

    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{base}-{year}" if year else base


def _quality(f: MediaFile) -> dict[str, Any]:
    q = f.quality or {}
    name = str(q.get("name") or "Unknown")
    res = q.get("resolution") or 0
    return {"quality": {"id": 0, "name": name, "source": q.get("source") or "unknown",
                        "resolution": int(res) if str(res).isdigit() else 0},
            "revision": {"version": int(q.get("revision") or 1), "real": 0,
                         "isRepack": False}}  # fmt: skip


class Compat:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---- numbers ---------------------------------------------------------------------------

    async def num(self, kind: str, ref: str) -> int:
        async with self.db.sessionmaker() as s:
            got = (
                await s.execute(
                    select(CompatId.id).where(CompatId.kind == kind, CompatId.ref == ref)
                )
            ).scalar()
            if got is not None:
                return int(got)
            row = CompatId(kind=kind, ref=ref)
            s.add(row)
            await s.commit()
            return int(row.id)

    async def nums(self, kind: str, refs: list[str]) -> dict[str, int]:
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(CompatId.ref, CompatId.id).where(
                        CompatId.kind == kind, CompatId.ref.in_(refs)
                    )
                )
            ).all()
        out = {r: int(i) for r, i in rows}
        for ref in refs:
            if ref not in out:
                out[ref] = await self.num(kind, ref)
        return out

    async def ref(self, kind: str, num: int) -> str | None:
        async with self.db.sessionmaker() as s:
            row = await s.get(CompatId, num)
        return row.ref if row is not None and row.kind == kind else None

    # ---- what's there ----------------------------------------------------------------------

    async def titles(self, kind: str) -> list[Title]:
        async with self.db.sessionmaker() as s:
            q = select(Title).where(Title.kind == kind).order_by(Title.sort_name)
            return list((await s.execute(q)).scalars())

    async def folders(self) -> dict[str, Destination]:
        async with self.db.sessionmaker() as s:
            return {d.id: d for d in (await s.execute(select(Destination))).scalars()}

    def title_path(self, t: Title, folders: dict[str, Destination], kind: str) -> str:
        dest = folders.get(t.destination_id or "") or next(
            (d for d in folders.values() if d.media_kind == kind and d.is_default), None
        )
        base = dest.path if dest else ""
        name = t.folder or (f"{t.name} ({t.year})" if t.year else t.name)
        return str(Path(base) / name) if base else name

    async def files_of(self, title_ids: list[str]) -> list[tuple[MediaFile, str, str | None]]:
        """(file, its title id, its episode id) for these titles' files."""
        if not title_ids:
            return []
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(MediaFile, WantedItem.title_id, WantedItem.episode_id)
                    .join(MediaFileItem, MediaFileItem.media_file_id == MediaFile.id)
                    .join(WantedItem, WantedItem.id == MediaFileItem.wanted_item_id)
                    .where(WantedItem.title_id.in_(title_ids))
                )
            ).all()
        return [(f, t, e) for f, t, e in rows]

    async def episodes_of(
        self, title_ids: list[str]
    ) -> list[tuple[Episode, Season, WantedItem | None]]:
        if not title_ids:
            return []
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(Episode, Season, WantedItem)
                    .join(Season, Season.id == Episode.season_id)
                    .outerjoin(WantedItem, WantedItem.episode_id == Episode.id)
                    .where(Season.title_id.in_(title_ids))
                    .order_by(Season.number, Episode.number)
                )
            ).all()
        return [(e, s_, w) for e, s_, w in rows]

    # ---- as Sonarr says them ---------------------------------------------------------------

    def _images(self, t: Title) -> list[dict[str, Any]]:
        poster = poster_of(t.meta)
        return [{"coverType": "poster", "url": poster, "remoteUrl": poster}] if poster else []

    async def file_json(
        self, f: MediaFile, folders: dict[str, Destination], owner_key: str, owner_num: int,
        season: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        dest = folders.get(f.destination_id or "")
        path = str(Path(dest.path) / f.relative_path) if dest else f.relative_path
        out = {
            "id": await self.num("file", f.id), owner_key: owner_num,
            "relativePath": f.relative_path, "path": path, "size": f.size,
            "dateAdded": _iso(f.imported_at), "sceneName": f.original_name,
            "releaseGroup": f.release_group, "quality": _quality(f),
            "mediaInfo": f.mediainfo or {}, "languages": [{"id": 1, "name": "English"}],
            "qualityCutoffNotMet": False,
        }  # fmt: skip
        if season is not None:
            out["seasonNumber"] = season
        return out

    async def series_json(
        self, t: Title, folders: dict[str, Destination], profiles: dict[str, int],
    ) -> dict[str, Any]:  # fmt: skip
        eps = await self.episodes_of([t.id])
        files = await self.files_of([t.id])
        by_ep: dict[str, MediaFile] = {e: f for f, _, e in files if e}
        seasons: dict[int, dict[str, Any]] = {}
        today = date.today()
        for e, s, w in eps:
            st = seasons.setdefault(s.number, {"seasonNumber": s.number, "monitored": s.monitored,
                                               "statistics": {"episodeFileCount": 0,
                                                              "episodeCount": 0,
                                                              "totalEpisodeCount": 0,
                                                              "sizeOnDisk": 0}})  # fmt: skip
            stats = st["statistics"]
            stats["totalEpisodeCount"] += 1
            if (w and w.monitored) and (e.air_date is None or e.air_date <= today):
                stats["episodeCount"] += 1
            if (f := by_ep.get(e.id)) is not None:
                stats["episodeFileCount"] += 1
                stats["sizeOnDisk"] += f.size
        for st in seasons.values():
            x = st["statistics"]
            x["percentOfEpisodes"] = (100.0 * x["episodeFileCount"] / x["episodeCount"]
                                      if x["episodeCount"] else 0.0)  # fmt: skip
        total = {k: sum(s["statistics"][k] for s in seasons.values())
                 for k in ("episodeFileCount", "episodeCount", "totalEpisodeCount",
                           "sizeOnDisk")}  # fmt: skip
        total["seasonCount"] = len([n for n in seasons if n > 0])
        total["percentOfEpisodes"] = (100.0 * total["episodeFileCount"] / total["episodeCount"]
                                      if total["episodeCount"] else 0.0)  # fmt: skip
        meta = t.meta or {}
        return {
            "id": await self.num("series", t.id), "title": t.name, "sortTitle": t.sort_name,
            "status": "ended" if meta.get("ended") or t.status in ("Ended", "Canceled")
            else "continuing",
            "overview": meta.get("overview") or "", "network": meta.get("network"),
            "images": self._images(t), "seasons": sorted(seasons.values(),
                                                         key=lambda s: s["seasonNumber"]),
            "year": t.year or 0, "path": self.title_path(t, folders, "series"),
            "qualityProfileId": profiles.get(t.profile_id, 1), "languageProfileId": 1,
            "seasonFolder": True, "monitored": t.monitor_mode != "none",
            "tvdbId": t.tvdb_id or 0, "imdbId": t.imdb_id, "tmdbId": t.tmdb_id or 0,
            "titleSlug": _slug(t.name, t.year), "added": _iso(t.added_at), "tags": [],
            "seriesType": "standard", "useSceneNumbering": False,
            "statistics": total, "genres": meta.get("genres") or [],
        }  # fmt: skip

    async def episode_json(
        self, e: Episode, s: Season, w: WantedItem | None, series_num: int,
        file_num: int | None,
    ) -> dict[str, Any]:  # fmt: skip
        return {
            "id": await self.num("episode", e.id), "seriesId": series_num,
            "episodeFileId": file_num or 0, "seasonNumber": s.number, "episodeNumber": e.number,
            "absoluteEpisodeNumber": e.absolute_number, "title": e.name or f"Episode {e.number}",
            "airDate": e.air_date.isoformat() if e.air_date else None,
            "airDateUtc": _iso(e.air_date), "hasFile": bool(file_num),
            "monitored": bool(w and w.monitored), "unverifiedSceneNumbering": False,
        }  # fmt: skip

    # ---- as Radarr says them ---------------------------------------------------------------

    async def movie_json(
        self, t: Title, folders: dict[str, Destination], profiles: dict[str, int],
        files: list[MediaFile] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        num = await self.num("movie", t.id)
        if files is None:
            files = [f for f, _, _ in await self.files_of([t.id])]
        f = files[0] if files else None
        meta = t.meta or {}
        today = date.today()
        cinemas = meta.get("theatrical_date")
        status = "released"
        if cinemas and str(cinemas) > today.isoformat():
            status = "announced"
        out = {
            "id": num, "title": t.name, "sortTitle": t.sort_name, "year": t.year or 0,
            "status": status, "overview": meta.get("overview") or "",
            "images": self._images(t), "path": self.title_path(t, folders, "movie"),
            "hasFile": f is not None, "monitored": t.monitor_mode != "none",
            "qualityProfileId": profiles.get(t.profile_id, 1), "tmdbId": t.tmdb_id or 0,
            "imdbId": t.imdb_id, "titleSlug": str(t.tmdb_id or _slug(t.name, t.year)),
            "added": _iso(t.added_at), "inCinemas": _iso_str(cinemas),
            "digitalRelease": _iso_str(meta.get("digital_date")),
            "physicalRelease": _iso_str(meta.get("physical_date")),
            "sizeOnDisk": sum(x.size for x in files), "tags": [],
            "isAvailable": status == "released",
            "minimumAvailability": t.minimum_availability, "genres": meta.get("genres") or [],
            "runtime": meta.get("runtime") or 0,
        }  # fmt: skip
        if f is not None:
            out["movieFile"] = await self.file_json(f, folders, "movieId", num)
        return out


def _iso_str(v: Any) -> str | None:
    if not v:
        return None
    try:
        return _iso(date.fromisoformat(str(v)[:10]))
    except ValueError:
        return None
