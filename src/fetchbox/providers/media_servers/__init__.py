"""Media servers (Plex, Jellyfin, Emby): told to rescan folders Fetchbox changed."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from fetchbox.core.providers import Provider, ProviderCategory

LibraryKind = Literal["movie", "series", "music", "other"]


class MediaServerError(Exception):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # auth, unavailable, config, invalid_response
        self.message = message


class Library(BaseModel):
    id: str
    name: str
    kind: LibraryKind
    paths: list[str]  # as the server sees them


def check_url(v: str) -> str:
    v = v.strip().rstrip("/")
    parts = urlsplit(v)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("must be an http(s) URL, e.g. http://192.168.1.10:8096")
    return v


def parent_of(path: str) -> str:
    """The folder holding ``path``, in the path's own style (``/`` or ``\\``)."""
    sep = "\\" if "\\" in path and "/" not in path else "/"
    head = path.rstrip(sep).rsplit(sep, 1)[0]
    return head or sep


MAC_DISK = ["volumes", "macintosh hd"]  # on a Mac, /Volumes/Macintosh HD/X is /X


def _names(path: str) -> list[str]:
    """The folder names in ``path``, without a Mac's /Volumes/Macintosh HD in front."""
    parts = [x for x in path.replace("\\", "/").split("/") if x]
    return parts[2:] if [x.casefold() for x in parts[:2]] == MAC_DISK else parts


def _key(names: list[str]) -> list[str]:
    return [x.casefold() for x in names]


def same_path(a: str, b: str) -> bool:
    """The same place, written either way: ``/`` or ``\\``, a trailing separator, other
    capitals (a Mac's and Windows' disks don't mind), /Volumes/Macintosh HD in front."""
    return _key(_names(a)) == _key(_names(b))


def place(libraries: list[Library], path: str) -> tuple[Library, str] | None:
    """The library whose folder holds ``path`` (the longest folder wins), and ``path``
    written the way that library writes its folder, which is the spelling to ask the
    server about. A folder written exactly the same wins over one with other capitals
    or /Volumes/Macintosh HD in front."""
    norm = path.replace("\\", "/").rstrip("/")
    exact: tuple[int, Library] | None = None
    for lib in libraries:
        for p in lib.paths:
            root = p.replace("\\", "/").rstrip("/")
            if (norm == root or norm.startswith(root + "/")) and (
                exact is None or len(root) > exact[0]
            ):
                exact = (len(root), lib)
    if exact:
        return exact[1], path
    mine = _names(path)
    near: tuple[int, Library, str] | None = None
    for lib in libraries:
        for root in lib.paths:
            theirs = _key(_names(root))
            n = len(theirs)
            if n and _key(mine[:n]) == theirs and (near is None or n > near[0]):
                near = (n, lib, root)
    if near is None:
        return None
    n, lib, root = near
    sep = "\\" if "\\" in root and "/" not in root else "/"
    return lib, root.rstrip("/\\") + "".join(sep + x for x in mine[n:])


def covering(libraries: list[Library], path: str) -> Library | None:
    """The library whose folder holds ``path`` (see ``place``)."""
    found = place(libraries, path)
    return found[0] if found else None


class MediaLink(BaseModel):
    """Where a title is on a media server, in its web app."""

    url: str
    app: str = ""  # the server's app (Plex, Jellyfin, Emby): "Open in …"
    seasons: dict[int, str] = {}  # a show's: season number -> its page
    episodes: dict[str, str] = {}  # "season:episode" -> its page (episodes it has)
    # a show's files: file name -> (season, episode, size), which episode Plex says it is
    files: dict[str, tuple[int, int, int | None]] = {}


class ServerUser(BaseModel):
    """Someone on a media server: their id there, their name, and email when it says."""

    id: str
    name: str
    email: str | None = None


class MediaServerProvider(Provider):
    category: ClassVar[ProviderCategory] = "media_server"

    async def libraries(self) -> list[Library]:
        raise NotImplementedError

    async def refresh(self, folders: list[str]) -> list[str]:
        """Rescan these folders (paths as the server sees them). Returns problems worth
        telling the user (e.g. a folder no library holds); raises MediaServerError when
        the server can't be reached or refuses."""
        raise NotImplementedError

    async def files(self, library: Library, limit: int) -> list[str]:
        """Up to ``limit`` media file paths in this library, as the server sees them (to
        line up with the files Fetchbox knows). Empty: the server can't say."""
        return []

    async def exists(self, path: str) -> bool | None:
        """Does the server see this file or folder? None: it can't tell (never raises)."""
        return None

    async def link(
        self, kind: str, guids: list[str], name: str, year: int | None
    ) -> MediaLink | None:
        """Where this title is on the server (``guids`` like ``tmdb://603``,
        ``imdb://tt0133093``), or None: not there, or it can't say (never raises)."""
        return None

    async def catalog(self, kind: str) -> set[str]:
        """Every title of a kind (movie, series) the server has, as ids ("tmdb://603",
        "imdb://tt0133093", "tvdb://..."): what Add marks "In Plex". One pass, no search."""
        raise NotImplementedError

    async def watched(self, link: MediaLink, user_id: str, user_name: str) -> datetime | None:
        """When this user finished the title ``link`` points at (a movie: watched; a show:
        every episode the server has), or None: not yet, or the server can't say. Never
        raises."""
        return None

    async def last_watched(self, link: MediaLink) -> datetime | None:
        """When anyone last watched any of it, or None (never raises)."""
        return None

    async def machine_id(self) -> str | None:
        """Plex: the server's own id. Others: None."""
        return None

    async def users(self) -> list[ServerUser]:
        """The people who use this server (its owner too): who a requester can be linked
        to. Empty: it can't say (never raises)."""
        return []

    async def user_libraries(self, user_id: str, token: str | None = None) -> set[str] | None:
        """The ids of the libraries this user can see (Jellyfin, Emby: their access; Plex:
        what ``token``, theirs, is shown). None: every library, or it can't say."""
        return None

    async def sign_in(self, username: str, password: str) -> tuple[str, str] | None:
        """A person's own account on the server: (their id, their name), or None when it
        refuses (Jellyfin, Emby; Plex signs in on plex.tv instead)."""
        return None

    async def aclose(self) -> None:
        return None
