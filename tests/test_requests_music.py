"""Friends and family ask for a song or an album, as Add adds one: that, and nothing else
of the artist's. Ready when it's in; removed in its time: only its album's files (the
artist, their other albums and other people's requests stay); Restore wants it again.
A request for the whole artist is kept while someone's album request for them is on."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, update

from fetchbox.core.db import utcnow
from fetchbox.modules.media.models import Album, WantedItem
from tests.conftest import Running
from tests.pipeline import Fakes
from tests.test_musicbrainz import ARTIST, fake_mb
from tests.test_requests import _age, plex_server, requester  # noqa: F401 (a fixture)

DUMMY = "48140466-cff6-3222-bd55-63c27e43190d"
GLORY_BOX = "19d8fec6-6761-407d-b335-2b610e6063c4"
SOUR_TIMES = "1234a7ae-2af2-4291-aa84-bd0bafe291a1"


def _song(**kw: Any) -> dict[str, Any]:
    return {"kind": "music", "mbid": ARTIST, "name": "Sour Times", "keep": "days",
            "keep_days": 30, "options": {"album_mbid": DUMMY,
                                         "song": {"recording": SOUR_TIMES, "title": "Sour Times"}},
            **kw}  # fmt: skip


def _album(mbid: str, name: str) -> dict[str, Any]:
    return {"kind": "music", "mbid": ARTIST, "name": name, "keep": "days", "keep_days": 30,
            "options": {"album_mbid": mbid}}  # fmt: skip


async def _one(c: httpx.AsyncClient, request_id: str) -> dict[str, Any]:
    for state in ("pending", "approved", "removed", "done", "declined", "cancelled"):
        for r in (await c.get("/requests", params={"state": state})).json():
            if r["id"] == request_id:
                return dict(r)
    raise AssertionError(f"no request {request_id}")


async def _wanted(server: Running) -> dict[str, tuple[bool, str]]:
    """Album id -> (wanted, state), for the albums of the artist."""
    async with server.app.state.fb.db.sessionmaker() as s:
        rows = (
            await s.execute(
                select(Album.mbid, WantedItem.monitored, WantedItem.state).join(
                    WantedItem, WantedItem.album_id == Album.id
                )
            )
        ).all()
    return {m: (mon, st) for m, mon, st in rows if mon or st != "missing"}


async def _arrive(server: Running, album_mbid: str) -> None:
    async with server.app.state.fb.db.sessionmaker() as s:
        album = (await s.execute(select(Album).where(Album.mbid == album_mbid))).scalar_one()
        await s.execute(update(WantedItem).where(WantedItem.album_id == album.id)
                        .values(state="acquired", lock="acquired"))  # fmt: skip
        await s.commit()


async def test_a_song_request_wants_just_that_and_goes_alone(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    svc = server.app.state.requests
    async with requester(server, c) as (sam, _):
        r = await sam.post("/requests", json=_song())
        assert r.status_code == 201, r.text
        song = r.json()
        assert song["state"] == "pending" and song["options"]["album_mbid"] == DUMMY
        assert (await sam.post("/requests", json=_song())).status_code == 409  # asked already
        # the whole album, or another album: other asks
        glory = (await sam.post("/requests", json=_album(GLORY_BOX, "Glory Box"))).json()
        assert glory["state"] == "pending"
        bad = _song(options={"album_mbid": "not-an-id"})
        assert (await sam.post("/requests", json=bad)).status_code == 422

        # approved: the artist (wanting nothing else), Dummy for Sour Times
        r = await c.post(f"/requests/{song['id']}/approve", json={})
        assert r.status_code == 200, r.text
        song = r.json()
        artist = (await c.get(f"/titles/{song['title_id']}")).json()
        assert artist["name"] == "Portishead" and artist["monitor_mode"] == "none"
        assert await _wanted(server) == {DUMMY: (True, "missing")}
        albums = (await c.get(f"/titles/{song['title_id']}/albums")).json()
        assert next(a for a in albums if a["mbid"] == DUMMY)["songs"] == ["Sour Times"]
        assert (await c.post(f"/requests/{glory['id']}/approve", json={})).status_code == 200
        assert set(await _wanted(server)) == {DUMMY, GLORY_BOX}

        # ready once its song is in (not before, not because of another album)
        await _arrive(server, GLORY_BOX)
        await svc.tick()
        assert (await _one(c, song["id"]))["available_at"] is None
        await _arrive(server, DUMMY)
        await svc.tick()
        song = await _one(c, song["id"])
        assert song["available_at"] and song["expires_at"]

        # its time up: only Dummy goes; the artist and Glory Box (another request) stay
        await _age(server, song["id"], expires_at=utcnow() - timedelta(minutes=1))
        assert (await svc.tick())["removed"] == 1
        assert (await _one(c, song["id"]))["state"] == "removed"
        assert (await _one(c, glory["id"]))["state"] == "approved"
        assert [t["name"] for t in (await c.get("/titles")).json()["items"]] == ["Portishead"]
        assert await _wanted(server) == {GLORY_BOX: (True, "acquired")}

        # Restore: Dummy (for Sour Times) wanted again, not searched for (its files are back)
        r = await c.post(f"/requests/{song['id']}/restore")
        assert r.status_code == 200, r.text
        assert set(await _wanted(server)) == {DUMMY, GLORY_BOX}


async def test_a_whole_artist_request_stays_while_an_album_request_is_on(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """Removing a whole artist would take someone's album too: it waits for them."""
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    svc = server.app.state.requests
    async with requester(server, c, "Sam", auto_approve=True) as (sam, _):
        whole = {"kind": "music", "mbid": ARTIST, "name": "Portishead", "keep": "days",
                 "keep_days": 30, "options": {"artist_mode": "none"}}  # fmt: skip
        everything = (await sam.post("/requests", json=whole)).json()
        assert everything["state"] == "approved", everything
    async with requester(server, c, "Alex", auto_approve=True) as (alex, _):
        one = (await alex.post("/requests", json=_album(DUMMY, "Dummy"))).json()
        assert one["state"] == "approved" and one["title_id"] == everything["title_id"]
    await _arrive(server, DUMMY)
    await svc.tick()
    await _age(server, everything["id"], expires_at=utcnow() - timedelta(minutes=1))
    await svc.tick()
    # kept (done, not removed): Alex's Dummy is still theirs
    assert (await _one(c, everything["id"]))["state"] == "done"
    assert (await _one(c, one["id"]))["state"] == "approved"
    assert await _wanted(server) == {DUMMY: (True, "acquired")}
