# ruff: noqa: E501  (test data, kept one record to a line)
"""A fake TVmaze, Wikidata and Wikipedia, shaped as the real ones answer (probed): the
key-free metadata Fetchbox uses without a TMDB key."""

from __future__ import annotations

import re
from typing import Any

import httpx


def _item(qid: str, v: str) -> dict[str, Any]:
    return {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": v}}}, "id": qid}


def _val(v: Any, rank: str = "normal", qualifiers: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"rank": rank, "mainsnak": {"datavalue": {"value": v}}}
    if qualifiers:
        out["qualifiers"] = qualifiers
    return out


def _time(day: str) -> dict[str, Any]:
    return {"time": f"+{day}T00:00:00Z", "precision": 11}


ENTITIES: dict[str, dict[str, Any]] = {
    # Dune: Part Two, its label only in "mul" (as Wikidata does now)
    "Q1": {
        "labels": {"mul": {"value": "Dune: Part Two"}},
        "descriptions": {"en": {"value": "2024 film directed by Denis Villeneuve"}},
        "aliases": {"en": [{"value": "Dune 2"}]},
        "sitelinks": {"enwiki": {"title": "Dune: Part Two"}, "frwiki": {}, "dewiki": {}},
        "claims": {
            "P4947": [_val("693134")],
            "P345": [_val("tt15239678")],
            "P577": [_val(_time("2023-10-18"), rank="deprecated"),  # postponed
                     _val(_time("2024-02-27")), _val(_time("2024-03-01"))],
            "P2047": [_val({"amount": "+165", "unit": "http://www.wikidata.org/entity/Q7727"})],
            "P136": [_val({"id": "Q10"})],
            "P1657": [_val({"id": "Q20"})],
            "P1651": [_val("trailerid")],
            "P364": [_val({"id": "Q40"})],
            "P161": [_val({"id": "Q30"}, qualifiers={"P453": [{"datavalue": {"value": {"id": "Q31"}}}]})],
        },
    },
    # Dune (2021): no free poster here (TMDB has one)
    "Q3": {"labels": {"en": {"value": "Dune"}}, "descriptions": {"en": {"value": "2021 film"}},
           "sitelinks": {}, "claims": {"P4947": [_val("438631")], "P577": [_val(_time("2021-09-15"))]}},
    # the novel: no TMDB id, so not a movie
    "Q2": {"labels": {"en": {"value": "Dune"}}, "descriptions": {"en": {"value": "novel"}},
           "sitelinks": {}, "claims": {}},
    "Q10": {"labels": {"en": {"value": "science fiction film"}}, "claims": {}},
    "Q20": {"labels": {"en": {"value": "PG-13"}}, "claims": {}},
    "Q40": {"labels": {"en": {"value": "English"}}, "claims": {"P218": [_val("en")]}},
    "Q30": {"labels": {"en": {"value": "Timothée Chalamet"}},
            "claims": {"P18": [_val("Timothée Chalamet 2024.jpg")], "P345": [_val("nm3154303")]}},
    "Q31": {"labels": {"en": {"value": "Paul Atreides"}}, "claims": {}},
    # Severance, the show: its TMDB id, TVDB id
    "Q50": {"labels": {"en": {"value": "Severance"}}, "sitelinks": {},
            "claims": {"P4983": [_val("95396")], "P4835": [_val("371980")],
                       "P345": [_val("tt11280740")]}},
}  # fmt: skip

SHOW = {
    "id": 44933, "url": "https://www.tvmaze.com/shows/44933/severance", "name": "Severance",
    "language": "English", "genres": ["Drama", "Mystery"], "status": "Running",
    "averageRuntime": 50, "premiered": "2022-02-18", "rating": {"average": 7.7},
    "summary": "<p><b>Severance</b> follows Mark &amp; his team.</p>",
    "image": {"medium": "https://static.tvmaze.com/m.jpg", "original": "https://static.tvmaze.com/o.jpg"},
    "externals": {"thetvdb": 371980, "imdb": "tt11280740"},
}  # fmt: skip
EPISODES = [
    {"season": 1, "number": 1, "name": "Good News About Hell", "airdate": "2022-02-18",
     "runtime": 57, "image": {"original": "https://static.tvmaze.com/e1.jpg"}},
    {"season": 1, "number": 2, "name": "Half Loop", "airdate": "2022-02-18", "runtime": 53,
     "image": None},
    {"season": 1, "number": None, "name": "A special", "airdate": "2022-03-01"},  # left out
]  # fmt: skip


# what Wikidata, Japanese Wikipedia and TVmaze have in Japanese (asked with languages=ja)
JA_LABELS = {"Q1": "デューン 砂の惑星PART2", "Q10": "SF映画", "Q50": "セヴェランス"}
JA_SITELINKS = {"Q1": {"jawiki": {"title": "デューン 砂の惑星PART2"}}}


class FakeOpen:
    def __init__(self, japanese: bool = False) -> None:
        self.requests: list[httpx.Request] = []
        self.down = False
        self.japanese = japanese  # TVmaze knows a show's Japanese name

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.down:
            raise httpx.ConnectError("refused", request=req)
        host, path, q = req.url.host, req.url.path, req.url.params
        ok = lambda data: httpx.Response(200, json=data)  # noqa: E731
        if host == "www.wikidata.org":
            action = q.get("action")
            if action == "wbsearchentities":
                hits = [{"id": k, "label": "x"} for k in ("Q2", "Q1")
                        if q["search"].lower() in "dune: part two"]  # fmt: skip
                return ok({"search": hits})
            if action == "query":
                return ok(
                    {
                        "query": {
                            "search": [{"title": "Q1"}] if "dune" in q["srsearch"].lower() else []
                        }
                    }
                )
            if action == "wbgetentities" and q.get("languages") == "ja":
                out = {}
                for i in q["ids"].split("|"):
                    if i in ENTITIES:
                        e = ENTITIES[i]
                        claims = dict(e.get("claims") or {})
                        if i == "Q50":
                            claims["P8600"] = [_val("44933")]
                        out[i] = {"labels": {"ja": {"value": JA_LABELS[i]}} if i in JA_LABELS else {},
                                  "sitelinks": JA_SITELINKS.get(i, {}), "claims": claims}  # fmt: skip
                return ok({"entities": out})
            if action == "wbgetentities":
                ids = q["ids"].split("|")
                return ok({"entities": {i: ENTITIES[i] for i in ids if i in ENTITIES}})
        if host == "query.wikidata.org":
            query = q["query"]
            if "VALUES" in query:  # TVmaze shows -> TMDB ids
                rows = (
                    [{"tvdb": {"value": "371980"}, "tmdb": {"value": "95396"}}]
                    if '"371980"' in query
                    else []
                )
                return ok({"results": {"bindings": rows}})
            m = re.search(r'wdt:(P\d+) "([^"]+)"', query)
            found = {("P4947", "693134"): "Q1", ("P4983", "95396"): "Q50", ("P4947", "438631"): "Q3",
                     ("P345", "tt15239678"): "Q1", ("P345", "tt11280740"): "Q50"}  # fmt: skip
            qid = found.get((m.group(1), m.group(2))) if m else None
            rows = [{"item": {"value": f"http://www.wikidata.org/entity/{qid}"}}] if qid else []
            return ok({"results": {"bindings": rows}})
        if host == "ja.wikipedia.org" and path.startswith("/api/rest_v1/page/summary/"):
            return ok({"extract": "『デューン 砂の惑星PART2』は、2024年のアメリカ合衆国のSF映画。"})
        if host == "en.wikipedia.org" and path.startswith("/api/rest_v1/page/summary/"):
            return ok({"extract": "Dune: Part Two is a 2024 American epic space opera film."})
        if host == "api.tvmaze.com":
            if path == "/search/shows":
                return ok([{"score": 0.9, "show": SHOW}] if "sever" in q["q"].lower() else [])
            if path == "/lookup/shows":
                return ok(SHOW) if q.get("thetvdb") == "371980" else httpx.Response(404)
            if path == "/shows/44933":
                embedded = {"episodes": EPISODES,
                            "seasons": [{"number": 1, "image": {"medium": "https://static.tvmaze.com/s1.jpg"}}],
                            "cast": [{"person": {"name": "Adam Scott", "image": {"medium": "https://static.tvmaze.com/p.jpg"}},
                                      "character": {"name": "Mark Scout"}}]}  # fmt: skip
                return ok({**SHOW, "_embedded": embedded})
            if path == "/shows/44933/images":
                return ok([{"type": "background", "resolutions": {"original": {"url": "https://static.tvmaze.com/bg.jpg"}}},
                           {"type": "poster", "resolutions": {"original": {"url": "https://static.tvmaze.com/p2.jpg"}}}])  # fmt: skip
            if path == "/shows/44933/akas":
                ja = [{"name": "セヴェランス", "country": {"code": "JP"}}] if self.japanese else []
                return ok([{"name": "Разделение"}, *ja])
            if path == "/shows/1":
                return ok({"id": 1})
        return httpx.Response(404)
