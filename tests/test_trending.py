"""Trending on the Add page. Popular: TMDB's or Trakt's trending movies and shows,
ListenBrainz's albums. Most downloaded: indexers' newest releases per media type, grouped
into titles, ranked by the people on them, matched to what Add shows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from typing import Any

import httpx

from fetchbox.modules.trending.names import read_music, read_video, split_music
from fetchbox.plugin.trending import PluginTrending
from fetchbox.providers.indexers import IndexerProvider, ReleaseCandidate, in_categories
from tests.conftest import Running
from tests.fake_torznab import Item
from tests.pipeline import Fakes, _indexer, standard_hd


def _ago(hours: float) -> str:
    return format_datetime(datetime.now(UTC) - timedelta(hours=hours))


def test_reading_names() -> None:
    dune = read_video("movie", "Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.H.265-FLUX")
    assert dune is not None and (dune.key, dune.year, dune.quality) == (
        "duneparttwo|2024", 2024, "WEBDL-2160p")  # fmt: skip
    ep = read_video("series", "Severance.S02E05.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb")
    assert ep is not None and (ep.key, ep.detail) == ("severance", "S02E05")
    assert read_video("movie", "Severance.S02E05.1080p.WEB") is None  # an episode isn't a movie
    assert read_video("series", "Dune.2021.1080p.WEB") is None
    pack = read_video("series", "The.Last.of.Us.S02.1080p.WEB.H264-GRP")
    assert pack is not None and pack.detail == "Season 2"

    assert split_music("Daft Punk - Random Access Memories [m4a AAC-256kbps]") == (
        "Daft Punk", "Random Access Memories")  # fmt: skip
    assert split_music("Taylor_Swift-The_Tortured_Poets_Department-WEB-2024-GRP") == (
        "Taylor Swift", "The Tortured Poets Department")  # fmt: skip
    assert split_music("Sabrina Carpenter-Short n Sweet-24BIT-WEB-FLAC-2024-ENRiCH") == (
        "Sabrina Carpenter", "Short n Sweet")  # fmt: skip
    assert split_music("Jay-Z - The Blueprint (2001) FLAC") == ("Jay-Z", "The Blueprint")
    assert split_music("VA - Now 100 (2018) MP3") is None  # various artists: no one artist
    assert split_music("Radiohead - Discography 1993-2016 FLAC") is None
    music = read_music("Kendrick Lamar - GNX (2024) [24Bit-44.1kHz] FLAC")
    assert music is not None and (music.label, music.detail, music.quality) == (
        "Kendrick Lamar", "GNX", "FLAC-24bit")  # fmt: skip


async def test_a_feed_of_one_kind() -> None:
    assert in_categories((2040,), {2000}) and in_categories((5070,), {5070})
    assert not in_categories((5000,), {2000}) and not in_categories((), {2000})

    class Rss(IndexerProvider):
        async def rss(self) -> list[ReleaseCandidate]:
            return [ReleaseCandidate(title="a", categories=(2040,)),
                    ReleaseCandidate(title="b", categories=(5000,)),
                    ReleaseCandidate(title="c", categories=(7030,))]  # fmt: skip

    p = object.__new__(Rss)  # (no settings needed for its feed)
    assert [c.title for c in await p.feed("movie")] == ["a"]  # by the kind's own categories
    assert [c.title for c in await p.feed("comics", (7030,))] == ["c"]  # a plugin's

    class Plain(IndexerProvider):  # a feed without categories
        async def rss(self) -> list[ReleaseCandidate]:
            return [ReleaseCandidate(title="d")]

    q = object.__new__(Plain)
    assert [c.title for c in await q.feed("movie")] == ["d"]  # (its name says movie or TV)
    assert await q.feed("music") == [] and await q.feed("comics", (7030,)) == []


async def test_most_downloaded_movies_and_tv(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    items = [
        Item("Dune.2021.2160p.WEB-DL.DDP5.1.H.265-FLUX", seeders=300, peers=500,
             published=_ago(3)),
        Item("Dune.2021.1080p.BluRay.x264-GRP", seeders=100, peers=150, published=_ago(30)),
        Item("Amelie.2001.1080p.BluRay.x264-OLD", seeders=5, peers=6, published=_ago(2)),
        Item("Severance.S02E05.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb", seeders=40, peers=90,
             category=5040, published=_ago(1)),
        Item("Unknown.Film.That.Isnt.Anywhere.2025.1080p.WEB-DL-X", seeders=1, peers=2,
             published=_ago(1)),
    ]  # fmt: skip
    await _indexer(c, fakes, "one", items)
    trending = server.app.state.trending
    out = await trending.sync()
    assert out["releases"]["movie"] == 4 and out["releases"]["series"] == 1

    week = (await c.get("/trending", params={"kind": "movie"})).json()
    # (the fake TMDB doesn't match "Amelie" to "Amélie": shown as the release names it)
    assert [i["name"] for i in week["items"]][:2] == ["Dune", "Amelie"]
    dune = week["items"][0]
    # both Dune releases, the people on them added up (leechers: peers less seeders)
    assert (dune["downloading"], dune["sharing"], dune["releases"]) == (250, 400, 2)
    assert set(dune["qualities"]) == {"WEBDL-2160p", "Bluray-1080p"}
    assert dune["summary"]["tmdb_id"] == 438631 and dune["title_id"] is None
    unknown = next(i for i in week["items"] if "Unknown" in i["name"])
    assert unknown["summary"] is None and unknown["search"].startswith("Unknown Film")

    day = (await c.get("/trending", params={"kind": "movie", "window": "day"})).json()
    dune_day = next(i for i in day["items"] if i["name"] == "Dune")
    assert dune_day["releases"] == 1  # the 30-hour-old release is out of today's

    tv = (await c.get("/trending", params={"kind": "series"})).json()
    [sev] = tv["items"]
    assert sev["name"] == "Severance" and sev["detail"] == "S02E05" and sev["downloading"] == 50

    # added to the library: the card says so (it links to the title, not Add)
    r = await c.post("/titles", json={"tmdb_id": 438631, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    again = (await c.get("/trending", params={"kind": "movie"})).json()
    assert again["items"][0]["title_id"] == r.json()["id"]
    # read again: the most people seen stay, nothing is counted twice
    fakes.torznab["one"].items[0].peers = 200
    await trending.sync()
    assert (await c.get("/trending", params={"kind": "movie"})).json()["items"][0]["releases"] == 2
    kinds = (await c.get("/trending/kinds")).json()
    assert [k["id"] for k in kinds][:3] == ["movie", "series", "music"]


async def test_the_first_look_starts_a_read(c: httpx.AsyncClient, fakes: Fakes) -> None:
    first = (await c.get("/trending")).json()
    assert first["updated_at"] is None and first["reading"] is True and first["items"] == []
    r = await c.post("/trending/read")
    assert r.status_code == 202


def _mb(found: bool) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/release-group") and "query" in req.url.params:
            groups = [{
                "id": "rg-gnx", "score": 100, "title": "GNX", "primary-type": "Album",
                "first-release-date": "2024-11-22",
                "artist-credit": [{"artist": {"id": "mbid-kdot", "name": "Kendrick Lamar",
                                              "sort-name": "Lamar, Kendrick"}}],
            }] if found else []  # fmt: skip
            return httpx.Response(200, json={"release-groups": groups})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


async def test_most_downloaded_music(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    items = [
        Item("Kendrick Lamar - GNX (2024) [24Bit-44.1kHz] FLAC", seeders=80, peers=120,
             category=3040, published=_ago(2)),
        Item("Kendrick_Lamar-GNX-WEB-2024-GRP", seeders=20, peers=25, category=3010,
             published=_ago(2)),
        Item("Some Band - Nobody Knows (2024) MP3", seeders=1, peers=1, category=3010,
             published=_ago(2)),
    ]  # fmt: skip
    await _indexer(c, fakes, "one", items)
    music = server.app.state.music
    music.transport, music.interval = _mb(True), 0
    await server.app.state.trending.sync()
    got = (await c.get("/trending", params={"kind": "music"})).json()["items"]
    gnx = got[0]
    assert (gnx["name"], gnx["detail"], gnx["releases"]) == ("Kendrick Lamar", "GNX", 2)
    assert gnx["artist"]["mbid"] == "mbid-kdot" and gnx["album"]["name"] == "GNX"
    assert gnx["poster_url"].endswith("/release-group/rg-gnx/front-250")
    assert "FLAC-24bit" in gnx["qualities"]
    # a name nobody could confirm (no such album): not shown, for music (names are a guess)
    assert [i["name"] for i in got] == ["Kendrick Lamar"]


async def test_a_plugins_kind() -> None:
    class Comics:
        name = "Comics"
        categories = (7030,)

        def parse(self, name: str) -> Any:
            if not name.startswith("Saga"):
                return None
            return SimpleNamespace(title="Saga", numbers=(61.0,), year=2012, quality="CBZ")

        async def search(self, ctx: Any, text: str) -> list[Any]:
            return [SimpleNamespace(ref="4050-1", name="Saga", year=2012, overview="",
                                    poster_url="http://x/saga.jpg")]  # fmt: skip

    k = Comics()

    class Titles:
        def running(self) -> list[Any]:
            return [("comics", k, None)]

        def kind(self, kind_id: str) -> Any:
            return k, None

        async def search(self, kind_id: str, text: str) -> list[Any]:
            return await k.search(None, text)

    p = PluginTrending(Titles())  # type: ignore[arg-type]
    assert p.kinds() == [("comics", "Comics", (7030,))]
    read = p.parse("comics", "Saga.061.2019.Digital.cbz")
    assert read is not None and (read.key, read.detail, read.quality) == ("saga|2012", "#61", "CBZ")
    assert p.parse("comics", "Something Else 001") is None
    assert (await p.find("comics", "Saga", 2012)) == {
        "ref": "4050-1", "name": "Saga", "year": 2012, "overview": "",
        "poster_url": "http://x/saga.jpg"}  # fmt: skip
    assert await p.find("comics", "Saga", 1990) is None  # another year: not this one


def _popular_fakes(seen: list[str]) -> httpx.MockTransport:
    """Trakt (what's watched) and ListenBrainz (what's listened to)."""

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host + req.url.path)
        if req.url.host == "api.trakt.tv":
            if req.url.path == "/movies/trending":
                return httpx.Response(200, json=[
                    {"watchers": 1234, "movie": {"title": "Dune", "year": 2021,
                                                 "ids": {"tmdb": 438631}}},
                    {"watchers": 5, "movie": {"title": "No Id", "year": 2020, "ids": {}}},
                ])  # fmt: skip
            if req.url.path == "/shows/watched/weekly":
                return httpx.Response(200, json=[
                    {"watcher_count": 900, "show": {"title": "Severance", "year": 2022,
                                                    "ids": {"tmdb": 95396}}},
                ])  # fmt: skip
        if req.url.host == "api.listenbrainz.org":
            g = {"release_group_mbid": "rg-1", "release_group_name": "GNX",
                 "artist_mbids": ["mbid-kdot"], "artist_name": "Kendrick Lamar",
                 "listen_count": 45000}  # fmt: skip
            twin = {**g, "release_group_mbid": "rg-2", "listen_count": 100}
            lone = {**g, "artist_mbids": [], "release_group_name": "No ids"}
            return httpx.Response(200, json={"payload": {"release_groups": [g, twin, lone]}})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


async def test_popular_from_tmdb(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    """With a TMDB key (the test kit sets one): TMDB's trending, today or this week."""
    week = (await c.get("/trending/popular", params={"kind": "movie"})).json()
    assert week["source"] == "TMDB" and week["items"][0]["summary"]["tmdb_id"] == 438631
    assert week["items"][0]["title_id"] is None
    r = await c.post("/titles", json={"tmdb_id": 438631, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    server.app.state.popular._kept.clear()
    again = (await c.get("/trending/popular", params={"kind": "movie", "window": "day"})).json()
    assert again["items"][0]["title_id"] == r.json()["id"]  # in the library: says so
    tv = (await c.get("/trending/popular", params={"kind": "series"})).json()
    assert tv["items"][0]["name"] == "Severance"
    none = (await c.get("/trending/popular", params={"kind": "comics"})).json()
    assert none["items"] == [] and none["source"] == ""  # plugins' kinds: no popular list


async def test_popular_from_trakt_and_listenbrainz(server: Running) -> None:
    """Without a TMDB key: Trakt's (with its Client ID), else a note saying what to add.
    Music: ListenBrainz, one album listed once."""
    seen: list[str] = []
    server.app.state.popular.transport = _popular_fakes(seen)
    async with server.client() as c:
        note = (await c.get("/trending/popular", params={"kind": "movie"})).json()
        assert note["source"] == "" and "TMDB key" in note["note"] and note["items"] == []
        await c.patch("/system/config", json={"watchlist": {"trakt_client_id": "abc"}})
        now = (await c.get("/trending/popular", params={"kind": "movie", "window": "day"})).json()
        assert now["source"] == "Trakt"
        [dune] = now["items"]  # (one without a TMDB id: Add couldn't take it)
        assert (dune["name"], dune["summary"]["tmdb_id"], dune["stat"]) == (
            "Dune", 438631, "1.2k watching now")  # fmt: skip
        week = (await c.get("/trending/popular", params={"kind": "series"})).json()
        assert week["items"][0]["stat"] == "900 watched this week"
        music = (await c.get("/trending/popular", params={"kind": "music"})).json()
        assert music["source"] == "ListenBrainz" and music["window"] == "week"
        [gnx] = music["items"]
        assert (gnx["name"], gnx["detail"], gnx["stat"]) == (
            "Kendrick Lamar", "GNX", "45k listens this week")  # fmt: skip
        assert gnx["artist"]["mbid"] == "mbid-kdot" and gnx["poster_url"].endswith(
            "/rg-1/front-250"
        )
    assert "api.trakt.tv/movies/trending" in seen and "api.trakt.tv/shows/watched/weekly" in seen


async def test_most_downloaded_uses_the_indexers_ids(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """A release the indexer says is a given title (Torznab imdbid / tmdbid) is that title,
    whatever its name (another language's, romanised): no guessing from the name."""
    items = [
        Item("Kokurojo.2021.1080p.WEB-DL-GRP", seeders=50, peers=90, published=_ago(2),
             extra={"tmdbid": "438631"}),  # Dune, under a name TMDB wouldn't match
        Item("Duna.Prima.Parte.2021.1080p.ITA-GRP", seeders=10, peers=12, published=_ago(2),
             extra={"imdbid": "1160419"}),  # Dune again, by its IMDb id (as indexers write it)
    ]  # fmt: skip
    await _indexer(c, fakes, "one", items)
    trending = server.app.state.trending
    await trending.sync()
    got = (await c.get("/trending", params={"kind": "movie"})).json()["items"]
    matched = {i["search"]: (i["summary"] or {}).get("tmdb_id") for i in got}
    assert matched == {"Kokurojo": 438631, "Duna Prima Parte": 438631}, matched


def _stub_discovery(hits: list[Any], details: dict[int, list[str]]) -> Any:
    from fetchbox.providers.metadata import TitleSummary

    class Stub:
        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            return [TitleSummary(kind=kind, **h) for h in hits]  # type: ignore[arg-type]

        async def movie(self, tmdb_id: int) -> Any:
            return SimpleNamespace(alt_titles=details.get(tmdb_id, []))

        series = movie

    return Stub()


async def test_matching_by_name_other_names_and_short_names() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    # the release's name is one of TMDB's other names for it (romanised Japanese)
    svc.discovery = _stub_discovery(
        [{"tmdb_id": 1, "name": "The Samurai and the Prisoner", "original_name": "黒牢城",
          "year": 2026}], {1: ["Kokurojo", "Black Jail Castle"]})  # fmt: skip
    hit = await svc._by_name("movie", Group("kokurojo|2026", "Kokurojo", 2026))
    assert hit is not None and hit.tmdb_id == 1
    # a one-word name: its year must agree, and only one title of that name
    svc.discovery = _stub_discovery([{"tmdb_id": 2, "name": "Tony", "year": 2025},
                                     {"tmdb_id": 3, "name": "Tony", "year": 2019}], {})  # fmt: skip
    assert await svc._by_name("movie", Group("tony|", "Tony", None)) is None  # no year: unsure
    hit = await svc._by_name("movie", Group("tony|2019", "Tony", 2019))
    assert hit is not None and hit.tmdb_id == 3
    # a long name that's none of the hits' names (nor their other names): unmatched
    svc.discovery = _stub_discovery([{"tmdb_id": 2, "name": "Tony", "year": 2025}], {2: []})
    g = Group("tonydiariodiungiovanecuoco|2025", "Tony Diario Di Un Giovane Cuoco", 2025)
    assert await svc._by_name("movie", g) is None
