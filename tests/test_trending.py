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
        "poster_url": "http://x/saga.jpg", "byline": "", "facts": []}  # fmt: skip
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
    # both are Dune: one card, its people and releases added up (the busier's name first)
    assert matched == {"Kokurojo": 438631}, matched
    assert got[0]["releases"] == 2 and got[0]["downloading"] == 90 + 12 - 50 - 10


def _stub_discovery(hits: list[Any], details: dict[int, list[str]]) -> Any:
    from fetchbox.providers.metadata import TitleSummary

    class Stub:
        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            return [TitleSummary(kind=kind, **h) for h in hits]  # type: ignore[arg-type]

        async def movie(self, tmdb_id: int) -> Any:
            return SimpleNamespace(alt_titles=[], translated_titles=details.get(tmdb_id, []))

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
    # "Tony Diario Di Un Giovane Cuoco" is Tony's Italian title (Matt Johnson's film about
    # Anthony Bourdain): when TMDB has it among the film's titles, it's Tony; when it
    # doesn't, unmatched (a short name is never matched by fit), with Tony as a guess
    g = Group("tonydiariodiungiovanecuoco|2025", "Tony Diario Di Un Giovane Cuoco", 2025)
    svc.discovery = _stub_discovery([{"tmdb_id": 2, "name": "Tony", "year": 2025}],
                                    {2: ["Tony - Diario di un giovane cuoco"]})  # fmt: skip
    hit = await svc._by_name("movie", g)
    assert hit is not None and hit.tmdb_id == 2
    svc.discovery = _stub_discovery([{"tmdb_id": 2, "name": "Tony", "year": 2025}], {2: []})
    guesses: list[Any] = []
    assert await svc._by_name("movie", g, guesses) is None
    assert [h.tmdb_id for h in guesses] == [2]


# ---- names in two scripts, bracketed episodes, a film's subtitle ----------------------------

ZOMBIE = "[LoliHouse] 殭屍搜尋中 / Zombie Sagashitemasu [08][WebRip 1080p HEVC-10bit AAC]"
KURUMI = "FX战士久留美 / FX Senshi Kurumi-chan [09][WebRip 1080p HEVC-10bit AAC]"
KNIGHT = (
    "Tsuihou Sareta Tensei Juu Kishi wa Game Chishiki de Musou Suru | Jukishi | Изгнанный "
    "реинкарнированный тяжёлый рыцарь не имеет себе равных в знаниях игры [TV-1] "
    "[01-12 из 12] [2026, WEB-DL 1080p]"
)


def test_reading_names_in_two_scripts() -> None:
    from fetchbox.modules.trending.names import search_text

    for name in (ZOMBIE, KURUMI, KNIGHT):
        assert read_video("movie", name) is None, name  # an episode: a show, not a film
        r = read_video("series", name)
        assert r is not None and "[" not in r.label, (name, r)
    zombie = read_video("series", ZOMBIE)
    assert zombie is not None and zombie.label == "殭屍搜尋中 / Zombie Sagashitemasu"
    # what an unmatched card searches Add for: its name in Latin letters, else as written
    assert search_text("殭屍搜尋中 / Zombie Sagashitemasu") == "Zombie Sagashitemasu"
    assert search_text("Tsuihou Sareta Tensei | Jukishi | Изгнанный") == "Tsuihou Sareta Tensei"
    assert search_text("殭屍搜尋中") == "殭屍搜尋中"
    assert search_text("Victor / Victoria") == "Victor / Victoria"


def _by_query(answers: dict[str, list[dict[str, Any]]], details: dict[int, list[str]],
              asked: list[str]) -> Any:  # fmt: skip
    from fetchbox.providers.metadata import TitleSummary

    class Stub:
        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            asked.append(q)
            return [TitleSummary(kind=kind, **h) for h in answers.get(q, [])]  # type: ignore[arg-type]

        async def movie(self, tmdb_id: int) -> Any:
            return SimpleNamespace(alt_titles=details.get(tmdb_id, []))

        series = movie

    return Stub()


