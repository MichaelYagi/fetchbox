"""Requests, users and signing in as a requester.

- ``/users``: Settings > Users (admins only): who signs in, invites, how their requests
  are handled.
- ``/invites/{token}``: an invite link (no sign-in): set a password, or sign in with Plex,
  Jellyfin or Emby.
- ``/sign-in/...``: a requester signing in with their media-server account.
- ``/requests``: a requester's own (Discover, My requests); every one for admins
  (the Requests tab).
- ``/notices``: the bell.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from fetchbox.core import wording
from fetchbox.core.errors import ProblemError, problem_responses
from fetchbox.core.events import Actor
from fetchbox.modules.auth import scopes as sc
from fetchbox.modules.auth.cookies import set_session_cookies
from fetchbox.modules.auth.deps import CurrentPrincipal, client_ip, get_auth, public, require
from fetchbox.modules.auth.models import AppUser
from fetchbox.modules.auth.service import AuthService, unauthorized
from fetchbox.modules.media.music_router import (
    ArtistHit,
    MusicFound,
    PickOut,
    SongIn,
    find_album,
    find_music,
    find_song,
    search_artists,
)
from fetchbox.modules.media_requests.models import MediaRequest, UserNotice
from fetchbox.modules.media_requests.service import DAY_CHOICES, RequestsService

router = APIRouter(tags=["requests"])
# approving (and an auto-approved request): ``?background=true`` approves at once and adds
# its title in the background (no one waits on TMDB or MusicBrainz): title_id is null until
# it's added; if it can't be, the request is pending again, why in its reason
APPROVE_LATER = Query(False, description="Approve now, add its title in the background")
pr = problem_responses
_admin = [Depends(require(sc.ADMIN))]
_mine = [Depends(require("requests:write"))]
_public = [Depends(public())]

Kind = Literal["movie", "series", "music"]
Keep = Literal["watched", "days", "forever"]


def _svc(request: Request) -> RequestsService:
    svc: RequestsService = request.app.state.requests
    return svc


def _auth(request: Request) -> AuthService:
    auth: AuthService = request.app.state.auth
    return auth


# ---- users (admins) -----------------------------------------------------------------------


class MediaUser(BaseModel):
    kind: str = Field(description="plex, jellyfin, emby")
    id: str = Field(description="Their id on that server (Plex: their plex.tv uuid)")
    name: str
    where: Literal["home", "friend", "server"] | None = Field(
        default=None, description="Plex: in your Plex Home, a friend, or only on the server"
    )
    managed: bool = Field(default=False, description="A managed Plex Home user (no sign-in)")
    protected: bool = Field(default=False, description="Has a Plex Home PIN")
    pin: str | None = Field(
        default=None, max_length=10, description="Linking: their Home PIN, when protected"
    )


class WatchlistState(BaseModel):
    via: str = Field(description="own (they signed in), friend, home")
    last_read: datetime | None
    titles: int | None
    error: str | None
    requested: int = Field(default=0, description="Titles that became their requests")
    already_there: int = Field(
        default=0, description="Titles not requested: the media server or library has them"
    )


class UserOut(BaseModel):
    id: str
    username: str
    name: str = Field(description="What Fetchbox calls them (their display name)")
    role: Literal["admin", "requester"]
    enabled: bool
    auto_approve: bool
    keep_forever: bool
    kinds: list[str] | None = Field(description="What they may request; null: every kind")
    email: str | None = Field(default=None, description="For emailing their invite")
    notify_email: bool = Field(default=False, description="Their notifications are emailed")
    ntfy_url: str | None = Field(default=None, description="Their notifications are pushed here")
    signs_in_with: list[str] = Field(description="password, plex, jellyfin, emby")
    media_user: MediaUser | None = Field(
        default=None, description="Who they are on the media server (what they've watched)"
    )
    watchlist: WatchlistState | None = Field(
        default=None, description="Their Plex watchlist, followed as their requests"
    )
    invite_pending: bool = Field(description="Hasn't used their invite link yet")
    created_at: datetime
    requests: int = Field(default=0, description="Their requests, every state")
    waiting: int = Field(default=0, description="Their requests waiting for an admin")


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: Literal["admin", "requester"] = "requester"
    invite: bool = Field(
        default=True,
        description="Make an invite link (a password); false: added from Plex, they sign "
        "in with Plex",
    )
    email: str | None = Field(default=None, max_length=320)
    media_user: MediaUser | None = None


class UserCreated(UserOut):
    invite: str = Field(description="Their invite link's path (shown once)")
    invite_url: str | None = Field(
        description="The whole link, at the public address (null: none set; use this page's)"
    )


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    role: Literal["admin", "requester"] | None = None
    enabled: bool | None = None
    auto_approve: bool | None = None
    keep_forever: bool | None = None
    kinds: list[Kind] | None = None
    every_kind: bool = Field(default=False, description="Let them request every kind")
    email: str | None = Field(default=None, max_length=320)
    media_user: MediaUser | None = Field(default=None, description="Link them (null: unlink)")
    notify_email: bool | None = None
    ntfy_url: str | None = Field(
        default=None, max_length=500, description="https://ntfy.sh/their-topic (empty: none)"
    )


class InviteOut(BaseModel):
    invite: str
    invite_url: str | None


class InviteOptions(BaseModel):
    email: bool = Field(description="Email is set up (Notifications): invites can be emailed")
    public_url: str | None = Field(description="Settings > Network's public address")
    server: str = Field(description="The media server's app (Plex), or empty: none on")
    from_name: str = Field(description="Who invites come from (the admin's name)")


class EmailIn(BaseModel):
    to: str = Field(min_length=3, max_length=320)
    subject: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=5000)


def _user_out(
    u: AppUser, counts: dict[str, tuple[int, int]] | None = None, logins: list[str] | None = None,
    wl: Any = None,
) -> UserOut:  # fmt: skip
    ways = (["password"] if u.password_hash else []) + (logins or [])
    seen: dict[str, int] = getattr(wl, "seen", None) or {}
    n, waiting = (counts or {}).get(u.id, (0, 0))
    linked = (MediaUser(kind=u.media_kind, id=u.media_user_id, name=u.media_user_name or "")
              if u.media_kind and u.media_user_id else None)  # fmt: skip
    return UserOut(
        id=u.id, username=u.username, name=u.display_name or u.username,
        role="admin" if u.role == "admin" else "requester", enabled=u.enabled,
        auto_approve=u.auto_approve, keep_forever=u.keep_forever, kinds=u.kinds,
        email=u.email, signs_in_with=ways, media_user=linked,
        notify_email=u.notify_email, ntfy_url=u.ntfy_url,
        watchlist=WatchlistState(via=wl.via, last_read=wl.last_sync_at, titles=wl.last_count,
                                 error=wl.last_error, requested=seen.get("requested", 0),
                                 already_there=seen.get("in_library", 0))
        if wl is not None else None,
        invite_pending=u.invite_hash is not None, created_at=u.created_at,
        requests=n, waiting=waiting,
    )  # fmt: skip


def _full(request: Request, path: str) -> str | None:
    base = request.app.state.config.current.network.public_url
    return f"{base}{path}" if base else None


@router.get("/users", response_model=list[UserOut], dependencies=_admin)
async def list_users(request: Request) -> list[UserOut]:
    counts: dict[str, tuple[int, int]] = {}
    for r, _u in await _svc(request).find():
        n, w = counts.get(r.user_id, (0, 0))
        counts[r.user_id] = (n + 1, w + (r.state == "pending"))
    auth = _auth(request)
    return [_user_out(u, counts, await auth.logins(u.id), await _watchlist(request, u.id))
            for u in await auth.users()]  # fmt: skip


async def _watchlist(request: Request, user_id: str) -> Any:
    """Their followed watchlist, with what became of its titles (``.seen``)."""
    wl = request.app.state.watchlist
    account = await wl.linked(user_id)
    if account is not None:
        account.seen = await wl.seen(account.id)
    return account


class WatchlistTitle(BaseModel):
    name: str
    year: int | None
    kind: str
    state: str = Field(description="requested, in_library (already there), skipped")
    reason: str | None
    seen_at: datetime


@router.get(
    "/users/{user_id}/watchlist",
    response_model=list[WatchlistTitle],
    dependencies=_admin,
    responses=pr(404),
)
async def their_watchlist(user_id: str, request: Request) -> list[WatchlistTitle]:
    """The titles read from their watchlist, newest first, and what became of each."""
    await _auth(request).user(user_id)
    wl = request.app.state.watchlist
    account = await wl.linked(user_id)
    if account is None:
        return []
    return [WatchlistTitle(name=i["name"], year=i["year"], kind=i["kind"], state=i["state"],
                           reason=i["reason"], seen_at=i["seen_at"])
            for i in await wl.items(account_id=account.id)]  # fmt: skip


@router.post(
    "/users/{user_id}/watchlist/check",
    response_model=UserOut,
    dependencies=_admin,
    responses=pr(404),
)
async def check_watchlist(user_id: str, request: Request, p: CurrentPrincipal) -> UserOut:
    """Read their watchlist now (what's new becomes their requests)."""
    auth = _auth(request)
    user = await auth.user(user_id)
    await request.app.state.watchlist.sync(actor=p.actor(), user_id=user_id)
    return _user_out(user, logins=await auth.logins(user.id), wl=await _watchlist(request, user.id))


@router.get("/users/media-users", response_model=list[MediaUser], dependencies=_admin)
async def media_users(request: Request) -> list[MediaUser]:
    """The people on your media server (through its API): who a requester is there, for
    "keep until watched" and their watchlist. Plex: your Plex Home users and friends
    (plex.tv), and the server's other accounts."""
    out: list[MediaUser] = []
    for p in await request.app.state.watchlist.people():
        out.append(MediaUser(kind="plex", id=p.uuid, name=p.name,
                             where="home" if p.home else "friend", managed=p.managed,
                             protected=p.protected))  # fmt: skip
    seen = {m.name.casefold() for m in out}
    for r in await request.app.state.integrations.server_users():
        if r["kind"] == "plex" and str(r["name"]).casefold() in seen:
            continue
        out.append(MediaUser(kind=str(r["kind"]), id=str(r["id"]), name=str(r["name"]),
                             where="server" if r["kind"] == "plex" else None))  # fmt: skip
    return out


async def _follow(request: Request, user_id: str, m: MediaUser | None, p: Any) -> None:
    """Linked to a Plex friend or Home user: their watchlist becomes their requests (read
    with your token); unlinked: no longer."""
    wl = request.app.state.watchlist
    await wl.unfollow_linked(user_id)
    if m is not None and m.kind == "plex" and m.where in ("home", "friend"):
        await wl.follow_linked(user_id, m.id, m.name, home=m.where == "home", pin=m.pin,
                               actor=p.actor())  # fmt: skip


@router.get("/users/invite-options", response_model=InviteOptions, dependencies=_admin)
async def invite_options(request: Request, p: CurrentPrincipal) -> InviteOptions:
    mailer = await request.app.state.notifications.mailer()
    me = await _auth(request).user(p.id) if p.type == "user" else None
    return InviteOptions(
        email=mailer is not None,
        public_url=request.app.state.config.current.network.public_url,
        server=(await request.app.state.integrations.media_server())[1],
        from_name=(me.display_name or me.username) if me else "Fetchbox",
    )


def _link(m: MediaUser | None) -> tuple[str, str, str] | None:
    return (m.kind, m.id, m.name) if m else None


@router.post(
    "/users", response_model=UserCreated, status_code=201, dependencies=_admin,
    responses=pr(409),
)  # fmt: skip
async def add_user(body: UserIn, request: Request, p: CurrentPrincipal) -> UserCreated:
    """Someone new: they open their invite link (7 days) to choose their password.
    Requesters need a media server (to watch what they ask for)."""
    has_server = (await request.app.state.integrations.media_server())[0]
    if body.role == "requester" and not has_server:
        why = "Connect a media server first (Settings > Connections): it's where they'll watch"
        raise ProblemError(409, "Conflict", why, slug="no-media-server")
    user, token = await _auth(request).create_user(
        body.name, role=body.role, actor=p.actor(), email=body.email,
        link=_link(body.media_user), invite=body.invite,
    )  # fmt: skip
    if body.role == "requester" and body.media_user is not None:
        await _follow(request, user.id, body.media_user, p)
        await request.app.state.watchlist.sync(actor=p.actor(), user_id=user.id)  # read now
    path = f"/invite/{token}"
    return UserCreated(**_user_out(user).model_dump(), invite=path, invite_url=_full(request, path))


@router.patch(
    "/users/{user_id}", response_model=UserOut, dependencies=_admin, responses=pr(404, 409)
)
async def update_user(
    user_id: str, body: UserPatch, request: Request, p: CurrentPrincipal
) -> UserOut:
    changes: dict[str, Any] = body.model_dump(
        exclude_unset=True, exclude={"every_kind", "name", "media_user"}
    )
    if body.name is not None:
        changes["display_name"] = body.name
    if body.every_kind:
        changes["kinds"] = None
    if "email" in changes:
        changes["email"] = (changes["email"] or "").strip() or None
    if "ntfy_url" in changes:
        url = (changes["ntfy_url"] or "").strip() or None
        if url and (not url.startswith(("https://", "http://")) or " " in url):
            raise ProblemError(422, "Validation Failed", "an ntfy topic's address, like "
                               "https://ntfy.sh/sam-fetchbox", slug="validation")  # fmt: skip
        changes["ntfy_url"] = url
    if "media_user" in body.model_fields_set:
        m = body.media_user
        changes.update(media_kind=m.kind if m else None, media_user_id=m.id if m else None,
                       media_user_name=m.name if m else None)  # fmt: skip
    auth = _auth(request)
    user = await auth.update_user(user_id, changes, by=p.id)
    if "media_user" in body.model_fields_set and user.role == "requester":
        await _follow(request, user.id, body.media_user, p)
        await request.app.state.watchlist.sync(actor=p.actor(), user_id=user.id)  # read now
    return _user_out(user, logins=await auth.logins(user.id), wl=await _watchlist(request, user.id))


@router.delete("/users/{user_id}", status_code=204, dependencies=_admin, responses=pr(404, 409))
async def delete_user(user_id: str, request: Request, p: CurrentPrincipal) -> Response:
    """Their pending requests and notifications go with them; what's here stays."""
    await _auth(request).delete_user(user_id, by=p.id, actor=p.actor())
    return Response(status_code=204)


@router.post(
    "/users/{user_id}/invite", response_model=InviteOut, dependencies=_admin, responses=pr(404)
)
async def new_invite(user_id: str, request: Request) -> InviteOut:
    """A new invite link (the old one stops working): to set a new password."""
    path = f"/invite/{await _auth(request).new_invite(user_id)}"
    return InviteOut(invite=path, invite_url=_full(request, path))


@router.post(
    "/users/{user_id}/invite/email",
    status_code=204,
    dependencies=_admin,
    responses=pr(404, 409, 502),
)
async def email_invite(
    user_id: str, body: EmailIn, request: Request, p: CurrentPrincipal
) -> Response:
    """Send their invite message (with its link) by email, through the mail server set up
    for email notifications. Their address is kept for next time."""
    from fetchbox.providers.notifiers import NotifierError

    mailer = await request.app.state.notifications.mailer()
    if mailer is None:
        raise ProblemError(409, "Conflict", "Email isn't set up: add an Email notification "
                           "under Settings > Connections first", slug="no-email")  # fmt: skip
    auth = _auth(request)
    await auth.user(user_id)
    me = await auth.user(p.id) if p.type == "user" else None
    sender = (me.display_name or me.username) if me else "Fetchbox"
    try:
        await mailer.send_to(body.to, body.subject, body.message, sender_name=sender)
    except NotifierError as exc:
        raise ProblemError(502, "Email not sent", exc.message, slug="email-failed") from None
    await auth.update_user(user_id, {"email": body.to.strip()}, by=p.id)
    return Response(status_code=204)


class TestSent(BaseModel):
    email: str | None = Field(description="Emailed: ok, or why not (null: not set)")
    push: str | None = Field(description="Pushed: ok, or why not (null: not set)")


@router.post(
    "/users/{user_id}/notify-test", response_model=TestSent, dependencies=_admin,
    responses=pr(404),
)  # fmt: skip
async def notify_test(user_id: str, request: Request) -> TestSent:
    """Send them a test notification, by email and push (whichever is set)."""
    user = await _auth(request).user(user_id)
    delivery = _svc(request).delivery
    out = TestSent(email=None, push=None)
    text = "Notifications from Fetchbox reach you here."
    if user.notify_email and user.email:
        try:
            await delivery.email(user.email, "Fetchbox: test", text)
            out.email = "ok"
        except Exception as exc:
            out.email = str(exc)
    if user.ntfy_url:
        try:
            await delivery.push(user.ntfy_url, "Fetchbox: test", text, None)
            out.push = "ok"
        except Exception as exc:
            out.push = str(exc)
    return out


@router.post("/users/{user_id}/sign-out", status_code=204, dependencies=_admin)
async def sign_out_user(user_id: str, request: Request) -> Response:
    await _auth(request).sign_out_user(user_id)
    return Response(status_code=204)


# ---- invites and signing in (no sign-in needed) --------------------------------------------


class SignInOptions(BaseModel):
    plex: bool = Field(description="Sign in with Plex")
    jellyfin: bool
    emby: bool


class InviteInfo(SignInOptions):
    name: str
    username: str


class PasswordIn(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=64)
    password: str = Field(max_length=1024)


class MediaSignIn(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(max_length=1024)


class PinOut(BaseModel):
    pin_id: int
    url: str = Field(description="plex.tv's page where they approve Fetchbox")


class PinIn(BaseModel):
    pin_id: int


class SignedIn(BaseModel):
    csrf_token: str | None = Field(description="Null while Plex hasn't been approved yet")
    user: str | None = None
    waiting: bool = Field(default=False, description="Plex not approved yet: ask again")


async def _options(request: Request) -> SignInOptions:
    """The ways besides a password that are turned on (Settings: requests.sign_in) and have
    their media server connected. None by default: invites set a password."""
    cfg = request.app.state.config.current.requests
    allowed = set(cfg.sign_in) | ({"plex"} if cfg.plex_open else set())
    kinds = set(await request.app.state.integrations.sign_in_kinds()) & allowed
    return SignInOptions(plex="plex" in kinds, jellyfin="jellyfin" in kinds, emby="emby" in kinds)


async def _allowed(request: Request, *kinds: str) -> None:
    o = await _options(request)
    if not any(getattr(o, k) for k in kinds):
        raise ProblemError(403, "Forbidden", "Signing in this way isn't turned on",
                           slug="sign-in-off")  # fmt: skip


async def _session(request: Request, response: Response, user: AppUser) -> SignedIn:
    token, csrf = await _auth(request).create_session(
        user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    set_session_cookies(response, token, csrf, secure=request.url.scheme == "https")
    return SignedIn(csrf_token=csrf, user=user.username)


async def _media_account(request: Request, body: MediaSignIn) -> tuple[str, str, str] | None:
    """Their Jellyfin or Emby account, checked by the server; failures count as failed
    logins (too many: wait, as signing in with a password)."""
    auth, ip = _auth(request), client_ip(request)
    if (wait := auth.limiter.retry_after(ip)) is not None:
        raise ProblemError(429, "Too Many Requests", "Too many failed sign-ins; try later",
                           slug="rate-limited", headers={"Retry-After": str(wait)})  # fmt: skip
    got: tuple[str, str, str] | None = await request.app.state.integrations.sign_in(
        body.username, body.password
    )
    if got is None:
        auth.limiter.failed(ip)
    else:
        auth.limiter.succeeded(ip)
    return got


def _requester_only(user: AppUser) -> None:
    """Plex, Jellyfin and Emby sign in requesters only: admins use their password."""
    if user.role != "requester":
        raise ProblemError(403, "Forbidden", "Admins sign in with their password",
                           slug="admin-password")  # fmt: skip


async def _invited(request: Request, token: str) -> AppUser:
    user = await _auth(request).invited(token)
    if user is None:
        raise ProblemError(410, "Gone", "This invite link has expired or was already used: "
                           "ask for a new one", slug="invite-expired")  # fmt: skip
    return user


@router.get("/sign-in/options", response_model=SignInOptions, dependencies=_public)
async def sign_in_options(request: Request) -> SignInOptions:
    """Which media servers people can sign in with (the sign-in page's buttons)."""
    return await _options(request)


@router.get("/invites/{token}", response_model=InviteInfo, dependencies=_public, responses=pr(410))
async def invite_info(token: str, request: Request) -> InviteInfo:
    user = await _invited(request, token)
    return InviteInfo(**(await _options(request)).model_dump(),
                      name=user.display_name or user.username,
                      username=user.username)  # fmt: skip


@router.post(
    "/invites/{token}/password",
    response_model=SignedIn,
    dependencies=_public,
    responses=pr(409, 410, 422),
)
async def invite_password(
    token: str, body: PasswordIn, request: Request, response: Response
) -> SignedIn:
    user = await _auth(request).accept_invite(token, password=body.password,
                                              username=body.username)  # fmt: skip
    return await _session(request, response, user)


@router.post(
    "/invites/{token}/media",
    response_model=SignedIn,
    dependencies=_public,
    responses=pr(401, 410),
)
async def invite_media(
    token: str, body: MediaSignIn, request: Request, response: Response
) -> SignedIn:
    """Their Jellyfin or Emby account: from now on they sign in with it."""
    _requester_only(await _invited(request, token))
    await _allowed(request, "jellyfin", "emby")
    got = await _media_account(request, body)
    if got is None:
        raise unauthorized("Your media server didn't accept that username and password")
    user = await _auth(request).accept_invite(token, media=got)
    return await _session(request, response, user)


@router.post("/sign-in/plex", response_model=PinOut, dependencies=_public)
async def plex_start(request: Request) -> PinOut:
    """A PIN to approve on plex.tv (then finish with it)."""
    await _allowed(request, "plex")
    got = await request.app.state.watchlist.start_sign_in()
    return PinOut(pin_id=got["pin_id"], url=got["url"])


async def _plex_identity(request: Request, pin_id: int) -> tuple[str, Any] | None:
    got: tuple[str, Any] | None = await request.app.state.watchlist.identity(pin_id)
    return got


@router.post(
    "/invites/{token}/plex",
    response_model=SignedIn,
    dependencies=_public,
    responses=pr(410),
)
async def invite_plex(token: str, body: PinIn, request: Request, response: Response) -> SignedIn:
    """Their Plex account, once approved on plex.tv: they sign in with it, and what they
    watchlist becomes their requests."""
    _requester_only(await _invited(request, token))
    await _allowed(request, "plex")
    got = await _plex_identity(request, body.pin_id)
    if got is None:
        return SignedIn(csrf_token=None, waiting=True)
    plex_token, plex_user = got
    await _can_see(request, plex_token)
    user = await _auth(request).accept_invite(
        token, media=("plex", str(plex_user.id), plex_user.username)
    )
    if user.role == "requester":
        await request.app.state.watchlist.follow_for(user.id, plex_token, plex_user,
                                                     request_actor(user))  # fmt: skip
    return await _session(request, response, user)


async def _can_see(request: Request, plex_token: str) -> None:
    """Signing in with Plex: only an account your Plex server is shared with."""
    if not await request.app.state.watchlist.sees_server(plex_token):
        why = "This Plex account can't see the Plex server: ask the admin to share it first"
        raise ProblemError(403, "Forbidden", why, slug="no-access")


def request_actor_plex(name: str) -> Actor:
    return Actor(type="system", id="plex-sign-in", name=f"{name} (signed in with Plex)")


def request_actor(user: AppUser) -> Actor:
    return Actor(type="user", id=user.id, name=user.username)


@router.post(
    "/sign-in/plex/finish", response_model=SignedIn, dependencies=_public, responses=pr(401)
)
async def plex_finish(body: PinIn, request: Request, response: Response) -> SignedIn:
    await _allowed(request, "plex")
    got = await _plex_identity(request, body.pin_id)
    if got is None:
        return SignedIn(csrf_token=None, waiting=True)
    plex_token, plex_user = got
    auth = _auth(request)
    user = await auth.by_media("plex", str(plex_user.id))
    if user is None and (linked := await auth.by_link("plex", str(plex_user.id))):
        # linked by an admin to this Plex account: it signs them in from now on
        await _can_see(request, plex_token)
        user = await auth.add_login(linked.id, ("plex", str(plex_user.id), plex_user.username))
    if user is None and request.app.state.config.current.requests.plex_open:
        # anyone your Plex is shared with: in, as a requester, linked to themselves
        await _can_see(request, plex_token)
        name = plex_user.username
        made, _ = await auth.create_user(
            name, actor=request_actor_plex(name), invite=False,
            link=("plex", str(plex_user.id), name),
        )  # fmt: skip
        user = await auth.add_login(made.id, ("plex", str(plex_user.id), name))
    if user is None:
        raise unauthorized("This Plex account isn't invited to Fetchbox: ask for an invite")
    _requester_only(user)
    await _can_see(request, plex_token)
    if user.role == "requester":  # (their token, renewed)
        await request.app.state.watchlist.follow_for(user.id, plex_token, plex_user,
                                                     request_actor(user))  # fmt: skip
    return await _session(request, response, user)


@router.post("/sign-in/media", response_model=SignedIn, dependencies=_public, responses=pr(401))
async def media_sign_in(body: MediaSignIn, request: Request, response: Response) -> SignedIn:
    """With a Jellyfin or Emby account linked to an invited user."""
    await _allowed(request, "jellyfin", "emby")
    got = await _media_account(request, body)
    user = await _auth(request).by_media(got[0], got[1]) if got else None
    if user is not None:
        _requester_only(user)
    if user is None:
        raise unauthorized("That account isn't invited to Fetchbox, or the media server "
                           "didn't accept the password")  # fmt: skip
    return await _session(request, response, user)


# ---- requests -----------------------------------------------------------------------------


class TitleState(BaseModel):
    label: str = Field(description="In library, Downloading, Missing, Not out yet…")
    tone: str = Field(description="acquired, downloading, missing, upcoming, unmonitored")


class RequestOptions(BaseModel):
    profile_id: str | None = None
    monitor_mode: str | None = Field(default=None, description="Shows: which episodes")
    minimum_availability: str | None = Field(default=None, description="Movies: when")
    artist_mode: str | None = Field(default=None, description="Music: which albums")
    album_kinds: list[str] | None = None
    album_mbid: str | None = Field(
        default=None, min_length=36, max_length=36,
        description="Music: just this album (or a song of it), not the whole artist",
    )  # fmt: skip
    song: SongIn | None = Field(default=None, description="Music: just this song of the album")


class RequestOut(BaseModel):
    id: str
    user_id: str
    user: str = Field(description="Whose (their name)")
    kind: str
    tmdb_id: int | None
    mbid: str | None
    name: str
    year: int | None
    poster_url: str | None
    overview: str | None
    options: dict[str, Any]
    note: str | None
    source: str = Field(description="discover, or watchlist (their Plex watchlist)")
    keep: Keep
    keep_days: int | None
    state: str = Field(description="pending, approved, declined, cancelled, removed, done")
    reason: str | None = Field(description="Declined: why")
    title_id: str | None
    owned_before: bool = Field(description="Was in the library before: never removed for it")
    created_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    available_at: datetime | None
    watched_at: datetime | None
    expires_at: datetime | None = Field(description="When it's removed (null: not set)")
    keep_asked: bool
    ended_at: datetime | None
    restorable: bool = Field(default=False, description="Removed, and Restore can try")
    title: TitleState | None = Field(default=None, description="Where its title is now")


class RequestIn(BaseModel):
    kind: Kind
    tmdb_id: int | None = Field(default=None, gt=0)
    mbid: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=1, max_length=500)
    year: int | None = None
    poster_url: str | None = Field(default=None, max_length=2000)
    overview: str | None = Field(default=None, max_length=5000)
    options: RequestOptions = RequestOptions()
    note: str | None = Field(default=None, max_length=1000)
    keep: Keep = "watched"
    keep_days: int | None = None


class ApproveIn(BaseModel):
    options: RequestOptions = RequestOptions()
    keep: Keep | None = None
    keep_days: int | None = None


class DeclineIn(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class KeepIn(BaseModel):
    action: Literal["forever", "extend", "shorten", "remove"]
    days: int | None = Field(default=None, ge=1, le=3650)


class Summary(BaseModel):
    requesters: int
    pending: int
    server: str = Field(description="The media server's app (Plex), or empty: requests paused")


def _stage(t: Any) -> TitleState:
    """As the web app's statusOf: what a card says about a title in the library."""
    c = t.episodes or t.albums or getattr(t, "items", None)
    if c is not None:
        noun = "episodes" if t.episodes else "albums" if t.albums else "items"
        if c.monitored == 0:
            tone = "acquired" if c.acquired > 0 else "unmonitored"
        elif c.missing > 0:
            tone = "missing"
        else:
            tone = "upcoming" if c.acquired == 0 else "acquired"
    else:
        noun = ""
        w = t.wanted[0] if t.wanted else None
        if w is None:
            tone = "missing"
        elif not w.monitored and w.state != "acquired":
            tone = "unmonitored"
        elif w.state in ("grabbed", "downloading", "importing"):
            tone = "downloading"
        elif w.state == "acquired":
            tone = "acquired"
        else:
            later = t.available_from is not None and t.available_from > date.today()
            tone = "upcoming" if later else "missing"
    label = {"acquired": "✓ In library", "downloading": "Downloading",
             "unmonitored": "Not monitored", "upcoming": "Not out yet"}.get(tone)  # fmt: skip
    if label is None:
        label = f"Missing {noun}" if c is not None and c.acquired > 0 else "Missing"
    return TitleState(label=label, tone=tone)


async def _states(request: Request, title_ids: set[str]) -> dict[str, TitleState]:
    from sqlalchemy import select

    from fetchbox.modules.media.models import Title
    from fetchbox.modules.media.router import _many

    if not title_ids:
        return {}
    media = request.app.state.media
    async with media.db.sessionmaker() as s:
        rows = list((await s.execute(select(Title).where(Title.id.in_(title_ids)))).scalars())
    return {t.id: _stage(t) for t in await _many(media, rows)}


async def _outs(request: Request, rows: list[tuple[MediaRequest, AppUser]]) -> list[RequestOut]:
    states = await _states(request, {r.title_id for r, _ in rows if r.title_id})
    return [
        RequestOut(
            **{
                k: getattr(r, k)
                for k in RequestOut.model_fields
                if k not in ("user", "title") and hasattr(r, k)
            },
            user=u.display_name or u.username,
            title=states.get(r.title_id) if r.title_id and r.state == "approved" else None,
            restorable=r.state == "removed" and bool(r.restore),
        )
        for r, u in rows
    ]


async def _one(request: Request, r: MediaRequest) -> RequestOut:
    user = await _auth(request).user(r.user_id)
    [out] = await _outs(request, [(r, user)])
    return out


@router.get("/requests/summary", response_model=Summary, dependencies=_admin)
async def summary(request: Request) -> Summary:
    """For the top bar: the Requests tab (when there's a requester) and what's waiting."""
    app = (await request.app.state.integrations.media_server())[1]
    return Summary(**await _svc(request).summary(), server=app)


@router.get("/requests", response_model=list[RequestOut], dependencies=_admin)
async def all_requests(
    request: Request,
    state: Annotated[list[str] | None, Query(description="Only these states")] = None,
    user_id: str | None = None,
    title_id: str | None = None,
) -> list[RequestOut]:
    """Every request (admins), newest first."""
    rows = await _svc(request).find(user_id=user_id, states=state, title_id=title_id)
    return await _outs(request, rows)


@router.get("/requests/mine", response_model=list[RequestOut], dependencies=_mine)
async def my_requests(request: Request, p: CurrentPrincipal) -> list[RequestOut]:
    """Your own requests (nobody else's), newest first."""
    return await _outs(request, await _svc(request).find(user_id=p.id))


@router.post(
    "/requests",
    response_model=RequestOut,
    status_code=201,
    dependencies=_mine,
    responses=pr(409, 422),
)
async def make_request(
    body: RequestIn, request: Request, p: CurrentPrincipal, background: bool = APPROVE_LATER
) -> RequestOut:
    """Ask for a movie, show or artist. Refused when it's already there to watch."""
    user = await _auth(request).user(p.id)
    data = body.model_dump()
    data["options"] = body.options.model_dump(exclude_none=True)
    return await _one(request, await _svc(request).create(user, data, background=background))


@router.post(
    "/requests/{request_id}/cancel",
    response_model=RequestOut,
    dependencies=_mine,
    responses=pr(404, 409),
)
async def cancel(request_id: str, request: Request, p: CurrentPrincipal) -> RequestOut:
    return await _one(request, await _svc(request).cancel(request_id, p.id))


@router.post(
    "/requests/{request_id}/ask-keep",
    response_model=RequestOut,
    dependencies=_mine,
    responses=pr(404, 409),
)
async def ask_keep(request_id: str, request: Request, p: CurrentPrincipal) -> RequestOut:
    """Ask the admin to keep it (they decide)."""
    return await _one(request, await _svc(request).ask_keep(request_id, p.id))


@router.post(
    "/requests/{request_id}/done",
    response_model=RequestOut,
    dependencies=_mine,
    responses=pr(404, 409),
)
async def done(request_id: str, request: Request, p: CurrentPrincipal) -> RequestOut:
    """Done with it: removed now (unless someone else's request keeps it)."""
    return await _one(request, await _svc(request).done(request_id, p.id))


@router.post(
    "/requests/{request_id}/approve",
    response_model=RequestOut,
    dependencies=_admin,
    responses=pr(404, 409, 422),
)
async def approve(
    request_id: str, body: ApproveIn, request: Request, p: CurrentPrincipal,
    background: bool = APPROVE_LATER,
) -> RequestOut:  # fmt: skip
    """Add it (as asked, or with these changes) and tell them."""
    changes: dict[str, Any] = {"options": body.options.model_dump(exclude_none=True)}
    if body.keep is not None:
        if body.keep == "days" and body.keep_days not in DAY_CHOICES:
            body.keep_days = DAY_CHOICES[0]
        changes.update(keep=body.keep, keep_days=body.keep_days)
    return await _one(request, await _svc(request).approve(request_id, changes, p.actor(),
                                                           background=background))  # fmt: skip


@router.post(
    "/requests/{request_id}/decline",
    response_model=RequestOut,
    dependencies=_admin,
    responses=pr(404, 409),
)
async def decline(
    request_id: str, body: DeclineIn, request: Request, p: CurrentPrincipal
) -> RequestOut:
    return await _one(request, await _svc(request).decline(request_id, body.reason, p.actor()))


@router.post(
    "/requests/{request_id}/restore",
    response_model=RequestOut,
    dependencies=_admin,
    responses=pr(404, 409),
)
async def restore(request_id: str, request: Request, p: CurrentPrincipal) -> RequestOut:
    """Put a removed request's title back (while the recycle folder still has its files)."""
    return await _one(request, await _svc(request).restore(request_id, p.actor()))


@router.post(
    "/requests/{request_id}/keep",
    response_model=RequestOut,
    dependencies=_admin,
    responses=pr(404, 409, 422),
)
async def keep(request_id: str, body: KeepIn, request: Request, p: CurrentPrincipal) -> RequestOut:
    """Keep for good, extend, shorten, or remove now."""
    out = await _svc(request).keep(request_id, body.action, body.days, p.actor())
    return await _one(request, out)


# ---- what Discover needs (requesters: nothing about folders, files or settings) ----------


class ProfileChoice(BaseModel):
    id: str
    name: str
    media: str


class DiscoverOptions(BaseModel):
    kinds: list[str] = Field(description="What you may request")
    keep_forever: bool = Field(description="You may choose Keep forever")
    keep_days: list[int]
    profiles: list[ProfileChoice]
    default_profiles: dict[str, str | None] = Field(description="By kind: the default quality")
    series_mode: str
    minimum_availability: str
    server_app: str = Field(
        description="Plex, Jellyfin, Emby: where you watch (empty: none, requests paused)"
    )
    auto_approve: bool
    until_watched: bool = Field(
        description="\"Keep until you've watched it\" works for you (you're linked to your "
        "media-server user); never for music"
    )


class LibraryFact(BaseModel):
    title_id: str
    kind: str
    tmdb_id: int | None
    mbid: str | None
    state: TitleState


class ServerHasOut(BaseModel):
    app: str
    tmdb_ids: list[int]


@router.get("/requests/options", response_model=DiscoverOptions, dependencies=_mine)
async def discover_options(request: Request, p: CurrentPrincipal) -> DiscoverOptions:
    from fetchbox.modules.releases.rules import default_profile_id

    user = await _auth(request).user(p.id)
    cfg = request.app.state.config.current
    profiles = request.app.state.profiles
    rows = await profiles.list_profiles()
    defaults = {k: await default_profile_id(profiles, cfg.rules, k)
                for k in ("movie", "series", "music")}  # fmt: skip
    app = (await request.app.state.integrations.media_server())[1]
    return DiscoverOptions(
        until_watched=_svc(request).can_watch(user, "movie"),
        kinds=user.kinds or ["movie", "series", "music"],
        keep_forever=user.keep_forever or user.role == "admin",
        keep_days=list(DAY_CHOICES),
        profiles=[ProfileChoice(id=x.id, name=x.name, media=x.media) for x in rows],
        default_profiles=defaults,
        series_mode=cfg.rules.series.series_mode,
        minimum_availability=cfg.rules.movie.minimum_availability,
        server_app=app, auto_approve=user.auto_approve or user.role == "admin",
    )  # fmt: skip


@router.get("/requests/library", response_model=list[LibraryFact], dependencies=_mine)
async def library_facts(request: Request, kind: Kind) -> list[LibraryFact]:
    """What's in the library of a kind, and where it is (In library, Downloading…): what
    Discover's cards say. Nothing about who asked, or files."""
    from sqlalchemy import select

    from fetchbox.modules.media.models import Title
    from fetchbox.modules.media.router import _many

    media = request.app.state.media
    async with media.db.sessionmaker() as s:
        rows = list((await s.execute(select(Title).where(Title.kind == kind))).scalars())
    return [
        LibraryFact(title_id=t.id, kind=t.kind, tmdb_id=t.tmdb_id, mbid=t.mbid, state=_stage(t))
        for t in await _many(media, rows)
    ]


@router.get("/requests/have", response_model=ServerHasOut, dependencies=_mine)
async def have(request: Request, kind: Literal["movie", "series"]) -> ServerHasOut:
    """What the media server has (Discover marks it "In Plex"; it can't be requested)."""
    app, ids = await request.app.state.integrations.have(kind)
    nums = sorted({int(i.split("://", 1)[1]) for i in ids
                   if i.startswith("tmdb://") and i.split("://", 1)[1].isdigit()})  # fmt: skip
    return ServerHasOut(app=app, tmdb_ids=nums)


@router.get(
    "/requests/music-search",
    response_model=list[ArtistHit],
    dependencies=_mine,
    responses=pr(409),
)
async def music_search(
    request: Request, q: str = Query(min_length=1, max_length=200)
) -> list[ArtistHit]:
    """Find an artist on MusicBrainz (Discover's Music: as Add's)."""
    return await search_artists(request, q)


@router.get("/requests/music-find", response_model=MusicFound, dependencies=_mine)
async def music_find(request: Request, q: str = Query(min_length=1, max_length=200)) -> MusicFound:
    """Songs, albums and artists (Discover's Music: as Add's)."""
    return await find_music(request, q)


@router.get("/requests/music-song", response_model=PickOut, dependencies=_mine,
            responses=pr(404, 409))  # fmt: skip
async def music_song(
    request: Request,
    title: str = Query(min_length=1, max_length=500),
    artist: str = Query(min_length=1, max_length=500),
    isrc: str | None = Query(default=None, max_length=20),
) -> PickOut:
    """A song, and the release it would come from (Discover's: as Add's)."""
    return await find_song(request, title, artist, isrc)


@router.get("/requests/music-album", response_model=PickOut, dependencies=_mine,
            responses=pr(404, 409, 422))  # fmt: skip
async def music_album(
    request: Request,
    mbid: str | None = Query(default=None, min_length=36, max_length=36),
    title: str | None = Query(default=None, max_length=500),
    artist: str | None = Query(default=None, max_length=500),
) -> PickOut:
    """An album (Discover's, and Trending's: as Add's)."""
    return await find_album(request, mbid, title, artist)


# ---- notices (the bell) -----------------------------------------------------------------


class NoticeOut(BaseModel):
    id: str
    kind: str
    text: str
    request_id: str | None
    title_id: str | None
    poster_url: str | None
    created_at: datetime
    read: bool


class Notices(BaseModel):
    unread: int
    items: list[NoticeOut]


def _notice(n: UserNotice, lang: str | None = None) -> NoticeOut:
    return NoticeOut(id=n.id, kind=n.kind, text=wording.notice(n.text, lang),
                     request_id=n.request_id,
                     title_id=n.title_id, poster_url=n.poster_url, created_at=n.created_at,
                     read=n.read_at is not None)  # fmt: skip


_anyone = [Depends(require("requests:read"))]


@router.get("/notices", response_model=Notices, dependencies=_anyone)
async def notices(request: Request, p: CurrentPrincipal) -> Notices:
    svc = _svc(request)
    if p.type != "user":
        return Notices(unread=0, items=[])
    lang = (await get_auth(request).user(p.id)).language  # in the reader's language
    return Notices(unread=await svc.unread(p.id),
                   items=[_notice(n, lang) for n in await svc.notices(p.id)])  # fmt: skip


@router.post("/notices/read", status_code=204, dependencies=_anyone)
async def read_notices(request: Request, p: CurrentPrincipal) -> Response:
    if p.type == "user":
        await _svc(request).mark_read(p.id)
    return Response(status_code=204)
