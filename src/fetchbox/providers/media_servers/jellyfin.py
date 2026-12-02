"""Jellyfin and Emby (same API family): API key auth, path-based change notices."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, ClassVar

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

log = structlog.get_logger(__name__)

TIMEOUT = httpx.Timeout(20.0, connect=10.0)
KINDS = {"movies": "movie", "tvshows": "series", "music": "music"}
ITEM_TYPES = {"movie": "Movie", "series": "Episode", "music": "Audio"}
TITLE_TYPES = {"movie": "Movie", "series": "Series", "music": "MusicArtist"}
# Fetchbox's ids (tmdb://603) -> the server's ProviderIds keys
PROVIDER_KEYS = {"tmdb": ("Tmdb",), "imdb": ("Imdb",), "tvdb": ("Tvdb",),
                 "mbid": ("MusicBrainzArtist",)}  # fmt: skip


class JellyfinSettings(BaseModel):
    url: str = Field(description="The server's address, e.g. http://192.168.1.10:8096")
    api_key: SecretStr = Field(
        description="Dashboard > API Keys (Jellyfin) or Settings > Advanced > API Keys (Emby): "
        "add one named Fetchbox"
    )

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_url(v)

    @field_validator("api_key", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return strip_key(v)


class JellyfinProvider(MediaServerProvider):
    kind: ClassVar[str] = "jellyfin"
    Settings: ClassVar[type[BaseModel]] = JellyfinSettings
    product = "Jellyfin"

    def __init__(
        self, settings: BaseModel, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        super().__init__(settings)
        assert isinstance(settings, JellyfinSettings)
        self.cfg = settings
        self._http = httpx.AsyncClient(
            base_url=settings.url,
            timeout=TIMEOUT,
            transport=transport,
            headers={
                "Accept": "application/json",
                **self._auth(settings.api_key.get_secret_value()),
            },
        )

    def _auth(self, key: str) -> dict[str, str]:
        # Jellyfin 10.11 refuses the legacy X-Emby-Token header by default.
        return {"Authorization": f'MediaBrowser Client="Fetchbox", Token="{key}"'}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            r = await self._http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise MediaServerError(
                "unavailable",
                f"{self.product} unreachable at {self.cfg.url}: {type(exc).__name__}",
            ) from None
        if r.status_code in (401, 403):
            raise MediaServerError("auth", f"{self.product} refused the API key")
        if r.status_code >= 400:
            raise MediaServerError("unavailable", f"{self.product} returned HTTP {r.status_code}")
        return r

    async def libraries(self) -> list[Library]:
        r = await self._call("GET", "/Library/VirtualFolders")
        try:
            rows = r.json()
            return [
                Library(
                    id=str(x.get("ItemId") or x["Name"]),
                    name=str(x["Name"]),
                    kind=KINDS.get(x.get("CollectionType") or "", "other"),
                    paths=[str(p) for p in x.get("Locations") or []],
                )
                for x in rows
            ]
        except (ValueError, KeyError, TypeError):
            raise MediaServerError(
                "invalid_response", f"no {self.product} at {self.cfg.url} (not its API)"
            ) from None

    async def test(self) -> TestResult:
        try:
            info = (await self._call("GET", "/System/Info")).json()
            libs = await self.libraries()
        except (MediaServerError, ValueError) as exc:
            msg = exc.message if isinstance(exc, MediaServerError) else "unexpected reply"
            return TestResult(ok=False, message=msg)
        name = info.get("ServerName") or self.product
        return TestResult(
            ok=True,
            message=f"{self.product} {info.get('Version', '')} works ({name}): "
            f"{len(libs)} librar{'y' if len(libs) == 1 else 'ies'}",
            details={"libraries": [lib.model_dump() for lib in libs]},
        )

    async def files(self, library: Library, limit: int) -> list[str]:
        kind = ITEM_TYPES.get(library.kind)
        if kind is None:
            return []
        params = {"ParentId": library.id, "Recursive": "true", "IncludeItemTypes": kind,
                  "Fields": "Path", "Limit": limit}  # fmt: skip
        r = await self._call("GET", "/Items", params=params)
        try:
            return [str(x["Path"]) for x in r.json().get("Items") or [] if x.get("Path")]
        except (ValueError, KeyError, TypeError, AttributeError):
            return []

    async def exists(self, path: str) -> bool | None:
        params = {"path": parent_of(path), "includeFiles": "true", "includeDirectories": "true"}
        try:
            r = await self._http.get("/Environment/DirectoryContents", params=params)
            if r.status_code != 200:
                return None
            seen = [str(x.get("Path", "")) for x in r.json()]
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return None
        return any(same_path(x, path) for x in seen)

    async def refresh(self, folders: list[str]) -> list[str]:
        libs = await self.libraries()
        problems = [
            f"no {self.product} library holds {f}" for f in folders if not covering(libs, f)
        ]
        wanted = [f for f in folders if covering(libs, f)]
        if wanted:
            await self._call(
                "POST",
                "/Library/Media/Updated",
                json={"Updates": [{"Path": f, "UpdateType": "Created"} for f in wanted]},
            )
        return problems

    # ---- where a title is: Open in Jellyfin, and which episode a file is ---------------

    def _page(self, item_id: str, server_id: str) -> str:
        return f"{self.cfg.url.rstrip('/')}/web/#/details?id={item_id}&serverId={server_id}"

    async def catalog(self, kind: str) -> set[str]:
        kind_type = {"movie": "Movie", "series": "Series"}.get(kind)
        if kind_type is None:
            return set()
        params = {"IncludeItemTypes": kind_type, "Recursive": "true", "Fields": "ProviderIds"}
        r = await self._call("GET", "/Items", params=params)
        back = {k.lower(): scheme for scheme, keys in PROVIDER_KEYS.items() for k in keys}
        out: set[str] = set()
        try:
            items = r.json().get("Items") or []
        except ValueError:
            return out
        for i in items:
            for k, v in (i.get("ProviderIds") or {}).items():
                if v and (scheme := back.get(str(k).lower())):
                    out.add(f"{scheme}://{str(v).lower()}")
        return out

    # ---- who watched what; signing in as yourself -------------------------------------

    @staticmethod
    def _item(link: MediaLink) -> str | None:
        m = re.search(r"[?&]id=([0-9a-fA-F-]+)", link.url)
        return m.group(1) if m else None

    async def _user_data(self, user_id: str, item: str) -> dict[str, Any]:
        try:
            r = await self._call("GET", f"/Users/{user_id}/Items/{item}")
            return dict(r.json().get("UserData") or {})
        except (MediaServerError, ValueError, AttributeError, TypeError):
            return {}

    @staticmethod
    def _date(v: object) -> datetime | None:
        """Jellyfin's "2024-05-01T20:15:30.1234567Z" (7 decimals, Z)."""
        if not v:
            return None
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(v)).replace("Z", "+00:00")
        try:
            when = datetime.fromisoformat(text)
        except ValueError:
            return None
        return when if when.tzinfo else when.replace(tzinfo=UTC)

    async def watched(self, link: MediaLink, user_id: str, user_name: str) -> datetime | None:
        item = self._item(link)
        if item is None:
            return None
        data = await self._user_data(user_id, item)
        if not data.get("Played"):
            return None
        return self._date(data.get("LastPlayedDate")) or datetime.now(UTC)

    async def last_watched(self, link: MediaLink) -> datetime | None:
        item = self._item(link)
        if item is None:
            return None
        try:
            users = (await self._call("GET", "/Users")).json() or []
        except (MediaServerError, ValueError, AttributeError, TypeError):
            return None
        when = [d for u in users if u.get("Id") and (d := self._date(
            (await self._user_data(str(u["Id"]), item)).get("LastPlayedDate")))]  # fmt: skip
        return max(when) if when else None

    async def users(self) -> list[ServerUser]:
        try:
            rows = (await self._call("GET", "/Users")).json() or []
        except (MediaServerError, ValueError, AttributeError, TypeError):
            return []
        return sorted(
            (ServerUser(id=str(u["Id"]), name=str(u.get("Name") or u["Id"]))
             for u in rows if u.get("Id")),
            key=lambda u: u.name.casefold(),
        )  # fmt: skip

    async def user_libraries(self, user_id: str, token: str | None = None) -> set[str] | None:
        """The libraries this user may open (their access settings); None: all."""
        try:
            policy = (await self._call("GET", f"/Users/{user_id}")).json().get("Policy") or {}
        except (MediaServerError, ValueError, AttributeError, TypeError):
            return None
        if policy.get("EnableAllFolders", True):
            return None
        return {str(x).replace("-", "") for x in policy.get("EnabledFolders") or []}

    async def sign_in(self, username: str, password: str) -> tuple[str, str] | None:
        device = ('MediaBrowser Client="Fetchbox", Device="Fetchbox", '
                  'DeviceId="fetchbox-sign-in", Version="1"')  # fmt: skip
        try:
            r = await self._http.post("/Users/AuthenticateByName",
                                      json={"Username": username, "Pw": password},
                                      headers={"Authorization": device})  # fmt: skip
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            return None
        user = (r.json() or {}).get("User") or {}
        if not user.get("Id"):
            return None
        return str(user["Id"]), str(user.get("Name") or username)

    async def link(
        self, kind: str, guids: list[str], name: str, year: int | None
    ) -> MediaLink | None:
        """Search by name, match by TMDB/IMDb/TVDB/MusicBrainz id (else one item of that
        name and year), and link to it in the web app. A show: each season's and
        episode's page, and which episode each of its files is (by the server's matching:
        a file whose name doesn't say)."""
        kind_type = TITLE_TYPES.get(kind)
        if kind_type is None:
            return None
        wanted: set[tuple[str, str]] = set()
        for g in guids:
            scheme, _, value = g.partition("://")
            for key in PROVIDER_KEYS.get(scheme.lower(), ()):
                wanted.add((key.lower(), value.lower()))

        def ids(item: dict[str, Any]) -> set[tuple[str, str]]:
            prov = item.get("ProviderIds") or {}
            return {(str(k).lower(), str(v).lower()) for k, v in prov.items() if v}

        def pick(items: list[dict[str, Any]]) -> dict[str, Any] | None:
            items = [i for i in items if i.get("Type") == kind_type and i.get("Id")]
            if hit := next((i for i in items if ids(i) & wanted), None):
                return hit
            same = [i for i in items if str(i.get("Name", "")).casefold() == name.casefold()
                    and (year is None or i.get("ProductionYear") == year)]  # fmt: skip
            # (one item in two libraries is still one title: the same ids)
            return same[0] if len({frozenset(ids(i)) for i in same}) == 1 else None

        base = {"IncludeItemTypes": kind_type, "Recursive": "true",
                "Fields": "ProviderIds,ProductionYear"}  # fmt: skip
        hit = None
        try:
            r = await self._call("GET", "/Items", params={**base, "searchTerm": name, "Limit": 30})
            hit = pick(r.json().get("Items") or [])
            if hit is None and wanted:  # known by another name: every one of the kind, by id
                r = await self._call("GET", "/Items", params=base)
                hit = next((i for i in r.json().get("Items") or []
                            if i.get("Type") == kind_type and ids(i) & wanted), None)  # fmt: skip
        except (MediaServerError, ValueError, AttributeError, TypeError) as exc:
            log.info("jellyfin.link", server=self.product, name=name, error=str(exc))
            return None
        if hit is None:
            return None
        server_id = str(hit.get("ServerId") or "")
        out = MediaLink(url=self._page(str(hit["Id"]), server_id), app=self.product)
        if kind == "series":
            try:
                r = await self._call("GET", f"/Shows/{hit['Id']}/Episodes",
                                     params={"Fields": "Path,MediaSources"})  # fmt: skip
                episodes = r.json().get("Items") or []
            except (MediaServerError, ValueError, AttributeError, TypeError):
                episodes = []
            for e in episodes:
                s, n = e.get("ParentIndexNumber"), e.get("IndexNumber")
                if not isinstance(s, int):
                    continue
                if e.get("SeasonId"):
                    out.seasons.setdefault(s, self._page(str(e["SeasonId"]), server_id))
                if not isinstance(n, int):
                    continue
                if e.get("Id"):
                    out.episodes[f"{s}:{n}"] = self._page(str(e["Id"]), server_id)
                if path := str(e.get("Path") or ""):
                    sources = e.get("MediaSources") or [{}]
                    size = sources[0].get("Size") if isinstance(sources[0], dict) else None
                    file = path.replace("\\", "/").rsplit("/", 1)[-1]
                    out.files[file] = (s, n, size if isinstance(size, int) else None)
        return out


class EmbyProvider(JellyfinProvider):
    kind: ClassVar[str] = "emby"
    product = "Emby"

    def _page(self, item_id: str, server_id: str) -> str:
        return f"{self.cfg.url.rstrip('/')}/web/index.html#!/item?id={item_id}&serverId={server_id}"

    def _auth(self, key: str) -> dict[str, str]:
        return {"X-Emby-Token": key}


registry.register(JellyfinProvider)
registry.register(EmbyProvider)