async def test_matching_names_in_two_scripts() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    kurumi = {"tmdb_id": 7, "name": "FX Fighter Kurumi-chan", "original_name": "FX戦士くるみちゃん",
              "year": 2026}  # fmt: skip
    asked: list[str] = []
    # TMDB finds it only by one of its names (the Chinese one); its other names say which
    svc.discovery = _by_query({"FX战士久留美": [kurumi]}, {7: ["FX Senshi Kurumi chan"]}, asked)
    hit = await svc._by_name("series", Group("k", "FX战士久留美 / FX Senshi Kurumi-chan", None))
    assert hit is not None and hit.tmdb_id == 7
    assert asked[0] == "FX战士久留美 / FX Senshi Kurumi-chan"  # the whole name first
    # found, but none of its names is one of the release's: unmatched, never a guess
    svc.discovery = _by_query({"FX战士久留美": [kurumi]}, {7: []}, [])
    assert (
        await svc._by_name("series", Group("k", "FX战士久留美 / FX Senshi Kurumi-chan", None))
        is None
    )

    knight = {"tmdb_id": 8, "name": "The Exiled Heavy Knight Knows How to Game the System",
              "original_name": "追放された転生重騎士はゲーム知識で無双する",
              "year": 2026}  # fmt: skip
    romaji = "Tsuihou sareta Tensei Juukishi wa Game Chishiki de Musou suru"
    svc.discovery = _by_query({"Jukishi": [knight]}, {8: [romaji, "jukishi"]}, [])
    label = ("Tsuihou Sareta Tensei Juu Kishi wa Game Chishiki de Musou Suru | Jukishi"
             " | Изгнанный рыцарь")  # fmt: skip
    hit = await svc._by_name("series", Group("k", label, 2026))
    assert hit is not None and hit.tmdb_id == 8

    # a name only in Latin letters is one name: "Victor / Victoria" isn't searched as "Victor"
    asked = []
    svc.discovery = _by_query(
        {"Victor": [{"tmdb_id": 9, "name": "Victor", "year": 1982}]}, {}, asked
    )
    assert await svc._by_name("movie", Group("k", "Victor / Victoria", 1982)) is None
    assert "Victor" not in asked


async def test_matching_a_films_subtitle() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    conan = {"tmdb_id": 29, "name": "Detective Conan: Fallen Angel of the Highway",
             "original_name": "名探偵コナン ハイウェイの堕天使", "year": 2026}  # fmt: skip
    svc.discovery = _by_query({"Fallen Angel of the Highway": [conan]}, {29: []}, [])
    label = "Detective Conan Movie 29 - Fallen Angel of the Highway"
    hit = await svc._by_name("movie", Group("k", label, 2026))
    assert hit is not None and hit.tmdb_id == 29
    # the subtitle alone isn't enough: the name must begin with the film's own, in its year
    assert await svc._by_name("movie", Group("k", label, 2019)) is None
    other = "Lupin the Third Movie 3 - Fallen Angel of the Highway"
    assert await svc._by_name("movie", Group("k", other, 2026)) is None


async def test_what_today_shows_is_matched_too() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    week = [Group(f"w{i}", f"W{i}", None) for i in range(50)]
    day = [Group("d0", "D0", None), week[3]]

    async def groups(kind: str, window: str = "week") -> list[Group]:
        return day if window == "day" else week

    svc.groups = groups  # type: ignore[method-assign]
    from fetchbox.modules.trending.service import MATCH_TOP

    week = [Group(f"w{i}", f"W{i}", None) for i in range(MATCH_TOP + 10)]
    day[1] = week[3]
    keys = [g.key for g in await svc._shown("movie")]
    assert keys[:MATCH_TOP] == [f"w{i}" for i in range(MATCH_TOP)] and keys[MATCH_TOP:] == ["d0"]


