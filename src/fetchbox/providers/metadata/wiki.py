"""What Wikipedia says about artists and albums, found by their Wikidata items (which
MusicBrainz links to: an exact link, never a search by name), in each language Fetchbox
is read in; and an artist's picture on Wikimedia Commons, from Wikidata.

Wikipedia's text is CC BY-SA: whatever shows it links to the article it came from.
Requests are batched (50 items, 20 articles at a time); no key is needed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from fetchbox.providers.metadata import MetadataError
from fetchbox.providers.metadata.open import P_IMAGE, WIKIDATA_API, OpenProvider, _commons, _first

ITEMS = 50  # Wikidata items a request
ARTICLES = 20  # Wikipedia's limit for intros in one request


@dataclass
class About:
    """An item's summary in each language its Wikipedia has an article in: language ->
    (text, the article's address); and its picture on Commons (a file name), if any."""

    text: dict[str, tuple[str, str]] = field(default_factory=dict)
    image: str | None = None

    def image_url(self, width: int = 500) -> str | None:
        return _commons(self.image, width)


def article_url(lang: str, title: str) -> str:
    from urllib.parse import quote

    return f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"


class Wiki:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._open = OpenProvider(transport=transport)

    async def aclose(self) -> None:
        await self._open.aclose()

    async def about(self, items: list[str], languages: list[str]) -> dict[str, About]:
        """Each item's summaries in ``languages`` (where its Wikipedia has an article) and
        picture. An item or language that can't be reached is left out (asked again later)."""
        items = list(dict.fromkeys(i for i in items if i))
        sites = {f"{lang.split('-')[0]}wiki": lang.split("-")[0] for lang in languages}
        out: dict[str, About] = {}
        titles: dict[str, dict[str, str]] = {}  # language -> article -> item
        for i in range(0, len(items), ITEMS):
            data = await self._open._get(
                WIKIDATA_API, "Wikidata", action="wbgetentities", ids="|".join(items[i:i + ITEMS]),
                props="sitelinks|claims", sitefilter="|".join(sites), format="json",
            )  # fmt: skip
            for qid, e in (data.get("entities") or {}).items():
                if not isinstance(e, dict) or "missing" in e:
                    continue
                out[qid] = About(image=_first(e, P_IMAGE))
                for site, lang in sites.items():
                    if t := ((e.get("sitelinks") or {}).get(site) or {}).get("title"):
                        titles.setdefault(lang, {})[t] = qid
        for lang, wanted in titles.items():
            names = list(wanted)
            for i in range(0, len(names), ARTICLES):
                try:
                    found = await self._intros(lang, names[i : i + ARTICLES])
                except MetadataError:
                    continue
                for title, text in found.items():
                    if (qid := wanted.get(title)) and text:
                        out[qid].text[lang] = (text, article_url(lang, title))
        return out

    async def _intros(self, lang: str, titles: list[str]) -> dict[str, str]:
        """The articles' opening paragraphs, plain text, by the titles asked for."""
        data: Any = await self._open._get(
            f"https://{lang}.wikipedia.org/w/api.php", "Wikipedia", action="query",
            prop="extracts", exintro=1, explaintext=1, exlimit=len(titles), redirects=1,
            titles="|".join(titles), format="json", formatversion=2,
        )  # fmt: skip
        q = data.get("query") or {}
        # asked as -> the page's title (spelling normalized, redirects followed)
        hops = (q.get("normalized") or []) + (q.get("redirects") or [])
        moved = {m["from"]: m["to"] for m in hops if m.get("from") and m.get("to")}
        pages = {p.get("title"): (p.get("extract") or "").strip() for p in q.get("pages") or []}
        out: dict[str, str] = {}
        for t in titles:
            page = t
            for _ in range(3):
                if page in moved:
                    page = moved[page]
            if text := pages.get(page):
                out[t] = text
        return out
