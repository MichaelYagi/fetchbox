"""The subtitles a release comes with: kept beside the video in your languages (named for
Plex), or deleted with the rest of the download when turned off."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from fetchbox.modules.library.release_subtitles import Keep, describe, pick
from fetchbox.providers.download_clients import DownloadClientError
from fetchbox.providers.download_clients.builtin import BuiltinClient
from tests.conftest import Running
from tests.fake_torznab import Item
from tests.pipeline import Fakes, _indexer, standard_hd
from tests.torrents import Made, make_torrent, seeder, until

MOVIE = "Movie.2020.1080p.mkv"


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("Movie.2020.1080p.srt", (None, False, False)),  # its own name: no language
        ("Subs/English.srt", ("en", False, False)),
        ("Subs/2_English.srt", ("en", False, False)),
        ("Subs/3_French.srt", ("fr", False, False)),
        ("Movie.2020.1080p.eng.forced.srt", ("en", True, False)),
        ("Movie.2020.1080p.en.hi.srt", ("en", False, True)),  # hi beside a language: SDH
        ("Movie.2020.1080p.hi.srt", ("hi", False, False)),  # alone: Hindi
        ("Subs/4_English_SDH.srt", ("en", False, True)),
        ("Movie.2020.1080p.pt-BR.srt", ("pt-br", False, False)),
        ("Subs/Brazilian.Portuguese.srt", ("pt-br", False, False)),
        ("Subs/English/1.srt", ("en", False, False)),  # the folder says it
        ("The.Cat.in.the.Hat.srt", (None, False, False)),  # a title's words aren't languages
    ],
)
def test_a_subtitles_language_from_its_name(name: str, want: tuple[Any, bool, bool]) -> None:
    assert describe(name, MOVIE) == want


def test_which_are_kept_and_their_names() -> None:
    files = [MOVIE, "Subs/2_English.srt", "Subs/3_English.srt", "Subs/4_English_SDH.srt",
             "Subs/5_French.srt", "Subs/6_English_Forced.srt", "Subs/7_German.srt"]  # fmt: skip
    assert pick(files, MOVIE, [MOVIE], ["en", "fr"], movie=True) == [
        Keep("Subs/2_English.srt", "en.srt"),
        Keep("Subs/3_English.srt", "en.2.srt"),
        Keep("Subs/4_English_SDH.srt", "en.sdh.srt"),
        Keep("Subs/6_English_Forced.srt", "en.forced.srt"),
        Keep("Subs/5_French.srt", "fr.srt"),
    ]  # German isn't one of the languages
    assert pick(files, MOVIE, [MOVIE], [], movie=True) == []


def test_one_without_a_language_is_the_main_one_only_when_alone() -> None:
    assert pick([MOVIE, "Movie.srt"], MOVIE, [MOVIE], ["fr", "en"], movie=True) == [
        Keep("Movie.srt", "fr.srt")
    ]
    assert pick([MOVIE, "a.srt", "b.srt"], MOVIE, [MOVIE], ["en"], movie=True) == []


def test_a_sub_and_its_idx_are_one() -> None:
    assert pick([MOVIE, "x.sub", "x.idx"], MOVIE, [MOVIE], ["en"], movie=True) == [
        Keep("x.idx", "en.idx"),
        Keep("x.sub", "en.sub"),
    ]


def test_each_episode_gets_its_own() -> None:
    eps = ["S/Show.S01E01.720p.mkv", "S/Show.S01E02.720p.mkv"]
    files = [*eps, "Subs/Show.S01E01.720p/2_English.srt", "Subs/Show.S01E02.720p/2_English.srt",
             "Subs/Show.S01E02.French.srt", "Subs/English.srt"]  # fmt: skip
    assert pick(files, eps[1], eps, ["en", "fr"], movie=False) == [
        Keep("Subs/Show.S01E02.720p/2_English.srt", "en.srt"),
        Keep("Subs/Show.S01E02.French.srt", "fr.srt"),
    ]  # a loose English.srt in a pack: whose? not guessed


def test_a_movie_with_extras_keeps_the_loose_ones() -> None:
    videos = [MOVIE, "Featurettes/Making.Of.mkv"]
    files = [*videos, "Subs/English.srt", "Featurettes/Making.Of.en.srt"]
    assert pick(files, MOVIE, videos, ["en"], movie=True) == [Keep("Subs/English.srt", "en.srt")]


# ---- end to end: a season pack with its subtitles ------------------------------------------

PACK = "Severance.S01.1080p.WEB-DL.DDP5.1.H.264-NTb"
KB = 1024
EP = "Severance.S01E0{n}.1080p.WEB-DL.DDP5.1.H.264-NTb"


@pytest.fixture
def made(tmp_path: Path) -> Made:
    files = {f"{EP.format(n=n)}.mkv": (100 + n) * KB for n in (1, 2)}
    for n in (1, 2):
        files[f"Subs/{EP.format(n=n)}/2_English.srt"] = 2 * KB
        files[f"Subs/{EP.format(n=n)}/3_French.srt"] = 2 * KB
    return make_torrent(tmp_path / "seedroot", PACK, files)


@pytest.fixture
async def seed(made: Made) -> AsyncIterator[BuiltinClient]:
    s = await seeder(made)
    yield s
    await s.stop()


@pytest.fixture(autouse=True)
def fast(server: Running) -> None:
    server.app.state.downloads.poll_interval = 0.1
    server.app.state.library.sweep_interval = 0.2


async def _import_pack(c: httpx.AsyncClient, fakes: Fakes, server: Running, made: Made,
                       seed: BuiltinClient) -> dict[str, Any]:  # fmt: skip
    await _indexer(c, fakes, "one", [Item(PACK, magnet=made.magnet, infohash=made.info_hash,
                                         size=2_000_000_000, category=5040)])  # fmt: skip
    body = {"kind": "series", "tmdb_id": 95396, "monitor_mode": "all",
            "profile_id": await standard_hd(c), "search": False}  # fmt: skip
    t = (await c.post("/titles", json=body)).json()
    res = (await c.get("/releases", params={"title_id": t["id"], "season": 1})).json()
    [rel] = [x for x in res["releases"] if x["candidate"]["title"] == PACK]
    assert (await c.post("/grabs", json={"release_id": rel["release_id"]})).status_code == 201

    async def downloading() -> bool:
        return any(d["status"] == "downloading" for d in (await c.get("/downloads")).json())

    await until(downloading, within=20)
    engine = next(x for x in server.app.state.downloads.clients.values()
                  if isinstance(x, BuiltinClient))  # fmt: skip

    async def imported() -> bool:
        with contextlib.suppress(DownloadClientError):
            engine.connect_peer(made.info_hash, "127.0.0.1", seed.listen_port or 0)
        imports = (await c.get("/imports")).json()
        return bool(imports) and imports[0]["status"] == "imported"

    await until(imported, within=90)
    files = (await c.get(f"/titles/{t['id']}/files")).json()
    return {f["relative_path"]: f for f in files}


async def test_a_packs_subtitles_are_kept_beside_their_episodes(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, made: Made, seed: BuiltinClient,
    settings: Any,
) -> None:  # fmt: skip
    files = await _import_pack(c, fakes, server, made, seed)
    library = settings.downloads_dir / "TV"
    for rel, f in files.items():
        n = 1 if "S01E01" in rel else 2
        assert [(s["suffix"], s["plugin"]) for s in f["sidecars"]] == [("en.srt", "fetchbox")]
        beside = library / Path(rel).with_suffix(".en.srt")
        assert beside.read_bytes() == made.payload[f"Subs/{EP.format(n=n)}/2_English.srt"]
        assert not (library / Path(rel).with_suffix(".fr.srt")).exists()  # not a language of yours
    hist = (await c.get("/history", params={"limit": 100})).json()["items"]
    added = [h for h in hist if h["type"] == "sidecar_added"]
    assert len(added) == 2 and all(h["data"]["plugin"] == "fetchbox" for h in added)


async def test_turned_off_they_go_with_the_download(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, made: Made, seed: BuiltinClient,
    settings: Any,
) -> None:  # fmt: skip
    r = await c.patch("/system/config", json={"subtitles": {"keep": False}})
    assert r.status_code == 200 and r.json()["config"]["subtitles"]["languages"] == ["en"]
    files = await _import_pack(c, fakes, server, made, seed)
    assert all(f["sidecars"] == [] for f in files.values())
    visible = [p for p in (settings.downloads_dir / "TV").rglob("*.srt")
               if ".incomplete" not in p.parts]  # fmt: skip
    assert visible == []


async def test_the_languages_setting(c: httpx.AsyncClient) -> None:
    cfg = (await c.get("/system/config")).json()["config"]["subtitles"]
    assert cfg == {"keep": True, "languages": ["en"]}
    r = await c.patch("/system/config", json={"subtitles": {"languages": ["FR", "en", "fr"]}})
    assert r.json()["config"]["subtitles"]["languages"] == ["fr", "en"]
    r = await c.patch("/system/config", json={"subtitles": {"languages": ["xx"]}})
    assert r.status_code == 422 and "unknown language" in r.text
    r = await c.patch("/system/config", json={"subtitles": {"languages": []}})
    assert r.status_code == 422
    langs = (await c.get("/system/subtitle-languages")).json()
    assert {"code": "pt-br", "name": "Portuguese (Brazil)"} in langs