async def test_releases_read_before_are_read_again(server: Running) -> None:
    """A release stored as a film under its old reading ("Name [08]") becomes the show's."""
    from fetchbox.core.db import utcnow
    from fetchbox.modules.trending.models import TrendingRelease

    trending = server.app.state.trending
    now = utcnow()
    async with trending.db.sessionmaker() as s:
        s.add(TrendingRelease(kind="movie", key="zombiesagashitemasu08|", source_id="x",
                              name=ZOMBIE, label="殭屍搜尋中 / Zombie Sagashitemasu [08]",
                              first_seen=now, last_seen=now, leechers=70))  # fmt: skip
        s.add(TrendingRelease(kind="movie", key="dune|2021", source_id="x",
                              name="Dune.2021.1080p.WEB-DL-FLUX", label="Dune", year=2021,
                              first_seen=now, last_seen=now))  # fmt: skip
        await s.commit()
    await trending._reread()
    movies = await trending.groups("movie", "week")
    shows = await trending.groups("series", "week")
    assert [g.key for g in movies] == ["dune|2021"]
    assert [(g.key, g.label, g.leechers) for g in shows] == [
        ("zombiesagashitemasu", "殭屍搜尋中 / Zombie Sagashitemasu", 70)]  # fmt: skip


async def test_matching_with_every_name_the_releases_use() -> None:
    """Real names from the feeds: a group's releases may name it differently (romaji in one,
    Chinese in another); TMDB finds it by one, its other names confirm it."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    knight = {"tmdb_id": 8, "name": "The Exiled Heavy Knight Knows How to Game the System",
              "year": 2026}  # fmt: skip
    romaji = "Tsuihou sareta Tensei Juukishi wa Game Chishiki de Musou suru"
    svc.discovery = _by_query({"被放逐的重骑士用游戏知识开无双": [knight]}, {8: [romaji]}, [])
    g = Group("k", "Tsuihou Sareta Tensei Juu Kishi wa Game Chishiki de Musou Suru", None)
    g.labels.update({g.label: 50, f"被放逐的重骑士用游戏知识开无双 / {romaji}": 30})
    hit = await svc._by_name("series", g)
    assert hit is not None and hit.tmdb_id == 8


async def test_matching_names_in_their_own_script() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    mage = {"tmdb_id": 9, "name": "The Laid-Off Cheat-Granting Mage Enjoys a Second Lease on Life",
            "original_name": "追放されたチート付与魔術師は", "year": 2026}  # fmt: skip
    chinese = "被放逐的作弊赋予魔术师享受随心所欲的第二人生"
    asked: list[str] = []
    svc.discovery = _by_query({chinese + "。": [mage]}, {9: [chinese + "。", "Chii Fuyo"]}, asked)
    # its Chinese name and a romanised short name, no " / " between: each is tried
    hit = await svc._by_name("series", Group("k", f"{chinese}。 Chiifuyo", None))
    assert hit is not None and hit.tmdb_id == 9
    # by its whole name in its own script alone (no Latin name to compare): found
    svc.discovery = _by_query({chinese + "。": [mage]}, {9: [chinese + "。"]}, [])
    hit = await svc._by_name("series", Group("k", f"{chinese}。", None))
    assert hit is not None and hit.tmdb_id == 9
    # a part of it isn't its name: unmatched
    svc.discovery = _by_query({"被放逐的": [mage]}, {9: [chinese + "。"]}, [])
    assert await svc._by_name("series", Group("k", "被放逐的", None)) is None


async def test_a_shows_release_year_is_its_seasons() -> None:
    """Russian trackers name a show with the season's year: Tulsa King (2022), season 4 in
    2026. A show that began that year or before is it; of two, the closer."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    tulsa = {"tmdb_id": 10, "name": "Tulsa King", "year": 2022}
    svc.discovery = _by_query({"Tulsa King": [tulsa]}, {}, [])
    hit = await svc._by_name("series", Group("k", "Король Талсы / Tulsa King", 2026))
    assert hit is not None and hit.tmdb_id == 10
    # a show that began after the release's year isn't it
    svc.discovery = _by_query({"Tulsa King": [{**tulsa, "year": 2029}]}, {}, [])
    assert await svc._by_name("series", Group("k", "Король Талсы / Tulsa King", 2026)) is None
    # two of the name: the one whose start is closest to the release's year
    who = [{"tmdb_id": 1, "name": "Doctor Who", "year": 1963},
           {"tmdb_id": 2, "name": "Doctor Who", "year": 2005}]  # fmt: skip
    svc.discovery = _by_query({"Doctor Who": who}, {}, [])
    hit = await svc._by_name("series", Group("k", "Doctor Who", 2005))
    assert hit is not None and hit.tmdb_id == 2
    # a film's year is still its own (within one)
    svc.discovery = _by_query({"Hideous Kinky": [{"tmdb_id": 3, "name": "Hideous Kinky",
                                                  "year": 1999}]}, {}, [])  # fmt: skip
    assert await svc._by_name("movie", Group("k", "Hideous Kinky", 1998)) is not None
    assert await svc._by_name("movie", Group("k", "Hideous Kinky", 2005)) is None


