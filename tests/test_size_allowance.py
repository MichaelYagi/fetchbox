"""File sizes: the default limits per quality, and each media type's size allowance (TV
1.5 by default: episodes run bigger per minute than movies), plugin types included."""

from __future__ import annotations

from typing import Any, ClassVar

import httpx
import pytest

from fetchbox.modules.profiles.qualities import default_size
from fetchbox.modules.releases.decision import (
    Candidate,
    DecisionContext,
    SeasonInfo,
    Target,
    WantedEpisode,
    decide,
)
from fetchbox.providers.indexers import ReleaseCandidate
from fetchbox_plugin import KindDeclarationError, Plugin, Qualities
from tests.conftest import Running
from tests.pipeline import standard_hd
from tests.test_decision import hd
from tests.test_plugin_upgrades import Strips

GB = 1_000_000_000


def as_gb(mb_per_min: float | None) -> float | None:
    """MB per minute as GB for a 2-hour movie (as Settings shows them)."""
    return None if mb_per_min is None else round(mb_per_min * 120 / 1024, 1)


@pytest.mark.parametrize(
    ("quality", "gb"),
    [
        ("WEBDL-1080p", (1, 4, 8)),
        ("WEBRip-1080p", (1, 4, 8)),
        ("Bluray-1080p", (4, 8, 15)),
        ("WEBDL-720p", (0.7, 2, 4)),
        ("WEBDL-2160p", (10, 20, 50)),
    ],
)
def test_default_sizes_for_a_2_hour_movie(quality: str, gb: tuple[float, ...]) -> None:
    s = default_size(quality)
    assert (as_gb(s.min), as_gb(s.preferred), as_gb(s.max)) == gb


def movie(minutes: int = 120) -> Target:
    return Target("movie", ("Dune",), 2021, "en", runtime_minutes=minutes)


def episode(minutes: int = 45) -> Target:
    return Target("series", ("Severance",), 2022, "en", runtime_minutes=minutes,
                  episodes=(WantedEpisode(1, 1),), seasons={1: SeasonInfo(9, True)})  # fmt: skip


def codes(name: str, target: Target, size: float, **ctx: Any) -> list[str]:
    cx = DecisionContext(profile=hd(), **ctx)
    d = decide(Candidate(title=name, size=int(size), seeders=50), target, cx)
    return [r.code for r in d.rejections]


def test_tv_gets_half_as_much_again_per_minute() -> None:
    """A 3.5 GB 45-minute episode (a usual 1080p WEB one) is fine; the same rate for a
    movie (9.3 GB for 2 hours) is above its 8 GB."""
    assert codes("Severance.S01E01.1080p.WEB-DL-GRP", episode(), 3.5 * GB) == []
    assert codes("Dune.2021.1080p.WEB-DL-GRP", movie(), 9.3 * GB) == ["size_too_large"]
    # the episode's limit: 8 GB / 120 min x 45 min x 1.5 = 4.5 GB (4.6 billion bytes)
    assert codes("Severance.S01E01.1080p.WEB-DL-GRP", episode(), 4.7 * GB) == ["size_too_large"]
    # its smallest grows too: 1 GB x 45/120 x 1.5 = 0.56 GB
    assert codes("Severance.S01E01.1080p.WEB-DL-GRP", episode(), 0.5 * GB) == ["size_too_small"]


def test_an_allowance_set_in_download_rules_wins() -> None:
    name = "Severance.S01E01.1080p.WEB-DL-GRP"
    assert codes(name, episode(), 3.5 * GB, size_allowance=1) == ["size_too_large"]
    assert codes("Dune.2021.1080p.WEB-DL-GRP", movie(), 12 * GB, size_allowance=2) == []


async def test_the_allowance_in_settings(c: httpx.AsyncClient) -> None:
    rules = (await c.get("/system/config")).json()["config"]["rules"]
    assert rules["series"]["size_allowance"] is None  # the default: 1.5 for TV
    two = {"series": {"size_allowance": 2}, "movie": {"size_allowance": 1.2}}
    r = await c.patch("/system/config", json={"rules": two})
    assert r.status_code == 200, r.text
    rules = (await c.get("/system/config")).json()["config"]["rules"]
    assert (rules["series"]["size_allowance"], rules["movie"]["size_allowance"]) == (2, 1.2)
    bad = await c.patch("/system/config", json={"rules": {"movie": {"size_allowance": 0}}})
    assert bad.status_code == 422


async def test_the_size_preview_takes_the_type(c: httpx.AsyncClient) -> None:
    pid = await standard_hd(c)
    release = {"title": "Severance.S01E01.1080p.WEB-DL-GRP", "size": int(3.5 * GB)}
    body: dict[str, Any] = {"releases": [release], "runtime_minutes": 45}
    r = await c.post(f"/quality-profiles/{pid}/evaluate", json=body)
    assert r.json()[0]["size_ok"] is False  # as the sizes are: over 3 GB for 45 minutes
    r = await c.post(f"/quality-profiles/{pid}/evaluate", json={**body, "kind": "series"})
    assert r.json()[0]["size_ok"] is True  # TV's allowance


