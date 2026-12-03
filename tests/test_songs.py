"""Songs and albums on their own: found by a search (Deezer's, ranked by popularity), found
on MusicBrainz (a song's single, else the album it came out on), and downloaded alone: the
artist is added wanting nothing else, and of an album only the song's file is downloaded
and filed.

Deezer's and MusicBrainz's answers are recorded from the real services (Song 2, Blur);
the download runs on the real torrent engine (Portishead's Dummy, wanting Sour Times).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from fetchbox.modules.library import music_files as mfiles
from fetchbox.providers.metadata.deezer import Deezer, plain
from fetchbox.providers.metadata.musicbrainz import MusicBrainzClient, find_song
from tests.conftest import Running
from tests.fake_torznab import Item
from tests.pipeline import Fakes, _indexer
from tests.test_music import _album_torrent
from tests.test_music_files import AUDIO
from tests.test_musicbrainz import ARTIST, FIX, fake_mb
from tests.torrents import seeder, until

DEEZER = Path(__file__).parent / "fixtures" / "deezer"
BLUR = "ba853904-ae25-4ebb-89d6-c44cfbd71bd2"
SONG2 = "b39b7227-c271-4ab8-912b-cb1fe2fc0e5e"
DUMMY = "48140466-cff6-3222-bd55-63c27e43190d"
SOUR_TIMES = "1234a7ae-2af2-4291-aa84-bd0bafe291a1"


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def fake_deezer() -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        what = req.url.path.rsplit("/", 1)[-1]
        if what == "track":
            return httpx.Response(200, json=_json(DEEZER / "tracks_song2.json"))
        if what == "album":
            return httpx.Response(200, json=_json(DEEZER / "albums_song2.json"))
        if what == "artist":
            return httpx.Response(200, json=_json(DEEZER / "artists_blur.json"))
        return httpx.Response(404)

    return httpx.MockTransport(handle)


def fake_mb_songs(single: bool = True) -> httpx.MockTransport:
    """Song 2's recording (by its ISRC), its single (when ``single``), its releases."""

    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.path.removeprefix("/ws/2")
        if p.startswith("/isrc/"):
            return httpx.Response(200, json=_json(FIX / "song2_isrc.json"))
        if p == f"/recording/{SONG2}":
            return httpx.Response(200, json=_json(FIX / "song2_recording.json"))
        if p == "/release-group":
            body = _json(FIX / "song2_singles.json")
            if not single:
                body["release-groups"] = []
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    return httpx.MockTransport(handle)


# ---- finding them --------------------------------------------------------------------------


def test_plain_titles() -> None:
    assert plain("Blur (Special Edition)") == "Blur"
    assert plain("Parklife [2012 Remaster]") == "Parklife"
    assert plain("Song 2") == "Song 2"
    assert plain("(What's the Story) Morning Glory?") == "(What's the Story) Morning Glory?"


async def test_deezer_search_one_of_each_and_no_live_takes() -> None:
    dz = Deezer(transport=fake_deezer())
    songs, records, artists = await dz.search("Song 2")
    await dz.aclose()
    assert (songs[0].title, songs[0].artist) == ("Song 2", "Blur")
    assert songs[0].isrc == "GBAYE9600015" and songs[0].cover
    # the 2012 remaster and the Special Edition's copy: the same song, listed once; the
    # Wembley live take: not the song as released
    assert sum(1 for s in songs if s.artist == "Blur") == 1
    assert records[0].kind == "single" and artists[0].name == "Blur" and artists[0].picture


async def test_a_song_comes_from_its_single_else_its_album() -> None:
    mb = MusicBrainzClient(transport=fake_mb_songs(), interval=0)
    p = await find_song(mb, "Song 2", "Blur", "GBAYE9600015")
    assert p is not None
    assert (p.recording_id, p.title, p.artist.id) == (SONG2, "Song 2", BLUR)
    assert (p.album.title, p.album.kind) == ("Song 2", "single")
    # no single of its own (only a remix's): the studio album it came out on, not a
    # compilation or soundtrack it was also on
    mb = MusicBrainzClient(transport=fake_mb_songs(single=False), interval=0)
    p = await find_song(mb, "Song 2", "Blur", "GBAYE9600015")
    await mb.aclose()
    assert p is not None and (p.album.title, p.album.kind) == ("Blur", "album")
    assert p.album.release_date is not None and p.album.release_date.year == 1997


