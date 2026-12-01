"""Import an existing library: scan (read-only), review, apply (files recorded in place)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from fetchbox.modules.library.existing import folder_hints
from tests.conftest import Running
from tests.pipeline import Fakes, standard_hd
from tests.torrents import until

KB = 1024


def _write(root: Path, rel: str, size: int = 50 * KB) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)


async def _job(c: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {}

    async def done() -> bool:
        nonlocal out
        out = (await c.get(f"/jobs/{job_id}")).json()
        return out["status"] in ("succeeded", "failed")

    await until(done, within=30)
    assert out["status"] == "succeeded", out
    return out


async def _dest(c: httpx.AsyncClient, kind: str) -> dict[str, Any]:
    out: dict[str, Any] = next(
        d for d in (await c.get("/destinations")).json() if d["media_kind"] == kind
    )
    return out


def test_folder_hints() -> None:
    assert folder_hints("Dune (2021) {tmdb-438631}") == {
        "tmdb_id": 438631, "title": "Dune", "year": 2021}  # fmt: skip
    assert folder_hints("Severance (2022) [tvdbid-371980]")["tvdb_id"] == 371980
    assert folder_hints("Amélie (2001)") == {"title": "Amélie", "year": 2001}
    h = folder_hints("Dune.2021.1080p.BluRay.x264-GRP")
    assert h["title"] == "Dune" and h["year"] == 2021
    assert folder_hints("Some Film")["year"] is None


async def test_scan_then_import_movies(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    dest = await _dest(c, "movie")
    root = Path(dest["path"])
    _write(root, "Dune (2021) {tmdb-438631}/Dune (2021) Bluray-1080p.mkv", 300 * KB)
    _write(root, "Dune (2021) {tmdb-438631}/Sample/dune-sample.mkv")
    _write(root, "Dune (2021) {tmdb-438631}/Dune (2021).nfo")
    _write(root, "Amélie (2001) 720p.mkv")  # a loose file
    _write(root, "Totally Unknown Film (1999)/film.avi")
    _write(root, "Empty Folder/notes.txt")
    before = sorted(p.as_posix() for p in root.rglob("*"))

    r = await c.post("/library/scan", json={"destination_id": dest["id"]})
    assert r.status_code == 202, r.text
    scan = (await _job(c, r.json()["id"]))["result"]
    assert sorted(p.as_posix() for p in root.rglob("*")) == before  # read-only
    items = {i["folder"]: i for i in scan["items"]}
    assert sorted(items) == ["Amélie (2001) 720p.mkv", "Dune (2021) {tmdb-438631}",
                             "Totally Unknown Film (1999)"]  # fmt: skip
    dune = items["Dune (2021) {tmdb-438631}"]
    assert dune["confidence"] == "exact" and dune["match"]["tmdb_id"] == 438631
    assert [f["path"] for f in dune["files"]] == [
        "Dune (2021) {tmdb-438631}/Dune (2021) Bluray-1080p.mkv"  # no sample
    ]
    assert dune["status"] == "new" and dune["quality"] == "Bluray-1080p"
    amelie = items["Amélie (2001) 720p.mkv"]
    assert amelie["match"]["tmdb_id"] == 194 and amelie["confidence"] == "high"
    unknown = items["Totally Unknown Film (1999)"]
    assert unknown["match"] is None and unknown["confidence"] == "none"
    assert scan["counts"] == {"new": 3, "in_library": 0, "imported": 0}

    profile = await standard_hd(c)
    body = {
        "destination_id": dest["id"],
        "items": [
            {"folder": i["folder"], "files": [f["path"] for f in i["files"]],
             "tmdb_id": i["match"]["tmdb_id"], "profile_id": profile}
            for i in (dune, amelie)
        ],
    }  # fmt: skip
    r = await c.post("/library/import", json=body)
    assert r.status_code == 202, r.text
    res = (await _job(c, r.json()["id"]))["result"]
    assert [a["name"] for a in res["added"]] == ["Dune", "Amélie"] and res["files"] == 2
    assert res["skipped"] == []
    assert sorted(p.as_posix() for p in root.rglob("*")) == before  # nothing moved

    t = (await c.get(f"/titles/{res['added'][0]['title_id']}")).json()
    w = t["wanted"][0]
    assert w["state"] == "acquired" and w["cutoff_met"]  # Bluray-1080p meets Standard HD
    assert w["next_search_at"] is not None  # no search right away
    [f] = (await c.get(f"/titles/{t['id']}/files")).json()
    assert f["relative_path"] == dune["files"][0]["path"] and f["link_mode"] == "existing"
    hist = (await c.get(f"/titles/{t['id']}/history")).json()["items"]
    assert [h["type"] for h in hist] == ["imported"] and hist[0]["data"]["existing"]
    a = (await c.get(f"/titles/{res['added'][1]['title_id']}")).json()["wanted"][0]
    assert a["state"] == "acquired" and not a["cutoff_met"]  # 720p: upgradable

    # scanning again: both already imported; importing again changes nothing
    again = (await _job(c, (await c.post("/library/scan",
              json={"destination_id": dest["id"]})).json()["id"]))["result"]  # fmt: skip
    assert again["counts"] == {"new": 1, "in_library": 0, "imported": 2}
    res2 = (await _job(c, (await c.post("/library/import", json=body)).json()["id"]))["result"]
    assert res2["files"] == 0 and all(not x["new"] for x in res2["added"])


async def test_import_a_series_by_episode(c: httpx.AsyncClient, fakes: Fakes) -> None:
    dest = await _dest(c, "series")
    root = Path(dest["path"])
    show = "Severance (2022) {tvdb-371980}"
    _write(root, f"{show}/Season 01/Severance - S01E01 - Good News.mkv")
    _write(root, f"{show}/Season 01/Severance.S01E02.1080p.WEB-DL-NTb.mkv")
    _write(root, f"{show}/Season 02/Severance.S02E01E02.720p.HDTV.x264-GRP.mkv")
    _write(root, f"{show}/Extras/Behind the scenes.mkv")
    scan = (await _job(c, (await c.post("/library/scan",
            json={"destination_id": dest["id"]})).json()["id"]))["result"]  # fmt: skip
    [item] = scan["items"]
    assert item["match"]["tmdb_id"] == 95396 and item["confidence"] == "exact"  # by tvdb id
    assert len(item["files"]) == 4

    body = {"destination_id": dest["id"], "items": [
        {"folder": item["folder"], "files": [f["path"] for f in item["files"]],
         "tmdb_id": 95396, "profile_id": await standard_hd(c), "monitor_mode": "all"}]}  # fmt: skip
    res = (await _job(c, (await c.post("/library/import", json=body)).json()["id"]))["result"]
    assert res["files"] == 3  # the extra matched no episode
    tid = res["added"][0]["title_id"]
    seasons = (await c.get(f"/titles/{tid}/episodes")).json()
    eps = {(s["number"], e["number"]): e["wanted"] for s in seasons for e in s["episodes"]}
    got = {k for k, w in eps.items() if w["state"] == "acquired"}
    assert got == {(1, 1), (1, 2), (2, 1), (2, 2)}
    assert eps[(1, 3)]["state"] == "missing" and eps[(1, 3)]["monitored"]
    files = (await c.get(f"/titles/{tid}/files")).json()
    multi = next(f for f in files if "S02E01E02" in f["relative_path"])
    assert len(multi["wanted_item_ids"]) == 2


async def test_scan_needs_a_folder_and_a_known_destination(c: httpx.AsyncClient) -> None:
    r = await c.post("/library/scan", json={"destination_id": "nope"})
    assert r.status_code == 404
    r = await c.post("/library/import", json={"destination_id": "nope", "items": []})
    assert r.status_code == 422


async def _eps(c: httpx.AsyncClient, tid: str) -> dict[tuple[int, int], dict[str, Any]]:
    seasons = (await c.get(f"/titles/{tid}/episodes")).json()
    return {(s["number"], e["number"]): e["wanted"] for s in seasons for e in s["episodes"]}


async def test_a_shows_episodes_already_in_its_folder_count(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Added with "Only new episodes" to a folder that already had its episodes (from
    before Fetchbox): they're in the library, not missing, and stay not wanted (nothing
    searched or upgraded). By name, however named; then by Plex; never guessed."""
    from fetchbox.providers.media_servers import MediaLink

    # the library check Fetchbox runs once it starts: on a slow machine it can come late,
    # beside this test's own looks (counting Plex's answers twice); run by hand below
    existing = server.app.state.existing
    scheduled_check = existing.rescan_all

    async def not_now(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"titles": 0, "adopted": 0, "titles_with_files": 0, "unplaced": 0}

    monkeypatch.setattr(existing, "rescan_all", not_now)

    body = {"kind": "series", "tmdb_id": 95396, "monitor_mode": "future",
            "profile_id": await standard_hd(c), "search": False}  # fmt: skip
    r = await c.post("/titles", json=body)
    assert r.status_code in (200, 201), r.text
    tid = r.json()["id"]
    folder = Path((await c.get(f"/titles/{tid}/folder")).json()["path"])
    root = Path((await _dest(c, "series"))["path"])
    rel = folder.relative_to(root).as_posix()
    _write(root, f"{rel}/Season 01/Severance - S01E01 - Good News About Hell.mkv")
    _write(root, f"{rel}/Season 01/severance.s01e02.720p.hdtv.x264-grp.mkv")
    _write(root, f"{rel}/Season 02/S02E03.mkv")
    _write(root, f"{rel}/Season 01/In Perpetuity.mkv", size=77 * KB)  # only Plex knows
    _write(root, f"{rel}/Season 01/Behind the scenes.mkv")  # nothing places it
    _write(root, f"{rel}/Season 01/sample.mkv")  # a sample: not even looked at
    eps = await _eps(c, tid)
    assert eps[(1, 1)]["state"] == "missing" and not eps[(1, 1)]["monitored"]  # as it was

    asked: list[str] = []

    async def plex(kind: str, guids: list[str], name: str, year: int | None) -> Any:
        asked.append(name)  # once for the whole show
        # the same name but another size: not this file
        files = {"In Perpetuity.mkv": (1, 3, 77 * KB), "Behind the scenes.mkv": (1, 4, 1)}
        return "Plex", MediaLink(url="x", files=files)

    server.app.state.existing.link_lookup = plex
    out = (await c.post(f"/titles/{tid}/rescan")).json()
    assert (out["adopted"], out["by_plex"]) == (4, 1) and asked == ["Severance"]
    assert out["unplaced"] == [f"{rel}/Season 01/Behind the scenes.mkv"]
    eps = await _eps(c, tid)
    got = {k for k, w in eps.items() if w["state"] == "acquired"}
    assert got == {(1, 1), (1, 2), (1, 3), (2, 3)}
    assert not any(eps[k]["monitored"] for k in got)  # "Only new episodes" is untouched
    files = (await c.get(f"/titles/{tid}/files")).json()
    assert {f["link_mode"] for f in files} == {"existing"}  # where they were
    assert (folder / "Season 01" / "In Perpetuity.mkv").exists()  # not moved or renamed
    t = (await c.get(f"/titles/{tid}")).json()
    assert t["episodes"]["acquired"] == 4

    # again: nothing new to count (the extra nothing places is asked about again: Plex
    # may have matched it since)
    asked.clear()
    assert (await c.post(f"/titles/{tid}/rescan")).json()["adopted"] == 0
    assert asked == ["Severance"]
    _write(root, f"{rel}/Season 02/Severance.S02E05.1080p.WEB-DL.mkv")
    out = await scheduled_check()  # the scheduled job
    assert out["adopted"] == 1 and out["unplaced"] == 1
    assert (await _eps(c, tid))[(2, 5)]["state"] == "acquired"
    # the activity entry is written in the background: give it a moment (slow runners)
    for _ in range(50):
        rows = (await c.get("/activity", params={"limit": 50})).json()["items"]
        if any("already there" in str(a) for a in rows):
            break
        await asyncio.sleep(0.1)
    assert any("already there" in str(a) for a in rows)


