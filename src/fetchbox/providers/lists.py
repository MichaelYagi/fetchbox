"""Public lists followed like watchlists: a Letterboxd list or watchlist, a TMDB list or
collection. Each is read as (its id there, kind, title, year, ids):

- IMDb: not readable. Its pages answer apps with a bot check (HTTP 202, empty) that needs a
  browser running JavaScript; an IMDb address says so, and to follow it through TMDB or
  Trakt instead. (``_imdb`` stays for its CSV export, should IMDb open it again.)
- Letterboxd: the list's pages (each film's slug), then each film's page for its TMDB id
  (``data-tmdb-id``; Letterboxd is films only). Pages are read until one has no films.
- TMDB: ``/list/{id}`` and ``/collection/{id}`` through the TMDB key (``tmdb_get``).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html import unescape
from typing import Any, Literal

import httpx

TIMEOUT = httpx.Timeout(25.0, connect=10.0)
AGENT = "Mozilla/5.0 (compatible; Fetchbox)"
MAX_PAGES = 40

ListKind = Literal["imdb", "letterboxd", "tmdb_list", "tmdb_collection"]


class ListError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ListItem:
    key: str  # its id on the list's site (tt1160419, a Letterboxd slug, tmdb:movie:603)
    kind: Literal["movie", "series"] | None  # None: not said (IMDb's page)
    title: str
    year: int | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None


@dataclass(frozen=True)
class ListRef:
    kind: ListKind
    ref: str  # ls123456789; user/list/slug or user/watchlist; a TMDB id
    url: str
    name: str


def parse_url(url: str) -> ListRef:
    """What list a pasted address is (refused with a hint when it's none of these)."""
    u = url.strip()
    if "imdb.com/" in u:
        raise ListError("IMDb blocks apps from reading its lists: import it into a TMDB list "
                        "(or Trakt) and follow that instead")  # fmt: skip
    if m := re.search(r"letterboxd\.com/([^/]+)/(watchlist|list/[^/?#]+)", u):
        ref = f"{m.group(1)}/{m.group(2)}"
        name = (f"{m.group(1)}'s Letterboxd watchlist" if m.group(2) == "watchlist"
                else f"Letterboxd: {m.group(2).split('/', 1)[1].replace('-', ' ')}")  # fmt: skip
        return ListRef("letterboxd", ref, f"https://letterboxd.com/{ref}/", name)
    if m := re.search(r"themoviedb\.org/list/(\d+)", u):
        return ListRef("tmdb_list", m.group(1), f"https://www.themoviedb.org/list/{m.group(1)}",
                       f"TMDB list {m.group(1)}")  # fmt: skip
    if m := re.search(r"themoviedb\.org/collection/(\d+)", u):
        return ListRef("tmdb_collection", m.group(1),
                       f"https://www.themoviedb.org/collection/{m.group(1)}",
                       f"TMDB collection {m.group(1)}")  # fmt: skip
    raise ListError("Paste a Letterboxd list or watchlist (letterboxd.com/you/list/…), or a "
                    "TMDB list or collection (themoviedb.org/list/…)")  # fmt: skip


class Lists:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(timeout=TIMEOUT, transport=transport,
                                       follow_redirects=True,
                                       headers={"User-Agent": AGENT})  # fmt: skip

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _text(self, url: str) -> str:
        try:
            r = await self._http.get(url)
        except httpx.HTTPError as exc:
            raise ListError(f"couldn't reach {url}: {type(exc).__name__}") from None
        if r.status_code == 404:
            raise ListError("not found: is the list public?")
        if r.status_code >= 400:
            raise ListError(f"{httpx.URL(url).host} answered HTTP {r.status_code}")
        return r.text

    async def check(
        self, ref: ListRef, tmdb_get: Callable[[str], Awaitable[dict[str, Any]]] | None = None
    ) -> str | None:
        """That the list is there (its first page), and its name: quick, before it's
        followed (a big Letterboxd list's films are looked up afterwards)."""
        if ref.kind == "letterboxd":
            html = await self._text(f"{ref.url}page/1/")
            if not re.search(r'data-(?:film-slug|target-link)="', html):
                raise ListError("Letterboxd shows no films on this list (is it public?)")
            m = re.search(r'<meta property="og:title" content="([^"]+)"', html)
            return unescape(m.group(1)).strip() if m else None
        name, _ = await self.read(ref, tmdb_get)
        return name

    async def read(
        self, ref: ListRef, tmdb_get: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        known: dict[str, int] | None = None,
    ) -> tuple[str | None, list[ListItem]]:  # fmt: skip
        """(its name, when the site says, and its titles). ``known``: Letterboxd slugs whose
        TMDB ids were looked up before (not asked again)."""
        if ref.kind == "imdb":
            return await self._imdb(ref)  # (not offered: see the module's note)
        if ref.kind == "letterboxd":
            return await self._letterboxd(ref, known or {})
        if tmdb_get is None:
            raise ListError("TMDB lists and collections need a TMDB key (Settings > Sources)")
        return await self._tmdb(ref, tmdb_get)

    # ---- IMDb --------------------------------------------------------------------------------

    async def _imdb(self, ref: ListRef) -> tuple[str | None, list[ListItem]]:
        try:
            text = await self._text(f"https://www.imdb.com/list/{ref.ref}/export")
            rows = list(csv.DictReader(io.StringIO(text)))
            if rows and "Const" in rows[0]:
                return None, [it for r in rows if (it := _imdb_row(r))]
        except ListError:
            pass
        page = await self._text(ref.url)
        name = m.group(1).strip() if (m := re.search(r"<title>([^<]+?)(?: - IMDb)?</title>",
                                                     page)) else None  # fmt: skip
        seen: list[str] = []
        for tt in re.findall(r"/title/(tt\d{7,9})/", page):
            if tt not in seen:
                seen.append(tt)
        if not seen:
            raise ListError("IMDb didn't show this list (is it public?)")
        return name, [ListItem(key=tt, kind=None, title=tt, imdb_id=tt) for tt in seen]

    # ---- Letterboxd --------------------------------------------------------------------------

    async def _letterboxd(
        self, ref: ListRef, known: dict[str, int]
    ) -> tuple[str | None, list[ListItem]]:
        slugs: list[str] = []
        name = None
        for page in range(1, MAX_PAGES + 1):
            html = await self._text(f"{ref.url}page/{page}/")
            if page == 1 and (m := re.search(r'<meta property="og:title" content="([^"]+)"',
                                              html)):  # fmt: skip
                name = unescape(m.group(1)).strip()
            found = [s for s in dict.fromkeys(re.findall(r'data-film-slug="([^"]+)"', html)
                     + re.findall(r'data-target-link="/film/([^/"]+)/"', html))]  # fmt: skip
            new = [s for s in found if s not in slugs]
            if not new:
                break
            slugs += new
        out = []
        for slug in slugs:
            tmdb = known.get(slug)
            if tmdb is None:
                film = await self._text(f"https://letterboxd.com/film/{slug}/")
                m = re.search(r'data-tmdb-id="(\d+)"', film)
                tmdb = int(m.group(1)) if m else None
            out.append(ListItem(key=slug, kind="movie", title=slug.replace("-", " "),
                                tmdb_id=tmdb))  # fmt: skip
        return name, out

    # ---- TMDB --------------------------------------------------------------------------------

    async def _tmdb(
        self, ref: ListRef, tmdb_get: Callable[[str], Awaitable[dict[str, Any]]]
    ) -> tuple[str | None, list[ListItem]]:
        path = f"/collection/{ref.ref}" if ref.kind == "tmdb_collection" else f"/list/{ref.ref}"
        try:
            d = await tmdb_get(path)
        except Exception as exc:  # (TMDB's own errors: not found, refused key)
            msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            raise ListError(f"TMDB: {msg}") from None
        if ref.kind == "tmdb_collection":
            rows = [{**p, "media_type": "movie"} for p in d.get("parts") or []]
        else:
            rows = d.get("items") or []
        out = []
        for r in rows:
            kind = {"movie": "movie", "tv": "series"}.get(str(r.get("media_type")))
            if kind is None or not r.get("id"):
                continue
            date = str(r.get("release_date") or r.get("first_air_date") or "")
            out.append(ListItem(key=f"tmdb:{kind}:{r['id']}", kind=kind,  # type: ignore[arg-type]
                                title=str(r.get("title") or r.get("name") or ""),
                                year=int(date[:4]) if date[:4].isdigit() else None,
                                tmdb_id=int(r["id"])))  # fmt: skip
        return d.get("name"), out


def _imdb_row(r: dict[str, str]) -> ListItem | None:
    tt = (r.get("Const") or "").strip()
    if not tt.startswith("tt"):
        return None
    kind = {"movie": "movie", "tvSeries": "series", "tvMiniSeries": "series",
            "tvMovie": "movie"}.get((r.get("Title Type") or "").strip())  # fmt: skip
    year = (r.get("Year") or "").strip()
    return ListItem(key=tt, kind=kind, title=(r.get("Title") or tt).strip(),  # type: ignore[arg-type]
                    year=int(year) if year.isdigit() else None, imdb_id=tt)  # fmt: skip
