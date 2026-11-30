"""Without a TMDB key (the default): movies from Wikidata and Wikipedia, shows from TVmaze,
all keeping their TMDB ids. A TMDB key switches to TMDB."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from fetchbox.providers.metadata.open import OpenProvider, _fold, _genre
from tests.conftest import Running
from tests.fake_open import FakeOpen
from tests.fake_tmdb import V3_KEY, FakeTmdb


@pytest.fixture
def fake(server: Running) -> FakeOpen:
    f = FakeOpen()
    server.app.state.discovery.transport = f.transport
    return f


async def test_movies_and_shows_without_a_key(client: httpx.AsyncClient, fake: FakeOpen) -> None:
    # a movie: found by name (the novel, with no TMDB id, left out)
    hits = (await client.get("/discovery/search", params={"q": "dune", "kind": "movie"})).json()
    assert [(h["tmdb_id"], h["name"], h["year"]) for h in hits] == [
        (693134, "Dune: Part Two", 2024)
    ]
    m = (await client.get("/discovery/movies/693134")).json()
    assert m["release_date"] == "2024-02-27"  # the postponed (deprecated) date left out
    assert (m["runtime"], m["imdb_id"], m["certification"]) == (165, "tt15239678", "PG-13")
    assert m["genres"] == ["Science fiction"] and m["original_language"] == "en"
    assert m["overview"].startswith("Dune: Part Two is a 2024") and m["poster_url"] is None
    assert m["trailer_url"] == "https://www.youtube.com/watch?v=trailerid"
    [p] = m["cast"]
    assert (p["name"], p["character"], p["imdb_id"]) == ("Timothée Chalamet", "Paul Atreides",
                                                          "nm3154303")  # fmt: skip
    assert p["photo_url"].startswith("https://commons.wikimedia.org/wiki/Special:FilePath/")
    assert [cr["name"] for cr in m["credits"]] == ["Wikipedia", "Wikidata"]

    # a show: TVmaze, its TMDB id through Wikidata
    hits = (
        await client.get("/discovery/search", params={"q": "severance", "kind": "series"})
    ).json()
    assert [(h["tmdb_id"], h["name"], h["year"]) for h in hits] == [(95396, "Severance", 2022)]
    assert hits[0]["overview"] == "Severance follows Mark & his team."  # (HTML taken out)
    s = (await client.get("/discovery/series/95396")).json()
    [season] = s["seasons"]
    assert [(e["number"], e["name"], bool(e["still_url"])) for e in season["episodes"]] == [
        (1, "Good News About Hell", True), (2, "Half Loop", False)]  # fmt: skip
    assert season["poster_url"] == "https://static.tvmaze.com/s1.jpg"
    assert (s["tvdb_id"], s["imdb_id"], s["status"], s["ended"]) == (
        371980, "tt11280740", "Returning Series", False)  # fmt: skip
    assert s["backdrop_urls"] == ["https://static.tvmaze.com/bg.jpg"] and s["rating"] == 7.7
    assert s["cast"][0]["character"] == "Mark Scout" and s["alt_titles"] == ["Разделение"]
    assert [cr["name"] for cr in s["credits"]] == ["TVmaze"]
    # every request said who's asking (the app, not the user)
    assert all("Fetchbox" in r.headers["user-agent"] for r in fake.requests)


async def test_adding_a_show_without_a_key(
    client: httpx.AsyncClient, fake: FakeOpen, settings: Any
) -> None:
    from tests.pipeline import standard_hd

    body = {"kind": "series", "tmdb_id": 95396, "monitor_mode": "all", "search": False,
            "profile_id": await standard_hd(client)}  # fmt: skip
    r = await client.post("/titles", json=body)
    assert r.status_code in (200, 201), r.text
    seasons = (await client.get(f"/titles/{r.json()['id']}/episodes")).json()
    assert [(s["number"], len(s["episodes"])) for s in seasons] == [(1, 2)]


async def test_health_setup_and_a_key_switching_to_tmdb(
    client: httpx.AsyncClient, fake: FakeOpen, server: Running
) -> None:
    checks = (await client.get("/system/health")).json()["checks"]
    meta = next(x for x in checks if x["name"] == "metadata")
    assert meta["status"] == "ok" and "no key needed" in meta["message"]
    assert (await client.get("/system/setup")).json()["tmdb"] is False  # optional: not set
    fake.down = True
    meta = next(
        x for x in (await client.get("/system/health")).json()["checks"] if x["name"] == "metadata"
    )
    assert meta["status"] == "error"
    # a key: TMDB from then on
    tmdb = FakeTmdb()
    server.app.state.discovery.transport = tmdb.transport
    assert (
        await client.patch("/system/config", json={"tmdb": {"api_key": V3_KEY}})
    ).status_code == 200
    r = await client.get("/discovery/search", params={"q": "dune", "year": 2021})
    assert r.status_code == 200 and r.json()[0]["tmdb_id"] == 438631 and tmdb.requests
    assert (await client.get("/system/setup")).json()["tmdb"] is True


async def test_find_by_imdb_id_for_watchlists() -> None:
    p = OpenProvider(transport=FakeOpen().transport)
    found = await p.find_by_external_id("imdb", "tt15239678")
    assert found and (found.kind, found.tmdb_id, found.name) == ("movie", 693134, "Dune: Part Two")
    show = await p.find_by_external_id("imdb", "tt11280740")
    assert show and (show.kind, show.tmdb_id) == ("series", 95396)
    assert await p.find_by_external_id("imdb", "tt0000000") is None
    await p.aclose()


def test_names_and_genres() -> None:
    assert _fold("Amélie") == _fold("amelie") == "amelie"
    assert _fold("Dune: Part Two") == "dune part two"
    assert _genre("science fiction film") == "Science fiction"
    assert _genre("drama television series") == "Drama"


async def test_a_key_added_or_removed_refreshes_every_title(
    client: httpx.AsyncClient, fake: FakeOpen, server: Running
) -> None:
    """Titles added without a key have no TMDB poster: when a key is added, every title is
    read again at once (not at its next refresh, up to 7 days on). Removing the key
    never takes a poster away. And the scheduled refresh works without a key."""
    from tests.pipeline import standard_hd

    media = server.app.state.media
    r = await client.post("/titles", json={"kind": "movie", "tmdb_id": 438631, "search": False,
                                           "profile_id": await standard_hd(client)})  # fmt: skip
    assert r.status_code in (200, 201), r.text
    tid = r.json()["id"]
    assert (await client.get(f"/titles/{tid}")).json()["poster_url"] is None  # Wikidata: none
    assert (await media.refresh_stale(older_than=timedelta(0)))["refreshed"] >= 1  # no key: runs

    # a key: every title queued for a refresh, which brings TMDB's poster
    queued: list[tuple[str, Any]] = []
    jobs = server.app.state.fb.jobs
    real = jobs.enqueue

    async def spy(type: str, payload: Any = None, **kw: Any) -> Any:
        queued.append((type, payload))
        if type == "media.refresh_metadata":
            return None  # recorded, not run: the test runs it itself (no race with the job)
        return await real(type, payload, **kw)

    jobs.enqueue = spy
    tmdb = FakeTmdb()
    server.app.state.discovery.transport = tmdb.transport
    assert (
        await client.patch("/system/config", json={"tmdb": {"api_key": V3_KEY}})
    ).status_code == 200
    assert ("media.refresh_metadata", {"all": True, "ids": [tid]}) in queued  # the titles now
    await media.refresh_everything([tid])
    poster = (await client.get(f"/titles/{tid}")).json()["poster_url"]
    assert poster and "image.tmdb.org" in poster

    # removed again: refreshed from Wikidata (no poster there), TMDB's poster kept
    queued.clear()
    server.app.state.discovery.transport = fake.transport
    assert (
        await client.patch("/system/config", json={"tmdb": {"api_key": None}})
    ).status_code == 200
    assert ("media.refresh_metadata", {"all": True, "ids": [tid]}) in queued
    out = await media.refresh_everything([tid])
    assert out["refreshed"] >= 1 and not out["failed"]
    assert (await client.get(f"/titles/{tid}")).json()["poster_url"] == poster
    # the same key again (no change): nothing queued
    queued.clear()
    await client.patch("/system/config", json={"tmdb": {"api_key": None}})
    assert not queued


async def test_a_title_changed_meanwhile_doesnt_stop_the_refresh(
    client: httpx.AsyncClient, fake: FakeOpen, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two refreshes at once, or an edit mid-refresh: that title is skipped (next time),
    the rest still refreshed."""
    from sqlalchemy.orm.exc import StaleDataError

    from tests.pipeline import standard_hd

    hd = await standard_hd(client)
    ids = []
    bodies = [{"kind": "movie", "tmdb_id": 438631},
              {"kind": "series", "tmdb_id": 95396, "monitor_mode": "all"}]  # fmt: skip
    for body in bodies:
        r = await client.post("/titles", json={**body, "search": False, "profile_id": hd})
        ids.append(r.json()["id"])
    media = server.app.state.media
    real = media.refresh_title

    async def refresh(tid: str, **kw: Any) -> Any:
        if tid == ids[0]:
            raise StaleDataError("changed meanwhile")
        return await real(tid, **kw)

    monkeypatch.setattr(media, "refresh_title", refresh)
    out = await media.refresh_everything()
    assert out["refreshed"] == 1 and out["failed"] == [f"{ids[0]}: changed while refreshing"]
    out = await media.refresh_stale(older_than=timedelta(0))
    assert out["refreshed"] == 1 and len(out["failed"]) == 1


