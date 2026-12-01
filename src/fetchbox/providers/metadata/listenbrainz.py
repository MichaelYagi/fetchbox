"""ListenBrainz: the albums most listened to across its users this week (its sitewide
statistics, free, no key). Each with its MusicBrainz ids, so Add can take it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

API = "https://api.listenbrainz.org"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


class ListenBrainzError(Exception):
    pass


@dataclass(frozen=True)
class TopAlbum:
    album_mbid: str
    album: str
    artist_mbid: str
    artist: str
    listens: int


class ListenBrainz:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        from fetchbox.providers.metadata.musicbrainz import user_agent

        self._http = httpx.AsyncClient(
            base_url=API, timeout=TIMEOUT, transport=transport,
            headers={"User-Agent": user_agent()},
        )  # fmt: skip

    async def aclose(self) -> None:
        await self._http.aclose()

    async def top_albums(self, range_: str = "week", count: int = 40) -> list[TopAlbum]:
        try:
            r = await self._http.get(
                "/1/stats/sitewide/release-groups", params={"range": range_, "count": count}
            )
        except httpx.HTTPError as exc:
            raise ListenBrainzError(f"ListenBrainz unreachable: {type(exc).__name__}") from None
        if r.status_code == 204:  # not computed yet
            return []
        if r.status_code >= 400:
            raise ListenBrainzError(f"ListenBrainz returned HTTP {r.status_code}")
        try:
            rows: list[dict[str, Any]] = (r.json().get("payload") or {}).get("release_groups") or []
        except ValueError:
            raise ListenBrainzError("ListenBrainz sent something unexpected") from None
        out = []
        seen: set[tuple[str, str]] = set()
        for g in rows:
            artists = g.get("artist_mbids") or []
            if not g.get("release_group_mbid") or not artists:
                continue  # without MusicBrainz ids Add couldn't take it
            same = (artists[0], (g.get("release_group_name") or "").casefold().strip())
            if same in seen:
                continue  # one album under two MusicBrainz entries: listed once
            seen.add(same)
            out.append(TopAlbum(g["release_group_mbid"], g.get("release_group_name") or "?",
                                artists[0], g.get("artist_name") or "?",
                                int(g.get("listen_count") or 0)))  # fmt: skip
        return out
