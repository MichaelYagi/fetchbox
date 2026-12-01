"""TMDB provider against a fake TMDB."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import SecretStr

from fetchbox.core.providers import registry
from fetchbox.providers.metadata import MetadataError
from fetchbox.providers.metadata.tmdb import TmdbProvider, TmdbSettings
from tests.fake_tmdb import V3_KEY, FakeTmdb


def provider(fake: FakeTmdb, key: str = V3_KEY) -> TmdbProvider:
    return TmdbProvider(TmdbSettings(api_key=SecretStr(key)), transport=fake.transport)


async def test_search_and_movie_detail() -> None:
    fake = FakeTmdb()
    p = provider(fake)
    hits = await p.search("dune", "movie", 2021)
    assert [(h.tmdb_id, h.name, h.year) for h in hits] == [(438631, "Dune", 2021)]
    assert hits[0].poster_url and hits[0].poster_url.startswith("https://image.tmdb.org/")
    m = await p.get_movie("438631")
    assert m.imdb_id == "tt1160419" and m.runtime == 155 and m.original_language == "en"
    assert m.release_date == date(2021, 9, 15) and m.genres == ["Science Fiction"]
    # alternate titles: deduplicated, the primary name left out
    assert m.alt_titles == ["Dune: Part One", "Dune : Première partie"]
    sent = fake.requests[-1].url.params
    assert sent["api_key"] == V3_KEY and sent["language"] == "en-US"
    # backdrops come in the same request: ones without text first, then by rating, at most 8
    assert "images" in sent["append_to_response"].split(",")
    assert sent["include_image_language"] == "null,en"
    big = "https://image.tmdb.org/t/p/w1280"
    assert m.backdrop_urls[:3] == [f"{big}/worm.jpg", f"{big}/sand.jpg", f"{big}/more0.jpg"]
    assert len(m.backdrop_urls) == 8 and f"{big}/titled.jpg" not in m.backdrop_urls
    assert (await p.get_movie("194")).backdrop_urls == []  # a title without images
    await p.aclose()


async def test_images_in_the_chosen_language_too() -> None:
    fake = FakeTmdb()
    p = TmdbProvider(TmdbSettings(api_key=SecretStr(V3_KEY), language="fr-FR"),
                     transport=fake.transport)  # fmt: skip
    await p.get_movie("438631")
    assert fake.requests[-1].url.params["include_image_language"] == "null,en,fr"
    await p.aclose()


async def test_v4_token_is_sent_as_bearer() -> None:
    token = "eyJhbGciOiJIUzI1NiJ9.fake.token"
    fake = FakeTmdb(key=token)
    p = provider(fake, token)
    assert (await p.test()).ok
    req = fake.requests[-1]
    assert req.headers["authorization"] == f"Bearer {token}"
    assert "api_key" not in req.url.params


async def test_errors() -> None:
    fake = FakeTmdb()
    bad = provider(fake, "wrong")
    with pytest.raises(MetadataError) as exc:
        await bad.get_movie("438631")
    assert exc.value.kind == "auth"
    res = await bad.test()
    assert not res.ok and "rejected" in res.message

    p = provider(fake)
    with pytest.raises(MetadataError) as exc:
        await p.get_movie("1")
    assert exc.value.kind == "not_found"

    fake.fail_next = [429]  # retried once after Retry-After
    assert (await p.get_movie("438631")).name == "Dune"
    fake.fail_next = [429, 429]
    with pytest.raises(MetadataError) as exc:
        await p.get_movie("438631")
    assert exc.value.kind == "rate_limited"
    fake.fail_next = [500]
    with pytest.raises(MetadataError) as exc:
        await p.get_movie("438631")
    assert exc.value.kind == "unavailable"


async def test_series_with_seasons() -> None:
    p = provider(FakeTmdb())
    s = await p.get_series("95396")
    assert s.tvdb_id == 371980 and s.year == 2022 and not s.ended
    assert [(x.number, x.episode_count) for x in s.seasons] == [(1, 9), (2, 10)]
    assert s.seasons[0].episodes[0].name == "Ep 1"
    assert s.seasons[0].episodes[0].still_url == "https://image.tmdb.org/t/p/w300/s1e1.jpg"
    assert s.seasons[0].episodes[1].still_url is None  # an episode without a still
    assert s.backdrop_urls == []
    assert s.alt_titles == []  # only the primary name, which is excluded


async def test_find_by_external_id() -> None:
    p = provider(FakeTmdb())
    hit = await p.find_by_external_id("imdb", "tt1160419")
    assert hit is not None and hit.kind == "movie" and hit.tmdb_id == 438631
    assert await p.find_by_external_id("imdb", "tt0000001") is None
    with pytest.raises(MetadataError):
        await p.find_by_external_id("imdb", "../movie/1")  # never reaches the URL


def test_registered() -> None:
    assert registry.get("metadata", "tmdb") is TmdbProvider
    schema = registry.settings_schema("metadata", "tmdb")
    assert schema["properties"]["api_key"]["format"] == "password"


def test_title_page_extras_from_tmdb() -> None:
    from fetchbox.providers.metadata.tmdb import _extras, _movie_certification, _tv_certification

    r = {
        "tagline": " Believe the unbelievable. ",
        "vote_average": 8.234,
        "credits": {"cast": [
            {"name": "Keanu Reeves", "character": "Neo", "profile_path": "/k.jpg"},
            {"name": "Nobody", "character": "", "profile_path": None}, {"character": "no name"},
        ]},
        "videos": {"results": [
            {"site": "Vimeo", "type": "Trailer", "key": "v"},
            {"site": "YouTube", "type": "Teaser", "key": "teaser"},
            {"site": "YouTube", "type": "Trailer", "key": "trailer"},
        ]},
    }  # fmt: skip
    out = _extras(r, "R")
    assert out["tagline"] == "Believe the unbelievable." and out["rating"] == 8.2
    assert out["certification"] == "R"
    assert (
        out["trailer_url"] == "https://www.youtube.com/watch?v=trailer"
    )  # a trailer over a teaser
    assert [c["name"] for c in out["cast"]] == ["Keanu Reeves", "Nobody"]
    assert (
        out["cast"][0]["photo_url"].endswith("/w185/k.jpg") and out["cast"][1]["photo_url"] is None
    )
    assert out["cast"][1]["character"] is None
    # nothing given: nothing shown
    assert _extras({}, None) == {"tagline": None, "rating": None, "votes": None,
                                 "certification": None, "cast": [],
                                 "trailer_url": None}  # fmt: skip
    # too few votes: no rating shown (a handful of 10s says little)
    assert _extras({"vote_average": 10, "vote_count": 3}, None)["rating"] is None
    # the US certification first, else any
    rd = {"results": [{"iso_3166_1": "GB", "release_dates": [{"certification": "15"}]},
                      {"iso_3166_1": "US", "release_dates": [{"certification": ""},
                                                             {"certification": "R"}]}]}  # fmt: skip
    assert _movie_certification(rd) == "R"
    assert _movie_certification({"results": rd["results"][:1]}) == "15"
    assert _movie_certification(None) is None
    cr = {
        "results": [{"iso_3166_1": "DE", "rating": "16"}, {"iso_3166_1": "US", "rating": "TV-MA"}]
    }
    assert _tv_certification(cr) == "TV-MA" and _tv_certification({}) is None


async def test_cast_links_to_imdb() -> None:
    fake = FakeTmdb()
    fake.movies[438631] = {**fake.movies[438631], "credits": {"cast": [
        {"id": 1, "name": "Timothée Chalamet", "character": "Paul"},
        {"id": 2, "name": "Rebecca Ferguson", "character": "Jessica"},
        {"id": 3, "name": "Nobody Known"},  # TMDB has no IMDb id for them
        {"name": "No Id"},
    ]}}  # fmt: skip
    fake.people = {1: "nm3154303", 2: "nm0272581", 3: None}
    p = provider(fake)
    m = await p.get_movie("438631")
    assert [(c.name, c.tmdb_id, c.imdb_id) for c in m.cast] == [
        ("Timothée Chalamet", 1, "nm3154303"), ("Rebecca Ferguson", 2, "nm0272581"),
        ("Nobody Known", 3, None), ("No Id", None, None)]  # fmt: skip
    # a person lookup that fails leaves just that person without one
    fake.people = {1: "nm3154303"}
    fake.fail_next = []
    m = await p.get_movie("438631")
    assert [c.imdb_id for c in m.cast] == ["nm3154303", None, None, None]
    await p.aclose()
