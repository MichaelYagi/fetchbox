"""Other downloads: what the indexers have, found by any text, and a release downloaded as
it is with no title (Fetchbox couldn't identify it): into the client's Other folder, never
imported, never blocking or searching for anything."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from fetchbox.providers.download_clients.builtin import BuiltinClient
from tests.conftest import Running
from tests.fake_torznab import Item
from tests.pipeline import Fakes, _indexer
from tests.test_downloads_api import engine_of
from tests.test_requests import plex_server, requester  # noqa: F401 - a fixture
from tests.torrents import Made, make_torrent, seeder, until

KURUMI = "FX战士久留美 / FX Senshi Kurumi-chan [09][WebRip 1080p HEVC-10bit AAC]"
DUNE = "Dune.2021.1080p.WEB-DL.DDP5.1.Atmos.H.264-FLUX"
MB = 1024 * 1024
# the torrent's own name (a folder on disk): Windows has no "/" or trailing space in one
TORRENT = "FX Senshi Kurumi-chan [09][WebRip 1080p HEVC-10bit AAC]"
WHEN = "Thu, 03 Dec 2026 10:00:00 +0000"


@pytest.fixture
async def made(tmp_path: Path) -> Made:
    return make_torrent(tmp_path / "seedroot", TORRENT, {f"{TORRENT}.mkv": 2 * MB})


@pytest.fixture
async def seed(made: Made) -> AsyncIterator[BuiltinClient]:
    s = await seeder(made)
    yield s
    await s.stop()


@pytest.fixture(autouse=True)
def fast_poll(server: Running) -> None:
    server.app.state.downloads.poll_interval = 0.1


async def _find(c: httpx.AsyncClient, q: str, kind: str) -> dict[str, Any]:
    r = await c.get("/releases/find", params={"q": q, "kind": kind})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def test_searching_the_indexers_by_text(c: httpx.AsyncClient, fakes: Fakes) -> None:
    await _indexer(c, fakes, "one", [
        Item(KURUMI, seeders=40, peers=70, category=5070),
        Item(KURUMI.replace("[09]", "[08]"), seeders=10, peers=12, category=5070),
        Item(DUNE, seeders=50, peers=90),
        Item("Severance.S02E05.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb", seeders=5, peers=8),
    ])  # fmt: skip
    body = await _find(c, "anything", "movie")
    # a show's episode, found searching movies: the show (Add's dialog for a show)
    show = next(i for i in body["items"] if i["key"] == "severance")
    assert show["summary"]["kind"] == "series" and not show["unidentified"]
    assert body["indexers_searched"] == 1 and body["failures"] == []
    by_key = {i["key"]: i for i in body["items"]}
    # a title Fetchbox knows: added as usual (Add's dialog), its releases listed too
    dune = by_key["dune|2021"]
    assert dune["summary"]["tmdb_id"] == 438631 and not dune["unidentified"]
    # one it doesn't: its releases (one show's two episodes), the busiest first
    kurumi = next(i for i in body["items"] if "Kurumi" in i["name"])
    assert kurumi["unidentified"] and kurumi["summary"] is None
    assert [o["name"] for o in kurumi["offered"]] == [KURUMI, KURUMI.replace("[09]", "[08]")]
    assert kurumi["offered"][0]["quality"] == "WEBRip-1080p" and kurumi["releases"] == 2


async def test_a_release_downloaded_as_it_is(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, made: Made, seed: BuiltinClient
) -> None:
    await _indexer(c, fakes, "one", [Item(KURUMI, magnet=made.magnet, infohash=made.info_hash)])
    item = (await _find(c, "kurumi", "series"))["items"][0]
    r = await c.post("/downloads/other", json={"release_id": item["offered"][0]["release_id"]})
    assert r.status_code == 201, r.text
    folder = r.json()["folder"]
    assert folder and Path(folder).name == "Other"

    async def running() -> bool:
        rows = (await c.get("/downloads")).json()
        return bool(rows) and rows[0]["status"] == "downloading"

    await until(running, within=20)
    d = (await c.get("/downloads")).json()[0]
    assert d["in_library"] is False and d["title_id"] is None
    assert d["save_path"] == folder and d["name"] == KURUMI  # (the release's name)
    engine_of(server).connect_peer(made.info_hash, "127.0.0.1", seed.listen_port or 0)

    async def done() -> bool:
        return bool((await c.get(f"/downloads/{d['id']}")).json()["status"] == "completed")

    await until(done, within=30)
    finished = (await c.get(f"/downloads/{d['id']}")).json()
    # never imported: nothing in the library, the file where it downloaded
    assert finished["imported_to"] is None and finished["in_library"] is False
    assert (Path(folder) / TORRENT / f"{TORRENT}.mkv").is_file() or (
        Path(folder) / f"{TORRENT}.mkv"
    ).is_file()
    assert await server.app.state.media.all_titles() == []  # nothing added to the library
    # removing it with its files: they go (it's the only copy, and you asked)
    r = await c.delete(f"/downloads/{d['id']}", params={"delete_data": True})
    assert r.status_code == 204
    await until(lambda: _gone(Path(folder) / TORRENT), within=10)
    assert (await c.get("/blocklist")).json() == []


async def _gone(p: Path) -> bool:
    return not p.exists()


async def test_one_that_fails_blocks_nothing(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    magnet = "magnet:?xt=urn:btih:" + "ab" * 20  # nobody has it: stays downloading
    await _indexer(c, fakes, "one", [Item(KURUMI, infohash="ab" * 20, magnet=magnet)])
    item = (await _find(c, "kurumi", "series"))["items"][0]
    r = await c.post("/downloads/other", json={"release_id": item["offered"][0]["release_id"]})
    assert r.status_code == 201, r.text
    svc = server.app.state.downloads

    async def added() -> bool:
        return bool(await svc.downloads(None))

    await until(added, within=20)
    d = (await svc.downloads(None))[0]
    await svc.fail(d.id, "broken")
    assert (await c.get(f"/downloads/{d.id}")).json()["status"] == "failed"
    assert (await c.get("/blocklist")).json() == []  # nothing to block it for


async def test_expired_and_who_may(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    r = await c.post("/downloads/other", json={"release_id": "nope"})
    assert r.status_code == 410
    async with requester(server, c) as (ui, _user):  # friends and family: only requests
        assert (await ui.post("/downloads/other", json={"release_id": "x"})).status_code == 403
        assert (await ui.get("/releases/find", params={"q": "dune"})).status_code == 403


async def test_trending_shows_what_it_couldnt_identify_to_download(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await _indexer(c, fakes, "one", [
        Item(KURUMI, seeders=40, peers=70, category=5070, published=WHEN),
        Item(DUNE, seeders=50, peers=90, published=WHEN),
    ])  # fmt: skip
    trending = server.app.state.trending
    await trending.sync()
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    kurumi = next(i for i in shows if "Kurumi" in i["name"])
    assert kurumi["unidentified"] and kurumi["summary"] is None
    r = await c.get("/trending/releases", params={"kind": "series", "key": kurumi["key"]})
    assert r.status_code == 200, r.text
    offered = r.json()["releases"]
    assert [o["name"] for o in offered] == [KURUMI]
    async with requester(server, c) as (ui, _user):  # can't download: not shown to them
        mine = (await ui.get("/trending", params={"kind": "series"})).json()["items"]
        assert all(not i["unidentified"] for i in mine)


async def test_a_release_read_before_links_were_kept(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """After updating, releases Trending read before keep no link: looked for by name."""
    from sqlalchemy import update

    from fetchbox.modules.trending.models import TrendingRelease

    await _indexer(c, fakes, "one", [Item(KURUMI, seeders=40, peers=70, published=WHEN)])
    trending = server.app.state.trending
    await trending.sync()
    async with trending.db.sessionmaker() as s:
        await s.execute(update(TrendingRelease).values(release=None))
        await s.commit()
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    kurumi = next(i for i in shows if "Kurumi" in i["name"])
    r = await c.get("/trending/releases", params={"kind": "series", "key": kurumi["key"]})
    assert [o["name"] for o in r.json()["releases"]] == [KURUMI]


async def test_choosing_the_title_is_remembered(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """ "Not this? Choose the title": a card set to the title you pick (or to none), kept
    for that name: reading again, or matching again, doesn't undo it."""
    await _indexer(c, fakes, "one", [Item(KURUMI, seeders=40, peers=70, published=WHEN)])
    trending = server.app.state.trending
    await trending.sync()
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    kurumi = next(i for i in shows if "Kurumi" in i["name"])
    assert kurumi["unidentified"]
    body = {"kind": "series", "key": kurumi["key"], "tmdb_id": 95396}  # (fake TMDB: Severance)
    r = await c.post("/trending/match", json=body)
    assert r.status_code == 204, r.text
    await trending.sync()  # read and matched again: still the one chosen
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    chosen = next(i for i in shows if i["key"] == kurumi["key"])
    assert chosen["summary"]["tmdb_id"] == 95396 and not chosen["unidentified"]
    # none of them: not identified, for good
    r = await c.post("/trending/match", json={**body, "tmdb_id": None})
    assert r.status_code == 204
    from fetchbox.modules.trending import service

    service.MATCHER += 1  # (a newer matcher retries what it couldn't match: not this)
    try:
        await trending.sync()
    finally:
        service.MATCHER -= 1
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    assert next(i for i in shows if i["key"] == kurumi["key"])["unidentified"]
    async with requester(server, c) as (ui, _user):  # friends and family can't
        assert (await ui.post("/trending/match", json=body)).status_code == 403