async def test_the_search_shows_songs_albums_and_artists(
    c: httpx.AsyncClient, server: Running
) -> None:
    music = server.app.state.music
    music.transport, music.interval, music.deezer_transport = fake_mb(), 0, fake_deezer()
    r = await c.get("/music/find", params={"q": "Song 2"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["first"] == "songs" and got["problem"] is None
    assert got["songs"][0]["title"] == "Song 2" and got["songs"][0]["artist"] == "Blur"
    assert got["albums"] and got["albums"][0]["cover"]
    # artists are MusicBrainz's (the fake knows Portishead), with no Deezer photo for them
    assert got["artists"][0]["mbid"] == ARTIST and got["artists"][0]["picture"] is None
    # Deezer down: the artists still answer
    music.deezer_transport = httpx.MockTransport(lambda req: httpx.Response(503))
    got = (await c.get("/music/find", params={"q": "Song 2"})).json()
    assert got["songs"] == [] and got["artists"] and "Deezer didn't answer" in got["problem"]


async def test_an_artists_name_puts_the_artist_first(c: httpx.AsyncClient, server: Running) -> None:
    """ "Blur": the band first (Deezer lists two artists called Blur: the popular one
    counts)."""
    music = server.app.state.music
    blur = {"artists": [{"id": BLUR, "name": "Blur", "sort-name": "Blur", "type": "Group",
                         "country": "GB", "score": 100, "life-span": {"begin": "1988"},
                         "disambiguation": "UK alternative rock band"}]}  # fmt: skip

    def mb(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=blur)

    def deezer(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/artist"):
            body = _json(DEEZER / "artists_blur.json")
            body["data"].append({**body["data"][0], "id": 1, "nb_fan": 3})  # a namesake
            return httpx.Response(200, json=body)
        return fake_deezer().handle_request(req)

    music.transport, music.interval = httpx.MockTransport(mb), 0
    music.deezer_transport = httpx.MockTransport(deezer)
    got = (await c.get("/music/find", params={"q": "blur"})).json()
    assert got["first"] == "artists"
    assert got["artists"][0]["name"] == "Blur" and got["artists"][0]["picture"]


# ---- which files ---------------------------------------------------------------------------


def _wt(n: int, name: str) -> mfiles.WantedTrack:
    return mfiles.WantedTrack(f"t{n}", 1, n, name, None)


def test_only_the_songs_files_are_downloaded() -> None:
    every = [_wt(1, "Mysterons"), _wt(2, "Sour Times"), _wt(3, "Strangers")]
    song = [every[1]]
    paths = ["Dummy/01 - Mysterons.flac", "Dummy/02 - Sour Times.flac",
             "Dummy/03 - Strangers.flac", "Dummy/folder.jpg"]  # fmt: skip
    assert mfiles.files_to_skip(paths, every, song) == [paths[0], paths[2]]
    # named another way ("Portishead - Sour Times"): still found by its title
    other = ["x/Portishead - Mysterons.mp3", "x/Portishead - Sour Times.mp3",
             "x/Portishead - Strangers.mp3"]  # fmt: skip
    assert mfiles.files_to_skip(other, every, song) == [other[0], other[2]]
    # not sure which file it is: nothing skipped (filed by its tags afterwards)
    assert mfiles.files_to_skip(["a/track1.flac", "a/track2.flac"], every, song) == []
    # one file for the whole album: a song can't come out of it
    reason = mfiles.files_to_skip(["Dummy/Dummy.flac", "Dummy/Dummy.cue"], every, song)
    assert isinstance(reason, str) and "one file" in reason
    assert mfiles.files_to_skip(paths, every, every) == []  # the whole album: nothing skipped


def test_a_song_is_matched_by_its_title_first() -> None:
    """Another edition, another order: track 2 there is Strangers. By number, the wrong
    song would be filed; by title, the right one."""

    def af(rel: str, number: int, title: str) -> mfiles.AudioFile:
        return mfiles.AudioFile(rel=rel, path=Path(rel), size=1, length_s=3.0, title=title,
                                track=number, disc=1, quality="FLAC", codec="flac")  # fmt: skip

    files = [af("02 - Strangers.flac", 2, "Strangers"), af("03 - Sour Times.flac", 3, "Sour Times")]
    m = mfiles.match_songs(files, [_wt(2, "Sour Times")])
    assert not m.missing and m.pairs["t2"].title == "Sour Times"


# ---- adding and downloading them -----------------------------------------------------------


async def _lossless(c: httpx.AsyncClient) -> str:
    profiles = (await c.get("/quality-profiles")).json()
    lossless = next(p for p in profiles if p["name"] == "Lossless")
    r = await c.patch(f"/quality-profiles/{lossless['id']}", json={"sizes": {"FLAC": {"min": 0}}},
                      headers={"If-Match": lossless["etag"]})  # fmt: skip
    assert r.status_code == 200, r.text
    return str(lossless["id"])


async def test_an_album_on_its_own(c: httpx.AsyncClient, server: Running) -> None:
    """From Trending (an album's MusicBrainz id): that album, nothing else of the artist's;
    then a song of another album; then that whole album: no longer just the song."""
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    profile = await _lossless(c)
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": DUMMY,
                                          "profile_id": profile, "search": False})  # fmt: skip
    assert r.status_code == 201, r.text
    artist = r.json()
    assert artist["monitor_mode"] == "none"
    albums = (await c.get(f"/titles/{artist['id']}/albums")).json()
    assert [a["name"] for a in albums if a["wanted"]["monitored"]] == ["Dummy"]
    # a song of an album, its artist there already: that album wanted, for the song
    glory = "19d8fec6-6761-407d-b335-2b610e6063c4"
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": glory,
                                          "song": {"recording": SOUR_TIMES, "title": "Sour Times"},
                                          "search": False})  # fmt: skip
    assert r.status_code == 201, r.text
    from sqlalchemy import select

    from fetchbox.modules.media.models import Album

    async with music.db.sessionmaker() as s:
        row = (await s.execute(select(Album).where(Album.mbid == glory))).scalar_one()
    assert row.songs == [{"recording": SOUR_TIMES, "title": "Sour Times"}]
    albums = (await c.get(f"/titles/{artist['id']}/albums")).json()
    assert next(a for a in albums if a["mbid"] == glory)["songs"] == ["Sour Times"]
    assert next(a for a in albums if a["mbid"] == DUMMY)["songs"] is None
    assert await music.have(ARTIST, glory, SOUR_TIMES) == "wanted"
    assert await music.have(ARTIST, glory, "another-recording") is None
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": glory,
                                          "search": False})  # fmt: skip
    assert r.status_code == 201
    async with music.db.sessionmaker() as s:
        row = (await s.execute(select(Album).where(Album.mbid == glory))).scalar_one()
    assert row.songs is None  # the whole album now
    albums = (await c.get(f"/titles/{artist['id']}/albums")).json()
    assert sorted(a["name"] for a in albums if a["wanted"]["monitored"]) == ["Dummy", "Glory Box"]


