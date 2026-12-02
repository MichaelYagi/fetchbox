"""Plex watchlists: what's bookmarked in Plex arrives in the library.

People sign in with Plex (its PIN flow: no password reaches Fetchbox) and each signed-in
account's watchlist is read every few minutes. A movie or show seen there for the first
time is added with the configured quality and searched for, or, with "ask first", waits
for approval. Each title seen is remembered with what became of it, so one removed in
Fetchbox isn't added again just because it's still on the watchlist, and one already in
the library is left as it is.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any

import httpx
import structlog
from sqlalchemy import func, or_, select

from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, NotFoundError, ProblemError
from fetchbox.core.events import Actor, EventBus, Subject
from fetchbox.core.ids import new_id
from fetchbox.core.secrets import SecretBox
from fetchbox.modules.discovery.service import DiscoveryService
from fetchbox.modules.integrations.service import IntegrationsService
from fetchbox.modules.media.models import Title
from fetchbox.modules.media.service import MediaService
from fetchbox.modules.profiles.service import ProfilesService
from fetchbox.modules.releases.rules import default_profile_id
from fetchbox.modules.system.config import ConfigService
from fetchbox.modules.watchlist.models import FollowedList, PlexAccount, TraktUser, WatchlistItem
from fetchbox.providers.lists import ListError, ListItem, ListRef, Lists, parse_url
from fetchbox.providers.media_servers.plex_tv import (
    PlexPerson,
    PlexTv,
    PlexTvError,
    WatchItem,
)
from fetchbox.providers.media_servers.trakt import Trakt, TraktError

log = structlog.get_logger(__name__)

SYNC_JOB = "watchlist.sync"
SYSTEM = Actor(type="system", id="watchlist", name="Plex watchlist")


def _aad(account_id: str) -> str:
    return f"plex_account:{account_id}"


class WatchlistService:
    def __init__(
        self,
        db: Database,
        bus: EventBus,
        box: SecretBox,
        config: ConfigService,
        media: MediaService,
        discovery: DiscoveryService,
        profiles: ProfilesService,
        integrations: IntegrationsService,
    ) -> None:
        self.db = db
        self.bus = bus
        self.box = box
        self.config = config
        self.media = media
        self.discovery = discovery
        self.profiles = profiles
        self.integrations = integrations
        self.transport: httpx.AsyncBaseTransport | None = None  # (tests)
        self._bg: set[asyncio.Task[None]] = set()
        self._last_list_task: asyncio.Task[None] | None = None  # (tests wait for it)
        # Requests (set once both exist): a requester's watchlist asks, it doesn't add
        self.requests: Any = None

    async def _plex(self) -> PlexTv:
        cfg = self.config.current.watchlist
        if not cfg.client_id:  # this Fetchbox's id with Plex, made once and kept
            await self.config.update(
                {"watchlist": {"client_id": f"fetchbox-{uuid.uuid4()}"}}, if_match=None,
                actor=SYSTEM,
            )  # fmt: skip
        return PlexTv(self.config.current.watchlist.client_id, transport=self.transport)

    # ---- signing in ------------------------------------------------------------------------

    async def start_sign_in(self) -> dict[str, Any]:
        """A PIN, and the plex.tv page where the person approves Fetchbox."""
        plex = await self._plex()
        try:
            pin = await plex.create_pin()
            return {"pin_id": pin.id, "url": plex.auth_url(pin), "expires_in": pin.expires_in}
        except PlexTvError as exc:
            raise ProblemError(502, "Plex unavailable", detail=exc.message) from None
        finally:
            await plex.aclose()

    async def finish_sign_in(self, pin_id: int, *, actor: Actor) -> PlexAccount | None:
        """The account, once the PIN was approved on plex.tv; None while it isn't yet."""
        plex = await self._plex()
        try:
            pin = await plex.check_pin(pin_id)
            if pin.token is None:
                return None
            user = await plex.user(pin.token)
        except PlexTvError as exc:
            raise ProblemError(502, "Plex unavailable", detail=exc.message) from None
        finally:
            await plex.aclose()
        return await self._save_account(pin.token, user, actor)

    async def from_server(self, server_id: str, *, actor: Actor) -> PlexAccount:
        """Follow the watchlist of the account a Plex server was added with, using the
        token Fetchbox already has for it (no sign-in)."""
        _name, token = await self.integrations.plex_token(server_id)
        plex = await self._plex()
        try:
            user = await plex.user(token)
        except PlexTvError as exc:
            if exc.kind == "auth":
                raise ConflictError(
                    "Plex didn't accept that server's token for the watchlist (a server "
                    "token, not an account's): use Sign in with Plex instead"
                ) from None
            raise ProblemError(502, "Plex unavailable", detail=exc.message) from None
        finally:
            await plex.aclose()
        return await self._save_account(token, user, actor)

    async def identity(self, pin_id: int) -> tuple[str, Any] | None:
        """Who approved this PIN on plex.tv: (their token, their Plex user), or None while
        it isn't approved yet. Nothing is saved (signing a requester in)."""
        plex = await self._plex()
        try:
            pin = await plex.check_pin(pin_id)
            if pin.token is None:
                return None
            return pin.token, await plex.user(pin.token)
        except PlexTvError as exc:
            raise ProblemError(502, "Plex unavailable", detail=exc.message) from None
        finally:
            await plex.aclose()

    async def follow_for(self, user_id: str, token: str, plex_user: Any, actor: Actor) -> None:
        """A requester signed in with Plex: their watchlist is followed (with their own
        token, private or not), as their requests."""
        row = await self._save_account(token, plex_user, actor)
        async with self.db.sessionmaker() as s:
            got = await s.get(PlexAccount, row.id)
            if got is not None:
                got.user_id, got.via = user_id, "own"
                await s.commit()

    # ---- your Plex people (with the token your Plex server was added with) ---------------

    async def _owner(self) -> tuple[str, set[str]] | None:
        try:
            got: tuple[str, set[str]] | None = await self.integrations.plex_owner()
        except Exception as exc:
            log.info("watchlist.no_owner_token", error=str(exc))
            return None
        return got

    async def people(self) -> list[PlexPerson]:
        """Your Plex friends and Plex Home users (from plex.tv). Empty: no Plex server,
        or plex.tv didn't answer."""
        owner = await self._owner()
        if owner is None:
            return []
        plex = await self._plex()
        found: dict[str, PlexPerson] = {}
        try:
            for get in (plex.home_users, plex.friends):
                try:
                    for p in await get(owner[0]):
                        found.setdefault(p.uuid, p)
                except PlexTvError as exc:
                    log.info("watchlist.people", error=exc.message)
        finally:
            await plex.aclose()
        return sorted(found.values(), key=lambda p: p.name.casefold())

    async def sees_server(self, token: str) -> bool:
        """This Plex account can see one of your Plex servers (signing in with Plex)."""
        owner = await self._owner()
        if owner is None or not owner[1]:
            return False
        plex = await self._plex()
        try:
            return bool(await plex.servers(token) & owner[1])
        except PlexTvError as exc:
            raise ProblemError(502, "Plex unavailable", detail=exc.message) from None
        finally:
            await plex.aclose()

    async def follow_linked(
        self, user_id: str, uuid: str, name: str, *, home: bool, pin: str | None, actor: Actor
    ) -> None:
        """A requester linked to a friend or Plex Home user: their watchlist is read with
        your token (a friend's when they share it with friends; a Home user's by switching
        to them, with their PIN when they have one)."""
        async with self.db.sessionmaker() as s:
            row = (
                await s.execute(select(PlexAccount).where(PlexAccount.plex_id == uuid))
            ).scalar_one_or_none()
            if row is not None and row.via == "own":  # (they signed in: their token wins)
                row.user_id = user_id
                await s.commit()
                return
            if row is None:
                row = PlexAccount(id=new_id(), plex_id=uuid, username=name)
                s.add(row)
            row.username, row.user_id, row.enabled, row.last_error = name, user_id, True, None
            row.via = "home" if home else "friend"
            row.token = self.box.encrypt(pin or "", aad=_aad(row.id))
            await s.commit()

    async def unfollow_linked(self, user_id: str) -> None:
        """Unlinked: their watchlist isn't read with your token any more."""
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(PlexAccount).where(PlexAccount.user_id == user_id,
                                              PlexAccount.via != "own")
                )
            ).scalars()  # fmt: skip
            for row in rows:
                await s.delete(row)
            await s.commit()

    async def linked(self, user_id: str) -> PlexAccount | None:
        """The watchlist followed for a requester (any way), with its last read."""
        async with self.db.sessionmaker() as s:
            q = select(PlexAccount).where(PlexAccount.user_id == user_id)
            return (await s.execute(q)).scalars().first()

    async def seen(self, account_id: str) -> dict[str, int]:
        """What became of its titles: requested, already there (in the media server or the
        library), skipped (no TMDB id)."""
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(WatchlistItem.state, func.count())
                    .where(WatchlistItem.account_id == account_id)
                    .group_by(WatchlistItem.state)
                )
            ).all()
        return {str(state): int(n) for state, n in rows}

    async def libraries_for(self, user_id: str) -> set[str] | None:
        """The Plex libraries a linked requester sees on your server (their own token,
        a Plex Home user's switched one, or your sharing settings for a friend). None:
        every library, or it can't say."""
        account = await self.linked(user_id)
        if account is None:
            return None
        owner_got = await self._owner()
        owner = owner_got[0] if owner_got else None
        plex = await self._plex()
        try:
            if account.via == "friend":
                if owner_got is None or not owner_got[1]:
                    return None
                for machine in owner_got[1]:
                    shared = await plex.shared_sections(owner_got[0], machine)
                    if account.username.casefold() in shared:
                        return shared[account.username.casefold()]
                return None
            token = await self._token_for(plex, account, owner)
        except PlexTvError:
            return None
        finally:
            await plex.aclose()
        got: set[str] | None = await self.integrations.user_libraries("plex", "", token)
        return got

    async def _token_for(self, plex: PlexTv, account: PlexAccount, owner: str | None) -> str:
        """The token that reads this account's watchlist: theirs, or a Home user's from
        your token (friends: your token)."""
        secret = self.box.decrypt(account.token, aad=_aad(account.id))
        if account.via == "own":
            return secret
        if owner is None:
            raise PlexTvError("auth", "no Plex server to read it through")
        if account.via == "home":
            return await plex.switch_home_user(owner, account.plex_id, secret or None)
        return owner

    async def _save_account(self, token: str, user: Any, actor: Actor) -> PlexAccount:
        async with self.db.sessionmaker() as s:
            row = (
                await s.execute(select(PlexAccount).where(PlexAccount.plex_id == user.id))
            ).scalar_one_or_none()
            if row is None:  # (signing in again replaces the token, keeps what it saw)
                row = PlexAccount(id=new_id(), plex_id=user.id, username=user.username)
                s.add(row)
            row.username, row.enabled, row.last_error = user.username, True, None
            row.token = self.box.encrypt(token, aad=_aad(row.id))
            await s.commit()
            await s.refresh(row)
        await self.bus.emit("watchlist.account_added", subject=Subject(type="plex_account",
                            id=row.id), actor=actor, name=row.username)  # fmt: skip
        return row

    async def accounts(self) -> list[PlexAccount]:
        async with self.db.sessionmaker() as s:
            q = select(PlexAccount).order_by(PlexAccount.created_at)
            return list((await s.execute(q)).scalars())

    async def set_enabled(self, account_id: str, enabled: bool) -> PlexAccount:
        async with self.db.sessionmaker() as s:
            row = await s.get(PlexAccount, account_id)
            if row is None:
                raise NotFoundError("plex_account", account_id)
            row.enabled = enabled
            await s.commit()
            await s.refresh(row)
            return row

    async def remove_account(self, account_id: str, *, actor: Actor) -> None:
        """Stop following it (what it added stays in the library)."""
        async with self.db.sessionmaker() as s:
            row = await s.get(PlexAccount, account_id)
            if row is None:
                raise NotFoundError("plex_account", account_id)
            name = row.username
            await s.delete(row)
            await s.commit()
        await self.bus.emit("watchlist.account_removed", subject=Subject(type="plex_account",
                            id=account_id), actor=actor, name=name)  # fmt: skip

    # ---- Trakt -------------------------------------------------------------------------------

    def _trakt(self) -> Trakt:
        key = self.config.current.watchlist.trakt_client_id
        if key is None:
            raise ConflictError(
                "add a Trakt Client ID first: make a free API app at trakt.tv/oauth/applications"
            )
        return Trakt(key.get_secret_value(), transport=self.transport)

    async def trakt_users(self) -> list[TraktUser]:
        async with self.db.sessionmaker() as s:
            q = select(TraktUser).order_by(TraktUser.created_at)
            return list((await s.execute(q)).scalars())

    async def add_trakt_user(self, username: str, *, actor: Actor) -> TraktUser:
        """Follow a Trakt user's watchlist (checked with Trakt first: it must be public)."""
        name = username.strip().lstrip("@")
        trakt = self._trakt()
        try:
            await trakt.watchlist(name)
        except TraktError as exc:
            if exc.kind == "unavailable":
                raise ProblemError(502, "Trakt unavailable", detail=exc.message) from None
            raise ConflictError(exc.message) from None
        finally:
            await trakt.aclose()
        async with self.db.sessionmaker() as s:
            if (await s.execute(select(TraktUser).where(TraktUser.username == name))).first():
                raise ConflictError(f"{name}'s Trakt watchlist is already followed")
            row = TraktUser(id=new_id(), username=name)
            s.add(row)
            await s.commit()
            await s.refresh(row)
        await self.bus.emit("watchlist.trakt_added", subject=Subject(type="trakt_user",
                            id=row.id), actor=actor, name=name)  # fmt: skip
        return row

    async def set_trakt_enabled(self, user_id: str, enabled: bool) -> TraktUser:
        async with self.db.sessionmaker() as s:
            row = await s.get(TraktUser, user_id)
            if row is None:
                raise NotFoundError("trakt_user", user_id)
            row.enabled = enabled
            await s.commit()
            await s.refresh(row)
            return row

    async def remove_trakt_user(self, user_id: str, *, actor: Actor) -> None:
        async with self.db.sessionmaker() as s:
            row = await s.get(TraktUser, user_id)
            if row is None:
                raise NotFoundError("trakt_user", user_id)
            name = row.username
            await s.delete(row)
            await s.commit()
        await self.bus.emit("watchlist.trakt_removed", subject=Subject(type="trakt_user",
                            id=user_id), actor=actor, name=name)  # fmt: skip

    async def _sync_trakt(self, counts: dict[str, Any], actor: Actor) -> None:
        users = [u for u in await self.trakt_users() if u.enabled]
        if not users or self.config.current.watchlist.trakt_client_id is None:
            return
        trakt = self._trakt()
        try:
            for u in users:
                try:
                    found = await trakt.watchlist(u.username)
                    async with self.db.sessionmaker() as s:
                        known = set(
                            (
                                await s.execute(
                                    select(WatchlistItem.plex_key).where(
                                        WatchlistItem.trakt_user_id == u.id
                                    )
                                )
                            ).scalars()
                        )
                    new = 0
                    for w in found:
                        if w.key in known:
                            continue
                        state = await self._new(
                            w, await self._tmdb_id(w), actor, owner=u.username,
                            source="Trakt", trakt_user_id=u.id,
                        )  # fmt: skip
                        counts[state] = counts.get(state, 0) + 1
                        new += 1
                    await self._trakt_ok(u.id, None, len(found))
                    self._read(counts, u.username, "Trakt", len(found), new)
                except TraktError as exc:
                    counts["failed_accounts"] += 1
                    await self._trakt_ok(u.id, exc.message)
                    counts["watchlists"].append({"name": u.username, "source": "Trakt",
                                                 "error": exc.message})  # fmt: skip
                    log.warning("watchlist.trakt_failed", user=u.username, error=exc.message)
        finally:
            await trakt.aclose()

    async def _trakt_ok(self, user_id: str, error: str | None, count: int | None = None) -> None:
        async with self.db.sessionmaker() as s:
            row = await s.get(TraktUser, user_id)
            if row is not None:
                row.last_sync_at, row.last_error = utcnow(), error
                if count is not None:
                    row.last_count = count
                await s.commit()

    # ---- the watchlist ---------------------------------------------------------------------

    async def items(
        self, *, states: list[str] | None = None, limit: int = 200,
        account_id: str | None = None,
    ) -> list[dict[str, Any]]:  # fmt: skip
        async with self.db.sessionmaker() as s:
            q = (
                select(WatchlistItem, PlexAccount.username, TraktUser.username, FollowedList.name)
                .outerjoin(PlexAccount, PlexAccount.id == WatchlistItem.account_id)
                .outerjoin(TraktUser, TraktUser.id == WatchlistItem.trakt_user_id)
                .outerjoin(FollowedList, FollowedList.id == WatchlistItem.list_id)
                .order_by(WatchlistItem.updated_at.desc())
                .limit(limit)
            )
            if states:
                q = q.where(WatchlistItem.state.in_(states))
            if account_id:
                q = q.where(WatchlistItem.account_id == account_id)
            else:  # (a requester's: their requests, under Settings > Users, not here)
                q = q.where(or_(PlexAccount.user_id.is_(None), WatchlistItem.account_id.is_(None)))
            rows = (await s.execute(q)).all()
        return [
            {"id": i.id, "account": plex or trakt or listed or "",
             "source": "trakt" if trakt else "list" if listed else "plex",
             "kind": i.kind, "name": i.name, "year": i.year, "tmdb_id": i.tmdb_id,
             "state": i.state, "reason": i.reason, "title_id": i.title_id, "seen_at": i.seen_at,
             "updated_at": i.updated_at}
            for i, plex, trakt, listed in rows
        ]  # fmt: skip

    async def sync(self, *, actor: Actor = SYSTEM, user_id: str | None = None) -> dict[str, Any]:
        """Read every followed watchlist (or only a requester's: ``user_id``); add what's new
        on it. Also says, per watchlist, how many titles it had and how many were new
        (Check now shows it)."""
        counts: dict[str, Any] = {"added": 0, "waiting": 0, "in_library": 0, "skipped": 0,
                                  "failed_accounts": 0, "watchlists": []}  # fmt: skip
        if user_id is None:
            await self._sync_trakt(counts, actor)
            await self._sync_lists(counts, actor)
        accounts = [a for a in await self.accounts() if a.enabled
                    and (user_id is None or a.user_id == user_id)]  # fmt: skip
        if not accounts:
            return counts
        plex = await self._plex()
        owner_got = await self._owner() if any(a.via != "own" for a in accounts) else None
        owner = owner_got[0] if owner_got else None
        try:
            for account in accounts:
                try:
                    if account.via == "friend":
                        token = await self._token_for(plex, account, owner)
                        found = await plex.friend_watchlist(token, account.plex_id)
                    else:
                        token = await self._token_for(plex, account, owner)
                        found = await plex.watchlist(token)
                    async with self.db.sessionmaker() as s:
                        known = set(
                            (
                                await s.execute(
                                    select(WatchlistItem.plex_key).where(
                                        WatchlistItem.account_id == account.id
                                    )
                                )
                            ).scalars()
                        )
                    new = 0
                    for w in found:
                        if w.key in known:
                            continue
                        new += 1
                        tmdb_id = await self._tmdb_id(w, plex=plex, token=token)
                        if account.user_id and self.requests is not None:
                            state = await self._ask(w, tmdb_id, account)
                            counts[state] = counts.get(state, 0) + 1
                            continue
                        state = await self._new(
                            w, tmdb_id, actor, owner=account.username, source="Plex",
                            account_id=account.id,
                        )  # fmt: skip
                        counts[state] = counts.get(state, 0) + 1
                    await self._account_ok(account.id, None, len(found))
                    self._read(counts, account.username, "Plex", len(found), new)
                except PlexTvError as exc:
                    counts["failed_accounts"] += 1
                    await self._account_ok(account.id, exc.message)
                    counts["watchlists"].append({"name": account.username, "source": "Plex",
                                                 "error": exc.message})  # fmt: skip
                    log.warning(
                        "watchlist.sync_failed", account=account.username, error=exc.message
                    )
        finally:
            await plex.aclose()
        return counts

    async def _ask(self, w: WatchItem, tmdb_id: int | None, account: PlexAccount) -> str:
        """A requester's watchlist: what's new there becomes their request (nothing for
        what the media server or the library has: they're told it's there)."""
        row = WatchlistItem(
            id=new_id(), account_id=account.id, plex_key=w.key, kind=w.kind, name=w.title,
            year=w.year, tmdb_id=tmdb_id, state="skipped",
        )  # fmt: skip
        if tmdb_id is None:
            row.reason = "Plex doesn't say which TMDB title this is"
        else:
            try:
                await self.requests.from_watchlist(account.user_id, w.kind, tmdb_id,
                                                   w.title, w.year)  # fmt: skip
                row.state = "requested"  # (not "waiting": the request is what waits)
            except ProblemError as exc:  # already there, or already asked
                row.state, row.reason = "in_library", exc.problem.detail
        async with self.db.sessionmaker() as s:
            s.add(row)
            await s.commit()
        return row.state

    # ---- public lists (IMDb, Letterboxd, TMDB) ------------------------------------------------

    async def lists(self) -> list[FollowedList]:
        async with self.db.sessionmaker() as s:
            q = select(FollowedList).order_by(FollowedList.created_at)
            return list((await s.execute(q)).scalars())

    async def _tmdb_get(self) -> Any:
        """TMDB's API through the key in Settings (lists and collections), or None."""
        if not self.discovery.tmdb_key:
            return None
        provider = self.discovery.provider()
        return getattr(provider, "_get", None)

    async def add_list(self, url: str, *, actor: Actor) -> FollowedList:
        """Follow a public list: read once now (so a wrong address says so), then with the
        watchlists."""
        try:
            ref = parse_url(url)
        except ListError as exc:
            raise ProblemError(422, "Validation Failed", exc.message, slug="validation") from None
        async with self.db.sessionmaker() as s:
            dup = (
                await s.execute(
                    select(FollowedList).where(FollowedList.kind == ref.kind,
                                               FollowedList.ref == ref.ref)
                )
            ).scalar_one_or_none()  # fmt: skip
        if dup is not None:
            raise ConflictError(f"{dup.name} is followed already")
        lists = Lists(transport=self.transport)
        try:
            name = await lists.check(ref, await self._tmdb_get())
        except ListError as exc:
            raise ProblemError(422, "List unavailable", exc.message, slug="list") from None
        finally:
            await lists.aclose()
        row = FollowedList(id=new_id(), kind=ref.kind, ref=ref.ref, url=ref.url,
                           name=(name or ref.name)[:300], enabled=True, known={},
                           created_at=utcnow())  # fmt: skip
        async with self.db.sessionmaker() as s:
            s.add(row)
            await s.commit()
            await s.refresh(row)
        # read now, in the background: a big Letterboxd list looks up each film once
        task = asyncio.create_task(self._sync_lists({"watchlists": [], "failed_accounts": 0},
                                                    actor, only=row.id))  # fmt: skip
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        self._last_list_task = task
        return row

    async def _list(self, list_id: str) -> FollowedList:
        async with self.db.sessionmaker() as s:
            row = await s.get(FollowedList, list_id)
        if row is None:
            raise NotFoundError("list", list_id)
        return row

    async def set_list_enabled(self, list_id: str, enabled: bool) -> FollowedList:
        async with self.db.sessionmaker() as s:
            row = await s.get(FollowedList, list_id)
            if row is None:
                raise NotFoundError("list", list_id)
            row.enabled = enabled
            await s.commit()
            await s.refresh(row)
        return row

    async def remove_list(self, list_id: str) -> None:
        """Stop following it (what it added stays in the library)."""
        async with self.db.sessionmaker() as s:
            row = await s.get(FollowedList, list_id)
            if row is None:
                raise NotFoundError("list", list_id)
            await s.delete(row)
            await s.commit()

    async def _list_tmdb(self, it: ListItem) -> tuple[str | None, int | None]:
        """A list title's kind and TMDB id (an IMDb id is looked up on TMDB)."""
        if it.tmdb_id:
            return it.kind, it.tmdb_id
        if it.imdb_id and self.discovery.configured:
            try:
                found = await self.discovery.provider().find_by_external_id("imdb", it.imdb_id)
            except Exception:
                return it.kind, None
            if found is not None:
                return found.kind, found.tmdb_id
        return it.kind, None

    async def _sync_lists(
        self, counts: dict[str, Any], actor: Actor, *, only: str | None = None
    ) -> None:
        rows = [x for x in await self.lists() if x.enabled and (only is None or x.id == only)]
        if not rows:
            return
        tmdb_get = await self._tmdb_get()
        lists = Lists(transport=self.transport)
        try:
            for fl in rows:
                ref = ListRef(fl.kind, fl.ref, fl.url, fl.name)  # type: ignore[arg-type]
                try:
                    _name, items = await lists.read(ref, tmdb_get, known=dict(fl.known or {}))
                except ListError as exc:
                    await self._list_ok(fl.id, exc.message)
                    counts["watchlists"].append({"name": fl.name, "source": "List",
                                                 "error": exc.message})  # fmt: skip
                    continue
                async with self.db.sessionmaker() as s:
                    seen = set(
                        (
                            await s.execute(
                                select(WatchlistItem.plex_key).where(WatchlistItem.list_id == fl.id)
                            )
                        ).scalars()
                    )
                new = 0
                known = dict(fl.known or {})
                for it in items:
                    if fl.kind == "letterboxd" and it.tmdb_id:
                        known[it.key] = it.tmdb_id
                    if it.key in seen:
                        continue
                    new += 1
                    kind, tmdb_id = await self._list_tmdb(it)
                    w = WatchItem(key=it.key, kind=kind or "movie",  # type: ignore[arg-type]
                                  title=it.title, year=it.year, guid="")  # fmt: skip
                    state = await self._new(w, tmdb_id, actor, owner=fl.name, source=fl.name,
                                            list_id=fl.id)  # fmt: skip
                    counts[state] = counts.get(state, 0) + 1
                await self._list_ok(fl.id, None, len(items), known)
                self._read(counts, fl.name, "List", len(items), new)
        finally:
            await lists.aclose()

    async def _list_ok(
        self, list_id: str, error: str | None, count: int | None = None,
        known: dict[str, Any] | None = None,
    ) -> None:  # fmt: skip
        async with self.db.sessionmaker() as s:
            row = await s.get(FollowedList, list_id)
            if row is not None:
                row.last_sync_at, row.last_error = utcnow(), error
                if count is not None:
                    row.last_count = count
                if known is not None:
                    row.known = known
                await s.commit()

    @staticmethod
    def _read(counts: dict[str, Any], name: str, source: str, found: int, new: int) -> None:
        counts["watchlists"].append({"name": name, "source": source, "titles": found, "new": new})
        log.info("watchlist.read", account=name, source=source, titles=found, new=new)

    async def _account_ok(
        self, account_id: str, error: str | None, count: int | None = None
    ) -> None:
        async with self.db.sessionmaker() as s:
            row = await s.get(PlexAccount, account_id)
            if row is not None:
                row.last_sync_at, row.last_error = utcnow(), error
                if count is not None:
                    row.last_count = count
                await s.commit()

    async def _tmdb_id(
        self, w: WatchItem, *, plex: PlexTv | None = None, token: str = ""
    ) -> int | None:
        ids: dict[str, Any] = {"tmdb_id": w.tmdb_id, "imdb_id": w.imdb_id}
        if ids["tmdb_id"] is None and ids["imdb_id"] is None and plex is not None:
            ids.update(await plex.ids(token, w.key))  # (the listing didn't carry them)
        if ids.get("tmdb_id"):
            return int(ids["tmdb_id"])
        if ids.get("imdb_id") and self.discovery.configured:
            try:
                found = await self.discovery.provider().find_by_external_id("imdb", ids["imdb_id"])
            except Exception:
                return None
            if found is not None and found.kind == w.kind:
                return found.tmdb_id
        return None

    async def _new(
        self,
        w: WatchItem,
        tmdb_id: int | None,
        actor: Actor,
        *,
        owner: str,
        source: str,
        account_id: str | None = None,
        trakt_user_id: str | None = None,
        list_id: str | None = None,
    ) -> str:
        """A title seen on a watchlist (or a followed list) for the first time: added,
        waiting, already there or skipped (and why)."""
        row = WatchlistItem(
            id=new_id(), account_id=account_id, trakt_user_id=trakt_user_id, list_id=list_id,
            plex_key=w.key,
            kind=w.kind, name=w.title, year=w.year, tmdb_id=tmdb_id, state="skipped",
        )  # fmt: skip
        if tmdb_id is None:
            row.reason = f"{source} doesn't say which TMDB title this is"
        elif (existing := await self._in_library(w.kind, tmdb_id)) is not None:
            row.state, row.title_id = "in_library", existing
        elif self.config.current.watchlist.ask_first:
            row.state = "waiting"
        else:
            row.state, row.reason, row.title_id = await self._add(row, actor)
        async with self.db.sessionmaker() as s:
            s.add(row)
            await s.commit()
        if row.state in ("added", "waiting"):
            await self.bus.emit(
                f"watchlist.{row.state}", subject=Subject(type="watchlist_item", id=row.id),
                actor=actor, name=w.title, year=w.year, account=owner, source=source,
                title_id=row.title_id,
            )  # fmt: skip
        return row.state

    async def _in_library(self, kind: str, tmdb_id: int) -> str | None:
        async with self.db.sessionmaker() as s:
            q = select(Title.id).where(Title.kind == kind, Title.tmdb_id == tmdb_id)
            return (await s.execute(q)).scalar_one_or_none()

    async def _profile(self, kind: str) -> str | None:
        """The Download rules' default for the type (a quality chosen for the watchlist
        before there were Download rules still counts)."""
        cfg = self.config.current.watchlist
        chosen = cfg.series_profile_id if kind == "series" else cfg.movie_profile_id
        video = [p for p in await self.profiles.list_profiles() if p.media == "video"]
        if chosen and any(p.id == chosen for p in video):
            return str((await self.profiles.for_kind(chosen, kind)).id)  # the type's own
        return await default_profile_id(self.profiles, self.config.current.rules, kind)

    def _series_mode(self) -> Any:
        """The Download rules' TV default, unless the watchlist had its own set."""
        own = self.config.current.watchlist.series_mode
        return own if own != "all" else self.config.current.rules.series.series_mode

    async def _add(self, item: WatchlistItem, actor: Actor) -> tuple[str, str | None, str | None]:
        """Add it to the library and search for it: (state, reason, title id)."""
        assert item.tmdb_id is not None
        profile = await self._profile(item.kind)
        if profile is None:
            return "skipped", "no quality profile for movies and shows", None
        try:
            if item.kind == "series":
                t = await self.media.add_series(
                    item.tmdb_id, profile_id=profile, actor=actor,
                    monitor_mode=self._series_mode(),
                )  # fmt: skip
            else:
                t = await self.media.add_movie(
                    item.tmdb_id, profile_id=profile, monitored=True, actor=actor
                )
        except ConflictError:  # added meanwhile, by hand
            return "in_library", None, await self._in_library(item.kind, item.tmdb_id)
        except Exception as exc:
            why = exc.problem.detail if isinstance(exc, ProblemError) else str(exc)
            return "skipped", f"couldn't add it: {why or exc}", None
        return "added", None, t.id

    async def approve(self, item_id: str, *, actor: Actor) -> dict[str, Any]:
        """A waiting (or skipped) title: add it now."""
        async with self.db.sessionmaker() as s:
            item = await s.get(WatchlistItem, item_id)
            if item is None:
                raise NotFoundError("watchlist_item", item_id)
            if item.tmdb_id is None:
                raise ConflictError("Plex doesn't say which TMDB title this is: add it by hand")
            item.state, item.reason, item.title_id = await self._add(item, actor)
            item.updated_at = utcnow()
            await s.commit()
            await s.refresh(item)
            state, name, year, title_id = item.state, item.name, item.year, item.title_id
        out = next(i for i in await self.items() if i["id"] == item_id)
        if state == "added":
            source = "Trakt" if out["source"] == "trakt" else "Plex"
            await self.bus.emit("watchlist.added", subject=Subject(type="watchlist_item",
                                id=item_id), actor=actor, name=name, year=year,
                                account=out["account"], source=source,
                                title_id=title_id)  # fmt: skip
        return out

    async def dismiss(self, item_id: str) -> None:
        """Not wanted: it stays off the library, and isn't asked about again."""
        async with self.db.sessionmaker() as s:
            item = await s.get(WatchlistItem, item_id)
            if item is None:
                raise NotFoundError("watchlist_item", item_id)
            item.state, item.updated_at = "dismissed", utcnow()
            await s.commit()


def last_sync(accounts: list[PlexAccount]) -> datetime | None:
    times = [a.last_sync_at for a in accounts if a.last_sync_at]
    return max(times) if times else None
