"""The Sonarr- and Radarr-compatible APIs (/sonarr/api/v3, /radarr/api/v3): what Bazarr and
phone apps (nzb360, LunaSea) read and do, signed in with a Fetchbox API key in the X-Api-Key
header or ``?apikey=``."""

from __future__ import annotations

import httpx

from tests.conftest import Running
from tests.pipeline import Fakes, standard_hd

DUNE, SEVERANCE = 438631, 95396
SONARR, RADARR = "http://test/sonarr/api/v3", "http://test/radarr/api/v3"


async def _setup(c: httpx.AsyncClient) -> str:
    hd = await standard_hd(c)
    assert (await c.post("/titles", json={"kind": "movie", "tmdb_id": DUNE,
                                          "profile_id": hd})).status_code == 201  # fmt: skip
    assert (await c.post("/titles", json={"kind": "series", "tmdb_id": SEVERANCE,
                                          "profile_id": hd})).status_code == 201  # fmt: skip
    return hd


async def test_status_and_signing_in_with_a_key(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    key = server.root_key
    async with server.client("") as anyone:
        assert (await anyone.get(f"{SONARR}/system/status")).status_code == 401
        r = await anyone.get(f"{SONARR}/system/status", headers={"X-Api-Key": key})
        assert r.status_code == 200 and r.json()["appName"] == "Sonarr"
        r = await anyone.get(f"{RADARR}/system/status", params={"apikey": key})
        assert r.status_code == 200 and r.json()["appName"] == "Radarr"
        assert (await anyone.get(f"{RADARR}/movie", params={"apikey": "fb_nope_x"})).status_code \
            == 401  # fmt: skip
    # a key without media access: refused
    made = (await c.post("/auth/keys", json={"name": "calendar only",
                                             "scopes": ["discovery:read"]})).json()  # fmt: skip
    async with server.client("") as anyone:
        r = await anyone.get(f"{RADARR}/movie", headers={"X-Api-Key": made["key"]})
        assert r.status_code == 403


async def test_series_episodes_and_files_as_sonarr_says_them(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await _setup(c)
    [series] = (await c.get(f"{SONARR}/series")).json()
    assert series["title"] == "Severance" and series["tmdbId"] == SEVERANCE
    assert isinstance(series["id"], int) and series["seasons"]
    again = (await c.get(f"{SONARR}/series/{series['id']}")).json()
    assert again["id"] == series["id"]  # (the same number every time)
    eps = (await c.get(f"{SONARR}/episode", params={"seriesId": series["id"]})).json()
    assert eps and {"seasonNumber", "episodeNumber", "hasFile", "episodeFileId"} <= set(eps[0])
    assert all(e["seriesId"] == series["id"] for e in eps)
    one = (await c.get(f"{SONARR}/episode/{eps[0]['id']}")).json()
    assert one["episodeNumber"] == eps[0]["episodeNumber"]
    assert (await c.get(f"{SONARR}/episodefile", params={"seriesId": series["id"]})).json() == []
    assert (await c.get(f"{SONARR}/languageprofile")).json()[0]["name"] == "English"
    assert (await c.get(f"{SONARR}/queue")).json()["records"] == []
    assert (await c.get(f"{SONARR}/series/9999")).status_code == 404


async def test_movies_as_radarr_says_them_and_adding_one(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await _setup(c)
    [movie] = (await c.get(f"{RADARR}/movie")).json()
    assert movie["title"] == "Dune" and movie["tmdbId"] == DUNE and not movie["hasFile"]
    assert (await c.get(f"{RADARR}/movie", params={"tmdbId": DUNE})).json()[0]["id"] == movie["id"]
    profiles = (await c.get(f"{RADARR}/qualityprofile")).json()
    assert profiles and all(isinstance(p["id"], int) for p in profiles)
    folders = (await c.get(f"{RADARR}/rootfolder")).json()
    assert folders and folders[0]["path"]
    # adding one, as a phone app does (looked up, then posted back)
    found = (await c.get(f"{RADARR}/movie/lookup", params={"term": "Dune"})).json()
    assert any(f["tmdbId"] == DUNE for f in found)
    r = await c.post(f"{RADARR}/movie", json={"tmdbId": DUNE, "title": "Dune",
                                              "qualityProfileId": profiles[0]["id"],
                                              "rootFolderPath": folders[0]["path"],
                                              "monitored": True})  # fmt: skip
    assert r.status_code == 400  # (Dune is there already)
    cmd = await c.post(f"{RADARR}/command", json={"name": "MoviesSearch",
                                                  "movieIds": [movie["id"]]})  # fmt: skip
    assert cmd.status_code == 201 and cmd.json()["name"] == "MoviesSearch"
    assert (await c.delete(f"{RADARR}/movie/{movie['id']}")).status_code == 200
    assert (await c.get(f"{RADARR}/movie")).json() == []


async def test_the_queue_shows_a_download_with_its_movie(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    from sqlalchemy import select

    from fetchbox.core.ids import new_id
    from fetchbox.modules.downloads.models import Download
    from fetchbox.modules.media.models import WantedItem
    from fetchbox.modules.releases.models import Grab, GrabItem

    await _setup(c)
    [movie] = (await c.get(f"{RADARR}/movie")).json()
    async with server.app.state.fb.db.sessionmaker() as s:
        wanted = (await s.execute(select(WantedItem).where(
            WantedItem.title_id == await server.app.state.compat.ref("movie", movie["id"])
        ))).scalar_one()  # fmt: skip
        grab = Grab(id=new_id(), release={}, release_title="Dune.2021.1080p.WEB-DL",
                    reason="search", actor="test")  # fmt: skip
        s.add(grab)
        await s.flush()
        s.add(GrabItem(grab_id=grab.id, wanted_item_id=wanted.id))
        s.add(Download(id=new_id(), grab_id=grab.id, client_ref="abc", name=grab.release_title,
                       media_kind="movie", status="downloading", progress=0.4,
                       size=1000))  # fmt: skip
        await s.commit()
    q = (await c.get(f"{RADARR}/queue")).json()
    assert q["totalRecords"] == 1
    [rec] = q["records"]
    assert rec["movieId"] == movie["id"] and rec["sizeleft"] == 600
    assert (await c.get(f"{SONARR}/queue")).json()["totalRecords"] == 0  # (a movie's)
