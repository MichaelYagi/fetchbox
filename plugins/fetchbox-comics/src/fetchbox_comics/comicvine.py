"""ComicVine's API (comicvine.gamespot.com/api): series ("volumes") and their issues.

Plain plugin code, except for one piece of Fetchbox: `ctx.http`, the HTTP client every
plugin is given (Fetchbox's timeouts, retries for GETs, a User-Agent naming the plugin,
and per-host rate limits), passed in from Comics' methods.
"""

from __future__ import annotations

import re
from datetime import date
from html import unescape
from typing import Any

API = "https://comicvine.gamespot.com/api"
HOST = "comicvine.gamespot.com"
PAGE = 100
VOLUME = "4050"  # ComicVine's resource prefix for volumes: a series' ref is "4050-49901"


class ComicVineError(Exception):
    pass


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _plain(html: Any, limit: int = 600) -> str:
    """ComicVine's summary (HTML) as plain text: its first paragraphs, at most ``limit``
    characters, cut at a word; not its tables (the list of covers and their creators) or
    their headings; nothing when it says nothing (".")."""
    html = re.sub(r"<(table|figure)\b.*?</\1>", "", str(html or ""), flags=re.I | re.S)
    html = re.sub(r"<h\d[^>]*>[^<]*(list of covers|covers? and (their )?creators)[^<]*</h\d>",
                  "", html, flags=re.I)  # fmt: skip
    text = re.sub(r"<(br|/p|/h\d|/li)[^>]*>", "\n", html, flags=re.I)
    text = unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()
    if not re.search(r"\w{2}", text):
        return ""
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def _year(v: Any) -> int | None:
    try:
        return int(str(v)[:4]) if v else None
    except ValueError:
        return None


class ComicVine:
    def __init__(self, ctx: Any, api_key: str) -> None:
        self.ctx = ctx
        self.api_key = api_key
        # Fetchbox: declared once, kept by every ctx.http request to the host: no sleeping
        # between requests here. ComicVine allows each app about one request a second.
        ctx.http.limit(HOST, per_second=1)

    async def _get(self, path: str, **params: Any) -> Any:
        """One request; ComicVine's own error codes become messages people can act on
        (Fetchbox shows them in the Test button's result and in Health)."""
        # Fetchbox: ctx.http.get retries a failed connection or a 429/5xx answer by itself
        r = await self.ctx.http.get(
            f"{API}{path}", params={"api_key": self.api_key, "format": "json", **params}
        )
        if r.status_code in (401, 403):
            raise ComicVineError("ComicVine refused the API key")
        r.raise_for_status()
        body = r.json()
        code = body.get("status_code")
        if code == 100:
            raise ComicVineError("ComicVine refused the API key")
        if code == 107:
            raise ComicVineError("ComicVine's rate limit: try again in an hour")
        if code != 1:
            raise ComicVineError(f"ComicVine: {body.get('error') or code}")
        return body

    async def check(self) -> str:
        """For the settings' Test button: the cheapest request that needs the key."""
        await self._get("/types/")
        return "The ComicVine key works"

    async def search(self, text: str) -> list[dict[str, Any]]:
        """Series ("volumes") by name, only the fields the Add page shows."""
        body = await self._get(
            "/search/", query=text, resources="volume", limit=20,
            field_list="id,name,start_year,image,deck,description,count_of_issues,publisher",
        )  # fmt: skip
        return [r for r in body.get("results") or [] if isinstance(r.get("id"), int)]

    async def volume(self, ref: str) -> dict[str, Any]:
        """One series by its ref ("4050-49901")."""
        body = await self._get(
            f"/volume/{ref}/",
            field_list="id,name,start_year,deck,description,image,publisher,people,count_of_issues",
        )
        return dict(body.get("results") or {})

    async def new_issues(self, since: date, until: date) -> list[dict[str, Any]]:
        """Issues on sale between the two dates, newest first (with their series)."""
        body = await self._get(
            "/issues/", filter=f"store_date:{since.isoformat()}|{until.isoformat()}",
            sort="store_date:desc", limit=PAGE,
            field_list="id,issue_number,name,store_date,image,deck,description,volume",
        )  # fmt: skip
        return [r for r in body.get("results") or [] if (r.get("volume") or {}).get("id")]

    async def covers(self, volume_id: int, count: int = 20) -> list[dict[str, Any]]:
        """A series' newest issues' covers (one request): the Add dialog's slides."""
        body = await self._get(
            "/issues/", filter=f"volume:{volume_id}", sort="cover_date:desc", limit=count,
            offset=0, field_list="id,issue_number,image",
        )  # fmt: skip
        return [r for r in body.get("results") or [] if (r.get("image") or {}).get("medium_url")]

    async def publishers(self, volume_ids: list[int]) -> dict[int, str]:
        """Series' publishers, by series id: one request for up to 100 of them."""
        if not volume_ids:
            return {}
        body = await self._get(
            "/volumes/", filter="id:" + "|".join(str(i) for i in volume_ids[:PAGE]),
            limit=PAGE, field_list="id,publisher",
        )  # fmt: skip
        return {
            int(r["id"]): str((r.get("publisher") or {}).get("name") or "")
            for r in body.get("results") or []
            if isinstance(r.get("id"), int)
        }

    async def issues(self, volume_id: int) -> list[dict[str, Any]]:
        """Every issue of a series, a page (100) at a time; a long run is several requests,
        kept to the rate limit by ctx.http."""
        out: list[dict[str, Any]] = []
        while True:
            body = await self._get(
                "/issues/", filter=f"volume:{volume_id}", limit=PAGE, offset=len(out),
                field_list="id,issue_number,name,cover_date,store_date,deck,description,image",
            )  # fmt: skip
            page = body.get("results") or []
            out += page
            if not page or len(out) >= int(body.get("number_of_total_results") or 0):
                return out
