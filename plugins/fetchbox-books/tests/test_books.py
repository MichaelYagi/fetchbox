"""Books against a fake Open Library (its search and work answers) and a real Fetchbox from
the test kit."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fetchbox_books import Books, BooksPlugin

from fetchbox_plugin import Item, Picture, Query, TitleDetails
from fetchbox_plugin.testing import check_parse, parse_cases

DUNE = {"key": "/works/OL893415W", "title": "Dune", "author_name": ["Frank Herbert"],
        "first_publish_year": 1965, "cover_i": 11481354, "edition_count": 216,
        "number_of_pages_median": 604,
        "first_sentence": ["In the week before their departure to Arrakis..."]}  # fmt: skip


def openlibrary(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if path == "/search.json":
        q = req.url.params["q"].lower()
        return httpx.Response(200, json={"docs": [DUNE] if "dune" in q else []})
    if path == "/works/OL893415W.json":
        return httpx.Response(200, json={
            "title": "Dune", "first_publish_date": "1965", "covers": [11481354, -1, 8231856],
            "description": {"type": "/type/text", "value": "Desert planet."},
            "subjects": ["Science fiction", "Dune (Imaginary place)", "Fiction", "Deserts"],
            "authors": [{"author": {"key": "/authors/OL79034A"}}]})  # fmt: skip
    if path in ("/trending/daily.json", "/trending/weekly.json"):
        return httpx.Response(200, json={"works": [DUNE, {"key": "/authors/OL1A", "title": "x"}]})
    if path == "/authors/OL79034A.json":
        return httpx.Response(200, json={"name": "Frank Herbert"})
    return httpx.Response(404)


async def _ctx(fetchbox_app: Any) -> tuple[Any, list[httpx.Request]]:
    app = await fetchbox_app(plugins=[BooksPlugin])
    return app, app.fake_http("books", openlibrary)


async def test_search_and_a_book(fetchbox_app: Any) -> None:
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["books"].kinds["books"]
    ctx = app.ctx("books")
    [hit] = await kind.search(ctx, "dune")
    assert (hit.ref, hit.name, hit.year, hit.overview) == (
        "OL893415W", "Dune", 1965, "In the week before their departure to Arrakis...")  # fmt: skip
    assert (hit.byline, hit.facts) == ("Frank Herbert", ["216 editions", "604 pages"])
    assert hit.poster_url == "https://covers.openlibrary.org/b/id/11481354-M.jpg"
    assert await kind.search(ctx, "nothing like it") == []
    t = await kind.title(ctx, hit.ref)
    assert (t.name, t.year, t.overview, t.extra["author"]) == (
        "Dune", 1965, "Desert planet.", "Frank Herbert")  # fmt: skip
    assert t.items == [Item("OL893415W", 1.0, "Dune", date(1965, 1, 1))]
    assert (t.byline, t.facts) == (
        "Frank Herbert", ["Science fiction", "Dune (Imaginary place)", "Fiction"])  # fmt: skip
    # its other covers, to choose from (Change picture)
    assert t.pictures == [
        Picture("https://covers.openlibrary.org/b/id/8231856-M.jpg", "Open Library")]  # fmt: skip
    assert "fetchbox" in seen[0].headers["user-agent"].lower()


def test_naming_and_queries() -> None:
    kind = Books()
    t = TitleDetails("OL893415W", "Dune", 1965, extra={"author": "Frank Herbert"})
    item = Item("OL893415W", 1.0, "Dune", date(1965, 1, 1))
    assert kind.naming.pattern.format(**kind.name_tokens(t, item)) == "Frank Herbert/Dune (1965)"
    assert kind.queries(t, [item]) == [Query("Frank Herbert Dune", (7020, 7000))]


@pytest.mark.parametrize(("name", "want"), parse_cases(Books, Path(__file__).parent / "cases.txt"))
def test_parse(name: str, want: list[str]) -> None:
    check_parse(Books, name, want)


async def test_popular_is_open_librarys_trending(fetchbox_app: Any) -> None:
    app, seen = await _ctx(fetchbox_app)
    kind = app.host.loaded["books"].kinds["books"]
    assert (kind.popular_name, kind.popular_source) == ("Popular", "Open Library")
    [dune] = await kind.popular(app.ctx("books"), "week")  # (works only: not an author)
    assert (dune.ref, dune.name, dune.byline) == ("OL893415W", "Dune", "Frank Herbert")
    assert seen[-1].url.path == "/trending/weekly.json"
    await kind.popular(app.ctx("books"), "day")
    assert seen[-1].url.path == "/trending/daily.json"


def test_a_comics_volume_isnt_a_book() -> None:
    from fetchbox_books.names import parse

    clevatess = "Clevatess - The King of Dark Beasts, the Baby, and the Undead Hero v01 (2026)"
    assert parse(f"{clevatess} (Digital) (Rillant)") is None
    assert parse("Drops of God - Mariage v01-16 (2023-2026) (Digital) (Rillant)") is None
    assert parse("Monthly Square Enix Manga Volumes Update - November 2026 (Digital)") is None
    dune = parse("Frank Herbert - Dune (1965) [EPUB]")
    assert dune is not None and dune.title == "Dune"
    # an ebook's file type said: a book's, volume or not
    lightnovel = parse("Reki Kawahara - Sword Art Online Vol. 1.epub")
    assert lightnovel is not None and lightnovel.title == "Sword Art Online Vol. 1"
