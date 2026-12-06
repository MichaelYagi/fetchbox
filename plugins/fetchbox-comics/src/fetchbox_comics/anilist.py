"""AniList's API (graphql.anilist.co): manga, for the series ComicVine doesn't have.

ComicVine lists few manga, and those under their English names; release names often give
a manga's Japanese or romanised name ("黒猫と魔女の教室", "Kuroneko to Majo no Kyoushitsu").
AniList knows every name of each, with its cover and description. No key: AniList is free
(about 90 requests a minute). Its volumes are a manga's "issues" here (v01 is #1), as
ComicVine lists them; AniList counts them once a manga has finished.
"""

from __future__ import annotations

import re
from html import unescape
from typing import Any

API = "https://graphql.anilist.co"
HOST = "graphql.anilist.co"
PREFIX = "anilist"  # a series' ref: "anilist-123456"

FIELDS = """id title { romaji english native } synonyms startDate { year } volumes status
format countryOfOrigin description(asHtml: false) coverImage { large }
staff(perPage: 4, sort: RELEVANCE) { edges { role node { name { full } } } }"""
SEARCH = f"""query ($s: String) {{ Page(perPage: 10) {{
  media(search: $s, type: MANGA, sort: SEARCH_MATCH) {{ {FIELDS} }} }} }}"""
ONE = f"""query ($id: Int) {{ Media(id: $id, type: MANGA) {{ {FIELDS} }} }}"""
FORMATS = {"MANGA": "Manga", "ONE_SHOT": "One-shot", "NOVEL": "Light novel"}


class AniListError(Exception):
    pass


def is_ref(ref: str) -> bool:
    return ref.startswith(f"{PREFIX}-")


def name(m: dict[str, Any]) -> str:
    """Its English name, else its romanised one, else its own."""
    t = m.get("title") or {}
    return str(t.get("english") or t.get("romaji") or t.get("native") or "")


def aliases(m: dict[str, Any]) -> list[str]:
    """Its other names: romanised, original-language, and the others it goes by."""
    t = m.get("title") or {}
    out: list[str] = []
    for n in [t.get("romaji"), t.get("native"), t.get("english"), *(m.get("synonyms") or [])]:
        if n and n != name(m) and n not in out:
            out.append(str(n))
    return out[:12]


def about(m: dict[str, Any], limit: int) -> str:
    text = re.sub(r"<br\s*/?>", "\n", str(m.get("description") or ""), flags=re.I)
    text = unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"\(Source:[^)]*\)\s*$", "", text.strip()).strip()
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def creators(m: dict[str, Any]) -> str:
    """Who made it: its story and art people."""
    people = []
    for e in ((m.get("staff") or {}).get("edges")) or []:
        role = str(e.get("role") or "").lower()
        who = (((e.get("node") or {}).get("name")) or {}).get("full")
        if who and ("story" in role or "art" in role) and who not in people:
            people.append(str(who))
    return ", ".join(people[:3])


def facts(m: dict[str, Any]) -> list[str]:
    """What it is and how many volumes (once it has finished): "Manga", "14 volumes"."""
    kind = FORMATS.get(str(m.get("format") or ""), "")
    if kind == "Manga" and m.get("countryOfOrigin") == "KR":
        kind = "Manhwa"
    vols = m.get("volumes")
    return [x for x in (kind, f"{vols} volumes" if vols else None, "AniList") if x]


def year(m: dict[str, Any]) -> int | None:
    y = (m.get("startDate") or {}).get("year")
    return int(y) if isinstance(y, int) else None


class AniList:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        # Fetchbox: kept by every ctx.http request to the host (AniList: 90 a minute)
        ctx.http.limit(HOST, per_second=1)

    async def _ask(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        r = await self.ctx.http.post(API, json={"query": query, "variables": variables})
        if r.status_code == 429:
            raise AniListError("AniList's rate limit: try again in a minute")
        r.raise_for_status()
        body = r.json()
        if body.get("errors") and not body.get("data"):
            raise AniListError(f"AniList: {body['errors'][0].get('message')}")
        return body.get("data") or {}

    async def search(self, text: str) -> list[dict[str, Any]]:
        """Manga by any of their names, the best matches first."""
        data = await self._ask(SEARCH, {"s": text})
        return [m for m in ((data.get("Page") or {}).get("media") or []) if m.get("id")]

    async def manga(self, ref: str) -> dict[str, Any]:
        data = await self._ask(ONE, {"id": int(ref.rsplit("-", 1)[-1])})
        m = data.get("Media")
        if not m:
            raise AniListError("AniList doesn't have this manga any more")
        return dict(m)
