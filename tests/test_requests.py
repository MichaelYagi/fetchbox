"""Requests from friends and family: users and invites (admins only), what a requester
may reach (their own requests, Discover; nothing else), asking, approving and declining,
and how long what they asked for is kept."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from fetchbox.core.db import utcnow
from fetchbox.modules.media.models import WantedItem
from fetchbox.modules.media_requests.models import MediaRequest
from tests.conftest import Running
from tests.pipeline import Fakes, standard_hd

DUNE, SEVERANCE = 438631, 95396


@pytest.fixture(autouse=True)
def plex_server(server: Running) -> Iterator[list[str]]:
    """A media server is connected (requests need one): its app name, changeable."""
    app = ["Plex"]
    integrations = server.app.state.integrations

    async def media_server() -> tuple[str, str]:
        return ("plex", app[0]) if app[0] else ("", "")

    integrations.media_server = media_server
    yield app


@asynccontextmanager
async def requester(
    server: Running, c: httpx.AsyncClient, name: str = "Sam", *, linked: bool = True,
    **settings: Any,
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, Any]]]:  # fmt: skip
    """An invited requester who set a password (linked to their Plex user, unless not):
    their signed-in client, and their user."""
    who = {"kind": "plex", "id": f"p-{name}", "name": name.lower()} if linked else None
    r = await c.post("/users", json={"name": name, "media_user": who})
    assert r.status_code == 201, r.text
    user = r.json()
    assert user["role"] == "requester" and user["invite_pending"]
    token = user["invite"].rsplit("/", 1)[1]
    if settings:
        assert (await c.patch(f"/users/{user['id']}", json=settings)).status_code == 200
    async with server.client("") as ui:
        info = (await ui.get(f"/invites/{token}")).json()
        assert info["name"] == name
        r = await ui.post(f"/invites/{token}/password", json={"password": "family-pass"})
        assert r.status_code == 200, r.text
        ui.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        yield ui, user


def _ask(tmdb_id: int = DUNE, kind: str = "movie", **kw: Any) -> dict[str, Any]:
    return {"kind": kind, "tmdb_id": tmdb_id, "name": "Dune" if tmdb_id == DUNE else "Severance",
            "year": 2021, **kw}  # fmt: skip


async def _arrive(server: Running, title_id: str) -> None:
    """Its files are in: every wanted item acquired."""
    async with server.app.state.fb.db.sessionmaker() as s:
        await s.execute(
            update(WantedItem).where(WantedItem.title_id == title_id).values(state="acquired")
        )
        await s.commit()


async def _age(server: Running, request_id: str, **values: Any) -> None:
    async with server.app.state.fb.db.sessionmaker() as s:
        await s.execute(update(MediaRequest).where(MediaRequest.id == request_id).values(**values))
        await s.commit()


async def test_a_requester_reaches_only_their_requests_and_discover(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async with requester(server, c) as (sam, _):
        me = (await sam.get("/auth/me")).json()
        assert sorted(me["scopes"]) == ["discovery:read", "requests:write"]
        # the library, settings, queue, users: none of it
        for path in ("/titles", "/system/config", "/downloads", "/users", "/requests",
                     "/quality-profiles", "/media-servers"):  # fmt: skip
            assert (await sam.get(path)).status_code == 403, path
        assert (await sam.post("/titles", json={"kind": "movie", "tmdb_id": DUNE})).status_code \
            == 403  # fmt: skip
        # their own: requests, the bell, what Discover needs
        assert (await sam.get("/requests/mine")).json() == []
        assert (await sam.get("/notices")).json() == {"unread": 0, "items": []}
        opts = (await sam.get("/requests/options")).json()
        assert opts["kinds"] == ["movie", "series", "music"] and not opts["keep_forever"]
        assert (await sam.get("/requests/library", params={"kind": "movie"})).status_code == 200


async def test_users_are_for_admins_and_the_last_admin_stays(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async with requester(server, c) as (sam, user):
        users = {u["name"]: u for u in (await c.get("/users")).json()}
        assert users["Sam"]["signs_in_with"] == ["password"]
        assert not users["Sam"]["invite_pending"]  # used
        # switched off: signed out, and can't sign in again
        assert (await c.patch(f"/users/{user['id']}", json={"enabled": False})).status_code \
            == 200  # fmt: skip
        assert (await sam.get("/requests/mine")).status_code == 401
        async with server.client("") as again:
            r = await again.post("/auth/login", json={"username": user["username"],
                                                      "password": "family-pass"})  # fmt: skip
            assert r.status_code == 401
    admin = next(u for u in (await c.get("/users")).json() if u["role"] == "admin")
    r = await c.patch(f"/users/{admin['id']}", json={"enabled": False})
    assert r.status_code == 409 and "last" in r.json()["detail"]
    assert (await c.delete(f"/users/{admin['id']}")).status_code == 409
    assert (await c.delete(f"/users/{user['id']}")).status_code == 204
    assert [u["role"] for u in (await c.get("/users")).json()] == ["admin"]


async def test_an_invite_works_once(c: httpx.AsyncClient, fakes: Fakes, server: Running) -> None:
    token = (await c.post("/users", json={"name": "Alex"})).json()["invite"].rsplit("/", 1)[1]
    async with server.client("") as ui:
        assert (await ui.post(f"/invites/{token}/password",
                              json={"password": "abcdefgh"})).status_code == 200  # fmt: skip
        assert (await ui.get(f"/invites/{token}")).status_code == 410
        assert (await ui.post(f"/invites/{token}/password",
                              json={"password": "abcdefgh"})).status_code == 410  # fmt: skip


async def test_ask_approve_and_hear_back(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    hd = await standard_hd(c)
    async with requester(server, c) as (sam, user):
        r = await sam.post("/requests", json=_ask(note="for movie night", keep="days",
                                                  keep_days=30))  # fmt: skip
        assert r.status_code == 201, r.text
        req = r.json()
        assert req["state"] == "pending" and req["note"] == "for movie night"
        assert (await sam.post("/requests", json=_ask())).status_code == 409  # asked already
        assert (await c.get("/titles")).json()["items"] == []  # nothing added yet
        # the admin hears of it, and sees it with whose it is
        assert (await c.get("/requests/summary")).json() == {
            "requesters": 1,
            "pending": 1,
            "server": "Plex",
        }
        [mine] = (await c.get("/requests")).json()
        assert mine["user"] == "Sam"
        r = await c.post(f"/requests/{req['id']}/approve", json={"options": {"profile_id": hd}})
        assert r.status_code == 200, r.text
        approved = r.json()
        assert approved["state"] == "approved" and approved["title_id"]
        assert approved["title"]["tone"] in ("missing", "downloading", "upcoming")
        [title] = (await c.get("/titles")).json()["items"]
        assert title["name"] == "Dune" and title["profile_id"] == hd
        bell = (await sam.get("/notices")).json()
        assert bell["unread"] == 1 and "approved" in bell["items"][0]["text"]
        assert (await sam.post("/notices/read")).status_code == 204
        assert (await sam.get("/notices")).json()["unread"] == 0
        # in the library now: Discover can't ask for it again
        await _arrive(server, title["id"])
        await server.app.state.requests.tick()
        got = (await sam.get("/requests/mine")).json()[0]
        assert got["available_at"] and got["title"]["label"] == "✓ In library"
        assert got["expires_at"]  # 30 days from now
        assert (await sam.post("/requests", json=_ask())).status_code == 409  # theirs already
        async with requester(server, c, "Alex") as (alex, _):  # someone else: it's here
            r = await alex.post("/requests", json=_ask())
            assert r.status_code == 409 and "already in the library" in r.json()["detail"]
        texts = [n["text"] for n in (await sam.get("/notices")).json()["items"]]
        assert any("ready" in t for t in texts)
        assert user["id"]


async def test_declined_with_a_reason_and_requests_stay_private(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async with requester(server, c) as (sam, _), requester(server, c, "Alex") as (alex, _):
        a = (await sam.post("/requests", json=_ask())).json()
        b = (await alex.post("/requests", json=_ask(SEVERANCE, "series"))).json()
        # each sees only their own; someone else's isn't there for them
        assert [r["id"] for r in (await sam.get("/requests/mine")).json()] == [a["id"]]
        assert (await alex.post(f"/requests/{a['id']}/cancel")).status_code == 404
        r = await c.post(f"/requests/{b['id']}/decline", json={"reason": "we have it on DVD"})
        assert r.json()["state"] == "declined"
        bell = (await alex.get("/notices")).json()["items"]
        assert "we have it on DVD" in bell[0]["text"]
        assert (await sam.post(f"/requests/{a['id']}/cancel")).json()["state"] == "cancelled"


async def test_auto_approve_adds_straight_away(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await standard_hd(c)
    async with requester(server, c, auto_approve=True) as (sam, _):
        req = (await sam.post("/requests", json=_ask())).json()
        assert req["state"] == "approved" and req["decided_by"] == "Requests"
        assert [t["name"] for t in (await c.get("/titles")).json()["items"]] == ["Dune"]


async def test_kept_for_its_time_then_recycled(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    await standard_hd(c)
    async with requester(server, c, auto_approve=True) as (sam, _):
        req = (await sam.post("/requests", json=_ask(keep="days", keep_days=30))).json()
        await _arrive(server, req["title_id"])
        svc = server.app.state.requests
        await svc.tick()
        # three days before: they're told, and may ask to keep it
        await _age(server, req["id"], expires_at=utcnow() + timedelta(days=2))
        assert (await svc.tick())["warned"] == 1
        assert any("leaves in" in n["text"] for n in (await sam.get("/notices")).json()["items"])
        asked = (await sam.post(f"/requests/{req['id']}/ask-keep")).json()
        assert asked["keep_asked"]
        # time up: removed (the title leaves the library)
        await _age(server, req["id"], expires_at=utcnow() - timedelta(minutes=1))
        assert (await svc.tick())["removed"] == 1
        assert (await c.get("/titles")).json()["items"] == []
        assert (await sam.get("/requests/mine")).json()[0]["state"] == "removed"


async def test_never_removed_when_it_was_there_before_or_kept(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    hd = await standard_hd(c)
    mine = (await c.post("/titles", json={"kind": "movie", "tmdb_id": DUNE,
                                          "profile_id": hd})).json()  # fmt: skip
    alex_is = requester(server, c, "Alex", auto_approve=True)
    async with requester(server, c) as (sam, _), alex_is as (alex, _):
        # Dune is on its way already (the admin's): Sam's request joins it
        a = (await sam.post("/requests", json=_ask(keep="days", keep_days=30))).json()
        assert a["state"] == "approved" and a["owned_before"] and a["title_id"] == mine["id"]
        await _arrive(server, mine["id"])
        svc = server.app.state.requests
        await svc.tick()
        await _age(server, a["id"], expires_at=utcnow() - timedelta(minutes=1))
        await svc.tick()
        assert len((await c.get("/titles")).json()["items"]) == 1  # the admin's stays
        # Severance, asked by Alex; kept for good by the admin
        b = (await alex.post("/requests", json=_ask(SEVERANCE, "series", keep="days",
                                                    keep_days=30))).json()  # fmt: skip
        await _arrive(server, b["title_id"])
        await svc.tick()
        kept = (await c.post(f"/requests/{b['id']}/keep", json={"action": "forever"})).json()
        assert kept["keep"] == "forever" and kept["expires_at"] is None
        await svc.tick()
        assert len((await c.get("/titles")).json()["items"]) == 2
        # Remove now (the admin): it goes
        r = await c.post(f"/requests/{b['id']}/keep", json={"action": "remove"})
        assert r.json()["state"] == "removed"
        assert [t["name"] for t in (await c.get("/titles")).json()["items"]] == ["Dune"]


async def test_the_media_server_already_has_it(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async def have(kind: str) -> tuple[str, set[str]]:
        return ("Plex", {f"tmdb://{DUNE}"}) if kind == "movie" else ("Plex", set())

    server.app.state.integrations.have = have
    async with requester(server, c) as (sam, _):
        r = await sam.post("/requests", json=_ask())
        assert r.status_code == 409 and "already in Plex" in r.json()["detail"]
        assert (await sam.get("/requests/have", params={"kind": "movie"})).json() == {
            "app": "Plex", "tmdb_ids": [DUNE]}  # fmt: skip


async def test_requests_need_a_media_server(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, plex_server: list[str]
) -> None:
    async with requester(server, c) as (sam, _):
        plex_server[0] = ""  # the media server is gone: no new requests, no new requesters
        r = await sam.post("/requests", json=_ask())
        assert r.status_code == 409 and "paused" in r.json()["detail"]
        assert (await sam.get("/requests/options")).json()["server_app"] == ""
        r = await c.post("/users", json={"name": "Alex"})
        assert r.status_code == 409 and "media server" in r.json()["detail"]
        assert (await c.post("/users", json={"name": "Jo", "role": "admin"})).status_code == 201


async def test_until_watched_needs_their_media_server_user(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async with requester(server, c, linked=False) as (sam, user):
        assert not (await sam.get("/requests/options")).json()["until_watched"]
        r = await sam.post("/requests", json=_ask(keep="watched"))
        assert r.status_code == 409 and "days" in r.json()["detail"]
        # the admin links them to their Plex user (from the server's list): now it's offered
        sam_on_plex = {"kind": "plex", "id": "7", "name": "sam"}
        r = await c.patch(f"/users/{user['id']}", json={"media_user": sam_on_plex})
        assert r.json()["media_user"]["name"] == "sam"
        assert (await sam.get("/requests/options")).json()["until_watched"]
        assert (await sam.post("/requests", json=_ask(keep="watched"))).status_code == 201
        # never for music (nothing says it was listened to)
        r = await sam.post("/requests", json={"kind": "music", "mbid": "a" * 36,
                                              "name": "Someone", "keep": "watched"})  # fmt: skip
        assert r.status_code == 409


async def test_the_media_servers_people_are_listed(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async def server_users() -> list[dict[str, Any]]:
        return [{"kind": "plex", "id": "7", "name": "sam", "email": None, "server": "Plex"}]

    server.app.state.integrations.server_users = server_users
    [sam] = (await c.get("/users/media-users")).json()
    assert (sam["kind"], sam["id"], sam["name"]) == ("plex", "7", "sam")
    assert sam["where"] == "server"


async def test_an_invite_is_emailed_through_the_notifications_mail_server(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    user = (await c.post("/users", json={"name": "Sam"})).json()
    msg = {"to": "sam@example.com", "subject": "You're invited", "message": f"Hi! {user['invite']}"}
    r = await c.post(f"/users/{user['id']}/invite/email", json=msg)
    assert r.status_code == 409 and "Email isn't set up" in r.json()["detail"]
    assert not (await c.get("/users/invite-options")).json()["email"]
    sent: list[tuple[str, str, str]] = []

    class Mailer:
        async def send_to(self, to: str, subject: str, body: str, *, sender_name: str) -> None:
            sent.append((to, subject, body))

    async def mailer() -> Mailer:
        return Mailer()

    server.app.state.notifications.mailer = mailer
    assert (await c.post(f"/users/{user['id']}/invite/email", json=msg)).status_code == 204
    assert sent == [("sam@example.com", "You're invited", msg["message"])]
    users = {u["name"]: u for u in (await c.get("/users")).json()}
    assert users["Sam"]["email"] == "sam@example.com"  # kept for next time


async def test_media_server_sign_in_is_off_unless_turned_on(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    async with server.client("") as anyone:
        assert (await anyone.get("/sign-in/options")).json() == {
            "plex": False, "jellyfin": False, "emby": False}  # fmt: skip
        assert (await anyone.post("/sign-in/plex")).status_code == 403
        r = await anyone.post("/sign-in/media", json={"username": "sam", "password": "x"})
        assert r.status_code == 403


async def test_their_notifications_are_emailed_and_pushed(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    sent: list[tuple[str, str]] = []

    class Mailer:
        async def send_to(self, to: str, subject: str, body: str, *, sender_name: str) -> None:
            sent.append(("email", f"{to}|{subject}|{body.splitlines()[0]}"))

    async def mailer() -> Mailer:
        return Mailer()

    def ntfy(req: httpx.Request) -> httpx.Response:
        sent.append(("push", f"{req.url}|{req.headers['title']}|{req.content.decode()}"))
        return httpx.Response(200)

    server.app.state.notifications.mailer = mailer
    delivery = server.app.state.requests.delivery
    delivery.transport = httpx.MockTransport(ntfy)
    async with requester(server, c) as (sam, user):
        r = await c.patch(f"/users/{user['id']}", json={
            "email": "sam@example.com", "notify_email": True,
            "ntfy_url": "https://ntfy.sh/sam-fetchbox"})  # fmt: skip
        assert r.json()["notify_email"] and r.json()["ntfy_url"]
        assert (await c.post(f"/users/{user['id']}/notify-test")).json() == {
            "email": "ok", "push": "ok"}  # fmt: skip
        sent.clear()
        req = (await sam.post("/requests", json=_ask())).json()
        await c.post(f"/requests/{req['id']}/decline", json={"reason": "not tonight"})
        for _ in range(50):
            if len(sent) >= 2:
                break
            await asyncio.sleep(0.05)
        assert (
            "email",
            "sam@example.com|Fetchbox: Declined|Dune was declined: not tonight",
        ) in sent
        assert any(k == "push" and "Declined" in v for k, v in sent)
        bad = await c.patch(f"/users/{user['id']}", json={"ntfy_url": "not a url"})
        assert bad.status_code == 422


async def test_their_notices_are_in_their_language(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """Someone who reads Fetchbox in Japanese: the bell, the email and the push are in
    Japanese (a Japanese push title survives the header); everyone else's stay English."""
    import base64
    import email.header

    sent: list[tuple[str, str, str]] = []

    class Mailer:
        async def send_to(self, to: str, subject: str, body: str, *, sender_name: str) -> None:
            sent.append(("email", subject, body.splitlines()[0]))

    async def mailer() -> Mailer:
        return Mailer()

    def ntfy(req: httpx.Request) -> httpx.Response:
        title = str(email.header.make_header(email.header.decode_header(req.headers["title"])))
        sent.append(("push", title, req.content.decode()))
        return httpx.Response(200)

    server.app.state.notifications.mailer = mailer
    server.app.state.requests.delivery.transport = httpx.MockTransport(ntfy)
    async with requester(server, c) as (sam, user):
        await c.patch(f"/users/{user['id']}", json={
            "email": "sam@example.com", "notify_email": True,
            "ntfy_url": "https://ntfy.sh/sam-fetchbox"})  # fmt: skip
        assert (await sam.patch("/auth/me", json={"language": "ja"})).status_code == 200
        req = (await sam.post("/requests", json=_ask())).json()
        await c.post(f"/requests/{req['id']}/decline", json={"reason": "not tonight"})
        for _ in range(50):
            if len(sent) >= 2:
                break
            await asyncio.sleep(0.05)
        assert ("email", "Fetchbox: 却下されました", "Dune は却下されました：not tonight") in sent
        assert ("push", "Fetchbox: 却下されました", "Dune は却下されました：not tonight") in sent
        bell = (await sam.get("/notices")).json()["items"]
        assert bell[0]["text"] == "Dune は却下されました：not tonight"
        # the admin reads English: their bell is as it always was
        mine = (await c.get("/notices")).json()["items"]
        assert all("さん" not in n["text"] for n in mine)
        assert base64  # (used by the header's encoding)


