"""Found but not taken: a search for something missing finds well-seeded releases and
takes none for a reason a setting can change. The title says so (once), and its own size
allowance (or any size) takes them next time."""

from __future__ import annotations

from typing import Any

import httpx

from tests.conftest import Running
from tests.fake_torznab import GB, Item
from tests.pipeline import Fakes, _indexer, _movie
from tests.torrents import until

TOO_BIG = "Dune.2021.1080p.WEB-DL.DDP5.1.H.264-HUGE"


def items() -> list[Item]:
    return [
        Item(TOO_BIG, infohash="a" * 40, size=18 * GB, seeders=230),  # WEB 1080p: over 10.6 GB
        Item("Dune.2021.2160p.WEB-DL.HEVC-GRP", infohash="b" * 40, size=20 * GB, seeders=40),
        Item("Dune.2021.1080p.WEB-DL-TINYSEEDS", infohash="c" * 40, size=30 * GB, seeders=2),
        Item("Dunes.2021.1080p.WEB-DL-OTHER", infohash="d" * 40, seeders=500),  # not it
    ]


async def _search(c: httpx.AsyncClient, wid: str) -> dict[str, Any]:
    r = await c.post(f"/wanted/{wid}/search")
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]

    async def done() -> bool:
        return (await c.get(f"/jobs/{job_id}")).json()["status"] in ("succeeded", "failed")

    await until(done, within=20)
    out: dict[str, Any] = (await c.get(f"/jobs/{job_id}")).json()
    return out


async def _refusal_rows(c: httpx.AsyncClient) -> list[dict[str, Any]]:
    rows = (await c.get("/activity", params={"limit": 100})).json()["items"]
    return [a for a in rows if (a["category"], a["action"]) == ("search", "refused")]


async def test_found_but_not_taken_then_allowed_for_the_title(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await _indexer(c, fakes, "one", items())
    movie = await _movie(c)
    tid, wid = movie["id"], movie["wanted"][0]["id"]
    etag = (await c.get(f"/titles/{tid}")).headers.get("ETag")

    job = await _search(c, wid)
    assert job["status"] == "succeeded" and not job["result"].get("grabbed"), job
    got = await c.get(f"/titles/{tid}")
    t = got.json()
    refused = t["refused"]
    # the oversized one and the 4K one (not in the profile); not the 2-seeder one, not
    # the other film
    assert refused["found"] == 2
    assert refused["reasons"] == {"size_too_large": 1, "quality_not_allowed": 1}
    assert refused["best"]["title"] == TOO_BIG and refused["best"]["seeders"] == 230
    assert refused["allowance_needed"] == 2.0  # 18 GB is 1.7 x the largest: x2 takes it
    assert got.headers.get("ETag") == etag  # kept, not a change someone made (same ETag)

    async def told() -> bool:
        return len(await _refusal_rows(c)) == 1

    await until(told, within=5)
    row = (await _refusal_rows(c))[0]
    assert "Found Dune but took none" in row["message"] and "1 too large" in row["message"]

    # the same again: not told twice
    await _search(c, wid)
    assert len(await _refusal_rows(c)) == 1

    # this title only: twice the sizes; the next search takes it
    r = await c.patch(f"/titles/{tid}", json={"size_allowance": 2})
    assert r.status_code == 200 and r.json()["size_allowance"] == 2
    job = await _search(c, wid)
    assert job["result"]["grabbed"] and job["result"]["release_title"] == TOO_BIG
    assert (await c.get(f"/titles/{tid}")).json()["refused"] is None

    # back to its type's setting
    r = await c.patch(f"/titles/{tid}", json={"size_allowance": None})
    assert r.json()["size_allowance"] is None
    assert (await c.patch(f"/titles/{tid}", json={"size_allowance": 0})).status_code == 422


async def test_any_size_for_a_title(c: httpx.AsyncClient, fakes: Fakes) -> None:
    await _indexer(c, fakes, "one", items()[:1])
    movie = await _movie(c)
    assert movie["any_size"] is False and movie["refused"] is None
    r = await c.patch(f"/titles/{movie['id']}", json={"any_size": True})
    assert r.json()["any_size"] is True
    job = await _search(c, movie["wanted"][0]["id"])
    assert job["result"]["release_title"] == TOO_BIG


async def test_nothing_worth_telling(c: httpx.AsyncClient, fakes: Fakes) -> None:
    """Only the wrong film and a 2-seeder: nothing a setting would fix."""
    await _indexer(c, fakes, "one", items()[2:])
    movie = await _movie(c)
    await _search(c, movie["wanted"][0]["id"])
    assert (await c.get(f"/titles/{movie['id']}")).json()["refused"] is None
    assert await _refusal_rows(c) == []
