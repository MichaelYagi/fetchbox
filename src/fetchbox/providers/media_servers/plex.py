"""Plex Media Server: token auth (X-Plex-Token), partial scans per folder."""

from __future__ import annotations

import base64
import re
from datetime import UTC, datetime
from typing import Any, ClassVar, Literal
from urllib.parse import quote

import httpx
import structlog
from pydantic import BaseModel, Field, SecretStr, field_validator

from fetchbox.core.providers import TestResult, registry
from fetchbox.core.secrets import strip_key
from fetchbox.providers.media_servers import (
    Library,
    MediaLink,
    MediaServerError,
    MediaServerProvider,
    ServerUser,
    check_url,
    covering,
    parent_of,
    same_path,
)

TIMEOUT = httpx.Timeout(20.0, connect=10.0)
KINDS = {"movie": "movie", "show": "series", "artist": "music"}
ITEM_TYPES = {"movie": 1, "series": 4, "music": 10}  # movies, episodes, tracks: what has files


log = structlog.get_logger(__name__)

# Plex's older agents keep a title's id in its guid: com.plexapp.agents.imdb://tt0133093?lang=en,
# com.plexapp.agents.themoviedb://603?lang=en, com.plexapp.agents.thetvdb://371980?lang=en
LEGACY = {"imdb": "imdb", "themoviedb": "tmdb", "thetvdb": "tvdb"}


def legacy_ids(guid: object) -> set[str]:
    """``tmdb://603`` (as the newer agents list them) from an older agent's guid."""
    m = re.match(r"com\.plexapp\.agents\.(\w+)://([^?/]+)", str(guid or ""))
    if not m or m.group(1) not in LEGACY:
        return set()
    return {f"{LEGACY[m.group(1)]}://{m.group(2)}".lower()}