async def test_a_films_subtitle_without_its_year() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    conan = {"tmdb_id": 29, "name": "Detective Conan: Fallen Angel of the Highway", "year": 2026}
    svc.discovery = _by_query({"Fallen Angel of the Highway": [conan]}, {29: []}, [])
    label = "Detective Conan Movie 29 - Fallen Angel of the Highway"
    hit = await svc._by_name("movie", Group("k", label, None))  # the only one: it
    assert hit is not None and hit.tmdb_id == 29
    two = [conan, {**conan, "tmdb_id": 30, "year": 2027}]
    svc.discovery = _by_query({"Fallen Angel of the Highway": two}, {29: [], 30: []}, [])
    assert await svc._by_name("movie", Group("k", label, None)) is None  # two: unsure


def test_cards_of_one_title_are_one() -> None:
    """Releases named in English and in romaji are two groups of one show: one card, its
    people added up, ranked again by the total."""
    from fetchbox.modules.trending.router import TrendingItem, merge_same
    from fetchbox.providers.metadata import TitleSummary

    show = TitleSummary(kind="series", tmdb_id=1, name="The Apothecary Diaries", year=2023)

    def card(key: str, n: int, summary: TitleSummary | None, q: str) -> TrendingItem:
        return TrendingItem(key=key, name=key, downloading=n, sharing=0, grabs=0, releases=2,
                            qualities=[q], search=key, summary=summary)  # fmt: skip

    items = [
        card("apothecarydiaries", 2700, show, "WEBDL-1080p"),
        card("jojo", 459, TitleSummary(kind="series", tmdb_id=2, name="JoJo", year=2012), "x"),
        card("kusuriyanohitorigoto", 2400, show, "WEBDL-720p"),
        card("unknown", 3000, None, "y"),
    ]
    out = merge_same(items)
    assert [i.key for i in out] == ["apothecarydiaries", "unknown", "jojo"]
    assert out[0].downloading == 5100 and out[0].releases == 4
    assert out[0].qualities == ["WEBDL-1080p", "WEBDL-720p"]