async def test_a_new_transport_reaches_a_source_made_before_it(
    client: httpx.AsyncClient, server: Running
) -> None:
    """The source may be made before a test gives discovery its transport (a job at start
    asks for it): the new transport still takes over."""
    discovery = server.app.state.discovery
    discovery.provider()  # made early, with the default transport
    f = FakeOpen()
    discovery.transport = f.transport
    f.down = True
    meta = next(
        x for x in (await client.get("/system/health")).json()["checks"] if x["name"] == "metadata"
    )
    assert meta["status"] == "error" and f.requests


async def test_a_key_with_no_titles_yet_refreshes_nothing(
    client: httpx.AsyncClient, server: Running
) -> None:
    """Setting up: a key added before any title queues nothing (a title added later is
    read with the key anyway)."""
    queued: list[str] = []
    jobs = server.app.state.fb.jobs
    real = jobs.enqueue

    async def spy(type: str, payload: Any = None, **kw: Any) -> Any:
        queued.append(type)
        return await real(type, payload, **kw)

    jobs.enqueue = spy
    server.app.state.discovery.transport = FakeTmdb().transport
    assert (
        await client.patch("/system/config", json={"tmdb": {"api_key": V3_KEY}})
    ).status_code == 200
    assert "media.refresh_metadata" not in queued
