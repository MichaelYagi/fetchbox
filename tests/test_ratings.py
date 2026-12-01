"""Ratings: each movie's and show's viewers' score (0-10) on search results, Trending,
Library cards and title pages; none with fewer than MIN_VOTES votes."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import update

from fetchbox.modules.media.models import Title
from fetchbox.modules.trending.models import TrendingMatch
from fetchbox.modules.trending.service import _before_ratings
from fetchbox.providers.metadata import MIN_VOTES, score
from tests.conftest import Running
from tests.pipeline import Fakes, standard_hd


def test_score() -> None:
    assert score(7.84, 12000) == 7.8
    assert score(10, MIN_VOTES - 1) is None  # three people's 10: not shown
    assert score(6.5, MIN_VOTES) == 6.5
    assert score(0, 500) is None and score(None) is None and score("7") is None
    assert score(7.7) == 7.7  # a source without a vote count (TVmaze)


def _votes(fakes: Fakes) -> None:
    fakes.tmdb.movies[438631].update(vote_average=7.84, vote_count=12000)  # Dune
    fakes.tmdb.movies[194].update(vote_average=9.9, vote_count=3)  # Amélie: too few


async def test_ratings_on_search_and_library(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    _votes(fakes)
    [dune] = (await c.get("/discovery/search", params={"q": "dune", "kind": "movie"})).json()
    assert (dune["rating"], dune["votes"]) == (7.8, 12000)
    [amelie] = (await c.get("/discovery/search", params={"q": "amélie", "kind": "movie"})).json()
    assert amelie["rating"] is None and amelie["votes"] == 3
    # the title page's (details) and, once added, the Library card's
    assert (await c.get("/discovery/movies/438631")).json()["rating"] == 7.8
    r = await c.post("/titles", json={"tmdb_id": 438631, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    tid = r.json()["id"]
    assert (await c.get(f"/titles/{tid}")).json()["rating"] == 7.8
    listed = (await c.get("/titles", params={"limit": 50})).json()["items"]
    assert next(t for t in listed if t["id"] == tid)["rating"] == 7.8
    # popular (TMDB's trending) carries it too
    pop = (await c.get("/trending/popular", params={"kind": "movie"})).json()
    assert next(i for i in pop["items"] if i["name"] == "Dune")["summary"]["rating"] == 7.8


async def test_titles_from_before_ratings_are_read_again_soon(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """A title added before ratings were kept has none stored: the 12-hourly refresh
    reads it again (not a week later), once."""
    _votes(fakes)
    r = await c.post("/titles", json={"tmdb_id": 438631, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    tid = r.json()["id"]
    media = server.app.state.media
    async with server.app.state.fb.db.sessionmaker() as s:  # as 0.10.36 left it
        t = await s.get(Title, tid)
        assert t is not None
        meta = dict(t.meta or {})
        meta.pop("rating", None)
        await s.execute(update(Title).where(Title.id == tid).values(meta=meta))
        await s.commit()
    assert (await c.get(f"/titles/{tid}")).json()["rating"] is None
    out = await media.refresh_stale()  # (refreshed just now: only for the missing rating)
    assert out["refreshed"] == 1
    assert (await c.get(f"/titles/{tid}")).json()["rating"] == 7.8
    assert (await media.refresh_stale())["refreshed"] == 0  # once


def test_trending_matches_from_before_ratings_are_matched_again() -> None:
    old = TrendingMatch(kind="movie", key="dune|2021", matched=True,
                        found={"summary": {"tmdb_id": 438631, "name": "Dune"}})  # fmt: skip
    new = TrendingMatch(kind="movie", key="dune|2021", matched=True,
                        found={"summary": {"tmdb_id": 438631, "rating": None}})  # fmt: skip
    music = TrendingMatch(kind="music", key="x", matched=True, found={"artist": {}})
    assert _before_ratings(old) and not _before_ratings(new) and not _before_ratings(music)


async def test_trakts_ratings(server: Running) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        assert req.url.params.get("extended") == "full"
        movie = {"title": "Dune", "year": 2021, "ids": {"tmdb": 438631},
                 "rating": 7.91, "votes": 80000}  # fmt: skip
        rare = {"title": "Rare", "year": 2020, "ids": {"tmdb": 1}, "rating": 10, "votes": 2}
        rows: list[dict[str, Any]] = [{"watchers": 5, "movie": movie},
                                      {"watchers": 1, "movie": rare}]  # fmt: skip
        return httpx.Response(200, json=rows)

    server.app.state.popular.transport = httpx.MockTransport(handle)
    async with server.client() as c:
        await c.patch("/system/config", json={"watchlist": {"trakt_client_id": "abc"}})
        got = (await c.get("/trending/popular", params={"kind": "movie", "window": "day"})).json()
    ratings = {i["name"]: i["summary"]["rating"] for i in got["items"]}
    assert ratings == {"Dune": 7.9, "Rare": None}
