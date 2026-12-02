"""Public lists followed like watchlists: an IMDb list (its CSV export), a Letterboxd list
(its pages, then each film's page for its TMDB id), what's new on them added (or waiting,
with ask first), and a wrong address said so.

The sites are faked, shaped on them: IMDb's export has Const, Title, Title Type and Year
columns; Letterboxd's list pages carry ``data-film-slug`` per film, a film's page
``data-tmdb-id``."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import Running
from tests.pipeline import Fakes, standard_hd

DUNE, SEVERANCE = 438631, 95396

IMDB_CSV = """Position,Const,Created,Modified,Description,Title,Original Title,URL,Title Type,Year
1,tt1160419,2024-01-01,,,Dune,Dune,https://www.imdb.com/title/tt1160419/,Movie,2021
2,tt11280740,2024-01-01,,,Severance,Severance,https://www.imdb.com/title/tt11280740/,TV Series,2022
"""
IMDB_CSV = IMDB_CSV.replace(",Movie,", ",movie,").replace(",TV Series,", ",tvSeries,")


class Sites:
    def __init__(self) -> None:
        self.letterboxd_films = ["dune-2021"]
        self.hits: list[str] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.hits.append(str(req.url))
        path = req.url.path
        if req.url.host == "www.imdb.com" and path == "/list/ls000000001/export":
            return httpx.Response(200, text=IMDB_CSV)
        if req.url.host == "letterboxd.com" and path.startswith("/sam/list/sci-fi/page/"):
            page = int(path.rstrip("/").rsplit("/", 1)[1])
            films = "".join(f'<div data-film-slug="{s}"></div>' for s in self.letterboxd_films)
            return httpx.Response(200, text=(
                '<meta property="og:title" content="Sci-fi I love">' + films if page == 1
                else "<html>no more</html>"))  # fmt: skip
        if req.url.host == "letterboxd.com" and path == "/film/dune-2021/":
            return httpx.Response(200, text=f'<body data-tmdb-id="{DUNE}" data-tmdb-type="movie">')
        return httpx.Response(404)


@pytest.fixture
def sites(server: Running) -> Sites:
    fake = Sites()
    server.app.state.watchlist.transport = httpx.MockTransport(fake.handle)

    discovery = server.app.state.watchlist.discovery
    current = discovery.provider

    async def find_by_external_id(source: str, value: str) -> Any:  # (TMDB: an IMDb id's)
        from types import SimpleNamespace

        ids = {"tt1160419": ("movie", DUNE), "tt11280740": ("series", SEVERANCE)}
        kind, tmdb = ids[value]
        return SimpleNamespace(kind=kind, tmdb_id=tmdb)

    def provider() -> Any:  # (whichever is current: a settings change makes a new one)
        p = current()
        p.find_by_external_id = find_by_external_id
        return p

    discovery.provider = provider
    return fake


async def test_an_imdb_list_is_followed(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, sites: Sites
) -> None:
    hd = await standard_hd(c)
    await c.patch("/system/config", json={"watchlist": {"movie_profile_id": hd,
                                                        "series_profile_id": hd}})  # fmt: skip
    r = await c.post("/watchlist/lists", json={"url": "https://www.imdb.com/list/ls000000001/"})
    assert r.status_code == 201, r.text
    lst = r.json()
    assert lst["kind"] == "imdb" and lst["last_count"] == 2 and lst["last_error"] is None
    names = {t["name"] for t in (await c.get("/titles")).json()["items"]}
    assert names == {"Dune", "Severance"}  # added straight away (no ask first)
    items = {i["name"]: i for i in (await c.get("/watchlist/items")).json()}
    assert items["Dune"]["source"] == "list" and items["Dune"]["account"] == lst["name"]
    # following it twice: said so
    again = await c.post("/watchlist/lists", json={"url": "https://www.imdb.com/list/ls000000001"})
    assert again.status_code == 409


async def test_a_letterboxd_list_and_its_tmdb_ids_once(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, sites: Sites
) -> None:
    await c.patch("/system/config", json={"watchlist": {"ask_first": True}})
    r = await c.post("/watchlist/lists",
                     json={"url": "https://letterboxd.com/sam/list/sci-fi/"})  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "Sci-fi I love"
    [item] = (await c.get("/watchlist/items")).json()
    assert item["state"] == "waiting" and item["tmdb_id"] == DUNE  # ask first: waits
    assert (await c.get("/titles")).json()["items"] == []
    sites.hits.clear()
    await server.app.state.watchlist.sync()
    assert not any("/film/" in h for h in sites.hits)  # its TMDB id: known, not asked again


async def test_a_list_address_that_isnt_one(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, sites: Sites
) -> None:
    r = await c.post("/watchlist/lists", json={"url": "https://example.com/my-movies"})
    assert r.status_code == 422 and "IMDb list" in r.json()["detail"]
    r = await c.post("/watchlist/lists", json={"url": "https://www.imdb.com/list/ls999999999/"})
    assert r.status_code == 422  # not there (private, or gone)
    r = await c.post("/watchlist/lists", json={"url": "https://www.themoviedb.org/list/42"})
    assert r.status_code == 422 and "TMDB" in r.json()["detail"]  # (no such list)