async def test_another_name_in_brackets() -> None:
    """ "JoJo's Bizarre Adventure (JoJo no Kimyou na Bouken)": its name fits the title's
    (score.py); "Obscure Film (Director's Cut)" isn't the film "Director's Cut"."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    jojo = {"tmdb_id": 45790, "name": "JoJo's Bizarre Adventure", "year": 2012}
    svc.discovery = _by_query({"JoJo's Bizarre Adventure": [jojo]}, {45790: []}, [])
    g = Group("k", "JoJo's Bizarre Adventure (JoJo no Kimyou na Bouken)", None)
    hit = await svc._by_name("series", g)
    assert hit is not None and hit.tmdb_id == 45790
    # the bracket's name alone: only when it's one of the title's other names
    other = {"tmdb_id": 7, "name": "Director's Cut", "year": 2016}
    svc.discovery = _by_query({"Director's Cut": [other]}, {7: []}, [])
    assert await svc._by_name("movie", Group("k", "Obscure Film (Director's Cut)", 2016)) is None
    # a short tag isn't a name: "(Pilot)" is searched as nothing on its own
    asked: list[str] = []
    svc.discovery = _by_query({}, {}, asked)
    await svc._by_name("series", Group("k", "Hunter x Hunter (Pilot)", None))
    assert "Pilot" not in asked


async def test_a_daily_shows_short_name() -> None:
    """ "Jimmy Fallon 2026 12 03": a dated release by its host's name is the one talk or news
    show of that name still airing (The Tonight Show Starring Jimmy Fallon)."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    shows = [{"tmdb_id": 1, "name": "The Tonight Show Starring Jimmy Fallon", "year": 2014},
             {"tmdb_id": 2, "name": "Late Night with Jimmy Fallon", "year": 2009},
             {"tmdb_id": 3, "name": "On Brand with Jimmy Fallon", "year": 2025}]  # fmt: skip
    about = {1: ("Returning Series", ["Comedy", "Talk"]), 2: ("Ended", ["Comedy", "Talk"]),
             3: ("Canceled", ["Reality"])}  # fmt: skip

    class Stub:
        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            from fetchbox.providers.metadata import TitleSummary

            return [TitleSummary(kind="series", **h) for h in shows]  # type: ignore[arg-type]

        async def series(self, tmdb_id: int) -> Any:
            status, genres = about[tmdb_id]
            return SimpleNamespace(alt_titles=[], status=status, genres=genres)

    svc.discovery = Stub()
    g = Group("jimmyfallon", "Jimmy Fallon", None)
    g.details["2026-12-03"] += 1
    hit = await svc._by_name("series", g)
    assert hit is not None and hit.tmdb_id == 1
    # not a dated release (an episode, a season): no such guess
    g = Group("jimmyfallon", "Jimmy Fallon", None)
    g.details["S01E01"] += 1
    assert await svc._by_name("series", g) is None
    # two still airing: unsure
    about[2] = ("Returning Series", ["Talk"])
    g = Group("jimmyfallon", "Jimmy Fallon", None)
    g.details["2026-12-03"] += 1
    assert await svc._by_name("series", g) is None


async def test_a_name_tmdb_writes_with_a_times_sign() -> None:
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    pilot = {"tmdb_id": 583315, "name": "Hunter \u00d7 Hunter Pilot", "year": 1998}
    svc.discovery = _by_query({"Hunter x Hunter (Pilot)": [pilot]}, {583315: []}, [])
    hit = await svc._by_name("movie", Group("k", "Hunter x Hunter (Pilot)", 1998))
    assert hit is not None and hit.tmdb_id == 583315


