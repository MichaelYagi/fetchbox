"""Requests and Plex: your Plex friends and Home users (read with the token your Plex
server was added with), their watchlists becoming their requests, and signing in with
Plex (only accounts that can see your server).

plex.tv is faked, shaped on its responses: /api/v2/friends and /api/v2/home/users list
people with a uuid; switching to a Home user (with their PIN) gives their token; a
friend's watchlist comes from Plex's GraphQL (``user.watchlist.nodes``, null when they
don't share it); /api/v2/resources lists the servers an account sees."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tests.conftest import Running
from tests.pipeline import Fakes

OWNER = "owner-token"
MACHINE = "machine-1"
DUNE, SEVERANCE = 438631, 95396


class FakePlexTv:
    def __init__(self) -> None:
        self.friends = [{"uuid": "f-sam", "username": "sam", "email": "sam@example.com"},
                        {"uuid": "f-pat", "username": "pat"}]  # fmt: skip
        self.home = [{"uuid": "h-kid", "title": "Kid", "restricted": True, "protected": True},
                     {"uuid": "owner", "title": "me", "admin": True}]  # fmt: skip
        self.pins = {"h-kid": "1234"}
        self.watchlists: dict[str, list[dict[str, Any]]] = {}  # by uuid
        self.private: set[str] = {"f-pat"}
        self.sees: dict[str, set[str]] = {}  # token -> server machine ids
        self.users: dict[str, dict[str, str]] = {}  # token -> /api/v2/user
        self.approved: dict[int, str] = {}
        self.guids = {"m-dune": f"tmdb://{DUNE}", "s-sev": f"tmdb://{SEVERANCE}"}

    def handle(self, req: httpx.Request) -> httpx.Response:
        token = req.headers.get("x-plex-token")
        path = req.url.path
        if req.url.host == "plex.tv" and path == "/api/v2/pins" and req.method == "POST":
            return httpx.Response(201, json={"id": 7, "code": "abcd", "authToken": None})
        if req.url.host == "plex.tv" and path.startswith("/api/v2/pins/"):
            return httpx.Response(200, json={"id": 7, "code": "abcd",
                                             "authToken": self.approved.get(7)})  # fmt: skip
        if path == "/api/v2/friends":
            return httpx.Response(410)  # retired: friends come from GraphQL
        if path == "/api/v2/home/users" and token == OWNER:
            return httpx.Response(200, json={"users": self.home})
        if path.endswith("/switch") and token == OWNER:
            uuid = path.split("/")[-2]
            if self.pins.get(uuid) and req.url.params.get("pin") != self.pins[uuid]:
                return httpx.Response(403)
            return httpx.Response(201, json={"authToken": f"tok-{uuid}"})
        if path == "/api/v2/resources":
            seen = self.sees.get(token or "", set())
            return httpx.Response(
                200, json=[{"clientIdentifier": m, "provides": "server"} for m in seen]
            )
        if path == "/api/v2/user" and token in self.users:
            return httpx.Response(200, json=self.users[token])
        if req.url.host == "community.plex.tv" and token == OWNER:
            body = json.loads(req.content)
            if "allFriendsV2" in body["query"]:
                return httpx.Response(200, json={"data": {"allFriendsV2": [
                    {"user": {"id": f["uuid"], "username": f["username"]}}
                    for f in self.friends]}})  # fmt: skip
            uuid = body["variables"]["uuid"]
            if uuid in self.private:
                return httpx.Response(200, json={"data": {"user": {"watchlist": None}},
                                                 "errors": [{"message": "private"}]})  # fmt: skip
            nodes = [{"id": m["ratingKey"], "title": m["title"], "type": m["type"].upper()}
                     for m in self.watchlists.get(uuid, [])]  # fmt: skip
            return httpx.Response(200, json={"data": {"user": {"watchlist": {
                "nodes": nodes, "pageInfo": {"hasNextPage": False}}}}})  # fmt: skip
        if path == "/library/sections/watchlist/all" and token:
            uuid = token.removeprefix("tok-").removeprefix("own-")
            rows = self.watchlists.get(uuid, [])
            mc = {"size": len(rows), "totalSize": len(rows), "Metadata": rows}
            return httpx.Response(200, json={"MediaContainer": mc})
        if path.startswith("/library/metadata/"):
            key = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                {"ratingKey": key, "Guid": [{"id": self.guids.get(key, "")}]}]}})  # fmt: skip
        return httpx.Response(404)


def _item(key: str, title: str, kind: str = "movie") -> dict[str, Any]:
    return {"ratingKey": key, "type": kind, "title": title, "guid": f"plex://{kind}/{key}"}


@pytest.fixture
def plex(server: Running) -> FakePlexTv:
    fake = FakePlexTv()
    server.app.state.watchlist.transport = httpx.MockTransport(fake.handle)
    integrations = server.app.state.integrations

    async def plex_owner() -> tuple[str, set[str]]:
        return OWNER, {MACHINE}

    async def media_server() -> tuple[str, str]:
        return "plex", "Plex"

    async def sign_in_kinds() -> list[str]:
        return ["plex"]

    async def server_users() -> list[dict[str, Any]]:
        return [{"kind": "plex", "id": "1", "name": "me", "email": None, "server": "Plex"}]

    integrations.plex_owner, integrations.media_server = plex_owner, media_server
    integrations.sign_in_kinds, integrations.server_users = sign_in_kinds, server_users
    return fake


@pytest.fixture
async def admin(c: httpx.AsyncClient, fakes: Fakes) -> AsyncIterator[httpx.AsyncClient]:
    yield c


async def _people(c: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    return {m["name"]: m for m in (await c.get("/users/media-users")).json()}


async def test_your_plex_people_are_listed(admin: httpx.AsyncClient, plex: FakePlexTv) -> None:
    people = await _people(admin)
    assert people["sam"]["where"] == "friend" and people["sam"]["id"] == "f-sam"
    assert people["Kid"]["where"] == "home" and people["Kid"]["managed"]
    assert people["Kid"]["protected"]
    assert people["me"]["where"] == "server"  # (the server's own account; you, here)


async def test_a_friends_watchlist_becomes_their_requests(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    people = await _people(admin)
    sam = (await admin.post("/users", json={"name": "Sam", "media_user": people["sam"]})).json()
    pat = (await admin.post("/users", json={"name": "Pat", "media_user": people["pat"]})).json()
    plex.watchlists["f-sam"] = [_item("m-dune", "Dune")]
    await server.app.state.watchlist.sync()
    reqs = (await admin.get("/requests")).json()
    assert [(r["user"], r["name"], r["source"]) for r in reqs] == [("Sam", "Dune", "watchlist")]
    assert reqs[0]["tmdb_id"] == DUNE
    users = {u["name"]: u for u in (await admin.get("/users")).json()}
    assert users["Sam"]["watchlist"]["via"] == "friend" and users["Sam"]["watchlist"]["titles"] == 1
    assert users["Pat"]["watchlist"]["error"]  # theirs isn't shared with friends: said so
    # read again: nothing new
    await server.app.state.watchlist.sync()
    assert len((await admin.get("/requests")).json()) == 1
    # unlinked: no longer followed
    await admin.patch(f"/users/{sam['id']}", json={"media_user": None})
    assert {u["name"]: u for u in (await admin.get("/users")).json()}["Sam"]["watchlist"] is None
    assert pat["id"]


async def test_a_plex_home_users_watchlist_with_their_pin(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    kid = (await _people(admin))["Kid"]
    await admin.post("/users", json={"name": "Kid", "media_user": {**kid, "pin": "1234"}})
    plex.watchlists["h-kid"] = [_item("s-sev", "Severance", "show")]
    await server.app.state.watchlist.sync()
    [r] = (await admin.get("/requests")).json()
    assert (r["user"], r["kind"], r["tmdb_id"]) == ("Kid", "series", SEVERANCE)
    # a wrong PIN: said on their row, nothing asked
    plex.pins["h-kid"] = "9999"
    plex.watchlists["h-kid"].append(_item("m-dune", "Dune"))
    await server.app.state.watchlist.sync()
    assert len((await admin.get("/requests")).json()) == 1
    users = {u["name"]: u for u in (await admin.get("/users")).json()}
    assert users["Kid"]["watchlist"]["error"]


async def test_sign_in_with_plex_needs_it_on_and_access_to_your_server(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    user = (await admin.post("/users", json={"name": "Alex"})).json()
    token = user["invite"].rsplit("/", 1)[1]
    plex.users["own-alex"] = {"uuid": "u-alex", "username": "alex"}
    async with server.client("") as anyone:
        assert (await anyone.post("/sign-in/plex")).status_code == 403  # not turned on
        await admin.patch("/system/config", json={"requests": {"sign_in": ["password", "plex"]}})
        assert (await anyone.get("/sign-in/options")).json()["plex"]
        pin = (await anyone.post("/sign-in/plex")).json()["pin_id"]
        assert (await anyone.post(f"/invites/{token}/plex", json={"pin_id": pin})).json()[
            "waiting"]  # fmt: skip
        plex.approved[7] = "own-alex"
        # Alex's Plex account can't see your server: refused
        r = await anyone.post(f"/invites/{token}/plex", json={"pin_id": pin})
        assert r.status_code == 403 and "share" in r.json()["detail"]
        plex.sees["own-alex"] = {MACHINE}
        r = await anyone.post(f"/invites/{token}/plex", json={"pin_id": pin})
        assert r.status_code == 200 and r.json()["csrf_token"]
    users = {u["name"]: u for u in (await admin.get("/users")).json()}
    assert users["Alex"]["signs_in_with"] == ["plex"] and not users["Alex"]["invite_pending"]
    assert users["Alex"]["media_user"]["id"] == "u-alex"  # who they are on Plex, from it
    assert users["Alex"]["watchlist"]["via"] == "own"  # their own token reads it
    # later: Sign in with Plex on the sign-in page
    async with server.client("") as again:
        r = await again.post("/sign-in/plex/finish", json={"pin_id": 7})
        assert r.status_code == 200 and r.json()["user"] == users["Alex"]["username"]


async def test_someone_you_linked_signs_in_with_plex_without_their_invite(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    await admin.patch("/system/config", json={"requests": {"sign_in": ["password", "plex"]}})
    sam = (await _people(admin))["sam"]
    await admin.post("/users", json={"name": "Sam", "media_user": sam})
    plex.users["own-sam"] = {"uuid": "f-sam", "username": "sam"}
    plex.sees["own-sam"] = {MACHINE}
    plex.approved[7] = "own-sam"
    async with server.client("") as anyone:
        r = await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})
        assert r.status_code == 200, r.text
        # a stranger's Plex account: not invited, not linked
        plex.users["own-x"] = {"uuid": "u-x", "username": "x"}
        plex.sees["own-x"] = {MACHINE}
        plex.approved[7] = "own-x"
        assert (await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})).status_code == 401


async def test_admins_sign_in_with_their_password_only(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    await admin.patch("/system/config", json={"requests": {"sign_in": ["password", "plex"]}})
    jo = (await admin.post("/users", json={"name": "Jo", "role": "admin"})).json()
    plex.users["own-jo"] = {"uuid": "u-jo", "username": "jo"}
    plex.sees["own-jo"] = {MACHINE}
    plex.approved[7] = "own-jo"
    token = jo["invite"].rsplit("/", 1)[1]
    async with server.client("") as anyone:
        pin = (await anyone.post("/sign-in/plex")).json()["pin_id"]
        r = await anyone.post(f"/invites/{token}/plex", json={"pin_id": pin})
        assert r.status_code == 403 and "password" in r.json()["detail"]


async def test_linking_reads_their_watchlist_and_check_now_reads_it_again(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    plex.watchlists["f-sam"] = [_item("m-dune", "Dune")]
    sam = (await _people(admin))["sam"]
    user = (await admin.post("/users", json={"name": "Sam", "media_user": sam})).json()
    assert [r["name"] for r in (await admin.get("/requests")).json()] == ["Dune"]  # at once
    plex.watchlists["f-sam"].append(_item("s-sev", "Severance", "show"))
    r = await admin.post(f"/users/{user['id']}/watchlist/check")
    assert r.json()["watchlist"]["requested"] == 2 and r.json()["watchlist"]["titles"] == 2
    assert {x["name"] for x in (await admin.get("/requests")).json()} == {"Dune", "Severance"}


async def test_their_watchlist_titles_say_what_became_of_each(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    async def have(kind: str) -> tuple[str, set[str]]:
        return "Plex", ({f"tmdb://{SEVERANCE}"} if kind == "series" else set())

    server.app.state.integrations.have = have
    plex.watchlists["f-sam"] = [_item("m-dune", "Dune"), _item("s-sev", "Severance", "show")]
    sam = (await _people(admin))["sam"]
    user = (await admin.post("/users", json={"name": "Sam", "media_user": sam})).json()
    got = {t["name"]: t for t in (await admin.get(f"/users/{user['id']}/watchlist")).json()}
    assert got["Dune"]["state"] == "requested"
    assert got["Severance"]["state"] == "in_library" and "Plex" in got["Severance"]["reason"]


async def test_anyone_you_share_plex_with_can_sign_in_when_switched_on(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    plex.users["own-pat"] = {"uuid": "f-pat", "username": "pat"}
    plex.sees["own-pat"] = {MACHINE}
    plex.approved[7] = "own-pat"
    async with server.client("") as anyone:
        assert (await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})).status_code == 403
        await admin.patch("/system/config", json={"requests": {"plex_open": True}})
        assert (await anyone.get("/sign-in/options")).json()["plex"]
        r = await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})
        assert r.status_code == 200, r.text
        # a Plex account the server isn't shared with: still refused
        plex.users["own-x"] = {"uuid": "u-x", "username": "x"}
        plex.approved[7] = "own-x"
        assert (await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})).status_code == 403
    users = {u["name"]: u for u in (await admin.get("/users")).json()}
    pat = users["pat"]
    assert pat["role"] == "requester" and pat["signs_in_with"] == ["plex"]
    assert pat["media_user"]["id"] == "f-pat" and pat["watchlist"]["via"] == "own"
    assert "x" not in users


async def test_added_from_plex_without_an_invite(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    sam = (await _people(admin))["sam"]
    r = await admin.post("/users", json={"name": "sam", "media_user": sam, "invite": False})
    user = r.json()
    assert not user["invite_pending"] and user["signs_in_with"] == []
    await admin.patch("/system/config", json={"requests": {"sign_in": ["password", "plex"]}})
    plex.users["own-sam"] = {"uuid": "f-sam", "username": "sam"}
    plex.sees["own-sam"] = {MACHINE}
    plex.approved[7] = "own-sam"
    async with server.client("") as anyone:
        r = await anyone.post("/sign-in/plex/finish", json={"pin_id": 7})
        assert r.status_code == 200 and r.json()["user"] == user["username"]


async def test_the_owners_watchlist_card_still_loads_beside_requesters_watchlists(
    admin: httpx.AsyncClient, plex: FakePlexTv, server: Running
) -> None:
    plex.watchlists["f-sam"] = [_item("m-dune", "Dune")]
    sam = (await _people(admin))["sam"]
    await admin.post("/users", json={"name": "Sam", "media_user": sam})
    r = await admin.get("/watchlist/items")
    assert r.status_code == 200 and r.json() == []  # (Sam's are requests, not here)
    assert (await admin.get("/watchlist/accounts")).status_code == 200
