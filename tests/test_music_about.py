"""Artists' and albums' words and pictures: Wikipedia's summaries (by the Wikidata items
MusicBrainz links them to), the artist's photo (Deezer's, when that Deezer artist has one
of their albums; else Wikimedia Commons'), never an album's cover unless added for that
album; and a picture chosen for any title (Change picture)."""

from __future__ import annotations

import copy
from typing import Any

import httpx
from sqlalchemy.orm.exc import StaleDataError

from fetchbox.providers.metadata.deezer import Deezer
from fetchbox.providers.metadata.musicbrainz import (
    MusicBrainzClient,
    commons_image,
    cover_url,
    wikidata_of,
)
from fetchbox.providers.metadata.wiki import Wiki
from tests.conftest import Running
from tests.test_musicbrainz import ARTIST, DUMMY, _load, fake_mb

THIRD = "163339ab-813b-3d29-bba8-e1d5acf63cab"
PHOTO = "https://cdn-images.dzcdn.net/images/artist/abc123/1000x1000-000000-80-0-0.jpg"
NAMESAKE = "https://cdn-images.dzcdn.net/images/artist/zzz/1000x1000.jpg"


def _rel(kind: str, url: str) -> dict[str, Any]:
    return {"type": kind, "url": {"resource": url}}


def mb_with_links(seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    """Recorded Portishead, with the links MusicBrainz has: the band's Wikidata item and
    Commons photo, and Dummy's Wikidata item."""
    base = fake_mb()

    def handle(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        p = req.url.path.removeprefix("/ws/2")
        links = req.url.params.get("inc") == "url-rels"
        if links and p == f"/artist/{ARTIST}":
            d = copy.deepcopy(_load("artist"))
            d["relations"] = [  # type: ignore[index]
                _rel("wikidata", "https://www.wikidata.org/wiki/Q191352"),
                _rel("image", "https://commons.wikimedia.org/wiki/File:Portishead_live_2008.jpg"),
                _rel("official homepage", "https://portishead.co.uk/"),
            ]
            return httpx.Response(200, json=d)
        if links and p == "/release-group" and req.url.params.get("artist"):
            d = copy.deepcopy(_load("rgs"))
            for g in d["release-groups"]:  # type: ignore[index]
                if g["id"] == DUMMY:
                    g["relations"] = [_rel("wikidata", "https://www.wikidata.org/wiki/Q1236517")]
            return httpx.Response(200, json=d)
        if links and p == f"/release-group/{DUMMY}":
            return httpx.Response(200, json={"id": DUMMY, "relations": [
                _rel("wikidata", "https://www.wikidata.org/wiki/Q1236517")]})  # fmt: skip
        return base.handle_request(req)

    return httpx.MockTransport(handle)


class FakeWiki:
    """Wikidata's items (their articles in English and Japanese) and Wikipedia's intros:
    Dummy's English article is asked for by its old name (a redirect)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        q = req.url.params
        if req.url.host == "www.wikidata.org" and q.get("action") == "wbgetentities":
            items = {
                "Q191352": {"sitelinks": {"enwiki": {"title": "Portishead (band)"},
                                          "jawiki": {"title": "ポーティスヘッド"}},
                            "claims": {}},
                "Q1236517": {"sitelinks": {"enwiki": {"title": "Dummy (Portishead album)"}},
                             "claims": {}},
            }  # fmt: skip
            want = q["ids"].split("|")
            return httpx.Response(200, json={"entities": {
                i: items.get(i, {"id": i, "missing": ""}) for i in want}})  # fmt: skip
        if req.url.path == "/w/api.php" and q.get("action") == "query":
            titles = q["titles"].split("|")
            if req.url.host == "en.wikipedia.org":
                return httpx.Response(200, json={"query": {
                    "redirects": [{"from": "Dummy (Portishead album)", "to": "Dummy (album)"}],
                    "pages": [
                        {"title": "Portishead (band)",
                         "extract": "Portishead are an English band formed in 1991 in Bristol."},
                        {"title": "Dummy (album)",
                         "extract": "Dummy is the debut studio album by Portishead."},
                    ][: len(titles)],
                }})  # fmt: skip
            if req.url.host == "ja.wikipedia.org":
                page = {
                    "title": "ポーティスヘッド",
                    "extract": "ポーティスヘッドはイギリスのバンド。",
                }
                return httpx.Response(200, json={"query": {"pages": [page]}})
        return httpx.Response(404)


def fake_deezer(albums: list[str]) -> httpx.MockTransport:
    """Deezer knows a Portishead (with these albums) and a namesake of the same name."""

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/search/artist":
            return httpx.Response(200, json={"data": [
                {"id": 7, "name": "Portishead", "picture_xl": NAMESAKE},
                {"id": 8, "name": "Portishead", "picture_xl": PHOTO},
            ]})  # fmt: skip
        if req.url.path == "/artist/7/albums":
            return httpx.Response(200, json={"data": [{"title": "Songs of the Sea"}]})
        if req.url.path == "/artist/8/albums":
            return httpx.Response(200, json={"data": [{"title": t} for t in albums]})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


# ---- the parts ---------------------------------------------------------------------------------


def test_links_musicbrainz_has() -> None:
    e = {"relations": [
        _rel("image", "https://commons.wikimedia.org/wiki/File:Blur_live_29.07.2013_in_Rome.jpg"),
        _rel("wikidata", "https://www.wikidata.org/wiki/Q485820"),
    ]}  # fmt: skip
    assert wikidata_of(e) == "Q485820"
    assert commons_image(e) == "Blur live 29.07.2013 in Rome.jpg"
    assert wikidata_of({}) is None and commons_image({"relations": []}) is None


async def test_albums_come_with_their_wikidata_items() -> None:
    seen: list[httpx.Request] = []
    mb = MusicBrainzClient(transport=mb_with_links(seen), interval=0)
    albums = {a.id: a for a in await mb.albums(ARTIST)}
    assert albums[DUMMY].wikidata == "Q1236517" and albums[THIRD].wikidata is None
    assert seen[0].url.params["inc"] == "url-rels"  # (in the same requests: none more)
    assert await mb.artist_links(ARTIST) == ("Q191352", "Portishead live 2008.jpg")
    assert await mb.album_wikidata(DUMMY) == "Q1236517"


async def test_wikipedias_summaries_by_language() -> None:
    fake = FakeWiki()
    wiki = Wiki(transport=fake.transport)
    got = await wiki.about(["Q191352", "Q1236517", "Q404"], ["en", "ja", "ru"])
    band, dummy = got["Q191352"], got["Q1236517"]
    assert band.text["en"] == (
        "Portishead are an English band formed in 1991 in Bristol.",
        "https://en.wikipedia.org/wiki/Portishead_%28band%29",
    )
    assert band.text["ja"][0] == "ポーティスヘッドはイギリスのバンド。"
    assert "ru" not in band.text  # no article there: nothing (never another language's)
    # asked by its old name, found under the new one
    assert dummy.text["en"][0] == "Dummy is the debut studio album by Portishead."
    assert "Q404" not in got
    # one request for every item, one per language for every article
    assert sum(r.url.host == "www.wikidata.org" for r in fake.requests) == 1
    assert sum(r.url.host == "en.wikipedia.org" for r in fake.requests) == 1


async def test_a_deezer_photo_only_of_the_artist_with_their_albums() -> None:
    dz = Deezer(transport=fake_deezer(["Dummy (Remastered)", "Third"]))
    assert await dz.artist_photo("Portishead", ["Dummy", "Portishead", "Third"]) == PHOTO
    # a namesake, never: none of theirs is one of these
    dz = Deezer(transport=fake_deezer(["Something Else"]))
    assert await dz.artist_photo("Portishead", ["Dummy", "Third"]) is None


# ---- in the library -------------------------------------------------------------------------


async def _profile(c: httpx.AsyncClient) -> str:
    return next(
        p["id"] for p in (await c.get("/quality-profiles")).json() if p["name"] == "Lossless"
    )


def _fakes(server: Running, albums: list[str] | None = None) -> FakeWiki:
    music = server.app.state.music
    music.transport, music.interval = mb_with_links(), 0
    music.deezer_transport = fake_deezer(albums if albums is not None else ["Dummy"])
    wiki = FakeWiki()
    music.wiki_transport = wiki.transport
    return wiki


async def test_an_artist_gets_their_words_and_photo(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    _fakes(server)
    r = await c.post("/music/artists", json={"mbid": ARTIST, "profile_id": await _profile(c)})
    assert r.status_code == 201, r.text
    artist = r.json()
    # never an album's cover: none yet, or its photo already (the job may have run)
    assert artist["poster_url"] in (None, PHOTO)
    await music.describe(artist["id"])  # (the background job, run now)
    t = (await c.get(f"/titles/{artist['id']}")).json()
    assert t["poster_url"] == PHOTO
    assert t["overview"] == "Portishead are an English band formed in 1991 in Bristol."
    assert t["about"]["ja"]["text"] == "ポーティスヘッドはイギリスのバンド。"
    assert t["about"]["en"]["url"] == "https://en.wikipedia.org/wiki/Portishead_%28band%29"
    albums = {a["name"]: a for a in (await c.get(f"/titles/{artist['id']}/albums")).json()}
    assert albums["Dummy"]["about"]["en"]["text"].startswith("Dummy is the debut")
    assert albums["Third"]["about"] == {}
    # the photos to choose from first, then the album covers
    pics = (await c.get(f"/titles/{artist['id']}/pictures")).json()
    assert pics["current"] == pics["automatic"] == PHOTO and not pics["chosen"]
    labels = [o["label"] for o in pics["options"]]
    assert labels[:2] == ["Deezer", "Wikimedia Commons"]
    assert pics["options"][1]["url"].startswith(
        "https://commons.wikimedia.org/wiki/Special:FilePath/Portishead_live_2008.jpg"
    )
    assert {"Dummy", "Third"} <= set(labels)


async def test_no_deezer_photo_the_commons_one(c: httpx.AsyncClient, server: Running) -> None:
    _fakes(server, albums=[])  # (Deezer's Portisheads have none of theirs)
    r = await c.post("/music/artists", json={"mbid": ARTIST, "profile_id": await _profile(c)})
    await server.app.state.music.describe(r.json()["id"])
    t = (await c.get(f"/titles/{r.json()['id']}")).json()
    assert "Special:FilePath/Portishead_live_2008.jpg" in t["poster_url"]


async def test_added_for_an_album_still_the_artists_photo(
    c: httpx.AsyncClient, server: Running
) -> None:
    """Added for one album: the artist's page shows the artist; the album's cover is in its
    list of albums."""
    _fakes(server)
    r = await c.post("/music/want", json={"artist_mbid": ARTIST, "album_mbid": DUMMY,
                                          "search": False})  # fmt: skip
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    await server.app.state.music.describe(tid)
    t = (await c.get(f"/titles/{tid}")).json()
    assert t["poster_url"] == PHOTO
    assert t["overview"].startswith("Portishead are")
    [dummy] = [a for a in (await c.get(f"/titles/{tid}/albums")).json() if a["mbid"] == DUMMY]
    assert dummy["cover_url"].startswith(f"https://coverartarchive.org/release-group/{DUMMY}/")


async def test_artists_from_before_photos(c: httpx.AsyncClient, server: Running) -> None:
    """Added before 0.14.0, with an album's cover as the artist's picture (the newest
    studio album's, or the one it was added for): the artist's photo instead."""
    from fetchbox.modules.media.models import Title

    music = server.app.state.music
    _fakes(server)
    r = await c.post("/music/artists", json={"mbid": ARTIST, "profile_id": await _profile(c)})
    tid = r.json()["id"]

    async def was(poster: str) -> str:
        for _ in range(5):  # (the describe job started by adding it may save it meanwhile)
            try:
                async with music.db.sessionmaker() as s:
                    row = await s.get(Title, tid)
                    assert row is not None
                    meta = dict(row.meta or {})
                    for k in ("picture_from", "described_at", "photos", "about"):
                        meta.pop(k, None)
                    row.meta = {**meta, "poster_url": poster}
                    await s.commit()
                break
            except StaleDataError:
                continue
        await music.describe(tid)
        return str((await c.get(f"/titles/{tid}")).json()["poster_url"])

    assert await was(cover_url(THIRD, 500)) == PHOTO  # the newest studio album: the old default
    assert await was(cover_url(DUMMY, 500)) == PHOTO  # added for Dummy: the artist all the same


async def test_the_add_dialogs_words(c: httpx.AsyncClient, server: Running) -> None:
    _fakes(server)
    r = await c.get("/music/about", params={"artist": ARTIST, "album": DUMMY})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["artist"]["en"]["text"].startswith("Portishead are")
    assert got["album"]["en"]["text"].startswith("Dummy is the debut")
    assert "Portishead_live_2008.jpg" in got["photo"]


# ---- Change picture (every title) -----------------------------------------------------------


async def test_a_chosen_picture_stays_until_undone(c: httpx.AsyncClient, server: Running) -> None:
    music = server.app.state.music
    _fakes(server)
    r = await c.post("/music/artists", json={"mbid": ARTIST, "profile_id": await _profile(c)})
    tid = r.json()["id"]
    await music.describe(tid)
    mine = "https://example.com/portishead.jpg"
    r = await c.put(f"/titles/{tid}/picture", json={"url": mine})
    assert r.status_code == 200 and r.json()["poster_url"] == mine
    await music.describe(tid)  # its details again: the choice stays
    assert (await c.get(f"/titles/{tid}")).json()["poster_url"] == mine
    pics = (await c.get(f"/titles/{tid}/pictures")).json()
    assert pics["chosen"] and pics["current"] == mine and pics["automatic"] == PHOTO
    # not a web address: refused
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "portishead.jpg"):
        r = await c.put(f"/titles/{tid}/picture", json={"url": bad})
        assert r.status_code == 422, bad
    r = await c.put(f"/titles/{tid}/picture", json={"url": None})  # automatic again
    assert r.status_code == 200 and r.json()["poster_url"] == PHOTO


async def test_a_movies_chosen_picture_survives_a_refresh(
    c: httpx.AsyncClient, server: Running
) -> None:
    from fetchbox.modules.media.service import _keep_poster

    old = {"poster_url": "https://image.tmdb.org/t/p/w500/a.jpg",
           "poster_choice": "https://image.tmdb.org/t/p/w500/b.jpg"}  # fmt: skip
    new = _keep_poster(old, {"poster_url": "https://image.tmdb.org/t/p/w500/c.jpg"})
    assert new == {"poster_url": "https://image.tmdb.org/t/p/w500/c.jpg",
                   "poster_choice": "https://image.tmdb.org/t/p/w500/b.jpg"}  # fmt: skip
    assert _keep_poster({}, {"poster_url": None}) == {"poster_url": None}


async def test_reading_only_needs_read(c: httpx.AsyncClient, server: Running) -> None:
    r = await c.put("/titles/01ARZ3NDEKTSV4RRFFQ69G5FAV/picture", json={"url": None})
    assert r.status_code == 404
    r = await c.get("/titles/01ARZ3NDEKTSV4RRFFQ69G5FAV/pictures")
    assert r.status_code == 404
