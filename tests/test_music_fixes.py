"""Music details: an album found by its name is the album (not an interview disc of the
same name), the download email names the album, and an artist added for one album shows
that album's cover."""

from __future__ import annotations

import json

import httpx

from fetchbox.modules.notifications.service import EVENTS
from fetchbox.providers.metadata.musicbrainz import MusicBrainzClient
from tests.conftest import Running
from tests.test_musicbrainz import ARTIST, FIX, fake_mb

JOSHUA_TREE = "6f3e9fa6-be7a-3de8-a2b2-2072ece8a54d"  # the 1987 album
DUMMY = "48140466-cff6-3222-bd55-63c27e43190d"


async def test_an_album_by_name_is_the_album_not_an_interview_disc() -> None:
    """MusicBrainz's real answer for The Joshua Tree by U2: a 2006 interview disc and the
    1987 album both score 100, the interview listed first."""
    body = json.loads((FIX / "joshua_tree_search.json").read_text(encoding="utf-8"))
    assert body["release-groups"][0]["secondary-types"] == ["Interview"]  # (listed first)
    mb = MusicBrainzClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)), interval=0
    )
    found = await mb.find_album("U2", "The Joshua Tree")
    await mb.aclose()
    assert found is not None
    artist, album = found
    assert (album.id, album.kind, artist.name) == (JOSHUA_TREE, "album", "U2")
    assert album.release_date is not None and album.release_date.year == 1987


def test_the_download_email_names_the_album() -> None:
    make = EVENTS["import.completed"][2]
    subject, body, level = make({
        "name": "U2", "year": 1976, "quality": "FLAC-24bit",
        "path": "U2/The Joshua Tree (1987)/01 - Where the Streets Have No Name.flac",
        "album": {"name": "The Joshua Tree", "year": 1987, "tracks": 11, "songs": None},
    })  # fmt: skip
    assert subject == "Downloaded The Joshua Tree (1987) by U2"
    assert body == "11 tracks · FLAC-24bit\nU2/The Joshua Tree (1987)" and level == "success"
    subject, body, _ = make({
        "name": "Blur", "quality": "FLAC", "path": "Blur/Song 2 (1997)/01 - Song 2.flac",
        "album": {"name": "Song 2", "year": 1997, "tracks": 1, "songs": ["Song 2"]},
    })  # fmt: skip
    assert subject == "Downloaded Song 2 by Blur" and body.startswith("1 track · FLAC")
    # a movie: as before
    subject, body, _ = make({"name": "Dune", "year": 2021, "path": "Dune (2021)/Dune.mkv",
                             "quality": "WEBDL-1080p"})  # fmt: skip
    assert subject == "Downloaded Dune (2021)" and body == "Dune (2021)/Dune.mkv\nWEBDL-1080p"


async def test_an_artist_added_for_an_album_never_shows_its_cover(
    c: httpx.AsyncClient, server: Running
) -> None:
    music = server.app.state.music
    music.transport, music.interval = fake_mb(), 0
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": DUMMY,
                                          "search": False})  # fmt: skip
    assert r.status_code == 201, r.text
    t = (await c.get(f"/titles/{r.json()['id']}")).json()
    # the artist's page is the artist's (their photo, fetched next): the album's cover is
    # in their list of albums
    assert "/release-group/" not in str(t["poster_url"])