async def test_restore_puts_a_removed_request_back(
    c: httpx.AsyncClient, fakes: Fakes, server: Running, tmp_path: Path
) -> None:
    await standard_hd(c)
    rescanned: list[str] = []

    class Existing:
        async def rescan(self, title_id: str, *, actor: Any) -> dict[str, Any]:
            rescanned.append(title_id)
            return {}

    server.app.state.requests.existing = Existing()
    async with requester(server, c, auto_approve=True) as (sam, _):
        req = (await sam.post("/requests", json=_ask(keep="days", keep_days=30))).json()
        await _arrive(server, req["title_id"])
        svc = server.app.state.requests
        await svc.tick()
        await _age(server, req["id"], expires_at=utcnow() - timedelta(minutes=1))
        await svc.tick()
        assert (await c.get("/titles")).json()["items"] == []
        gone = (await c.get("/requests", params={"state": "removed"})).json()[0]
        assert gone["restorable"]
        # (its file, recycled: as Fetchbox's recycle folder keeps it)
        recycled, home = tmp_path / "recycle" / "Dune.mkv", tmp_path / "Movies" / "Dune.mkv"
        recycled.parent.mkdir(parents=True)
        recycled.write_bytes(b"x")
        snap = {**gone, **{}}  # (the request's own snapshot, plus that file)
        async with server.app.state.fb.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req["id"])
            assert row is not None and row.restore is not None
            row.restore = {**row.restore, "files": [{"from": str(recycled), "to": str(home)}]}
            await s.commit()
        r = await c.post(f"/requests/{req['id']}/restore")
        assert r.status_code == 200, r.text
        back = r.json()
        assert back["state"] == "approved" and back["available_at"] and back["expires_at"]
        assert home.exists() and not recycled.exists()
        assert [t["name"] for t in (await c.get("/titles")).json()["items"]] == ["Dune"]
        assert rescanned == [back["title_id"]]
        assert any("is back" in n["text"] for n in (await sam.get("/notices")).json()["items"])
        assert snap["id"]
        # removed again, and the recycle folder emptied: Restore says so
        await _age(server, req["id"], expires_at=utcnow() - timedelta(minutes=1))
        await svc.tick()
        async with server.app.state.fb.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req["id"])
            assert row is not None
            row.restore = {**(row.restore or {}), "files": [{"from": str(recycled),
                                                              "to": str(home)}]}  # fmt: skip
            await s.commit()
        r = await c.post(f"/requests/{req['id']}/restore")
        assert r.status_code == 409 and "recycle folder" in r.json()["detail"]


