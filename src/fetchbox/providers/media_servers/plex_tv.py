"""plex.tv: signing in with Plex, and an account's watchlist.

Signing in is Plex's own PIN flow, so Fetchbox never sees a password: Fetchbox asks for a
PIN, the person approves it on plex.tv (``auth_url``), and the PIN then carries the
account's token. The watchlist is what the account bookmarked with "+ Watchlist" in any
Plex app, read from Plex's Discover service; each title's TMDB, IMDb and TVDB ids come
from its ``Guid`` list (read for each new title when the listing doesn't carry them).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx

PLEX_TV = "https://plex.tv"
DISCOVER = "https://discover.provider.plex.tv"
COMMUNITY = "https://community.plex.tv/api"  # Plex's own GraphQL (friends' watchlists)
APP_AUTH = "https://app.plex.tv/auth"
PRODUCT = "Fetchbox"
PAGE = 100
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


class PlexTvError(Exception):
    def __init__(
        self, kind: Literal["auth", "unavailable", "invalid_response", "private"], message: str
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class Pin:
    id: int
    code: str
    token: str | None  # set once the person approved it on plex.tv
    expires_in: int | None = None


@dataclass(frozen=True)
class PlexUser:
    id: str
    username: str


@dataclass(frozen=True)
class PlexPerson:
    """Someone the owner shares Plex with: a friend, or a Plex Home user (managed: no
    plex.tv sign-in of their own; ``protected``: their Home PIN is needed to switch)."""

    uuid: str
    name: str
    email: str | None
    home: bool
    managed: bool = False
    protected: bool = False


@dataclass(frozen=True)
class WatchItem:
    key: str  # Plex's ratingKey: the item's id on the watchlist
    kind: Literal["movie", "series"]
    title: str
    year: int | None
    guid: str
    tmdb_id: int | None = None
    imdb_id: str | None = None
    tvdb_id: int | None = None


def ids_of(guids: list[dict[str, Any]]) -> dict[str, Any]:
    """{"tmdb_id": 438631, "imdb_id": "tt1160419", "tvdb_id": ...} from Plex's Guid list
    (``[{"id": "tmdb://438631"}, {"id": "imdb://tt1160419"}]``)."""
    out: dict[str, Any] = {}
    for g in guids:
        scheme, _, value = str(g.get("id") or "").partition("://")
        if scheme == "tmdb" and value.isdigit():
            out["tmdb_id"] = int(value)
        elif scheme == "tvdb" and value.isdigit():
            out["tvdb_id"] = int(value)
        elif scheme == "imdb" and value.startswith("tt"):
            out["imdb_id"] = value
    return out


class PlexTv:
    def __init__(
        self, client_id: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.client_id = client_id
        self._http = httpx.AsyncClient(
            timeout=TIMEOUT,
            transport=transport,
            headers={
                "Accept": "application/json",
                "X-Plex-Product": PRODUCT,
                "X-Plex-Client-Identifier": client_id,
            },
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, url: str, *, token: str | None = None, **params: Any) -> Any:
        headers = {"X-Plex-Token": token} if token else {}
        return await self._call("GET", url, headers=headers, params=params)

    async def _call(self, method: str, url: str, **kw: Any) -> Any:
        try:
            r = await self._http.request(method, url, **kw)
        except httpx.TimeoutException:
            raise PlexTvError("unavailable", "plex.tv timed out") from None
        except httpx.HTTPError as exc:
            raise PlexTvError("unavailable", f"plex.tv unreachable: {type(exc).__name__}") from None
        if r.status_code == 401:
            raise PlexTvError("auth", "Plex no longer accepts this sign-in: sign in again")
        if r.status_code >= 400:
            raise PlexTvError("unavailable", f"plex.tv returned HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise PlexTvError("invalid_response", "plex.tv sent something unexpected") from None

    # ---- signing in --------------------------------------------------------------------------

    async def create_pin(self) -> Pin:
        d = await self._call("POST", f"{PLEX_TV}/api/v2/pins", params={"strong": "true"})
        return Pin(id=int(d["id"]), code=str(d["code"]), token=None, expires_in=d.get("expiresIn"))

    def auth_url(self, pin: Pin) -> str:
        """Where the person approves Fetchbox (Plex's sign-in page)."""
        q = urlencode({"clientID": self.client_id, "code": pin.code,
                       "context[device][product]": PRODUCT})  # fmt: skip
        return f"{APP_AUTH}#?{q}"

    async def check_pin(self, pin_id: int) -> Pin:
        d = await self._get(f"{PLEX_TV}/api/v2/pins/{pin_id}")
        return Pin(id=int(d["id"]), code=str(d["code"]), token=d.get("authToken") or None)

    async def user(self, token: str) -> PlexUser:
        d = await self._get(f"{PLEX_TV}/api/v2/user", token=token)
        name = d.get("username") or d.get("title") or d.get("email") or "Plex account"
        return PlexUser(id=str(d.get("uuid") or d.get("id")), username=str(name))

    # ---- the people the owner shares with ------------------------------------------------

    async def friends(self, token: str) -> list[PlexPerson]:
        """Your Plex friends: from Plex's GraphQL (``allFriendsV2``, what Plex's apps use);
        the older /api/v2/friends only when that doesn't answer (plex.tv retired it: 410)."""
        query = "query { allFriendsV2 { user { id username displayName } } }"
        try:
            d = await self._call("POST", COMMUNITY, headers={"X-Plex-Token": token},
                                 json={"query": query})  # fmt: skip
            rows = ((d or {}).get("data") or {}).get("allFriendsV2")
            if rows is not None:
                out = []
                for f in rows:
                    u = (f or {}).get("user") or {}
                    name = u.get("username") or u.get("displayName")
                    if u.get("id") and name:
                        out.append(PlexPerson(uuid=str(u["id"]), name=str(name), email=None,
                                              home=False))  # fmt: skip
                return out
        except PlexTvError as exc:
            if exc.kind == "auth":
                raise
        rows = await self._get(f"{PLEX_TV}/api/v2/friends", token=token)
        return [
            PlexPerson(uuid=str(f["uuid"]), name=str(f.get("username") or f.get("title")),
                       email=f.get("email") or None, home=bool(f.get("home")))
            for f in rows or [] if isinstance(f, dict) and f.get("uuid")
            and (f.get("username") or f.get("title"))
        ]  # fmt: skip

    async def home_users(self, token: str) -> list[PlexPerson]:
        """Plex Home: the owner and the people in their Home (managed ones too)."""
        d = await self._get(f"{PLEX_TV}/api/v2/home/users", token=token)
        rows = d.get("users") if isinstance(d, dict) else d
        return [
            PlexPerson(uuid=str(u["uuid"]), name=str(u.get("title") or u.get("username")),
                       email=u.get("email") or None, home=True,
                       managed=bool(u.get("restricted")), protected=bool(u.get("protected")))
            for u in rows or [] if isinstance(u, dict) and u.get("uuid") and not u.get("admin")
        ]  # fmt: skip

    async def switch_home_user(self, token: str, uuid: str, pin: str | None = None) -> str:
        """A Plex Home user's own token, from the owner's (as Plex apps switch users)."""
        params = {"pin": pin} if pin else {}
        d = await self._call("POST", f"{PLEX_TV}/api/v2/home/users/{uuid}/switch",
                             headers={"X-Plex-Token": token}, params=params)  # fmt: skip
        got = (d or {}).get("authToken") or (d or {}).get("authenticationToken")
        if not got:
            raise PlexTvError("auth", "Plex didn't switch to that Home user (their PIN?)")
        return str(got)

    async def shared_sections(self, token: str, machine: str) -> dict[str, set[str]]:
        """What the owner shares from one server, by friend: {username: library keys}
        (plex.tv's sharing settings, XML). Empty when plex.tv doesn't say."""
        import xml.etree.ElementTree as ET

        try:
            r = await self._http.get(f"{PLEX_TV}/api/servers/{machine}/shared_servers",
                                     headers={"X-Plex-Token": token,
                                              "Accept": "application/xml"})  # fmt: skip
        except httpx.HTTPError:
            return {}
        if r.status_code != 200:
            return {}
        try:
            root = ET.fromstring(r.text)
        except ET.ParseError:
            return {}
        out: dict[str, set[str]] = {}
        for srv in root.iter("SharedServer"):
            who = (srv.get("username") or srv.get("email") or "").casefold()
            keys = {str(sec.get("key")) for sec in srv.iter("Section")
                    if sec.get("shared") == "1" and sec.get("key")}  # fmt: skip
            if who:
                out[who] = keys
        return out

    async def servers(self, token: str) -> set[str]:
        """The Plex servers an account can see (their machine identifiers)."""
        rows = await self._get(f"{PLEX_TV}/api/v2/resources", token=token, includeHttps=1)
        return {str(r.get("clientIdentifier")) for r in rows or []
                if isinstance(r, dict) and "server" in str(r.get("provides") or "")}  # fmt: skip

    # ---- the watchlist -----------------------------------------------------------------------

    async def friend_watchlist(self, token: str, uuid: str) -> list[WatchItem]:
        """A friend's watchlist, read with the owner's token (Plex's GraphQL, as Plex's
        own apps show friends' watchlists). Only when the friend lets friends see it."""
        query = (
            'query GetWatchlistHub($uuid: ID = "", $first: PaginationInt!, $after: String) {'
            " user(id: $uuid) { watchlist(first: $first, after: $after) {"
            " nodes { id title type } pageInfo { hasNextPage endCursor } } } }"
        )
        out: list[WatchItem] = []
        after: str | None = None
        for _ in range(50):  # (100 a page: 5000 titles at most)
            d = await self._call(
                "POST", COMMUNITY, headers={"X-Plex-Token": token},
                json={"query": query, "variables": {"uuid": uuid, "first": PAGE, "after": after},
                      "operationName": "GetWatchlistHub"},
            )  # fmt: skip
            wl = (((d or {}).get("data") or {}).get("user") or {}).get("watchlist")
            if wl is None:
                why = "; ".join(str(e.get("message")) for e in (d or {}).get("errors") or [])
                raise PlexTvError("private", why or "their watchlist isn't shared with friends")
            for n in wl.get("nodes") or []:
                kind = {"movie": "movie", "show": "series"}.get(str(n.get("type", "")).lower())
                if kind is None or not n.get("id"):
                    continue
                title = str(n.get("title") or "")
                item = WatchItem(key=str(n["id"]), kind=kind, title=title, year=None, guid="")  # type: ignore[arg-type]
                out.append(item)
            page = wl.get("pageInfo") or {}
            if not page.get("hasNextPage") or not page.get("endCursor"):
                return out
            after = str(page["endCursor"])
        return out

    async def watchlist(self, token: str) -> list[WatchItem]:
        """Every movie and show on the account's watchlist, newest first."""
        out: list[WatchItem] = []
        start = 0
        while True:
            d = await self._get(
                f"{DISCOVER}/library/sections/watchlist/all", token=token,
                includeGuids=1, sort="watchlistedAt:desc",
                **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE},
            )  # fmt: skip
            mc = (d or {}).get("MediaContainer") or {}
            rows = mc.get("Metadata") or []
            for m in rows:
                kind = {"movie": "movie", "show": "series"}.get(str(m.get("type")))
                if kind is None or not m.get("ratingKey"):
                    continue  # (an episode, a person: not something to download)
                out.append(
                    WatchItem(
                        key=str(m["ratingKey"]),
                        kind=kind,  # type: ignore[arg-type]
                        title=str(m.get("title") or ""),
                        year=m.get("year"),
                        guid=str(m.get("guid") or ""),
                        **ids_of(m.get("Guid") or []),
                    )
                )
            start += len(rows)
            total = mc.get("totalSize")
            if not rows or (isinstance(total, int) and start >= total):
                return out

    async def ids(self, token: str, key: str) -> dict[str, Any]:
        """A watchlist title's TMDB/IMDb/TVDB ids, when the listing didn't carry them."""
        d = await self._get(f"{DISCOVER}/library/metadata/{key}", token=token)
        rows = ((d or {}).get("MediaContainer") or {}).get("Metadata") or []
        return ids_of(rows[0].get("Guid") or []) if rows else {}
