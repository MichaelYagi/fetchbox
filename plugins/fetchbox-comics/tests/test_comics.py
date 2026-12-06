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
    if path == "/volumes/":  # the week's series' publishers (a manga one's: "Manga")
        assert q["filter"] in ("id:49901|7", "id:7|49901")
        pubs = [{"id": 49901, "publisher": {"name": "Image"}},
                {"id": 7, "publisher": {"name": "VIZ Media"}}]  # fmt: skip
        return httpx.Response(200, json={**ok, "results": pubs})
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
    assert batman.facts == ["#1", "Manga", "out Dec 2"]  # (its publisher's a manga one)
    issues = [r for r in seen if r.url.path.endswith("/issues/")]
    assert issues[-1].url.params["sort"] == "store_date:desc"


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


def test_a_manga_volume_is_its_issue() -> None:
    from fetchbox_comics.names import parse

    name = "Clevatess - The King of Dark Beasts, the Baby, and the Undead Hero v01 (2026) (Digital) (Rillant).cbz"  # noqa: E501
    p = parse(name)
    assert p is not None
    assert (p.title, p.numbers, p.year, p.quality) == (
        "Clevatess - The King of Dark Beasts, the Baby, and the Undead Hero",
        (1.0,),
        2026,
        "CBZ",
    )
    assert parse("Chainsaw Man Vol. 3 (2021) (Digital)").numbers == (3.0,)
    assert parse("Chainsaw Man Vol. 3 (2021) (Digital)").title == "Chainsaw Man"
    assert parse("Berserk v01-03 (2019)").numbers == (1.0, 2.0, 3.0)
    assert parse("Spy x Family Volume 12").numbers == (12.0,)
    # a volume then its issue: the issue, as before
    assert (parse("Batman v2 012 (2012)").title, parse("Batman v2 012 (2012)").numbers) == (
        "Batman",
        (12.0,),
    )
    assert parse("Detective Comics v1 #27").numbers == (27.0,)


KURONEKO = {
    "id": 140000,
    "title": {"romaji": "Kuroneko to Majo no Kyoushitsu", "native": "黒猫と魔女の教室",
                            "english": "The Classroom of a Black Cat and a Witch"},
    "synonyms": [], "startDate": {"year": 2022}, "volumes": 3, "status": "FINISHED",
    "format": "MANGA", "countryOfOrigin": "JP", "description": "A cat<br>and a witch. (Source: X)",
    "coverImage": {"large": "https://s4.anilist.co/cover.jpg"},
    "staff": {"edges": [{"role": "Story & Art", "node": {"name": {"full": "Someone"}}}]},
}  # fmt: skip


def anilist_too(req: httpx.Request) -> httpx.Response:
    import json

    if req.url.host == "graphql.anilist.co":
        body = json.loads(req.content)
        if "Media(id" in body["query"]:
            return httpx.Response(200, json={"data": {"Media": KURONEKO}})
        found = [KURONEKO] if "黒猫" in body["variables"]["s"] else []
        return httpx.Response(200, json={"data": {"Page": {"media": found}}})
    return comicvine(req)


async def test_a_manga_comicvine_hasnt_got_is_anilists(fetchbox_app: Any) -> None:
    app = await fetchbox_app(
        plugins=[ComicsPlugin], settings={"comics": {"comicvine_key": "cv-key"}}
    )
    app.fake_http("comics", anilist_too)
    kind = app.host.loaded["comics"].kinds["comics"]
    ctx = app.ctx("comics")
    hits = await kind.search(ctx, "黒猫と魔女の教室")
    assert [(h.ref, h.name, h.year) for h in hits] == [
        ("anilist-140000", "The Classroom of a Black Cat and a Witch", 2022)]  # fmt: skip
    h = hits[0]
    assert h.poster_url == "https://s4.anilist.co/cover.jpg" and h.overview == "A cat\nand a witch."
    if hasattr(h, "aliases"):  # (plugin API 1.7)
        assert "黒猫と魔女の教室" in h.aliases and "Kuroneko to Majo no Kyoushitsu" in h.aliases
    t = await kind.title(ctx, "anilist-140000")
    assert [i.number for i in t.items] == [1.0, 2.0, 3.0]  # (its volumes, as issues)
    assert all(i.released for i in t.items)
    assert [h.ref for h in await kind.search(ctx, "saga")] == ["4050-49901"]  # (ComicVine's)


def test_japanese_and_odd_names() -> None:
    from fetchbox_comics.names import parse

    p = parse("黒猫と魔女の教室 第01-16巻 [Kuroneko to Majo no kyoshitsu vol 01-16]")
    assert p is not None and (p.title, p.numbers[0], p.numbers[-1]) == (
        "黒猫と魔女の教室",
        1.0,
        16.0,
    )
    camp = parse(
        "一人キャンプしたら異世界に転移した話\uff08コミック\uff09 第01-06巻 [Ichi Nin Camp v 01-06]"
    )
    assert camp is not None and camp.title == "一人キャンプしたら異世界に転移した話"
    assert parse("13DL.APP-Kanojo ga koushaku-tei ni itta riyu vol 01-11").title == (
        "Kanojo ga koushaku-tei ni itta riyu")  # fmt: skip
    assert parse("[CUBE] Mint na Bokura Vol 4").title == "Mint na Bokura"
    inferno = parse("Inferno cbr italian")
    assert inferno is not None and (inferno.title, inferno.numbers) == ("Inferno", ())
    run = parse("Magazine (1928-1940, 1956-2026)")
    assert run is not None and (run.title, run.numbers) == ("Magazine", ())
    assert parse("Some Light Novel v01-03 [Audiobook]") is None


def test_a_manga_publishers_series_says_manga() -> None:
    from fetchbox_comics import _facts

    assert _facts({"publisher": {"name": "VIZ Media"}, "count_of_issues": 112}) == [
        "VIZ Media", "Manga", "112 issues"]  # fmt: skip
    assert _facts({"publisher": {"name": "Image"}, "count_of_issues": 72}) == ["Image", "72 issues"]


async def test_a_comicvine_series_anilist_has_as_manga_says_manga(fetchbox_app: Any) -> None:
    import json

    saga_manga = {
        **KURONEKO,
        "id": 9,
        "title": {"romaji": "Saga", "english": None, "native": "サガ"},
    }

    def both(req: httpx.Request) -> httpx.Response:
        if req.url.host == "graphql.anilist.co":
            body = json.loads(req.content)
            found = [saga_manga] if "saga" in body["variables"]["s"].lower() else []
            return httpx.Response(200, json={"data": {"Page": {"media": found}}})
        return comicvine(req)

    app = await fetchbox_app(
        plugins=[ComicsPlugin], settings={"comics": {"comicvine_key": "cv-key"}}
    )
    app.fake_http("comics", both)
    kind = app.host.loaded["comics"].kinds["comics"]
    cv, al = await kind.search(app.ctx("comics"), "saga")
    assert cv.ref == "4050-49901" and "Manga" in cv.facts  # (AniList has a manga "Saga")
    assert al.ref == "anilist-9"


async def test_the_add_dialogs_slides_are_its_newest_covers(fetchbox_app: Any) -> None:
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["comics"].kinds["comics"]
    pics = await kind.pictures(app.ctx("comics"), "4050-49901")
    assert all(p.url.startswith("https://") for p in pics)  # (issues with a cover)
    q = seen[-1].url.params  # one request: the newest 20
    assert (q["sort"], q["limit"], q["filter"]) == ("cover_date:desc", "20", "volume:49901")
    assert await kind.pictures(app.ctx("comics"), "anilist-1") == []