class PlexSettings(BaseModel):
    url: str = Field(description="Plex's address, e.g. http://192.168.1.10:32400")
    token: SecretStr = Field(
        description="Your Plex token: in Plex Web, open any item > Get Info > View XML; "
        "the token is the X-Plex-Token at the end of the address"
    )
    open_in: Literal["plex.tv", "server"] = Field(
        default="plex.tv",
        description="Open in Plex: app.plex.tv (works anywhere, as whoever is signed in to "
        "Plex in that browser), or this server's own page (its address + /web: its own "
        "sign-in, so the owner can stay signed in there; only where that address opens)",
    )

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_url(v)

    @field_validator("token", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return strip_key(v)


class PlexProvider(MediaServerProvider):
    kind: ClassVar[str] = "plex"
    Settings: ClassVar[type[BaseModel]] = PlexSettings

    def __init__(
        self, settings: BaseModel, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        super().__init__(settings)
        assert isinstance(settings, PlexSettings)
        self.cfg = settings
        self._http = httpx.AsyncClient(
            base_url=settings.url,
            timeout=TIMEOUT,
            transport=transport,
            headers={
                "Accept": "application/json",
                "X-Plex-Token": settings.token.get_secret_value(),
                "X-Plex-Client-Identifier": "fetchbox",
                "X-Plex-Product": "Fetchbox",
            },
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, url: str, **params: Any) -> httpx.Response:
        try:
            r = await self._http.get(url, params=params or None)
        except httpx.HTTPError as exc:
            raise MediaServerError(
                "unavailable", f"Plex unreachable at {self.cfg.url}: {type(exc).__name__}"
            ) from None
        if r.status_code in (401, 403):
            raise MediaServerError("auth", "Plex refused the token")
        if r.status_code >= 400:
            raise MediaServerError("unavailable", f"Plex returned HTTP {r.status_code}")
        return r

    async def link(
        self, kind: str, guids: list[str], name: str, year: int | None
    ) -> MediaLink | None:
        """Search Plex by name, match by TMDB/IMDb/TVDB/MusicBrainz id (else by name and
        year), and link to it in Plex's web app."""
        want = {"movie": "movie", "series": "show", "music": "artist"}.get(kind)
        if want is None:
            return None
        wanted = {g.lower() for g in guids}

        def ids(m: dict[str, Any]) -> set[str]:
            return {str(g.get("id", "")).lower() for g in m.get("Guid") or []} | legacy_ids(
                m.get("guid")
            )

        def pick(items: list[dict[str, Any]]) -> dict[str, Any] | None:
            items = [m for m in items if m.get("type") == want and m.get("ratingKey")]
            if hit := next((m for m in items if ids(m) & wanted), None):
                return hit
            # no id to go by: the same name and year, and only when exactly one matches
            same = [m for m in items if str(m.get("title", "")).casefold() == name.casefold()
                    and (year is None or m.get("year") == year)]  # fmt: skip
            return same[0] if len(same) == 1 else None

        try:
            ident = (await self._get("/")).json()["MediaContainer"]["machineIdentifier"]
        except (MediaServerError, ValueError, KeyError, TypeError) as exc:
            log.info("plex.link", name=name, outcome="no server identity", error=str(exc))
            return None
        hit, seen = None, 0
        # Plex's search first; then its libraries of this kind, filtered by title
        try:
            r = await self._get("/hubs/search", query=name, includeGuids=1, limit=20)
            items = [m for h in r.json()["MediaContainer"].get("Hub") or []
                     for m in h.get("Metadata") or []]  # fmt: skip
            seen += len(items)
            hit = pick(items)
        except (MediaServerError, ValueError, KeyError, TypeError) as exc:
            log.info("plex.link", name=name, outcome="search failed", error=str(exc))
        if hit is None:
            plex_type = {"movie": 1, "show": 2, "artist": 8}[want]
            try:
                libs = [lib for lib in await self.libraries() if lib.kind == kind]
            except MediaServerError:
                libs = []
            # by title; then, when Plex knows it under another name, the whole library by
            # id (Plex can't filter by TMDB/IMDb id)
            for by_title in (True, False):
                if hit is not None or (not by_title and not wanted):
                    break
                for lib in libs:
                    params: dict[str, Any] = {"type": plex_type, "includeGuids": 1}
                    if by_title:
                        params["title"] = name
                    try:
                        r = await self._get(f"/library/sections/{lib.id}/all", **params)
                        items = r.json()["MediaContainer"].get("Metadata") or []
                    except (MediaServerError, ValueError, KeyError, TypeError):
                        continue
                    seen += len(items)
                    if by_title:
                        hit = pick(items)
                    else:
                        hit = next((m for m in items if m.get("type") == want
                                    and m.get("ratingKey") and ids(m) & wanted), None)  # fmt: skip
                    if hit:
                        break
        if hit is None:
            log.info("plex.link", name=name, year=year, outcome="not found", candidates=seen)
            return None

        base = (
            f"{self.cfg.url.rstrip('/')}/web/index.html"
            if self.cfg.open_in == "server"
            else "https://app.plex.tv/desktop/"
        )

        def page(rating_key: object) -> str:
            key = quote(f"/library/metadata/{rating_key}", safe="")
            return f"{base}#!/server/{ident}/details?key={key}"

        out = MediaLink(url=page(hit["ratingKey"]), app="Plex")
        if want == "show":
            # every episode it has, each with its season: one request
            try:
                r = await self._get(f"/library/metadata/{hit['ratingKey']}/allLeaves")
                leaves = r.json()["MediaContainer"].get("Metadata") or []
            except (MediaServerError, ValueError, KeyError, TypeError) as exc:
                log.info("plex.link", name=name, outcome="no episodes", error=str(exc))
                leaves = []
            for e in leaves:
                s, n = e.get("parentIndex"), e.get("index")
                if not isinstance(s, int):
                    continue
                if e.get("parentRatingKey"):
                    out.seasons.setdefault(s, page(e["parentRatingKey"]))
                if isinstance(n, int) and e.get("ratingKey"):
                    out.episodes[f"{s}:{n}"] = page(e["ratingKey"])
                if isinstance(n, int):
                    for m in e.get("Media") or []:
                        for part in m.get("Part") or []:
                            if f := str(part.get("file") or ""):
                                size = part.get("size")
                                name = f.replace("\\", "/").rsplit("/", 1)[-1]
                                out.files[name] = (s, n, size if isinstance(size, int) else None)
        return out

    # ---- who watched what (requests kept "until watched") -----------------------------

    @staticmethod
    def _key(link: MediaLink) -> str | None:
        m = re.search(r"%2Flibrary%2Fmetadata%2F(\d+)", link.url)
        return m.group(1) if m else None

    async def _history(self, **params: Any) -> list[dict[str, Any]]:
        try:
            r = await self._get("/status/sessions/history/all", sort="viewedAt:desc",
                                **{"X-Plex-Container-Size": 1000, **params})  # fmt: skip
            return list(r.json()["MediaContainer"].get("Metadata") or [])
        except (MediaServerError, ValueError, KeyError, TypeError) as exc:
            log.info("plex.history", error=str(exc))
            return []

    async def _account(self, user_name: str) -> str | None:
        """The server's own number for a Plex user (its history is kept by it)."""
        try:
            r = await self._get("/accounts")
            accounts = r.json()["MediaContainer"].get("Account") or []
        except (MediaServerError, ValueError, KeyError, TypeError):
            return None
        for a in accounts:
            if str(a.get("name", "")).casefold() == user_name.casefold():
                return str(a.get("id"))
        return None

    @staticmethod
    def _when(rows: list[dict[str, Any]]) -> datetime | None:
        times = [int(r["viewedAt"]) for r in rows if isinstance(r.get("viewedAt"), int)]
        return datetime.fromtimestamp(max(times), UTC) if times else None

    def _its(self, rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
        return [r for r in rows if str(r.get("ratingKey")) == key
                or str(r.get("grandparentRatingKey")) == key]  # fmt: skip

    async def user_libraries(self, user_id: str, token: str | None = None) -> set[str] | None:
        """The libraries this server shows to the holder of ``token`` (a Plex user's own
        token); None without one."""
        if not token:
            return None
        try:
            r = await self._http.get("/library/sections", headers={"X-Plex-Token": token})
            if r.status_code != 200:
                return None
            rows = r.json()["MediaContainer"].get("Directory") or []
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None
        return {str(d["key"]) for d in rows if d.get("key") is not None}

    async def machine_id(self) -> str | None:
        """The server's own id (plex.tv lists the servers an account sees by it)."""
        try:
            return str((await self._get("/")).json()["MediaContainer"]["machineIdentifier"])
        except (MediaServerError, ValueError, KeyError, TypeError):
            return None

    async def users(self) -> list[ServerUser]:
        """The server's accounts: you, Plex Home, friends who've used it (friends shared
        with who haven't yet come from plex.tv: see the watchlist module)."""
        found: dict[str, ServerUser] = {}
        try:
            r = await self._get("/accounts")
            for a in r.json()["MediaContainer"].get("Account") or []:
                name = str(a.get("name") or "").strip()
                if name and a.get("id") is not None:
                    found[name.casefold()] = ServerUser(id=str(a["id"]), name=name)
        except (MediaServerError, ValueError, KeyError, TypeError) as exc:
            log.info("plex.users", outcome="no accounts", error=str(exc))
        return sorted(found.values(), key=lambda u: u.name.casefold())

    async def watched(self, link: MediaLink, user_id: str, user_name: str) -> datetime | None:
        key = self._key(link)
        account = await self._account(user_name) if key else None
        if key is None or account is None:
            return None
        rows = self._its(await self._history(accountID=account), key)
        if not rows:
            return None
        if link.episodes:  # a show: every episode it has, watched
            seen = {str(r.get("ratingKey")) for r in rows}
            if len(seen) < len(link.episodes):
                return None
        return self._when(rows)

    async def last_watched(self, link: MediaLink) -> datetime | None:
        key = self._key(link)
        if key is None:
            return None
        if not link.episodes:
            return self._when(await self._history(metadataItemID=key))
        return self._when(self._its(await self._history(), key))

    async def catalog(self, kind: str) -> set[str]:
        want = {"movie": "movie", "series": "show"}.get(kind)
        if want is None:
            return set()
        out: set[str] = set()
        for lib in [x for x in await self.libraries() if x.kind == kind]:
            r = await self._get(f"/library/sections/{lib.id}/all",
                                type={"movie": 1, "show": 2}[want], includeGuids=1)  # fmt: skip
            try:
                items = r.json()["MediaContainer"].get("Metadata") or []
            except (ValueError, KeyError, TypeError):
                continue
            for m in items:
                if m.get("type") == want:
                    out |= {str(g.get("id", "")).lower() for g in m.get("Guid") or []}
                    out |= legacy_ids(m.get("guid"))
        out.discard("")
        return out

    async def libraries(self) -> list[Library]:
        r = await self._get("/library/sections")
        try:
            dirs = r.json()["MediaContainer"].get("Directory") or []
        except (ValueError, KeyError, TypeError):
            raise MediaServerError(
                "invalid_response", f"no Plex at {self.cfg.url} (not Plex's API)"
            ) from None
        return [
            Library(
                id=str(d["key"]),
                name=str(d.get("title") or d["key"]),
                kind=KINDS.get(d.get("type", ""), "other"),
                paths=[str(loc["path"]) for loc in d.get("Location") or [] if loc.get("path")],
            )
            for d in dirs
        ]

    async def test(self) -> TestResult:
        try:
            libs = await self.libraries()
        except MediaServerError as exc:
            return TestResult(ok=False, message=exc.message, details={"kind": exc.kind})
        return TestResult(
            ok=True,
            message=f"Plex works: {len(libs)} librar{'y' if len(libs) == 1 else 'ies'}",
            details={"libraries": [lib.model_dump() for lib in libs]},
        )

    async def files(self, library: Library, limit: int) -> list[str]:
        kind = ITEM_TYPES.get(library.kind)
        if kind is None:
            return []
        page = {"X-Plex-Container-Start": 0, "X-Plex-Container-Size": limit}
        r = await self._get(f"/library/sections/{library.id}/all", type=kind, **page)
        try:
            items = r.json()["MediaContainer"].get("Metadata") or []
            return [
                str(part["file"])
                for item in items
                for media in item.get("Media") or []
                for part in media.get("Part") or []
                if part.get("file")
            ][:limit]
        except (ValueError, KeyError, TypeError, AttributeError):
            return []

    async def exists(self, path: str) -> bool | None:
        # Plex Web's "Add folders" browser: what the server itself sees in a folder
        parent = parent_of(path)
        key = base64.b64encode(parent.encode()).decode()
        try:
            r = await self._http.get(f"/services/browse/{key}", params={"includeFiles": 1})
            if r.status_code != 200:
                return None
            box = r.json()["MediaContainer"]
            seen = [str(x.get("path", "")) for k in ("Path", "File") for x in box.get(k) or []]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return any(same_path(x, path) for x in seen)

    async def refresh(self, folders: list[str]) -> list[str]:
        libs = await self.libraries()
        problems = []
        for folder in folders:
            lib = covering(libs, folder)
            if lib is None:
                problems.append(f"no Plex library holds {folder}")
                continue
            await self._get(f"/library/sections/{lib.id}/refresh", path=folder)
        return problems


registry.register(PlexProvider)
