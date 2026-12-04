"""Titles in the language people read Fetchbox in: fetched in the background from TMDB
(with a key), TVDB (with a key), Wikidata, Wikipedia and TVmaze; served beside the title,
which itself never changes (its name is what searching and naming use)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from fetchbox.providers.metadata import LocalText, episode_name
from fetchbox.providers.metadata.tvdb import TvdbClient
from tests.conftest import Running
from tests.fake_open import FakeOpen
from tests.fake_tmdb import V3_KEY, FakeTmdb
from tests.pipeline import standard_hd
from tests.test_auth import ui_session


async def _add(c: httpx.AsyncClient, kind: str, tmdb_id: int) -> dict[str, Any]:
    r = await c.post("/titles", json={"kind": kind, "tmdb_id": tmdb_id, "search": False,
                                      "profile_id": await standard_hd(c)})  # fmt: skip
    assert r.status_code in (200, 201), r.text
    return r.json()  # type: ignore[no-any-return]


async def test_nothing_is_fetched_while_everyone_reads_english(
    server: Running, client: httpx.AsyncClient
) -> None:
    server.app.state.discovery.transport = FakeOpen(japanese=True).transport
    await _add(client, "movie", 693134)
    assert await server.app.state.localizer.sweep() == {"titles": {}, "more": False}
    assert (await client.get("/titles/local", params={"language": "ja"})).json() == {}


async def test_without_a_key_wikidata_wikipedia_and_tvmaze(
    server: Running, client: httpx.AsyncClient
) -> None:
    """The name and genres from Wikidata, the summary from Japanese Wikipedia, a show's
    name from TVmaze; the title itself as it was."""
    server.app.state.discovery.transport = FakeOpen(japanese=True).transport
    movie = await _add(client, "movie", 693134)
    show = await _add(client, "series", 95396)
    before = (await client.get(f"/titles/{movie['id']}")).json()
    async with ui_session(server) as ui:
        assert (await ui.patch("/auth/me", json={"language": "ja"})).status_code == 200
    result = await server.app.state.localizer.sweep()
    assert result == {"titles": {"ja": 2}, "more": False}

    names = (await client.get("/titles/local", params={"language": "ja"})).json()
    assert names == {movie["id"]: {"name": "デューン 砂の惑星PART2", "poster_url": None},
                     show["id"]: {"name": "セヴェランス", "poster_url": None}}  # fmt: skip
    text = (await client.get(f"/titles/{movie['id']}/text", params={"language": "ja"})).json()
    assert text["overview"].startswith("『デューン 砂の惑星PART2』")
    assert text["genres"] == ["SF"]  # (Wikidata's "SF映画": SF film)
    # the title itself: unchanged (its name is what searching and naming use)
    assert (await client.get(f"/titles/{movie['id']}")).json() == before
    # fetched: not again until it's old
    assert await server.app.state.localizer.sweep() == {"titles": {"ja": 0}, "more": False}


async def test_with_a_tmdb_key_its_translations_and_episode_names(
    server: Running, client: httpx.AsyncClient
) -> None:
    tmdb = FakeTmdb()
    server.app.state.discovery.transport = tmdb.transport
    await client.patch("/system/config", json={"tmdb": {"api_key": V3_KEY}})
    movie = await _add(client, "movie", 438631)
    show = await _add(client, "series", 95396)
    async with ui_session(server) as ui:
        await ui.patch("/auth/me", json={"language": "ja"})
    await server.app.state.localizer.sweep()

    text = (await client.get(f"/titles/{movie['id']}/text", params={"language": "ja"})).json()
    assert text["name"] == "DUNE/デューン 砂の惑星" and text["overview"] == "砂の惑星で…"
    assert text["genres"] == ["サイエンスフィクション"] and text["tagline"] is None
    assert text["poster_url"] == "https://image.tmdb.org/t/p/w500/ja-dune.jpg"  # the Japanese one
    text = (await client.get(f"/titles/{show['id']}/text", params={"language": "ja"})).json()
    assert text["name"] == "セヴェランス"
    # TMDB's "第2話" is just a number: only real names are kept
    assert text["episodes"] == {"1:1": "おいしい仕事"}
    # no text yet, or never fetched: all empty (the page shows the title's own)
    r = await client.get("/titles/nope/text", params={"language": "ja"})
    assert r.json() == {"name": None, "overview": None, "tagline": None, "genres": [],
                        "episodes": {}, "poster_url": None}  # fmt: skip


async def test_a_source_down_leaves_it_for_later(
    server: Running, client: httpx.AsyncClient
) -> None:
    fake = FakeOpen(japanese=True)
    server.app.state.discovery.transport = fake.transport
    await _add(client, "movie", 693134)
    async with ui_session(server) as ui:
        await ui.patch("/auth/me", json={"language": "ja"})
    fake.down = True
    assert await server.app.state.localizer.sweep() == {"titles": {"ja": 0}, "more": False}
    fake.down = False
    assert await server.app.state.localizer.sweep() == {"titles": {"ja": 1}, "more": False}


async def test_tvdb_a_shows_name_overview_and_episodes() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/login"):
            return httpx.Response(200, json={"data": {"token": "t"}})
        if req.url.path.endswith("/series/371980/translations/jpn"):
            return httpx.Response(
                200, json={"data": {"name": "セヴェランス", "overview": "会社で…"}}
            )
        if req.url.path.endswith("/series/371980/episodes/default/jpn"):
            return httpx.Response(200, json={"data": {"episodes": [
                {"seasonNumber": 1, "number": 1, "name": "おいしい仕事"},
                {"seasonNumber": 1, "number": 2, "name": None},
                {"seasonNumber": 1, "number": 3, "name": "エピソード 3"},
            ]}, "links": {"next": None}})  # fmt: skip
        return httpx.Response(404)

    tvdb = TvdbClient("key", transport=httpx.MockTransport(handle))
    out = await tvdb.local_text(371980, "ja")
    await tvdb.aclose()
    assert out == LocalText(
        name="セヴェランス", overview="会社で…", episodes={"1:1": "おいしい仕事"}
    )


NAMES = [("Episode 4", None), ("第12話", None), ("", None), (" エピソード2 ", None),
         ("おいしい仕事", "おいしい仕事"), ("Episode 4: Return", "Episode 4: Return")]  # fmt: skip


@pytest.mark.parametrize(("name", "kept"), NAMES)
def test_an_episode_named_only_by_its_number_has_no_name(name: str, kept: str | None) -> None:
    assert episode_name(name) == kept


def test_one_sources_text_fills_what_anothers_lacks() -> None:
    a = LocalText(name="A", episodes={"1:1": "x"})
    b = LocalText(name="B", overview="o", genres=["g"], episodes={"1:1": "y", "1:2": "z"})
    assert a.fill(b) == LocalText(name="A", overview="o", genres=["g"],
                                  episodes={"1:1": "x", "1:2": "z"})  # fmt: skip


async def test_search_trending_and_the_title_page_in_japanese(
    server: Running, client: httpx.AsyncClient
) -> None:
    """With a TMDB key, what's found or trending shows its Japanese name, overview and
    poster; a title's details its Japanese words, cast (names and characters) included,
    English where TMDB has none; English readers get the same as ever."""
    tmdb = FakeTmdb()
    tmdb.movies[438631]["credits"] = {"cast": [
        {"id": 1190668, "name": "Timothée Chalamet", "character": "Paul Atreides"},
        {"id": 7, "name": "Nobody Known", "character": "Guard"},
    ]}  # fmt: skip
    tmdb.ja_characters = {"Paul Atreides": "ポール・アトレイデス"}
    tmdb.ja_people = {"Nobody Known": "ノーバディ・ノウン"}  # in the Japanese cast list
    tmdb.aka = {1190668: ["Timothee Chalamet", "ティモシー・シャラメ", "提摩西·夏勒梅"]}
    server.app.state.discovery.transport = tmdb.transport
    await client.patch("/system/config", json={"tmdb": {"api_key": V3_KEY}})

    english = (await client.get("/discovery/movies/438631")).json()
    r = await client.get(
        "/discovery/local", params={"language": "ja", "ids": "movie:438631,movie:194,movie:x"}
    )
    dune = {"name": "DUNE/デューン 砂の惑星", "overview": "砂の惑星で…",
            "poster_url": "https://image.tmdb.org/t/p/w500/ja-dune.jpg"}  # fmt: skip
    assert r.json() == {"movie:438631": dune}

    ja = (await client.get("/discovery/movies/438631", params={"language": "ja"})).json()
    assert ja["name"] == "DUNE/デューン 砂の惑星" and ja["genres"] == ["サイエンスフィクション"]
    assert ja["poster_url"].endswith("/ja-dune.jpg")
    assert [(c["name"], c["character"]) for c in ja["cast"]] == [
        ("ティモシー・シャラメ", "ポール・アトレイデス"),
        ("ノーバディ・ノウン", "Guard"),
    ]
    assert ja["tagline"] == english["tagline"]  # none in Japanese: the English one
    # English: as it was
    assert (await client.get("/discovery/movies/438631")).json() == english
    assert (
        await client.get("/discovery/movies/438631", params={"language": "en"})
    ).json() == english


async def test_a_language_with_a_region(monkeypatch: pytest.MonkeyPatch) -> None:
    """pt-BR: TMDB's Portuguese, Brazil's before Portugal's; Wikidata's Brazilian label,
    else the Portuguese one; Portuguese Wikipedia."""
    from fetchbox.core.reading import READING, Reading
    from fetchbox.providers.metadata.open import OpenProvider
    from fetchbox.providers.metadata.tmdb import TmdbProvider, TmdbSettings

    monkeypatch.setitem(
        READING, "pt-BR", Reading(code="pt-BR", tmdb="pt-BR", tvdb="por", country="BR")
    )
    asked: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        asked.append(req)
        q, path = req.url.params, req.url.path
        if path.endswith("/movie/603"):
            assert q["include_image_language"] == "pt"
            return httpx.Response(200, json={"genres": [], "translations": {"translations": [
                {"iso_639_1": "pt", "iso_3166_1": "PT", "data": {"title": "Matrix (PT)"}},
                {"iso_639_1": "pt", "iso_3166_1": "BR",
                 "data": {"title": "Matrix", "overview": "Neo…"}},
            ]}, "images": {"posters": [{"iso_639_1": "pt", "file_path": "/pt.jpg"},
                                       {"iso_639_1": "en", "file_path": "/en.jpg"}]}})  # fmt: skip
        if path.startswith("/3/genre/"):
            return httpx.Response(200, json={"genres": []})
        if req.url.host == "query.wikidata.org":
            return httpx.Response(200, json={"results": {"bindings": [
                {"item": {"value": "http://www.wikidata.org/entity/Q83495"}}]}})  # fmt: skip
        if req.url.host == "www.wikidata.org":
            assert q["languages"] == "pt-br|pt" and q.get("sitefilter", "ptwiki") == "ptwiki"
            return httpx.Response(200, json={"entities": {"Q83495": {
                "labels": {"pt": {"value": "Matrix (pt)"}, "pt-br": {"value": "Matrix (br)"}},
                "sitelinks": {"ptwiki": {"title": "The Matrix"}}, "claims": {}}}})  # fmt: skip
        if req.url.host == "pt.wikipedia.org":
            return httpx.Response(200, json={"extract": "Matrix é um filme…"})
        return httpx.Response(404)

    tmdb = TmdbProvider(TmdbSettings(api_key=V3_KEY), transport=httpx.MockTransport(handle))
    t = await tmdb.local_text("movie", 603, "pt-BR")
    await tmdb.aclose()
    assert (t.name, t.overview) == ("Matrix", "Neo…")  # Brazil's
    assert t.poster_url and t.poster_url.endswith("/pt.jpg")

    wd = OpenProvider(transport=httpx.MockTransport(handle))
    w = await wd.local_text("movie", "pt-BR", tmdb_id=603)
    await wd.aclose()
    assert (w.name, w.overview) == ("Matrix (br)", "Matrix é um filme…")
    sent = [r for r in asked if r.url.host == "pt.wikipedia.org"]
    assert sent and sent[0].headers["accept-language"] == "pt-br"