async def test_whats_out_over_what_isnt_yet() -> None:
    """ "Kusuriya no Hitorigoto (The Apothecary Diaries)": the anime, not the live-action
    version still in production (no year yet): releases mean it has come out."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    anime = {"tmdb_id": 220542, "name": "The Apothecary Diaries", "year": 2023}
    live = {"tmdb_id": 333686, "name": "The Apothecary Diaries", "year": None}
    svc.discovery = _by_query(
        {"Kusuriya no Hitorigoto": [anime, live]},
        {220542: ["Kusuriya no Hitorigoto"], 333686: ["Kusuriya no Hitorigoto"]}, [],
    )  # fmt: skip
    g = Group("k", "Kusuriya no Hitorigoto (The Apothecary Diaries)", None)
    hit = await svc._by_name("series", g)
    assert hit is not None and hit.tmdb_id == 220542


async def test_a_title_tmdb_found_but_couldnt_confirm_is_a_guess() -> None:
    """Not identified, but close: the titles found for its names, the closest first, kept
    as guesses ("Maybe Tony (2025)?"). Nothing found: no guess."""
    from fetchbox.modules.trending.service import Group, TrendingService

    svc = object.__new__(TrendingService)
    svc.discovery = _by_query(
        {"Tony Diario Di Un Giovane Cuoco": [{"tmdb_id": 2, "name": "Tony", "year": 2025},
                                             {"tmdb_id": 3, "name": "Tony", "year": 1990}]},
        {2: [], 3: []}, [],
    )  # fmt: skip
    found = await svc._find("movie", Group("k", "Tony Diario Di Un Giovane Cuoco", 2025))
    assert found is not None and "summary" not in found
    assert [h["tmdb_id"] for h in found["guesses"]] == [2]  # (1990: not its year)
    svc.discovery = _by_query({}, {}, [])
    assert await svc._find("movie", Group("k", "Nothing Like It", 2025)) is None


async def test_a_films_year_a_year_off_still_finds_it() -> None:
    """A release says 2025 (its festival year), TMDB says 2026: a search filtered by 2025
    finds nothing, so it's searched again without the year (and a year apart still fits)."""
    from fetchbox.modules.trending.service import Group, TrendingService
    from fetchbox.providers.metadata import TitleSummary

    tony = {"tmdb_id": 1329016, "name": "Tony", "year": 2026}

    class Stub:
        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            if year not in (None, 2026) or "Tony" not in q:
                return []
            return [TitleSummary(kind=kind, **tony)]  # type: ignore[arg-type]

        async def movie(self, tmdb_id: int) -> Any:
            return SimpleNamespace(
                alt_titles=[], translated_titles=["Tony - Diario di un giovane cuoco"]
            )

    svc = object.__new__(TrendingService)
    svc.discovery = Stub()
    hit = await svc._by_name("movie", Group("k", "Tony Diario Di Un Giovane Cuoco", 2025))
    assert hit is not None and hit.tmdb_id == 1329016


async def test_of_two_films_of_the_name_the_one_of_its_year() -> None:
    """Two films of one name a year apart (a 2025 film, its 2026 remake): the release's
    year picks, whichever TMDB lists first; a year apart only when there's no exact one."""
    from fetchbox.modules.trending.service import Group, TrendingService
    from fetchbox.providers.metadata import TitleSummary

    remake = {"tmdb_id": 2, "name": "The Long Night Home", "year": 2026}
    original = {"tmdb_id": 1, "name": "The Long Night Home", "year": 2025}

    class Stub:
        def __init__(self, films: list[dict[str, Any]]) -> None:
            self.films = films

        async def search(self, q: str, kind: str, year: int | None) -> list[Any]:
            return [TitleSummary(kind=kind, **f) for f in self.films]  # type: ignore[arg-type]

    svc = object.__new__(TrendingService)
    svc.discovery = Stub([remake, original])
    hit = await svc._by_name("movie", Group("k", "The Long Night Home", 2025))
    assert hit is not None and hit.tmdb_id == 1
    hit = await svc._by_name("movie", Group("k", "The Long Night Home", 2026))
    assert hit is not None and hit.tmdb_id == 2
    svc.discovery = Stub([remake])  # only a year apart: still found
    hit = await svc._by_name("movie", Group("k", "The Long Night Home", 2025))
    assert hit is not None and hit.tmdb_id == 2


