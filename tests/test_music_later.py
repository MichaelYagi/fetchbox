"""A song or album added while MusicBrainz can't be asked (busy, down): accepted at once and
added in the background, tried again and again; one MusicBrainz doesn't have, or that
couldn't be added in the end, said in the bell of who added it."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from fetchbox.modules.media.adding import JOB as ADD_JOB
from fetchbox.modules.media.music import NO_ANSWER, NOT_FOUND, MusicUnavailable
from tests.conftest import Running
from tests.test_musicbrainz import ARTIST, DUMMY, fake_mb


def busy_mb() -> httpx.MockTransport:
    return httpx.MockTransport(lambda _r: httpx.Response(503))


def mb_without_songs() -> httpx.MockTransport:
    """Recorded Portishead; no recording found by any song search."""
    base = fake_mb()

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/recording"):
            return httpx.Response(200, json={"recordings": []})
        return base.handle_request(req)

    return httpx.MockTransport(handle)


async def _profile(c: httpx.AsyncClient) -> str:
    return next(
        p["id"] for p in (await c.get("/quality-profiles")).json() if p["name"] == "Lossless"
    )


def _told(server: Running) -> list[tuple[list[str], str, str]]:
    said: list[tuple[list[str], str, str]] = []

    async def notify(users: list[str], kind: str, text: str) -> None:
        said.append((users, kind, text))

    server.app.state.music.notify = notify
    return said


async def test_accepted_at_once_and_queued(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    music.transport, music.interval = busy_mb(), 0
    body = {"what": "album", "find": {"mbid": DUMMY, "title": "Dummy", "artist": "Portishead"},
            "search": False}  # fmt: skip
    r = await c.post("/music/want-later", json=body)
    assert r.status_code == 202, r.text
    job = (await c.get(f"/jobs/{r.json()['job_id']}")).json()
    assert job["type"] == ADD_JOB
    # added twice before it's done: the one job
    again = await c.post("/music/want-later", json=body)
    assert again.json()["job_id"] == r.json()["job_id"]
    # nothing to find it by: refused
    bad = await c.post("/music/want-later", json={"what": "song", "find": {"title": "Song 2"}})
    assert bad.status_code == 422


async def test_added_once_musicbrainz_answers(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    said = _told(server)
    payload = {"what": "album", "find": {"mbid": DUMMY, "title": "Dummy", "artist": "Portishead"},
        "pick": {"artist_mbid": ARTIST, "album_mbid": DUMMY, "song": None},
               "profile_id": await _profile(c), "user": "u1", "actor": {"type": "user", "id": "u1"},
               "search_after": None}  # fmt: skip
    music.transport, music.interval = busy_mb(), 0
    with pytest.raises(MusicUnavailable):  # busy: the job tries again later, saying nothing
        await music.add_later(payload)
    assert said == []
    music.transport = fake_mb()
    got = await music.add_later(payload)
    assert got["added"] is True
    albums = (await c.get(f"/titles/{got['title_id']}/albums")).json()
    assert [a["name"] for a in albums if a["wanted"]["monitored"]] == ["Dummy"]
    t = (await c.get(f"/titles/{got['title_id']}")).json()
    assert t["mbid"] == ARTIST and t["monitor_mode"] == "none"  # (nothing else of theirs)


async def test_not_on_musicbrainz_is_said(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    music.transport, music.interval = mb_without_songs(), 0
    said = _told(server)
    payload: dict[str, Any] = {
        "what": "song", "find": {"title": "Nowhere Song", "artist": "Portishead"},
        "profile_id": await _profile(c), "user": "u1", "actor": {"type": "user", "id": "u1"},
    }  # fmt: skip
    assert (await music.add_later(payload))["added"] is False
    assert said == [(["u1"], "music_not_found",
                     NOT_FOUND.format(name="Nowhere Song", artist="Portishead"))]  # fmt: skip
    # added with an API key: no one's bell
    said.clear()
    await music.add_later({**payload, "user": None})
    assert said == []


async def test_still_busy_at_the_last_try_is_said(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    music.transport, music.interval = busy_mb(), 0
    said = _told(server)
    payload = {"what": "song", "find": {"title": "Glory Box", "artist": "Portishead"},
               "profile_id": await _profile(c), "user": "u1"}  # fmt: skip
    with pytest.raises(MusicUnavailable):
        await music.add_later(payload, last=True)
    assert said == [(["u1"], "music_failed",
                     NO_ANSWER.format(name="Glory Box", artist="Portishead"))]  # fmt: skip


def test_the_bells_words_in_every_language() -> None:
    from fetchbox.core.wording import notice

    for text in (NOT_FOUND.format(name="Song 2", artist="Blur"),
                 NO_ANSWER.format(name="Song 2", artist="Blur")):  # fmt: skip
        for lang in ("ja", "ru"):
            worded = notice(text, lang)
            assert worded != text and "Song 2" in worded and "Blur" in worded, (lang, text)