async def test_a_movie_already_in_its_folder_counts(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the library check Fetchbox runs once it starts can come late on a slow machine and
    # count the file before this test's own Rescan folder does: not here
    existing = server.app.state.existing

    async def not_now(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"titles": 0, "adopted": 0, "titles_with_files": 0, "unplaced": 0}

    monkeypatch.setattr(existing, "rescan_all", not_now)
    r = await c.post("/titles", json={"tmdb_id": 438631, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    tid = r.json()["id"]
    folder = Path((await c.get(f"/titles/{tid}/folder")).json()["path"])
    root = Path((await _dest(c, "movie"))["path"])
    rel = folder.relative_to(root).as_posix()
    _write(root, f"{rel}/Dune.2021.1080p.BluRay.x264-GRP.mkv", size=900 * KB)
    _write(root, f"{rel}/Dune.2021.trailer.mkv", size=10 * KB)
    out = (await c.post(f"/titles/{tid}/rescan")).json()
    assert out["adopted"] == 1
    [f] = (await c.get(f"/titles/{tid}/files")).json()
    assert f["relative_path"].endswith("BluRay.x264-GRP.mkv")  # the biggest
    assert (await c.get(f"/titles/{tid}")).json()["wanted"][0]["state"] == "acquired"
    # a title with no folder on disk: nothing to do, no error
    r = await c.post("/titles", json={"tmdb_id": 194, "profile_id": await standard_hd(c),
                                      "search": False})  # fmt: skip
    assert (await c.post(f"/titles/{r.json()['id']}/rescan")).json()["adopted"] == 0


async def test_two_looks_in_one_folder_take_turns(server: Running) -> None:
    """Rescan folder while the scheduled check looks at the same title: one after the
    other, never both at once (both would count the same files)."""
    existing = server.app.state.existing
    inside, most = 0, 0

    async def slow(title: Any) -> dict[str, Any]:
        nonlocal inside, most
        inside += 1
        most = max(most, inside)
        await asyncio.sleep(0.05)
        inside -= 1
        return {"adopted": 0, "by_plex": 0, "unplaced": [], "folder": None}

    existing._rescan_now = slow
    t = SimpleNamespace(id="T1")
    await asyncio.gather(existing._rescan(t), existing._rescan(t), existing._rescan(t))
    assert most == 1
    other = SimpleNamespace(id="T2")  # another title's folder: no need to wait
    most = 0
    await asyncio.gather(existing._rescan(t), existing._rescan(other))
    assert most == 2


async def test_a_servers_wrong_guess_places_nothing(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A media server may place a file whose name doesn't say wrongly (a real Jellyfin put
    "In Perpetuity.mkv" at season 6, episode 26 of a one-season show): an episode the show
    doesn't have places nothing; the file is listed, not counted."""
    from fetchbox.providers.media_servers import MediaLink

    existing = server.app.state.existing

    async def not_now(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"titles": 0, "adopted": 0, "titles_with_files": 0, "unplaced": 0}

    monkeypatch.setattr(existing, "rescan_all", not_now)
    body = {"kind": "series", "tmdb_id": 95396, "monitor_mode": "future",
            "profile_id": await standard_hd(c), "search": False}  # fmt: skip
    tid = (await c.post("/titles", json=body)).json()["id"]
    folder = Path((await c.get(f"/titles/{tid}/folder")).json()["path"])
    root = Path((await _dest(c, "series"))["path"])
    rel = folder.relative_to(root).as_posix()
    _write(root, f"{rel}/Season 01/In Perpetuity.mkv", size=77 * KB)

    async def jellyfin(kind: str, guids: list[str], name: str, year: int | None) -> Any:
        return "Den", MediaLink(url="x", app="Jellyfin",
                                files={"In Perpetuity.mkv": (6, 26, 77 * KB)})  # fmt: skip

    existing.link_lookup = jellyfin
    out = (await c.post(f"/titles/{tid}/rescan")).json()
    assert out["adopted"] == 0 and out["unplaced"] == [f"{rel}/Season 01/In Perpetuity.mkv"]


async def test_an_import_beside_the_scheduled_look_in_its_folder(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import existing files while the scheduled look in folders gets to the new title
    first (a real race on a slow machine): it isn't recorded twice (it failed, unique
    file), and the import still says the file is in."""
    existing = server.app.state.existing
    adopt = existing._adopt_files

    async def check_first(title: Any, dest: Any, paths: list[str]) -> int:
        out = await existing._rescan_now(title)  # the scheduled look, just before
        assert out["adopted"] == 1
        return int(await adopt(title, dest, paths))

    monkeypatch.setattr(existing, "_adopt_files", check_first)
    dest = await _dest(c, "movie")
    root = Path(dest["path"])
    rel = "Dune (2021) {tmdb-438631}/Dune (2021) Bluray-1080p.mkv"
    _write(root, rel, 300 * KB)
    body = {"destination_id": dest["id"], "items": [{"folder": "Dune (2021) {tmdb-438631}",
            "files": [rel], "tmdb_id": 438631, "profile_id": await standard_hd(c)}]}  # fmt: skip
    res = (await _job(c, (await c.post("/library/import", json=body)).json()["id"]))["result"]
    assert res["skipped"] == [] and res["files"] == 1
    [added] = res["added"]
    assert added["name"] == "Dune" and added["files"] == 1
    [f] = (await c.get(f"/titles/{added['title_id']}/files")).json()
    assert f["relative_path"] == rel