def test_a_plugin_kinds_release_is_which_title() -> None:
    """Comics' (any plugin kind's) names: the very name, its year, else the newest of the
    name (what's out this week is of the running series); else the best fit of names."""
    from types import SimpleNamespace as H

    from fetchbox.plugin.trending import pick

    dracula = [H(ref="1974", name="Dracula", year=1974), H(ref="2025", name="Dracula", year=2025),
               H(ref="1993", name="Dracula", year=1993)]  # fmt: skip
    assert pick("Dracula", None, dracula).ref == "2025"  # no year: the newest
    assert pick("Dracula", 1974, dracula).ref == "1974"  # its year
    assert pick("Dracula", 1975, dracula).ref == "1974"  # a year apart
    assert pick("Dracula", 2010, dracula) is None  # none near its year
    # not the very name: the best fit, by a clear margin
    batman = [H(ref="a", name="Absolute Batman", year=2024), H(ref="b", name="Batman", year=2016)]
    assert pick("Absolute Batman Annual", 2025, batman).ref == "a"
    assert pick("Superman", 2025, batman) is None


def test_a_plugin_kinds_old_match_is_looked_at_again_once() -> None:
    from fetchbox.modules.trending.models import TrendingMatch
    from fetchbox.modules.trending.service import MATCHER, _before_picking

    old = TrendingMatch(kind="comics", key="dracula|", matched=True,
                        found={"hit": {"ref": "4050-1", "name": "Dracula"}})  # fmt: skip
    assert _before_picking(old)  # (found before: matched again)
    assert not _before_picking(TrendingMatch(kind="comics", key="k", matched=True,
                                             found={"hit": {}, "matcher": MATCHER}))  # fmt: skip
    chosen = {"hit": {"ref": "4050-1"}, "chosen": True}
    assert not _before_picking(TrendingMatch(kind="comics", key="k", matched=True, found=chosen))
    movie = {"summary": {"tmdb_id": 1}}  # (movies and shows: as before)
    assert not _before_picking(TrendingMatch(kind="movie", key="k", matched=True, found=movie))


def test_an_issues_year_is_its_own_not_its_series() -> None:
    from types import SimpleNamespace as H

    from fetchbox.plugin.trending import pick

    saga = [H(ref="2012", name="Saga", year=2012), H(ref="1990", name="Saga", year=1990)]
    assert pick("Saga", 2023, saga) is None  # (a series of 2023: none)
    # issue #61 of 2023: the latest Saga started by then
    assert pick("Saga", 2023, saga, numbered=True).ref == "2012"
    later = [H(ref="2030", name="Saga", year=2030)]
    assert pick("Saga", 2023, later, numbered=True) is None  # (started after it: not it)
    clevatess = [H(ref="4050-176480", name="Clevatess: The King of Dark Beasts, the Baby, "
                   "and the Undead Hero", year=2025)]  # fmt: skip
    name = "Clevatess - The King of Dark Beasts, the Baby, and the Undead Hero"
    assert pick(name, 2028, clevatess, numbered=True).ref == "4050-176480"  # (its v05)


class _TwoKinds:
    """Books (reads "Author - Title") and Comics (reads "Name v01"), as the plugins do."""

    def kinds(self) -> list[tuple[str, str, tuple[int, ...]]]:
        return [("books", "Books", (7000,)), ("comics", "Comics", (7030,))]

    def parse(self, kind: str, name: str) -> Any:
        from fetchbox.modules.trending.names import Read

        if kind == "comics" and " v01" in name:
            title = name.split(" v01")[0]
            return Read(f"{title.lower().replace(' ', '')}|", title, None, "#1", None)
        if kind == "books" and " - " in name and " v01" not in name:
            title = name.split(" - ", 1)[1]
            return Read(f"{title.lower().replace(' ', '')}|", title, None, None, None)
        return None

    def claims(self, kind: str, name: str) -> bool:
        return kind == "comics" and " v01" in name

    async def find(self, kind: str, label: str, year: Any, numbered: bool = False) -> Any:
        return None


