"""Download rules (Settings > Download rules): words that reject or rank releases, per media
type and for everything, and the defaults new titles get."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from fetchbox.modules.releases.rules import compile_rules, word_pattern
from fetchbox.modules.system.config import RulesConfig
from tests.conftest import Running
from tests.fake_torznab import Item
from tests.pipeline import GB, Fakes, _indexer, _movie, standard_hd


@pytest.mark.parametrize(
    ("word", "title", "hit"),
    [
        ("x265", "Movie.2021.1080p.WEB-DL.x265-GRP", True),
        ("x265", "Movie.2021.1080p.WEB-DL.X265-GRP", True),  # any case
        ("x265", "Movie.2021.1080p.WEB-DL.x2650-GRP", False),  # whole words only
        ("CAM", "Movie.2021.HDCAM.x264-GRP", False),
        ("HDCAM", "Movie.2021.HDCAM.x264-GRP", True),
        ("web dl", "Movie.2021.1080p.WEB-DL-GRP", True),  # whatever separates the words
        ("web dl", "Movie 2021 1080p WEB.DL GRP", True),
        ("REPACK", "Movie.2021.1080p.REPACK.WEB-DL-GRP", True),
    ],
)
def test_words_match_whole_words_whatever_separates_them(word: str, title: str, hit: bool) -> None:
    import re

    assert bool(re.search(word_pattern(word), title, re.I)) is hit


def test_everything_blocks_every_type_and_a_types_own_only_it() -> None:
    cfg = RulesConfig.model_validate({
        "never": ["CAM"],
        "movie": {"never": ["x265"], "must": ["WEB-DL", "BluRay"], "prefer": ["REPACK"],
                  "patterns": [{"pattern": r"\bAtmos\b", "score": 25, "name": "Atmos"}]},
    })  # fmt: skip
    movie, tv = compile_rules(cfg, "movie"), compile_rules(cfg, "series")
    assert "Never, on Everything" in (movie.never_hit("Film.2021.CAM-X") or "")
    assert "Never, on Everything" in (tv.never_hit("Show.S01E01.CAM-X") or "")
    assert "Never, on Movies" in (movie.never_hit("Film.2021.1080p.WEB-DL.x265-X") or "")
    assert tv.never_hit("Show.S01E01.1080p.WEB-DL.x265-X") is None  # only Movies said so
    assert "Must include" in (movie.must_miss("Film.2021.1080p.HDTV-X") or "")
    assert movie.must_miss("Film.2021.1080p.BluRay-X") is None
    assert movie.bonus("Film.2021.1080p.REPACK.WEB-DL.Atmos-X") == 10 + 25
    specs, scores = movie.formats()
    assert [s.name for s in specs] == ["Prefer: REPACK", "Pattern: Atmos"]
    assert sorted(scores.values()) == [10, 25]


async def _releases(c: httpx.AsyncClient, movie: dict[str, Any]) -> list[dict[str, Any]]:
    wid = movie["wanted"][0]["id"]
    out: list[dict[str, Any]] = (await c.get("/releases", params={"wanted_item_id": wid})).json()[
        "releases"
    ]
    return out


async def test_rules_reject_and_rank_releases(c: httpx.AsyncClient, fakes: Fakes) -> None:
    await _indexer(c, fakes, "one", [
        Item("Dune.2021.1080p.WEB-DL.x264-AAA", infohash="a" * 40, seeders=90),
        Item("Dune.2021.1080p.REPACK.WEB-DL.x264-BBB", infohash="b" * 40, seeders=10),
        Item("Dune.2021.1080p.WEB-DL.x264-SHADY", infohash="c" * 40, seeders=500),
        Item("Dune.2021.1080p.WEB-DL.x265-DDD", infohash="d" * 40, seeders=300, size=4 * GB),
    ])  # fmt: skip
    movie = await _movie(c)
    before = await _releases(c, movie)
    assert sum(r["accepted"] for r in before) == 4

    r = await c.patch("/system/config", json={"rules": {
        "never": ["SHADY"], "movie": {"never": ["x265"], "prefer": ["REPACK"]}}})  # fmt: skip
    assert r.status_code == 200, r.text
    after = {x["candidate"]["title"]: x for x in await _releases(c, movie)}
    hdcam = after["Dune.2021.1080p.WEB-DL.x264-SHADY"]
    assert not hdcam["accepted"] and "Never, on Everything" in hdcam["rejections"][0]["message"]
    x265 = after["Dune.2021.1080p.WEB-DL.x265-DDD"]
    assert not x265["accepted"] and "Never, on Movies" in x265["rejections"][0]["message"]
    ranked = [x["candidate"]["title"] for x in await _releases(c, movie) if x["accepted"]]
    # the REPACK first, though the other has nine times the seeders: preferred
    assert ranked == ["Dune.2021.1080p.REPACK.WEB-DL.x264-BBB", "Dune.2021.1080p.WEB-DL.x264-AAA"]
    repack = after["Dune.2021.1080p.REPACK.WEB-DL.x264-BBB"]
    assert {"name": "Prefer: REPACK", "score": 10} in [
        {k: m[k] for k in ("name", "score")} for m in repack["matched_formats"]
    ]

    # TV doesn't get Movies' rule, but does get Everything's
    r = await c.post("/download-rules/preview", json={"kind": "series", "titles": [
        "Show.S01E01.1080p.WEB-DL.x265-X", "Show.S01E01.WEB-DL-SHADY"]})  # fmt: skip
    rows = {x["title"]: x for x in r.json()}
    assert rows["Show.S01E01.1080p.WEB-DL.x265-X"]["rejected"] is None
    assert "Everything" in (rows["Show.S01E01.WEB-DL-SHADY"]["rejected"] or "")


async def test_preview_tries_draft_rules_on_recent_names(
    c: httpx.AsyncClient, fakes: Fakes
) -> None:
    await _indexer(c, fakes, "one", [Item("Dune.2021.1080p.WEB-DL.x264-AAA", infohash="a" * 40)])
    movie = await _movie(c)
    await _releases(c, movie)  # a search: its results are the recent names
    draft = {"movie": {"must": ["BluRay"], "prefer": ["x264"]}}
    r = await c.post("/download-rules/preview", json={"kind": "movie", "rules": draft})
    [row] = r.json()
    assert row["title"] == "Dune.2021.1080p.WEB-DL.x264-AAA"
    assert "Must include" in (row["rejected"] or "") and row["bonus"] == 10
    saved = (await c.get("/system/config")).json()["config"]["rules"]["movie"]
    assert saved["must"] == []  # a draft: nothing saved


async def test_new_titles_get_the_types_defaults(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    hd = await standard_hd(c)

    def ids(kind: str) -> Any:
        return c.get("/quality-profiles", params={"kind": kind})

    profiles = {p["name"]: p["id"] for p in (await ids("movie")).json()}
    tv = {p["name"]: p["id"] for p in (await ids("series")).json()}  # TV's own
    r = await c.patch("/system/config", json={"rules": {
        "movie": {"default_profile_id": hd, "minimum_availability": "in_cinemas",
                  "search_on_add": False},
        "series": {"default_profile_id": tv["720p"], "series_mode": "first_season"},
    }})  # fmt: skip
    assert r.status_code == 200, r.text

    movie = (await c.post("/titles", json={"tmdb_id": 438631})).json()  # nothing chosen
    assert movie["profile_id"] == hd and movie["minimum_availability"] == "in_cinemas"
    assert movie["wanted"][0]["next_search_at"] is not None  # not searched straight away
    show = (await c.post("/titles", json={"kind": "series", "tmdb_id": 95396})).json()
    assert show["profile_id"] == tv["720p"] and show["monitor_mode"] == "first_season"

    # what's chosen for a title still wins
    other = await c.post("/titles", json={"tmdb_id": 194, "profile_id": profiles["2160p"],
                                          "minimum_availability": "released"})  # fmt: skip
    assert other.json()["profile_id"] == profiles["2160p"]
    assert other.json()["minimum_availability"] == "released"
