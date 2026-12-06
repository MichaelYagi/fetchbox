"""Comics against a fake ComicVine (the real API's requests and answers) and a real Fetchbox
from the test kit."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fetchbox_comics import Comics, ComicsPlugin

from fetchbox_plugin import Item, Query, TitleDetails
from fetchbox_plugin.testing import check_parse, parse_cases

SETTINGS = {"comics": {"comicvine_key": "cv-key"}}
SAGA = {"id": 49901, "name": "Saga", "start_year": "2012", "deck": "Space opera.",
        "description": "<p>Star-crossed lovers from <b>warring</b> races.</p>",
        "image": {"medium_url": "https://img.example/saga.jpg"}, "publisher": {"name": "Image"},
        "count_of_issues": 66,
        "people": [{"name": "Fonografiks", "count": "40"},
                   {"name": "Brian K. Vaughan", "count": "66"},
                   {"name": "Fiona Staples", "count": "66"},
                   {"name": "Steven Finch", "count": "2"}]}  # fmt: skip


def comicvine(req: httpx.Request) -> httpx.Response:
    q = req.url.params
    if q.get("api_key") != "cv-key":
        return httpx.Response(200, json={"status_code": 100, "error": "Invalid API Key"})
    ok = {"status_code": 1, "error": "OK"}
    path = req.url.path.removeprefix("/api")
    if path == "/types/":
        return httpx.Response(200, json={**ok, "results": []})
    if path == "/search/":
        hits = [SAGA] if "saga" in q["query"].lower() else []
        return httpx.Response(200, json={**ok, "results": hits})
    if path == "/volume/4050-49901/":
        return httpx.Response(200, json={**ok, "results": SAGA})
    if path == "/issues/" and q["filter"].startswith("store_date:"):  # the week's new issues
        saga, batman = {"id": 49901, "name": "Saga"}, {"id": 7, "name": "Absolute Batman"}
        new = [
            {"id": 2, "issue_number": "73", "store_date": "2026-12-02", "volume": saga,
             "image": {"medium_url": "https://img.example/73.jpg"}, "deck": "The war goes on."},
            {"id": 3, "issue_number": "72", "store_date": "2026-11-25", "volume": saga},
            {"id": 4, "issue_number": "1", "store_date": "2026-12-02", "volume": batman},
        ]  # fmt: skip
        return httpx.Response(200, json={**ok, "results": new, "number_of_total_results": 3})
    if path == "/issues/":
        assert q["filter"] == "volume:49901"
        every = [
            {"id": 1000 + n, "issue_number": str(n), "name": f"Chapter {n}",
             "store_date": f"{2011 + (n + 11) // 12}-01-1{n % 10}"}
            for n in range(1, 67)
        ]  # fmt: skip
        every[60] |= {"deck": None, "image": {"medium_url": "https://img.example/61.jpg"},
                      "description": "<p>The <em>war</em> comes home.</p><p>Hazel &amp; her "
                                     "parents run.</p>"
                                     "<h4>List of covers and their creators:</h4>"
                                     "<table><tr><th>Cover</th></tr></table>"}  # fmt: skip
        every[59] |= {"deck": "."}  # (says nothing)
        every.append({"id": 9, "issue_number": "½", "name": "Special", "cover_date": "2013-01-01"})
        offset, limit = int(q["offset"]), int(q["limit"])
        return httpx.Response(200, json={**ok, "results": every[offset : offset + limit],
                                          "number_of_total_results": len(every)})  # fmt: skip
    return httpx.Response(404)


async def _ctx(fetchbox_app: Any) -> tuple[Any, list[httpx.Request]]:
    app = await fetchbox_app(plugins=[ComicsPlugin], settings=SETTINGS)
    return app, app.fake_http("comics", comicvine)


async def test_comics_join_the_media_kinds(fetchbox_app: Any) -> None:
    app, _ = await _ctx(fetchbox_app)
    kind = app.host.loaded["comics"].kinds["comics"]
    assert kind.settings.comicvine_key.value == "cv-key"


async def test_search_and_a_series_issues(fetchbox_app: Any) -> None:
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["comics"].kinds["comics"]
    ctx = app.ctx("comics")
    [hit] = await kind.search(ctx, "saga")
    assert (hit.ref, hit.name, hit.year, hit.poster_url) == (
        "4050-49901",
        "Saga",
        2012,
        "https://img.example/saga.jpg",
    )
    # its words (its summary, else its description as text) and facts beside them
    assert (hit.overview, hit.facts) == ("Space opera.", ["Image", "66 issues"])
    assert await kind.search(ctx, "nothing like it") == []
    t = await kind.title(ctx, hit.ref)
    # in the library: its description in full, the people on most of its issues
    assert t.overview == "Star-crossed lovers from warring races."
    assert (t.byline, t.facts) == (
        "Brian K. Vaughan, Fiona Staples, Fonografiks",
        ["Image", "66 issues"],
    )
    assert (t.name, t.year, len(t.items)) == ("Saga", 2012, 67)  # two pages of issues
    assert [i.number for i in t.items[:3]] == [1, 2, 3] and t.items[-1].number is None  # "½" last
    # an issue's summary (ComicVine's HTML as text) and cover
    assert t.items[60] == Item("1061", 61.0, "Chapter 61", date(2017, 1, 11),
                               overview="The war comes home.\nHazel & her parents run.",
                               poster_url="https://img.example/61.jpg")  # fmt: skip
    assert t.items[59].overview == "" and t.items[59].poster_url is None
    assert "fetchbox" in seen[0].headers["user-agent"].lower()


async def test_a_wrong_key_is_said_plainly(fetchbox_app: Any) -> None:
    app = await fetchbox_app(plugins=[ComicsPlugin], settings={"comics": {"comicvine_key": "nope"}})
    app.fake_http("comics", comicvine)
    kind = app.host.loaded["comics"].kinds["comics"]
    with pytest.raises(Exception, match="refused the API key"):
        await kind.search(app.ctx("comics"), "saga")
    with pytest.raises(Exception, match="refused the API key"):
        await kind.settings.test(app.ctx("comics"))


def test_naming_and_queries() -> None:
    kind = Comics()
    t = TitleDetails("4050-49901", "Saga", 2012, extra={"publisher": "Image"})
    item = Item("1061", 61.0, "Chapter 61", date(2023, 1, 11))
    assert kind.naming.pattern.format(**kind.name_tokens(t, item)) == "Saga (2012)/Saga #061 (2023)"
    assert kind.queries(t, [item, Item("x", 50.5)]) == [
        Query("Saga 061", (7030,)),
        Query("Saga 50.5", (7030,)),
    ]


@pytest.mark.parametrize(("name", "want"), parse_cases(Comics, Path(__file__).parent / "cases.txt"))
def test_parse(name: str, want: list[str]) -> None:
    check_parse(Comics, name, want)


async def test_new_this_week_by_series(fetchbox_app: Any) -> None:
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["comics"].kinds["comics"]
    assert (kind.popular_name, kind.popular_source) == ("New this week", "ComicVine")
    saga, batman = await kind.popular(app.ctx("comics"), "week")
    # each series once, with its newest issue: its number, when it's out, its cover
    assert (saga.ref, saga.name, saga.facts) == ("4050-49901", "Saga", ["#73", "out Dec 2"])
    assert saga.poster_url == "https://img.example/73.jpg" and saga.overview == "The war goes on."
    assert batman.ref == "4050-7"
    assert seen[-1].url.params["sort"] == "store_date:desc"


async def test_its_page_first(fetchbox_app: Any) -> None:
    """API 1.6: the series alone, from a single request (its issues come after)."""
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["comics"].kinds["comics"]
    n = len(seen)
    t = await kind.summary(app.ctx("comics"), "4050-49901")
    assert (t.name, t.year, t.items, t.facts) == ("Saga", 2012, [], ["Image", "66 issues"])
    assert len(seen) == n + 1  # (one request: the series)


def test_a_bare_year_is_its_year_not_an_issue() -> None:
    from fetchbox_comics.names import parse

    p = parse("Dracula 1982 (Digital)")
    assert p is not None and (p.title, p.numbers, p.year) == ("Dracula", (), 1982)
    assert parse("Dracula #1982").numbers == (1982.0,)  # (said with #: an issue)
    assert parse("Action Comics 1050 (2023)").numbers == (1050.0,)
    assert parse("Detective Comics 1027").numbers == (1027.0,)
