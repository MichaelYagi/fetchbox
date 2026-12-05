"""Deezer's public search: songs, albums and artists ranked by how popular they are, with
covers and artist photos. No key; only the words searched for are sent.

MusicBrainz (what Fetchbox files music by) doesn't rank by popularity: "Song 2" there
lists compilations and an artist called Song 2 before Blur. So searching is Deezer's, and
a pick is then found on MusicBrainz (a song by its ISRC, the recording's code).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

API = "https://api.deezer.com"
TIMEOUT = httpx.Timeout(15.0, connect=8.0)


class DeezerError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Song:
    title: str  # without its version ("2012 Remaster")
    artist: str
    album: str
    isrc: str | None
    cover: str | None
    seconds: int | None


@dataclass(frozen=True)
class Record:
    title: str
    artist: str
    kind: str  # album, ep, single, compile
    tracks: int | None
    cover: str | None


@dataclass(frozen=True)
class Artist:
    name: str
    picture: str | None
    fans: int | None


_VERSION = re.compile(
    r"\s*[\(\[][^)\]]*(remaster|deluxe|edition|expanded|anniversary|bonus)[^)\]]*[\)\]]",
    re.I,
)


def plain(title: str) -> str:
    """A title without "(2012 Remaster)", "[Deluxe Edition]" and the like."""
    return _VERSION.sub("", title).strip() or title


def _key(*parts: str) -> str:
    return "|".join(re.sub(r"[^a-z0-9]+", "", p.casefold()) for p in parts)


def _picture(d: dict[str, Any], field: str) -> str | None:
    url = d.get(field)
    # Deezer's stand-in for "no picture": an image path with no id in it (".../artist//250x250",
    # ".../artist//1000x1000-...")
    ok = isinstance(url, str) and url.startswith("https://") and "//" not in url[8:]
    return url if ok else None


class Deezer:
    # tests: a fake Deezer for every client, so none reaches the internet
    default_transport: ClassVar[httpx.AsyncBaseTransport | None] = None

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(
            base_url=API, timeout=TIMEOUT, transport=transport or self.default_transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _search(self, what: str, query: str, limit: int) -> list[dict[str, Any]]:
        return await self._list(f"/search/{what}", {"q": query, "limit": limit})

    async def _list(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            r = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise DeezerError(f"Deezer unreachable: {type(exc).__name__}") from None
        if r.status_code >= 400:
            raise DeezerError(f"Deezer returned HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            raise DeezerError("Deezer sent something unexpected") from None
        if isinstance(body, dict) and body.get("error"):
            raise DeezerError(f"Deezer: {(body['error'] or {}).get('message') or 'error'}")
        rows = body.get("data") if isinstance(body, dict) else None
        return [x for x in rows or [] if isinstance(x, dict)]

    async def search(
        self, query: str, *, songs: int = 8, records: int = 8, artists: int = 6
    ) -> tuple[list[Song], list[Record], list[Artist]]:
        """Songs, albums (and singles, EPs) and artists for ``query``, most popular first;
        one of each (a remaster, a deluxe edition: the same song or album) kept."""
        t, a, r = await asyncio.gather(
            self._search("track", query, songs * 3),
            self._search("album", query, records * 2),
            self._search("artist", query, artists),
        )
        out_songs: list[Song] = []
        seen: set[str] = set()
        for x in t:
            artist = str((x.get("artist") or {}).get("name") or "")
            title = plain(str(x.get("title_short") or x.get("title") or ""))
            version = str(x.get("title_version") or "")
            if not artist or not title or re.search(r"live|karaoke|instrumental", version, re.I):
                continue  # (a live take, a karaoke one: not the song as released)
            k = _key(artist, title)
            if k in seen:
                continue
            seen.add(k)
            album = x.get("album") or {}
            out_songs.append(Song(
                title=title, artist=artist, album=plain(str(album.get("title") or "")),
                isrc=x.get("isrc") or None, cover=_picture(album, "cover_medium"),
                seconds=int(x["duration"]) if x.get("duration") else None,
            ))  # fmt: skip
            if len(out_songs) >= songs:
                break
        out_records: list[Record] = []
        seen = set()
        for x in a:
            artist = str((x.get("artist") or {}).get("name") or "")
            title = plain(str(x.get("title") or ""))
            k = _key(artist, title)
            if not artist or not title or k in seen:
                continue
            seen.add(k)
            out_records.append(Record(title=title, artist=artist,
                                      kind=str(x.get("record_type") or "album"),
                                      tracks=x.get("nb_tracks"),
                                      cover=_picture(x, "cover_medium")))  # fmt: skip
            if len(out_records) >= records:
                break
        out_artists = [Artist(name=str(x.get("name") or ""), picture=_picture(x, "picture_medium"),
                              fans=x.get("nb_fan")) for x in r if x.get("name")]  # fmt: skip
        return out_songs, out_records, out_artists

    async def artist_pictures(self, names: list[str]) -> dict[str, str]:
        """A photo for each artist name (the best match Deezer has of that exact name)."""

        async def one(name: str) -> tuple[str, str | None]:
            try:
                rows = await self._search("artist", name, 3)
            except DeezerError:
                return name, None
            want = _key(name)
            return name, next((_picture(x, "picture_medium") for x in rows
                               if _key(str(x.get("name") or "")) == want), None)  # fmt: skip

        got = await asyncio.gather(*(one(n) for n in dict.fromkeys(names)))
        return {n: p for n, p in got if p}

    async def artist_photo(self, name: str, albums: list[str]) -> str | None:
        """The artist's photo: of a Deezer artist of exactly that name who has one of
        ``albums`` (MusicBrainz's titles of theirs), so a namesake's isn't taken; else None."""
        want = _key(name)
        titles = {_key(plain(a)) for a in albums if a}
        try:
            rows = await self._search("artist", name, 5)
        except DeezerError:
            return None
        for x in rows:
            if _key(str(x.get("name") or "")) != want or not x.get("id"):
                continue
            try:
                theirs = await self._list(f"/artist/{int(x['id'])}/albums", {"limit": 100})
            except (DeezerError, ValueError):
                continue
            if any(_key(plain(str(a.get("title") or ""))) in titles for a in theirs):
                return _picture(x, "picture_xl") or _picture(x, "picture_big")
        return None