async def test_anime_is_its_own_list(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    """TV's Most downloaded without anime, and Anime on its own: a title is anime when
    most of its releases are in the indexers' anime category (5070)."""
    await _indexer(c, fakes, "one", [
        Item(KURUMI, seeders=40, peers=70, category=5070, published=WHEN),
        Item(KURUMI.replace("[09]", "[08]"), seeders=4, peers=7, category=5070, published=WHEN),
        Item("Severance.S02E05.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb", seeders=50, peers=90,
             category=5040, published=WHEN),
    ])  # fmt: skip
    await server.app.state.trending.sync()

    async def names(**q: str) -> list[str]:
        got = (await c.get("/trending", params={"kind": "series", **q})).json()["items"]
        return [i["name"] for i in got]

    everything = await names()
    assert any("Kurumi" in n for n in everything) and "Severance" in everything
    assert await names(anime="exclude") == ["Severance"]
    only = await names(anime="only")
    assert len(only) == 1 and "Kurumi" in only[0]


async def test_a_guess_until_its_answered(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """An unidentified card says what it may be ("Maybe Severance (2022)?"); "None of these"
    stops asking, for good."""
    from sqlalchemy import update

    from fetchbox.modules.trending.models import TrendingMatch
    from fetchbox.modules.trending.service import MATCHER

    await _indexer(c, fakes, "one", [Item(KURUMI, seeders=40, peers=70, published=WHEN)])
    trending = server.app.state.trending
    await trending.sync()
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    kurumi = next(i for i in shows if "Kurumi" in i["name"])
    guess = {"kind": "series", "tmdb_id": 95396, "name": "Severance", "year": 2022}
    async with trending.db.sessionmaker() as s:
        await s.execute(
            update(TrendingMatch)
            .where(TrendingMatch.key == kurumi["key"])
            .values(found={"matcher": MATCHER, "guesses": [guess]})
        )
        await s.commit()
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    card = next(i for i in shows if i["key"] == kurumi["key"])
    assert card["unidentified"] and [g["tmdb_id"] for g in card["guesses"]] == [95396]
    body = {"kind": "series", "key": kurumi["key"], "tmdb_id": None}
    assert (await c.post("/trending/match", json=body)).status_code == 204
    shows = (await c.get("/trending", params={"kind": "series"})).json()["items"]
    card = next(i for i in shows if i["key"] == kurumi["key"])
    assert card["unidentified"] and card["guesses"] == []