@pytest.mark.parametrize("source", ["torrent", "magnet", "type folders"])
async def test_gate_a_song_downloads_alone(
    c: httpx.AsyncClient, server: Running, fakes: Fakes, tmp_path: Path, source: str
) -> None:
    """Gate: Sour Times wanted, the whole of Dummy offered: only its file is downloaded
    (the engine skips the rest), and only it is filed. A .torrent file says its files
    before anything downloads; a magnet link once it has them (a little of the rest may
    come first: never filed)."""
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    downloads = server.app.state.downloads
    downloads.poll_interval = 0.1
    server.app.state.library.sweep_interval = 0.2
    profile = await _lossless(c)
    music_dest = next(
        d for d in (await c.get("/destinations")).json() if d["media_kind"] == "music"
    )
    if source == "type folders":  # (Settings: a folder per type, Artist/Album/Dummy (1994))
        r = await c.patch("/system/config", json={"music": {"type_folders": True}})
        assert r.status_code == 200, r.text
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": DUMMY,
                                          "song": {"recording": SOUR_TIMES, "title": "Sour Times"},
                                          "profile_id": profile, "search": False})  # fmt: skip
    assert r.status_code == 201, r.text
    artist = r.json()
    dummy = next(a for a in (await c.get(f"/titles/{artist['id']}/albums")).json()
                 if a["name"] == "Dummy")  # fmt: skip
    assert any(t["name"] == "Sour Times" for t in dummy["tracks"])  # an edition with it
    sources = ["flac16_1s.flac", "flac16_2s.flac", "flac16_3s.flac"]
    files = {
        f"{t['number']:02d} - {t['name']}.flac": (AUDIO / sources[i % 3]).read_bytes()
        for i, t in enumerate(dummy["tracks"])
    }
    files["folder.jpg"] = b"\xff\xd8\xff not really"
    song_file = next(k for k in files if k.endswith("Sour Times.flac"))
    whole = sum(len(b) for b in files.values())
    name = "Portishead - Dummy (1994) [FLAC]"
    made = _album_torrent(tmp_path / "seedroot", name, files)
    seed = await seeder(made)
    try:
        how: dict[str, Any] = (
            {"magnet": made.magnet}
            if source == "magnet"
            else {"link": "http://musicidx/dl/0", "torrent": made.torrent}
        )
        await _indexer(c, fakes, "musicidx",
                       [Item(name, size=whole, category=3010, infohash=made.info_hash,
                             **how)])  # fmt: skip
        rel = (await c.get("/releases", params={"wanted_item_id": dummy["wanted"]["id"]})).json()
        best = rel["releases"][0]
        assert best["accepted"], best["rejections"]
        assert (await c.post("/grabs", json={"release_id": best["release_id"]})).status_code == 201

        async def imported() -> bool:
            with contextlib.suppress(Exception):
                engine = next(x for x in downloads.clients.values() if x.kind == "builtin")
                engine.connect_peer(made.info_hash, "127.0.0.1", seed.listen_port or 0)
            albums = (await c.get(f"/titles/{artist['id']}/albums")).json()
            return (
                next(a for a in albums if a["id"] == dummy["id"])["wanted"]["state"] == "acquired"
            )

        try:
            await until(imported, within=60)
        except Exception as exc:  # (what it was doing, to tell why: it happens rarely)
            seen = {
                "downloads": (await c.get("/downloads")).json(),
                "history": (await c.get(f"/titles/{artist['id']}/history")).json(),
            }
            raise AssertionError(f"not imported within 60 s: {exc!r}: {seen}") from None
    finally:
        await seed.stop()

    typed = ["Album"] if source == "type folders" else []
    folder = Path(music_dest["path"]).joinpath("Portishead", *typed, "Dummy (1994)")
    assert sorted(p.name for p in folder.iterdir()) == ["02 - Sour Times.flac"]
    [dl] = (await c.get("/downloads")).json()
    assert await music.have(ARTIST, DUMMY, SOUR_TIMES) == "song"
    if source != "torrent":
        return
    # what was downloaded: the song (and the pieces it shares with its neighbours), not
    # the album; the files were chosen before it started (a .torrent file says them)
    assert dl["size"] < whole / 3, (dl["size"], whole, len(files[song_file]))
    assert not (Path(music_dest["path"]) / ".incomplete" / name / "01 - Mysterons.flac").exists()
    hist = (await c.get(f"/titles/{artist['id']}/history")).json()["items"]
    assert next(h for h in hist if h["type"] == "imported")["data"]["tracks"] == 1
    assert await music.have(ARTIST, DUMMY, None) is None  # (not the whole album)
