"""Books against a fake Open Library (its search and work answers) and a real Fetchbox from
the test kit."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fetchbox_books import Books, BooksPlugin

from fetchbox_plugin import Item, Query, TitleDetails
from fetchbox_plugin.testing import check_parse, parse_cases

DUNE = {"key": "/works/OL893415W", "title": "Dune", "author_name": ["Frank Herbert"],
        "first_publish_year": 1965, "cover_i": 11481354}  # fmt: skip


def openlibrary(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if path == "/search.json":
        q = req.url.params["q"].lower()
        return httpx.Response(200, json={"docs": [DUNE] if "dune" in q else []})
    if path == "/works/OL893415W.json":
        return httpx.Response(200, json={
            "title": "Dune", "first_publish_date": "1965", "covers": [11481354],
            "description": {"type": "/type/text", "value": "Desert planet."},
            "authors": [{"author": {"key": "/authors/OL79034A"}}]})  # fmt: skip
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
        "OL893415W", "Dune", 1965, "by Frank Herbert")  # fmt: skip
    assert hit.poster_url == "https://covers.openlibrary.org/b/id/11481354-M.jpg"
    assert await kind.search(ctx, "nothing like it") == []
    t = await kind.title(ctx, hit.ref)
    assert (t.name, t.year, t.overview, t.extra["author"]) == (
        "Dune", 1965, "Desert planet.", "Frank Herbert")  # fmt: skip
    assert t.items == [Item("OL893415W", 1.0, "Dune", date(1965, 1, 1))]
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