async def test_a_release_another_plugin_kind_reads_is_that_kinds(server: Running) -> None:
    """A manga volume an indexer files under Books is Comics' (read again, it moves); one
    neither reads goes; a card moved by hand stays where it was moved."""
    from fetchbox.core.db import utcnow
    from fetchbox.modules.trending.models import TrendingRelease

    trending = server.app.state.trending
    before = trending.plugins
    trending.plugins = _TwoKinds()
    try:
        now = utcnow()
        async with trending.db.sessionmaker() as s:
            names = [("x|", "Flashlight v01"), ("dune|", "Frank Herbert - Dune"),
                     ("odd|", "Odd Light Novel 2"), ("mine|", "Some One - Mine")]  # fmt: skip
            for key, name in names:
                s.add(TrendingRelease(kind="books", key=key, source_id="x", name=name, label=name,
                                      first_seen=now, last_seen=now, leechers=5))  # fmt: skip
            await s.commit()
        await trending._reread()
        assert [g.key for g in await trending.groups("comics", "week")] == ["flashlight|"]
        assert sorted(g.key for g in await trending.groups("books", "week")) == ["dune|", "mine|"]
        # "Choose the title" in Comics, for a Books card: it moves there, and stays
        hit = {"hit": {"ref": "4050-1", "name": "Mine", "year": 2026}}
        await trending.move("books", "mine|", "comics", hit)
        await trending._reread()
        assert sorted(g.key for g in await trending.groups("comics", "week")) == [
            "flashlight|",
            "mine|",
        ]
        assert [g.key for g in await trending.groups("books", "week")] == ["dune|"]
        assert await trending._moved() == {("books", "mine|"): "comics"}
        m = await trending.matches("comics", ["mine|"])
        assert m["mine|"]["hit"]["ref"] == "4050-1"
    finally:
        trending.plugins = before


async def test_moving_a_card_is_only_between_plugin_kinds(c: httpx.AsyncClient) -> None:
    hit = {"ref": "4050-1", "name": "Mine"}
    r = await c.post("/trending/match", json={"kind": "movie", "key": "k", "hit": hit,
                                               "to_kind": "comics"})  # fmt: skip
    assert r.status_code == 422


def test_comics_manga_is_its_own_list() -> None:
    from fetchbox.modules.trending.router import trending_item
    from fetchbox.modules.trending.service import Group

    def card(label: str, m: dict[str, Any], sample: str = "") -> Any:
        g = Group(key=label.lower(), label=label, sample=sample or label)
        return trending_item(g, m, {}, unidentified=not m, kind="comics")

    anilist = {"hit": {"ref": "anilist-1", "name": "FlashLight", "facts": ["Manga", "AniList"]}}
    viz = {"hit": {"ref": "4050-2", "name": "One Piece", "facts": ["Viz", "Manga", "112 issues"]}}
    image = {"hit": {"ref": "4050-3", "name": "Saga", "facts": ["Image", "72 issues"]}}
    assert card("FlashLight", anilist).anime and card("One Piece", viz).anime
    assert not card("Saga", image).anime
    # not identified: its releases' Japanese name says so
    assert card("黒猫と魔女の教室", {}, "黒猫と魔女の教室 第01-16巻 [Kuroneko vol 01-16]").anime
    assert not card("Topolino N.3660", {}).anime


def test_a_manga_volume_not_identified_is_manga() -> None:
    from fetchbox.modules.trending.router import is_manga

    assert is_manga(None, "Flashlight v01 (2026) (Digital) (Rillant)", identified=False)
    assert is_manga(None, "13DL.APP-Kanojo ga koushaku-tei ni itta riyu vol 01-11.rar",
                    identified=False)  # fmt: skip
    assert not is_manga(None, "Saga 061 (2023) (Digital) (Zone-Empire)", identified=False)
    assert not is_manga(None, "Wall Street Journal Friday December 4, 2026", identified=False)
    # identified: what its match says, not its releases' volumes
    assert not is_manga(["Image", "6 issues"], "Saga v01 (2014) (Digital)")
    assert is_manga(["Viz", "Manga"], "One Piece 1201")
