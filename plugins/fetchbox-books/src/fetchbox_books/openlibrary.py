"""Open Library (openlibrary.org): books ("works") found by title or author, and each one's
description, cover, first publication year and author. No key: Open Library is free and
asks only that you name your app (Fetchbox's HTTP client does) and go easy on it."""

from __future__ import annotations

from typing import Any

API = "https://openlibrary.org"
HOST = "openlibrary.org"
COVERS = "https://covers.openlibrary.org/b/id/{}-M.jpg"


class OpenLibraryError(Exception):
    pass


def _year(v: Any) -> int | None:
    import re

    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(v or ""))
    return int(m.group(1)) if m else None


class OpenLibrary:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        ctx.http.limit(HOST, per_second=2)  # (kept by every request: no sleeping here)

    async def _get(self, path: str, **params: Any) -> Any:
        r = await self.ctx.http.get(f"{API}{path}", params=params or None)
        if r.status_code == 404:
            raise OpenLibraryError("Open Library doesn't have that book")
        r.raise_for_status()
        return r.json()

    async def search(self, text: str) -> list[dict[str, Any]]:
        fields = ("key,title,author_name,first_publish_year,cover_i,edition_count,"
                  "number_of_pages_median,first_sentence")  # fmt: skip
        d = await self._get("/search.json", q=text, limit=20, fields=fields)
        return [x for x in d.get("docs") or [] if x.get("key", "").startswith("/works/")]

    async def trending(self, period: str) -> list[dict[str, Any]]:
        """Open Library's trending works (``daily``, ``weekly``), as search results are."""
        d = await self._get(f"/trending/{period}.json", limit=40)
        return [x for x in d.get("works") or [] if str(x.get("key", "")).startswith("/works/")]

    async def work(self, ref: str) -> dict[str, Any]:
        """A work and its first author's name."""
        w = await self._get(f"/works/{ref}.json")
        author = None
        for a in w.get("authors") or []:
            key = ((a or {}).get("author") or {}).get("key")
            if key:
                try:
                    author = (await self._get(f"{key}.json")).get("name")
                except Exception:
                    author = None
                break
        w["_author"] = author
        return w

    async def check(self) -> str:
        await self.search("dune")
        return "Open Library works"