async def test_a_request_goes_to_a_library_they_can_see(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    from types import SimpleNamespace

    svc = server.app.state.requests
    movies = SimpleNamespace(id="d-movies", name="Movies", path="/media/Movies")
    kids = SimpleNamespace(id="d-kids", name="Kids", path="/media/Kids")

    class Storage:
        async def destinations(self, kind: str) -> list[Any]:
            return [movies, kids]  # (the default first)

    async def folder_libraries(kind: str, folders: list[str]) -> dict[str, str | None]:
        return {"/media/Movies": "1", "/media/Kids": "2"}

    seen: dict[str, set[str] | None] = {"now": {"2"}}

    async def visible(user: Any) -> set[str] | None:
        return seen["now"]

    svc.storage, svc.visible = Storage(), visible
    server.app.state.integrations.folder_libraries = folder_libraries
    async with requester(server, c) as (sam, _):
        req = (await sam.post("/requests", json=_ask())).json()
        row = await svc.get(req["id"])
        assert await svc._where(row, "movie") == "d-kids"  # they only see Kids
        seen["now"] = {"1", "2"}
        assert await svc._where(row, "movie") is None  # the default: they see it
        seen["now"] = {"9"}
        assert await svc._where(row, "movie") is None  # none they see: the default, and…
        notes = [n["text"] for n in (await c.get("/notices")).json()["items"]]
        assert notes == []  # (the bell is per user: the API key isn't one)
        admins = [u for u in (await c.get("/users")).json() if u["role"] == "admin"]
        async with server.app.state.fb.db.sessionmaker() as s:
            from sqlalchemy import select

            from fetchbox.modules.media_requests.models import UserNotice

            texts = list((await s.execute(select(UserNotice.text).where(
                UserNotice.user_id == admins[0]["id"]))).scalars())  # fmt: skip
        assert any("can't see the library" in t for t in texts)


async def test_approved_at_once_added_in_the_background(
    c: httpx.AsyncClient, fakes: Fakes, server: Running
) -> None:
    """``?background=true``: approved now, its title added by a job (no one waits on TMDB);
    the title follows; TMDB refusing it: pending again, why in its reason."""
    from tests.torrents import until

    await standard_hd(c)

    async def mine(rid: str) -> dict[str, Any]:
        return next(x for x in (await c.get("/requests")).json() if x["id"] == rid)

    async with requester(server, c, auto_approve=True) as (sam, _):
        r = await sam.post("/requests", params={"background": "true"}, json=_ask())
        assert r.status_code == 201, r.text
        req = r.json()
        assert req["state"] == "approved" and req["title_id"] is None  # approved · adding

        async def added() -> bool:
            return (await mine(req["id"]))["title_id"] is not None

        await until(added)
        t = (await c.get(f"/titles/{(await mine(req['id']))['title_id']}")).json()
        assert (t["kind"], t["tmdb_id"]) == ("movie", DUNE)
        # one TMDB doesn't have: pending again, why said
        r = await sam.post("/requests", params={"background": "true"}, json=_ask(999999))
        bad = r.json()

        async def back() -> bool:
            return (await mine(bad["id"]))["state"] == "pending"

        await until(back)
        assert (await mine(bad["id"]))["reason"]