def test_a_plugin_declares_sizes_or_not() -> None:
    assert Qualities(["CBZ"]).sizes == {}
    assert Qualities(["CBZ", "PDF"], sizes={"CBZ": (5, None)}).sizes == {"CBZ": (5.0, None)}
    with pytest.raises(KindDeclarationError):
        Qualities(["CBZ"], sizes={"EPUB": (1, 2)})
    with pytest.raises(KindDeclarationError):
        Qualities(["CBZ"], sizes={"CBZ": (10, 2)})


class Sized(Strips):
    id = "sized"
    name = "Sized"
    qualities = Qualities(["CBZ", "CBR"], sizes={"CBZ": (10, 100)})  # MB per issue


class SizedPlugin(Plugin):
    id = "sized"
    name = "Sized"
    contributes: ClassVar[list[type[Any]]] = [Sized]


async def test_a_plugins_sizes_times_its_allowance(server: Running, c: httpx.AsyncClient) -> None:
    await server.app.state.plugins.host.load(SizedPlugin)
    try:
        tid = (await c.post("/plugins/kinds/sized/titles", json={"ref": "saga"})).json()["id"]
        pipeline = server.app.state.plugin_pipeline
        title = await server.app.state.media.get_title(tid)
        kind = server.app.state.plugin_titles.kind("sized")[0]
        rows = await pipeline._rows(tid)
        details = pipeline._details(title, rows)

        def rel(name: str, mb: float | None) -> ReleaseCandidate:
            return ReleaseCandidate(title=name, size=None if mb is None else int(mb * 1_000_000),
                                    info_hash=name.encode().hex()[:40].ljust(40, "0"))  # fmt: skip

        async def picked(found: list[ReleaseCandidate]) -> list[str]:
            picks = await pipeline.decide(title, kind, details, rows, found)
            return sorted(p.candidate.title for p in picks)

        found = [rel("Saga 1 tiny.cbz", 2), rel("Saga 1.cbz", 50), rel("Saga 2 huge.cbz", 150),
                 rel("Saga 2 any.cbr", 900), rel("Saga 2 unknown.cbz", None)]  # fmt: skip
        # CBZ: 10 to 100 MB; CBR declares nothing (any size); an unknown size isn't judged
        assert await picked(found) == ["Saga 1.cbz", "Saga 2 any.cbr", "Saga 2 unknown.cbz"]
        twice = {"kinds": {"sized": {"size_allowance": 2}}}
        r = await c.patch("/system/config", json={"rules": twice})
        assert r.status_code == 200, r.text
        assert "Saga 2 huge.cbz" in await picked(found)  # 150 MB: under 100 x 2
    finally:
        await server.app.state.plugins.host.unload("sized")


async def test_a_plugin_title_too_says_found_but_not_taken(
    server: Running, c: httpx.AsyncClient
) -> None:
    """A plugin type's title: what its sizes turned down is counted, and the title's own
    allowance or any size takes it."""
    from fetchbox.modules.releases.refusals import summarize

    await server.app.state.plugins.host.load(SizedPlugin)
    try:
        tid = (await c.post("/plugins/kinds/sized/titles", json={"ref": "saga"})).json()["id"]
        pipeline = server.app.state.plugin_pipeline
        kind = server.app.state.plugin_titles.kind("sized")[0]
        rows = await pipeline._rows(tid)
        huge = ReleaseCandidate(title="Saga 1 huge.cbz", size=250_000_000, seeders=90,
                                info_hash="e" * 40)  # fmt: skip

        async def run() -> tuple[list[str], list[Any]]:
            title = await server.app.state.media.get_title(tid)
            refused: list[Any] = []
            picks = await pipeline.decide(title, kind, pipeline._details(title, rows), rows,
                                          [huge], refused=refused)  # fmt: skip
            return [p.candidate.title for p in picks], refused

        picks, refused = await run()
        assert picks == [] and [r.reasons for r in refused] == [("size_too_large",)]
        s = summarize("Saga", refused, 0)
        assert s and s["allowance_needed"] == 2.5  # 250 MB is 2.5 x 100 MB
        await c.patch(f"/titles/{tid}", json={"size_allowance": 3})
        assert (await run())[0] == ["Saga 1 huge.cbz"]
        await c.patch(f"/titles/{tid}", json={"size_allowance": None, "any_size": True})
        assert (await run())[0] == ["Saga 1 huge.cbz"]
    finally:
        await server.app.state.plugins.host.unload("sized")
