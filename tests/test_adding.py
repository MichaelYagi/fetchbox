"""Adding any kind of title in the background (``?background=true``): checked at once
(known quality profile, not already in the library), then added by a job that asks its
source; a source that's busy or down is asked again later; what can't be added is said in
the bell of who added it."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from fetchbox.modules.media.adding import FAILED, JOB, NO_ANSWER
from tests.conftest import Running
from tests.pipeline import Fakes
from tests.test_musicbrainz import ARTIST, fake_mb
from tests.torrents import until

DUNE = 438631


async def _profile(c: httpx.AsyncClient, name: str = "1080p") -> str:
    return str(
        next(p["id"] for p in (await c.get("/quality-profiles")).json() if p["name"] == name)
    )


async def _done(c: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    async def finished() -> bool:
        return (await c.get(f"/jobs/{job_id}")).json()["status"] in ("succeeded", "failed")

    await until(finished)
    out: dict[str, Any] = (await c.get(f"/jobs/{job_id}")).json()
    return out


def _told(server: Running) -> list[tuple[list[str], str, str]]:
    said: list[tuple[list[str], str, str]] = []

    async def notify(users: list[str], kind: str, text: str) -> None:
        said.append((users, kind, text))

    server.app.state.adds.notify = notify
    return said


async def test_a_movie_in_the_background(c: httpx.AsyncClient, fakes: Fakes) -> None:
    body = {"kind": "movie", "tmdb_id": DUNE, "profile_id": await _profile(c), "search": False}
    r = await c.post("/titles", params={"background": "true", "name": "Dune"}, json=body)
    assert r.status_code == 202, r.text
    job = await _done(c, r.json()["job_id"])
    assert job["type"] == JOB and job["status"] == "succeeded", job
    tid = job["result"]["title_id"]
    t = (await c.get(f"/titles/{tid}")).json()
    assert (t["kind"], t["tmdb_id"]) == ("movie", DUNE)
    # already there: said at once (409), nothing queued
    again = await c.post("/titles", params={"background": "true"}, json=body)
    assert again.status_code == 409 and "already in the library" in again.text
    # no such profile: said at once too
    bad = await c.post("/titles", params={"background": "true"},
                       json={**body, "tmdb_id": 1, "profile_id": "nope"})  # fmt: skip
    assert bad.status_code in (404, 422), bad.text


async def test_a_series_in_the_background(c: httpx.AsyncClient, fakes: Fakes) -> None:
    body = {"kind": "series", "tmdb_id": 95396, "profile_id": await _profile(c),
            "monitor_mode": "all", "search": False}  # fmt: skip
    r = await c.post("/titles", params={"background": "true"}, json=body)
    assert r.status_code == 202, r.text
    job = await _done(c, r.json()["job_id"])
    tid = job["result"]["title_id"]
    # its page first (one TMDB request); its seasons and episodes from a job right after
    assert (await c.get(f"/titles/{tid}")).json()["kind"] == "series"

    async def episodes() -> bool:
        return (await c.get(f"/titles/{tid}")).json()["episodes"]["episodes"] == 19

    await until(episodes)
    assert (await c.get(f"/titles/{tid}")).json()["episodes"]["monitored"] == 19  # (all)


async def test_just_that_episode_in_the_background(c: httpx.AsyncClient, fakes: Fakes) -> None:
    body = {"kind": "series", "tmdb_id": 95396, "profile_id": await _profile(c),
            "monitor_episode": {"season": 1, "episode": 3}, "search": False}  # fmt: skip
    r = await c.post("/titles", params={"background": "true"}, json=body)
    tid = (await _done(c, r.json()["job_id"]))["result"]["title_id"]

    async def episodes() -> bool:
        return (await c.get(f"/titles/{tid}")).json()["episodes"]["episodes"] == 19

    await until(episodes)
    t = (await c.get(f"/titles/{tid}")).json()
    assert t["monitor_mode"] == "none" and t["episodes"]["monitored"] == 1


async def test_tmdb_down_is_asked_again_and_said_at_the_end(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    from fetchbox.core.errors import ProblemError

    adds = server.app.state.adds
    said = _told(server)
    payload = {"op": "movie", "name": "Dune", "user": "u1", "actor": {"type": "user", "id": "u1"},
               "args": {"tmdb_id": DUNE, "profile_id": await _profile(c), "monitored": True,
                        "minimum_availability": "released", "search_after": None,
                        "destination_id": None, "title_folder": None}}  # fmt: skip
    fakes.tmdb.fail_next = [503] * 20
    with pytest.raises(ProblemError):  # down: the job tries again later, saying nothing
        await adds.run(payload)
    assert said == []
    with pytest.raises(ProblemError):  # down at the last try: said
        await adds.run(payload, last=True)
    assert said == [(["u1"], "add_failed", NO_ANSWER.format(name="Dune"))]
    fakes.tmdb.fail_next = []
    assert (await adds.run(payload))["added"] is True  # up again: added


async def test_one_its_source_doesnt_know_is_said(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    said = _told(server)
    hd = await _profile(c)
    r = await c.post("/titles", params={"background": "true", "name": "Nothing"},
                     json={"kind": "movie", "tmdb_id": 999999, "profile_id": hd})  # fmt: skip
    job = await _done(c, r.json()["job_id"])
    assert job["result"]["added"] is False
    # (added with the root key: no one's bell) the job's words say why
    assert job["result"]["why"] and said == []
    payload = {"op": "movie", "name": "Nothing", "user": "u1",
               "args": {"tmdb_id": 999999, "profile_id": hd, "monitored": True}}  # fmt: skip
    out = await server.app.state.adds.run(payload)
    assert out["added"] is False
    assert said == [(["u1"], "add_failed", FAILED.format(name="Nothing", why=out["why"]))]


async def test_an_artist_in_the_background(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    profile = await _profile(c, "Lossless")
    r = await c.post("/music/artists", params={"background": "true", "name": "Portishead"},
                     json={"mbid": ARTIST, "profile_id": profile})  # fmt: skip
    assert r.status_code == 202, r.text
    job = await _done(c, r.json()["job_id"])
    tid = job["result"]["title_id"]
    # its page first; its albums from a job right after (many MusicBrainz requests)
    assert (await c.get(f"/titles/{tid}")).json()["name"] == "Portishead"

    async def catalogue() -> bool:
        return (await c.get(f"/titles/{tid}")).json()["albums"]["albums"] == 91

    await until(catalogue)
    monitored = {a["name"] for a in (await c.get(f"/titles/{tid}/albums")).json()
                 if a["wanted"]["monitored"]}  # fmt: skip
    assert monitored == {"Dummy", "Portishead", "Third"}  # (as the mode says: all studio albums)
    again = await c.post("/music/artists", params={"background": "true"},
                         json={"mbid": ARTIST, "profile_id": profile})  # fmt: skip
    assert again.status_code == 409


def test_the_bells_words_in_every_language() -> None:
    from fetchbox.core.wording import notice

    for text in (FAILED.format(name="Dune", why="TMDB has no such title"),
                 NO_ANSWER.format(name="Dune")):  # fmt: skip
        for lang in ("ja", "ru"):
            worded = notice(text, lang)
            assert worded != text and "Dune" in worded, (lang, text)
    # the one that says why keeps the why
    assert "TMDB has no such title" in notice(
        FAILED.format(name="Dune", why="TMDB has no such title"), "ja"
    )
