"""Downloads: grabs become torrents in a client; a poller keeps their state current.

* Grab -> download: a sweep finds grabs whose wanted items are ``grabbed`` and have no
  download yet, and queues a ``downloads.add`` job for each (deduplicated). The
  ``release.grabbed`` event only wakes the sweep early, so a dropped event or a crash
  between grab and add can't lose a grab.
* The job resolves the release through its indexer, picks a client, adds the torrent
  *paused* and records the download as ``queued``.
* Queue manager: per client, at most ``policy.max_active`` downloads run; the rest
  wait paused, highest ``queue_priority`` first, then oldest.
* Stall detection: a running download with no progress and no peers for
  ``policy.stall_minutes`` goes back to the queue (``attempts`` + 1); after
  ``policy.stall_limit`` stalls it fails.
* A failed download is removed from the client with its data, its release is
  blocklisted, and its wanted items return to ``missing``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import httpx
import structlog
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import case, exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from fetchbox.core import kinds
from fetchbox.core.concurrency import check_if_match
from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, FieldError, NotFoundError, ProblemError
from fetchbox.core.events import Actor, EventBus, Subject
from fetchbox.core.ids import new_id
from fetchbox.core.jobs import JobContext, JobRunner
from fetchbox.core.paths import native_folder_problem
from fetchbox.core.providers import HealthStatus, ProviderRegistry, TestResult
from fetchbox.core.secrets import MASK, SecretBox, mask_settings, open_settings, seal_settings
from fetchbox.modules.downloads.models import ACTIVE, Download, DownloadClient
from fetchbox.modules.media.models import HistoryEvent, Title, WantedItem
from fetchbox.modules.releases.models import BlocklistEntry, Grab, GrabItem
from fetchbox.modules.sources.service import SourcesService
from fetchbox.providers.download_clients import (
    AddOptions,
    ClientTorrent,
    DownloadClientError,
    DownloadClientProvider,
    TransferLimits,
)
from fetchbox.providers.download_clients.builtin import BuiltinClient
from fetchbox.providers.download_clients.direct import DirectClient
from fetchbox.providers.indexers import IndexerError, ReleaseCandidate, TorrentSource

log = structlog.get_logger(__name__)

ADD_JOB = "downloads.add"
ADD_ATTEMPTS = 3
POLL_INTERVAL = 2.0
IP_ECHO = "https://api.ipify.org?format=json"  # the IP check (only when asked)
SWEEP_EVERY = 15  # polls between sweeps when nothing wakes us
INCOMPLETE = ".incomplete"  # downloads in progress, inside each library folder


def _new_policy(data: dict[str, Any]) -> Policy:
    """A policy being saved: also refuses a folder from the other system (in WSL a
    Windows folder, on Windows a WSL one). Stored policies load without this check."""
    policy = Policy.model_validate(data)
    if policy.save_path and (why := native_folder_problem(policy.save_path)):
        raise ProblemError(
            422, "Validation Failed", slug="validation",
            errors=[FieldError(field="body.policy.save_path", message=why)],
        )  # fmt: skip
    return policy


def _norm_path(p: str) -> str:
    """For comparing paths: one separator, and Windows' case-insensitivity."""
    return os.path.normcase(os.path.normpath(p))


def _same_path(a: str, b: str) -> bool:
    return _norm_path(a) == _norm_path(b)


def _remove_leftovers(files: list[Path], save_path: str | None) -> None:
    """Delete what a torrent left in .incomplete, and the folders it empties; never
    anything outside that folder."""
    if not files or not save_path:
        return
    root = Path(save_path)
    for f in files:
        if root not in f.parents:
            continue
        f.unlink(missing_ok=True)
        p = f.parent
        while p != root and root in p.parents:
            try:
                p.rmdir()
            except OSError:
                break
            p = p.parent


def _remove_job_folder(folder: str, name: str, keep: set[str]) -> None:
    """A finished Usenet job's own folder, once it's in the library: NZBGet keeps it after
    the job is removed. Only a folder named for the job, never a library folder or one
    holding one."""
    path = Path(folder)
    norm = path.as_posix().rstrip("/")
    if not path.is_dir() or len(path.parts) < 3 or not name:
        return
    if _norm_name(path.name) != _norm_name(name):
        return  # not the job's own folder (a category folder, say): leave it
    if any(k == norm or k.startswith(norm + "/") for k in keep):
        return
    shutil.rmtree(path, ignore_errors=True)


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# A download with no title ("Other downloads"): a release downloaded by hand from an indexer
# search or Trending. Never imported (its import status says so), filed nowhere, and never
# blocks or searches for anything when it fails: it's simply a download.
OTHER = "other"  # its import_status
OTHER_FOLDER = "Other"  # in the client's download folder
OTHER_CATEGORY = "fetchbox-other"  # an external client's category for them


def is_other(grab: Grab) -> bool:
    return bool((grab.release or {}).get("other"))


def in_library(d: Download) -> bool:
    """Downloaded into a library folder (its .incomplete): imported by moving, in place,
    so after import its files are the library's own."""
    path = (d.save_path or "").replace("\\", "/")
    return bool(path) and PurePosixPath(path).name == INCOMPLETE


BUILTIN_NAME = "Built-in"
DIRECT_NAME = "Direct downloads"


def _writable(folder: Path) -> str | None:
    """None if Fetchbox can create and write files in ``folder``; else why not."""
    try:
        folder = folder.expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".fetchbox-write-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"can't write to {folder}: {exc.strerror or exc}"
    return None


def _superseded(item_id: Any, created_at: Any) -> Any:
    """EXISTS a later grab for the same wanted item. A grab that failed before reaching
    a client has no download row; once a newer grab claims its items, it must not be
    picked up again."""
    later = aliased(Grab)
    later_item = aliased(GrabItem)
    return (
        exists()
        .where(later_item.grab_id == later.id)
        .where(later_item.wanted_item_id == item_id)
        .where(later.created_at > created_at)
    )


class PathMapping(BaseModel):
    local: str = Field(min_length=1, description="Path as Fetchbox sees it")
    client: str = Field(min_length=1, description="The same path as the client sees it")


class Policy(BaseModel):
    max_active: int = Field(default=3, ge=1, le=50, description="Downloads running at once")
    stall_minutes: int = Field(default=120, ge=1, le=10080)
    stall_limit: int = Field(default=3, ge=1, le=20, description="Stalls before failing")
    save_path: str | None = Field(
        default=None,
        description="External clients: the download folder as Fetchbox sees it (default: the "
        "client's own). Built-in downloads always go into the library folders",
    )

    @field_validator("save_path", mode="before")
    @classmethod
    def _folder(cls, v: object) -> object:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return None  # empty: back to the default

            if not (v.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", v) or v.startswith("~")):
                raise ValueError("must be an absolute folder path")
        return v

    seed: bool = Field(
        default=False,
        description="Keep sharing a torrent after it's downloaded and filed. Off (the "
        "default): it stops as soon as it's in the library, and its file stays",
    )
    seed_ratio: float | None = Field(
        default=None, ge=0, description="Stop seeding at this upload ratio; null: no limit"
    )
    seed_minutes: int | None = Field(
        default=None, ge=0, description="Stop seeding after this long; null: no limit"
    )
    seed_action: Literal["remove", "pause"] = Field(
        default="remove",
        description="When a goal is met (whichever first, after import): remove the torrent "
        "(a file filed in place stays; another client's download, already copied or linked "
        "into the library, is deleted), or pause it. With seeding off: always remove",
    )

    path_mappings: list[PathMapping] = Field(
        default=[],
        description="Where the client sees Fetchbox's folders differently (Docker, another "
        "machine): each maps a Fetchbox path prefix to the client's",
    )

    def to_client(self, path: str) -> str:
        """Fetchbox's path as the client sees it (longest matching prefix wins)."""
        norm = path.replace("\\", "/")
        for m in sorted(self.path_mappings, key=lambda m: len(m.local), reverse=True):
            local = m.local.replace("\\", "/").rstrip("/")
            if norm == local or norm.startswith(local + "/"):
                return m.client.rstrip("/\\") + norm[len(local) :]
        return path

    def to_local(self, path: str) -> str:
        """The client's path as Fetchbox sees it (the reverse of ``to_client``)."""
        norm = path.replace("\\", "/")
        for m in sorted(self.path_mappings, key=lambda m: len(m.client), reverse=True):
            remote = m.client.replace("\\", "/").rstrip("/")
            if norm == remote or norm.startswith(remote + "/"):
                return m.local.rstrip("/\\") + norm[len(remote) :]
        return path

    def seeding_done(self, ratio: float | None, seed_seconds: int | None) -> bool:
        if not self.seed:
            return True  # not seeding: done as soon as it's imported
        if self.seed_ratio is not None and (ratio or 0.0) >= self.seed_ratio:
            return True
        return self.seed_minutes is not None and (seed_seconds or 0) >= self.seed_minutes * 60


def _invalid(exc: ValidationError, prefix: str) -> ProblemError:
    return ProblemError(
        422,
        "Validation Failed",
        slug="validation",
        errors=[
            FieldError(
                field=".".join(str(p) for p in (prefix, *e["loc"])),
                message=e["msg"].removeprefix("Value error, "),
            )
            for e in exc.errors()
        ],
    )


class DownloadsService:
    def __init__(
        self,
        db: Database,
        bus: EventBus,
        box: SecretBox,
        providers: ProviderRegistry,
        jobs: JobRunner,
        sources: SourcesService,
        *,
        downloads_root: Path,
        state_dir: Path,
        isolated: bool = False,
    ) -> None:
        self.db = db
        self.bus = bus
        self.box = box
        self.providers = providers
        self.jobs = jobs
        self.sources = sources
        self.downloads_root = downloads_root
        self.state_dir = state_dir
        self.isolated = isolated
        self.clients: dict[str, DownloadClientProvider] = {}
        self.live: dict[str, ClientTorrent] = {}  # download id -> last client status
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._sub_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()  # one poll/schedule pass at a time
        self._progress_pct: dict[str, int] = {}
        self.poll_interval = POLL_INTERVAL
        # (tests: a transport per source address, for the IP check)
        self.ip_transport: Callable[[str | None], httpx.AsyncBaseTransport] | None = None
        self.provider_kwargs: dict[str, Any] = {}  # tests inject a mock transport
        # Which of a torrent's files not to download (a grab id and its file paths -> the
        # paths to skip, or why the torrent can't be used): songs wanted from an album
        self.choose_files: Callable[[str, list[str]], Awaitable[list[str] | str]] | None = None
        self._chosen: set[str] = set()  # downloads whose files were chosen (this run)

    # ---- lifecycle ----------------------------------------------------------------------------

    def register_jobs(self) -> None:
        @self.jobs.handler(ADD_JOB, queue="io", max_attempts=ADD_ATTEMPTS)
        async def add(ctx: JobContext) -> dict[str, Any]:
            return await self._add_job(ctx.payload["grab_id"], final=ctx.attempt >= ADD_ATTEMPTS)

    async def repair_stuck(self) -> int:
        """At startup: items still "grabbed / downloading / importing" with no download
        that will finish them (it was removed or failed, or Fetchbox stopped mid-import)
        go back to wanting a file; an import cut off mid-way is tried again."""
        fixed = 0
        async with self.db.sessionmaker() as s:
            await s.execute(
                update(Download)
                .where(Download.status == "completed", Download.import_status == "importing")
                .values(import_status="pending")
                .execution_options(synchronize_session=False)
            )
            busy = list(
                (
                    await s.execute(
                        select(WantedItem).where(
                            WantedItem.state.in_(("grabbed", "downloading", "importing"))
                        )
                    )
                ).scalars()
            )
            for w in busy:
                live = await s.scalar(
                    select(Download.id)
                    .join(GrabItem, GrabItem.grab_id == Download.grab_id)
                    .where(
                        GrabItem.wanted_item_id == w.id,
                        or_(
                            Download.status.in_(ACTIVE),
                            (Download.status == "completed")
                            & (Download.import_status != "imported"),
                        ),
                    )
                    .limit(1)
                )
                pending_grab = await s.scalar(
                    select(Grab.id)
                    .join(GrabItem, GrabItem.grab_id == Grab.id)
                    .outerjoin(Download, Download.grab_id == Grab.id)
                    .where(GrabItem.wanted_item_id == w.id, Download.id.is_(None))
                    .limit(1)
                )  # fmt: skip
                if live is None and pending_grab is None:
                    w.state = "acquired" if w.lock == "acquired" else "missing"
                    w.version += 1
                    fixed += 1
            await s.commit()
        if fixed:
            log.warning("downloads.repaired_stuck_items", count=fixed)
        return fixed

    async def start(self) -> None:
        await self.repair_stuck()
        await self._seed_builtin()
        async with self.db.sessionmaker() as s:
            rows = list((await s.execute(select(DownloadClient))).scalars())
        for row in rows:
            if row.enabled:
                await self._start_client(row)
        sub = self.bus.subscribe("release.grabbed")

        async def wake_on_grab() -> None:
            async for _ in sub:
                self._wake.set()

        self._sub_task = asyncio.create_task(wake_on_grab(), name="downloads-wake")
        self._task = asyncio.create_task(self._loop(), name="downloads-poll")

    async def stop(self) -> None:
        for t in (self._task, self._sub_task):
            if t is not None:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        for c in self.clients.values():
            await c.stop()
        self.clients.clear()

    async def _seed_builtin(self) -> None:
        """The built-in torrent engine and the direct (HTTP) client, once each."""
        seeds: list[tuple[str, str, type[DownloadClientProvider], Policy]] = [
            ("builtin", BUILTIN_NAME, BuiltinClient, Policy()),
            # A direct download has nothing to seed: drop its copy once imported.
            ("direct", DIRECT_NAME, DirectClient, Policy(seed_minutes=0, seed_action="remove")),
        ]
        async with self.db.sessionmaker() as s:
            for kind, name, cls, policy in seeds:
                if await s.scalar(select(DownloadClient.id).where(DownloadClient.kind == kind)):
                    continue
                row = DownloadClient(
                    kind=kind, name=name, priority=1, policy=policy.model_dump(), settings={}
                )
                s.add(row)
                await s.flush()
                row.settings = seal_settings(
                    self.box, cls.Settings(), context=f"download_client:{row.id}"
                )
            await s.commit()

    def _settings(self, row: DownloadClient) -> BaseModel:
        cls = self.providers.get("download_client", row.kind).Settings
        settings = open_settings(self.box, cls, row.settings, context=f"download_client:{row.id}")
        if self.isolated and row.kind == "builtin":
            settings = settings.model_copy(
                update={
                    "listen_interfaces": "127.0.0.1:0",
                    "dht": False,
                    "lsd": False,
                    "upnp": False,
                }
            )
        return settings

    async def _start_client(self, row: DownloadClient) -> None:
        cls = self.providers.get("download_client", row.kind)
        kwargs: dict[str, Any] = {}
        if row.kind == "builtin":
            kwargs["state_dir"] = self.state_dir
        elif row.kind == "direct":
            kwargs["state_dir"] = self.state_dir.parent / "direct"
            kwargs.update(self.provider_kwargs)
        else:
            kwargs.update(self.provider_kwargs)
        client = cls(self._settings(row), **kwargs)
        assert isinstance(client, DownloadClientProvider)
        await client.start()
        self.clients[row.id] = client

    def policy(self, row: DownloadClient) -> Policy:
        return Policy.model_validate(row.policy or {})

    def saves_to(self, row: DownloadClient) -> str | None:
        """Where an external client's downloads go (Fetchbox's view); None: the client
        decides, or (built-in, direct) each library folder."""
        if row.kind not in ("builtin", "direct") and self.policy(row).save_path:
            return str(self.save_root(row))
        return None

    async def move_seeding_file(self, old: str, new: str) -> bool:
        """A library file that a torrent seeds from: have the engine move it (a rename
        behind its back would break the torrent). False: no torrent seeds it."""
        async with self.db.sessionmaker() as s:
            rows = list(
                (
                    await s.execute(
                        select(Download).where(
                            Download.status == "completed", Download.import_status == "imported"
                        )
                    )
                ).scalars()
            )
        for d in rows:
            client = self.clients.get(d.client_id or "")
            if client is None or not client.can_relocate or not in_library(d):
                continue
            try:
                files = await client.files(d.client_ref)
            except DownloadClientError:
                continue
            if any(_same_path(f.path, old) for f in files):
                await client.relocate(d.client_ref, {old: new})
                return True
        return False

    async def release_files(self, paths: set[str]) -> int:
        """Before the library replaces or deletes files: stop the torrents seeding from
        them (keeping the data), else they'd error over the missing file."""
        if not paths:
            return 0
        wanted = {_norm_path(p) for p in paths}
        async with self.db.sessionmaker() as s:
            rows = list(
                (
                    await s.execute(
                        select(Download).where(
                            Download.status == "completed", Download.import_status == "imported"
                        )
                    )
                ).scalars()
            )
        stopped = 0
        for d in rows:
            client = self.clients.get(d.client_id or "")
            if client is None or not in_library(d):
                continue
            try:
                files = await client.files(d.client_ref)
            except DownloadClientError:
                continue
            if any(_norm_path(f.path) in wanted for f in files if Path(f.path).is_absolute()):
                await self.remove(d.id, delete_data=False, blocklist=False, actor=Actor())
                stopped += 1
        return stopped

    async def _leftovers(self, d: Download) -> list[Path]:
        """The torrent's files still in .incomplete (what the import didn't move)."""
        client = self.clients.get(d.client_id or "")
        if client is None or not d.save_path:
            return []
        try:
            files = await client.files(d.client_ref)
        except DownloadClientError:
            return []
        root = Path(d.save_path)
        return [root / f.path for f in files if not Path(f.path).is_absolute()]

    async def protocols(self) -> frozenset[str]:
        """What can be downloaded: torrents (always: the built-in engine), and Usenet when
        an enabled SABnzbd or NZBGet is set up."""
        async with self.db.sessionmaker() as s:
            ids = set(
                (
                    await s.execute(
                        select(DownloadClient.id).where(DownloadClient.enabled.is_(True))
                    )
                ).scalars()
            )
        usenet = any(c.protocol == "usenet" for i, c in self.clients.items() if i in ids)
        return frozenset({"torrent", "usenet"} if usenet else {"torrent"})

    async def _library_roots(self) -> list[str]:
        """Every library folder's path (never deleted, nor what holds one)."""
        from fetchbox.modules.storage.models import Destination

        async with self.db.sessionmaker() as s:
            return [str(p) for p in (await s.execute(select(Destination.path))).scalars()]

    async def _is_default_folder(self, folder: Path) -> bool:
        from fetchbox.modules.storage.models import Destination

        async with self.db.sessionmaker() as s:
            return bool(
                await s.scalar(
                    select(Destination.id).where(
                        Destination.path == str(folder), Destination.is_default.is_(True)
                    )
                )
            )

    async def library_folder(self, title: Title | None, media_kind: str) -> Path | None:
        """The title's library folder (its own, else the default one for its kind)."""
        from fetchbox.modules.storage.models import Destination

        async with self.db.sessionmaker() as s:
            row = None
            if title is not None and title.destination_id:
                row = await s.get(Destination, title.destination_id)
            if row is None:
                row = await s.scalar(
                    select(Destination)
                    .where(Destination.media_kind == media_kind)
                    .order_by(Destination.is_default.desc(), Destination.name)
                    .limit(1)
                )
        return Path(row.path) if row is not None else None

    def save_root(self, row: DownloadClient) -> Path:
        p = self.policy(row).save_path
        return Path(p).expanduser() if p else self.downloads_root / "Torrents"

    # ---- grab -> download ---------------------------------------------------------------------

    async def sweep(self) -> int:
        """Queue an add job for every grab still waiting for its download."""
        async with self.db.sessionmaker() as s:
            waiting = (
                select(Grab.id)
                .join(GrabItem, GrabItem.grab_id == Grab.id)
                .join(WantedItem, WantedItem.id == GrabItem.wanted_item_id)
                .where(WantedItem.state == "grabbed")
                .where(~exists().where(Download.grab_id == Grab.id))
                .where(~_superseded(GrabItem.wanted_item_id, Grab.created_at))
                .distinct()
            )
            ids = list((await s.execute(waiting)).scalars())
        n = 0
        for gid in ids:
            if await self.jobs.enqueue(ADD_JOB, {"grab_id": gid}, dedupe_key=f"download:{gid}"):
                n += 1
        return n

    async def _pick_client(
        self, media_kind: str, src: TorrentSource
    ) -> tuple[DownloadClient, DownloadClientProvider]:
        """Each to the best enabled client for it: torrents to a torrent client, NZBs to a
        Usenet one (SABnzbd, NZBGet), direct files to the direct one."""
        wanted = src.protocol
        async with self.db.sessionmaker() as s:
            q = select(DownloadClient).where(DownloadClient.enabled.is_(True))
            rows = sorted((await s.execute(q)).scalars(), key=lambda r: (r.priority, r.name))
        for row in rows:
            kinds = row.media_kinds or []
            client = self.clients.get(row.id)
            if client is None or client.protocol != wanted:
                continue
            if not kinds or media_kind in kinds:
                return row, client
        what = {"direct": "direct download client", "usenet": "Usenet client (SABnzbd or "
                "NZBGet)"}.get(wanted, "torrent client")  # fmt: skip
        raise DownloadClientError("unavailable", f"no enabled {what} is running")

    async def _source(self, grab: Grab) -> TorrentSource:
        c = ReleaseCandidate.model_validate(grab.release["candidate"])
        if c.magnet_url:
            return TorrentSource(magnet=c.magnet_url)
        if grab.indexer_id:
            try:
                row = await self.sources.get(grab.indexer_id)
            except NotFoundError:
                row = None
            if row is not None:
                return await (await self.sources.provider(row)).resolve(c)
        if c.download_url and c.download_url.startswith("magnet:"):
            return TorrentSource(magnet=c.download_url)
        raise IndexerError("invalid_response", "the release's indexer is gone; search again")

    async def _add_job(self, grab_id: str, *, final: bool) -> dict[str, Any]:
        async with self.db.sessionmaker() as s:
            grab = await s.get(Grab, grab_id)
            if grab is None:
                return {"skipped": "grab deleted"}
            if await s.scalar(select(Download.id).where(Download.grab_id == grab_id)):
                return {"skipped": "already added"}
        if is_other(grab):  # no title: downloaded as it is
            return await self._add_other(grab, str(grab.release["other"].get("kind") or "movie"),
                                         final=final)  # fmt: skip
        async with self.db.sessionmaker() as s:
            items = await self._items(s, grab_id)
            if not items or all(w.state != "grabbed" for w in items):
                return {"skipped": "items no longer waiting"}
            newer = await s.scalar(
                select(
                    _superseded(GrabItem.wanted_item_id, grab.created_at).where(
                        GrabItem.wanted_item_id.in_([w.id for w in items])
                    )
                )
            )
            if newer:  # a later grab (say, the alternative to this failed one) owns them
                return {"skipped": "superseded by a newer grab"}
            title = await s.get(Title, items[0].title_id)
        media_kind = title.kind if title else "movie"
        try:
            src = await self._source(grab)
            row, client = await self._pick_client(media_kind, src)
            policy = self.policy(row)
            built_in = row.kind in ("builtin", "direct")
            # Built-in clients download straight into the title's library folder (a hidden
            # .incomplete folder in it): on import the file is moved into place there and,
            # for torrents, seeded from it. One file, in the library. An external client
            # keeps its own folder unless the client's policy names one.
            folder = await self.library_folder(title, media_kind) if built_in else None
            # Fetchbox's own default folder is simply created (the first health check may
            # not have run yet); one you chose may be an unmounted share: wait for it
            missing = folder is not None and not await asyncio.to_thread(folder.is_dir)
            if missing and folder is not None and await self._is_default_folder(folder):
                await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            if folder is not None and not await asyncio.to_thread(folder.is_dir):
                # A NAS that's off, a folder gone: never download onto the disk underneath;
                # the grab waits and is tried again
                raise DownloadClientError(
                    "unavailable",
                    f"the library folder {folder} isn't available (offline or missing); "
                    "the download starts when it's back",
                )
            category = kinds.get(media_kind).category
            save: Path | None = (
                folder / INCOMPLETE if folder is not None
                else self.save_root(row) / category if built_in or policy.save_path
                else None
            )  # fmt: skip
            ref = await client.add(
                src,
                AddOptions(
                    save_path=policy.to_client(str(save)) if save else None,
                    category=category,
                    paused=True,
                ),
            )
            if save is None:  # where did the client put it? (as Fetchbox sees that path)
                with contextlib.suppress(DownloadClientError):
                    for t in await client.status([ref]):
                        if t.save_path:
                            save = Path(policy.to_local(t.save_path))
        except Exception as exc:
            kind = exc.kind if isinstance(exc, IndexerError | DownloadClientError) else None
            permanent = kind in ("invalid_torrent", "invalid_response", "auth", "config")
            if not final and not permanent:
                raise  # the job runner retries with backoff
            # Final: never leave the items "grabbed", or the sweep would retry forever.
            await self._give_up(grab, items, f"could not add the torrent: {exc}")
            return {"failed": str(exc)}

        now = utcnow()
        async with self.db.sessionmaker() as s:
            existing = await s.scalar(
                select(Download).where(Download.client_id == row.id, Download.client_ref == ref)
            )
            if existing is not None and existing.status in ACTIVE:
                return {"skipped": f"torrent already in the client as download {existing.id}"}
            # A completed download of the same torrent (still seeding; say a redownload
            # without blocklisting) is reused: verified again, then imported again.
            reused = existing is not None and existing.status == "completed"
            d = existing or Download(client_id=row.id, client_ref=ref)
            d.grab_id, d.name, d.media_kind = grab.id, grab.release_title, media_kind
            d.status, d.progress, d.error, d.attempts = "queued", 0.0, None, 0
            d.save_path, d.last_progress_at, d.created_at = (str(save) if save else None), now, now
            d.started_at = d.completed_at = d.removed_at = None
            d.import_status = d.import_error = d.import_retry_at = d.imported_at = None
            d.import_attempts = 0
            if existing is None:
                s.add(d)
            await s.execute(
                update(WantedItem)
                .where(WantedItem.id.in_([w.id for w in items]), WantedItem.state == "grabbed")
                .values(state="downloading", version=WantedItem.version + 1)
                .execution_options(synchronize_session=False)
            )
            await s.commit()
        if reused:
            with contextlib.suppress(DownloadClientError):
                await client.recheck(ref)
        await self._emit("download.queued", d, name=d.name)
        self._wake.set()
        return {"download_id": d.id, "client": row.name, "ref": ref}

    async def download_other(self, c: ReleaseCandidate, kind: str, *, actor: Actor) -> Grab:
        """A release downloaded as it is, with no title: into the client's Other downloads
        folder (an external client: its category for them), never imported."""
        grab = Grab(
            release={"candidate": c.model_dump(mode="json"), "other": {"kind": kind}},
            indexer_id=c.source_id or None,
            info_hash=c.info_hash,
            release_title=c.title,
            reason="manual",
            actor=actor.name or actor.id or actor.type,
        )
        async with self.db.sessionmaker() as s:
            s.add(grab)
            await s.commit()
            await s.refresh(grab)
        await self.jobs.enqueue(ADD_JOB, {"grab_id": grab.id}, dedupe_key=f"download:{grab.id}")
        await self.bus.emit(
            "release.grabbed",
            subject=Subject(type="grab", id=grab.id),
            actor=actor,
            name=c.title,
            release_title=c.title,
            indexer=c.source_name,
            reason="manual",
            wanted_item_ids=[],
            in_library=False,
        )
        return grab

    async def other_folder(self) -> str | None:
        """Where Other downloads go with the first enabled torrent client (as Fetchbox sees
        it), or None when it's the client's own choice."""
        async with self.db.sessionmaker() as s:
            q = select(DownloadClient).where(DownloadClient.enabled.is_(True))
            rows = sorted((await s.execute(q)).scalars(), key=lambda r: (r.priority, r.name))
        for row in rows:
            client = self.clients.get(row.id)
            if client is None or client.protocol != "torrent":
                continue
            if row.kind in ("builtin", "direct") or self.policy(row).save_path:
                return str(self.save_root(row) / OTHER_FOLDER)
            return None
        return None

    async def _add_other(self, grab: Grab, kind: str, *, final: bool) -> dict[str, Any]:
        try:
            src = await self._source(grab)
            row, client = await self._pick_client(kind, src)
            policy = self.policy(row)
            built_in = row.kind in ("builtin", "direct")
            save = self.save_root(row) / OTHER_FOLDER if built_in or policy.save_path else None
            if save is not None and built_in:
                await asyncio.to_thread(save.mkdir, parents=True, exist_ok=True)
            ref = await client.add(
                src,
                AddOptions(
                    save_path=policy.to_client(str(save)) if save else None,
                    category=OTHER_CATEGORY,
                    paused=True,
                ),
            )
            if save is None:
                with contextlib.suppress(DownloadClientError):
                    for t in await client.status([ref]):
                        if t.save_path:
                            save = Path(policy.to_local(t.save_path))
        except Exception as exc:
            kind_ = exc.kind if isinstance(exc, IndexerError | DownloadClientError) else None
            permanent = kind_ in ("invalid_torrent", "invalid_response", "auth", "config")
            if not final and not permanent:
                raise
            await self.bus.emit(
                "download.failed",
                subject=Subject(type="grab", id=grab.id),
                name=grab.release_title,
                error=f"could not add the torrent: {exc}",
                in_library=False,
            )
            return {"failed": str(exc)}
        now = utcnow()
        async with self.db.sessionmaker() as s:
            existing = await s.scalar(
                select(Download).where(Download.client_id == row.id, Download.client_ref == ref)
            )
            if existing is not None and existing.status in (*ACTIVE, "completed"):
                return {"skipped": f"torrent already in the client as download {existing.id}"}
            d = existing or Download(client_id=row.id, client_ref=ref)
            d.grab_id, d.name, d.media_kind = grab.id, grab.release_title, kind[:10]
            d.status, d.progress, d.error, d.attempts = "queued", 0.0, None, 0
            d.save_path, d.last_progress_at, d.created_at = (str(save) if save else None), now, now
            d.started_at = d.completed_at = d.removed_at = None
            d.import_status, d.import_error, d.import_retry_at, d.imported_at = (
                OTHER,
                None,
                None,
                None,
            )
            d.import_attempts = 0
            if existing is None:
                s.add(d)
            await s.commit()
        await self._emit("download.queued", d, name=d.name)
        self._wake.set()
        return {"download_id": d.id, "client": row.name, "ref": ref}

    async def wanted_ids(self, download_id: str) -> list[str]:
        """The wanted items (a movie, or the episodes of a release) a download was for."""
        d = await self.get(download_id)
        async with self.db.sessionmaker() as s:
            return [w.id for w in await self._items(s, d.grab_id)]

    async def _items(self, s: AsyncSession, grab_id: str) -> list[WantedItem]:
        q = (
            select(WantedItem)
            .join(GrabItem, GrabItem.wanted_item_id == WantedItem.id)
            .where(GrabItem.grab_id == grab_id)
        )
        return list((await s.execute(q)).scalars())

    async def _give_up(self, grab: Grab, items: Sequence[WantedItem], reason: str) -> None:
        """A grab that never became a download: block it, return its items to missing."""
        async with self.db.sessionmaker() as s:
            await self._release_items(s, [w.id for w in items], grab, reason)
            await s.commit()
        await self.bus.emit(
            "download.failed",
            subject=Subject(type="grab", id=grab.id),
            name=grab.release_title,
            error=reason,
        )

    async def _release_items(
        self,
        s: AsyncSession,
        item_ids: list[str],
        grab: Grab,
        reason: str,
        *,
        block: bool = True,
        search_soon: bool = True,
    ) -> None:
        """Items go back to wanting a file. ``search_soon`` clears ``next_search_at`` so
        automatic search looks for an alternative release on its next sweep."""
        soon: dict[str, Any] = {"next_search_at": None} if search_soon else {}
        await s.execute(
            update(WantedItem)
            .where(WantedItem.id.in_(item_ids), WantedItem.state.in_(("grabbed", "downloading")))
            # An upgrade's item still has its old file: back to acquired, not missing.
            .values(
                state=case((WantedItem.lock == "acquired", "acquired"), else_="missing"),
                version=WantedItem.version + 1,
                **soon,
            )
            .execution_options(synchronize_session=False)
        )
        title_id = None
        for wid in item_ids:
            w = await s.get(WantedItem, wid)
            if w is None:
                continue
            title_id = w.title_id
            s.add(
                HistoryEvent(
                    wanted_item_id=wid,
                    title_id=w.title_id,
                    type="failed",
                    data={
                        "grab_id": grab.id,
                        "release_title": grab.release_title,
                        "reason": reason,
                    },
                )
            )
        if block:
            s.add(
                BlocklistEntry(
                    title_id=title_id,
                    info_hash=grab.info_hash,
                    guid=grab.release.get("candidate", {}).get("guid"),
                    release_title=grab.release_title,
                    indexer_id=grab.indexer_id,
                    reason=reason,
                )
            )

    # ---- polling, queue, stalls ---------------------------------------------------------------

    async def _loop(self) -> None:
        n = 0
        while True:
            try:
                if self._wake.is_set() or n % SWEEP_EVERY == 0:
                    self._wake.clear()
                    await self.sweep()
                await self.poll()
            except Exception:
                log.exception("downloads.poll_failed")
            n += 1
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self.poll_interval)

    async def poll(self) -> None:
        async with self._lock:
            async with self.db.sessionmaker() as s:
                seeding = (Download.status == "completed") & Download.seeded_at.is_(None)
                rows = list(
                    (
                        await s.execute(
                            select(Download).where(Download.status.in_(ACTIVE) | seeding)
                        )
                    ).scalars()
                )
                clients = {c.id: c for c in (await s.execute(select(DownloadClient))).scalars()}
            by_client: dict[str, list[Download]] = {}
            for d in rows:
                by_client.setdefault(d.client_id or "", []).append(d)
            for client_id, downloads in by_client.items():
                client = self.clients.get(client_id)
                row = clients.get(client_id)
                if client is None or row is None:
                    continue
                try:
                    statuses = {
                        t.ref: t for t in await client.status([d.client_ref for d in downloads])
                    }
                except DownloadClientError as exc:
                    log.warning("downloads.client_unavailable", client=row.name, error=exc.message)
                    continue
                for d in downloads:
                    t = statuses.get(d.client_ref)
                    if d.status == "completed":
                        await self._seed(d, t, row, client)
                    else:
                        await self._observe(d, t, row, client)
                await self._schedule(row, client)

    async def _observe(
        self,
        d: Download,
        t: ClientTorrent | None,
        row: DownloadClient,
        client: DownloadClientProvider,
    ) -> None:
        now = utcnow()
        if t is None:
            await self.fail(d.id, "the torrent disappeared from the download client")
            return
        self.live[d.id] = t
        changes: dict[str, Any] = {}
        if t.save_path and row.kind not in ("builtin", "direct"):
            local = self.policy(row).to_local(t.save_path)  # the client may have moved it
            if local != d.save_path:
                changes["save_path"] = local
        if t.progress > d.progress + 1e-6:
            changes["last_progress_at"] = now
        changes.update(progress=t.progress, size=t.size, ratio=t.ratio, seed_seconds=t.seed_seconds)
        if t.state == "error":
            await self.fail(d.id, t.error or "download client error")
            return
        if d.status == "downloading" and await self._choose_files(d, t, client):
            return  # (failed: its files can't give what's wanted)
        event: str | None = None
        if d.status == "downloading" and t.state == "seeding":
            changes.update(
                status="completed", completed_at=now, progress=1.0,
                import_status=OTHER if d.import_status == OTHER else "pending",
            )  # fmt: skip
            event = "download.completed"
        elif (
            d.status == "downloading"
            and t.state in ("downloading", "metadata")
            and client.protocol == "torrent"  # (Usenet has no peers; its client says if it fails)
        ):
            policy = self.policy(row)
            idle = now - (d.last_progress_at or d.started_at or now)
            if t.seeds + t.peers == 0 and idle >= timedelta(minutes=policy.stall_minutes):
                stalls = d.attempts + 1
                if stalls >= policy.stall_limit:
                    await self.fail(d.id, f"stalled {stalls} times with no peers")
                    return
                await client.pause(d.client_ref)
                changes.update(status="queued", attempts=stalls, last_progress_at=now)
                event = "download.stalled"
        await self._update(d.id, changes)
        if event:
            await self._emit(event, d, name=d.name, save_path=d.save_path, attempts=d.attempts)
        pct = int(t.progress * 100)
        if self._progress_pct.get(d.id) != pct and d.status == "downloading":
            self._progress_pct[d.id] = pct
            await self._emit(
                "download.progress", d, progress=t.progress, rate=t.download_rate, eta=t.eta_seconds
            )

    async def _choose_files(
        self, d: Download, t: ClientTorrent, client: DownloadClientProvider
    ) -> bool:
        """Once its file list is known: skip what isn't wanted (other tracks of an album,
        for a song). True when the download was failed instead (it can't be used)."""
        if (
            self.choose_files is None
            or d.id in self._chosen
            or d.media_kind != "music"
            or client.protocol != "torrent"
            or t.size is None  # no metadata yet (a magnet link: once it has it)
        ):
            return False
        self._chosen.add(d.id)
        try:
            files = await client.files(d.client_ref)
            skip = await self.choose_files(d.grab_id, [f.path for f in files])
            if isinstance(skip, str):
                await self.fail(d.id, skip)
                return True
            if skip and await client.skip_files(d.client_ref, skip):
                log.info("downloads.files_skipped", download=d.id, skipped=len(skip))
        except DownloadClientError as exc:
            self._chosen.discard(d.id)  # (tried again next time)
            log.warning("downloads.choose_files_failed", download=d.id, error=exc.message)
        return False

    async def _seed(
        self,
        d: Download,
        t: ClientTorrent | None,
        row: DownloadClient,
        client: DownloadClientProvider,
    ) -> None:
        """A completed torrent: keep ratio / seed time current and stop it once the
        policy's seeding goal is met, but never before its import has succeeded."""
        if t is None:  # removed from the client by hand: nothing left to stop
            await self._update(d.id, {"seeded_at": utcnow()})
            self.live.pop(d.id, None)
            return
        self.live[d.id] = t
        if (t.ratio, t.seed_seconds) != (d.ratio, d.seed_seconds):
            await self._update(d.id, {"ratio": t.ratio, "seed_seconds": t.seed_seconds})
        policy = self.policy(row)
        imported = d.import_status in (
            "imported",
            OTHER,
        )  # (an Other download: nothing to wait for)
        if not imported or not policy.seeding_done(t.ratio, t.seed_seconds):
            return
        action = policy.seed_action if policy.seed else "remove"  # not seeding: stop it for good
        if d.import_status == OTHER and action == "remove":
            action = "pause"  # its files are the only copy: stop seeding, keep them
        delete_data = action == "remove" and not await self._symlinked(d)
        leftovers: list[Path] = []
        if in_library(d):  # its files are the library's: keep them
            delete_data = False
            leftovers = await self._leftovers(d) if action == "remove" else []
        try:
            if action == "remove":
                await client.remove(d.client_ref, delete_data)
                await asyncio.to_thread(_remove_leftovers, leftovers, d.save_path)
                if client.protocol == "usenet" and delete_data and d.save_path:
                    keep = {p.replace("\\", "/").rstrip("/") for p in await self._library_roots()}
                    await asyncio.to_thread(_remove_job_folder, d.save_path, d.name, keep)
            else:
                await client.pause(d.client_ref)
        except DownloadClientError as exc:
            log.warning("downloads.seed_stop_failed", download=d.id, error=exc.message)
            return
        await self._update(d.id, {"seeded_at": utcnow()})
        if action == "remove":
            self.live.pop(d.id, None)
        await self._emit(
            "download.seeded",
            d,
            name=d.name,
            ratio=round(t.ratio or 0.0, 2),
            hours=round((t.seed_seconds or 0) / 3600, 1),
            action=action,
            deleted_data=delete_data,
        )

    async def titles_of(self, grab_ids: list[str]) -> dict[str, str]:
        """grab id -> the title it's for (the Library's posters and shelves link to it)."""
        if not grab_ids:
            return {}
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(GrabItem.grab_id, WantedItem.title_id)
                    .join(WantedItem, WantedItem.id == GrabItem.wanted_item_id)
                    .where(GrabItem.grab_id.in_(set(grab_ids)))
                )
            ).all()
        return {g: t for g, t in rows}

    async def imported_to(self, download_ids: list[str]) -> dict[str, tuple[str, str]]:
        """download id -> (where its file is in the library, how: hardlink / copy / ...),
        from the import history; the newest import wins."""
        if not download_ids:
            return {}
        from fetchbox.modules.storage.models import Destination

        async with self.db.sessionmaker() as s:
            folders = {d.name: d.path for d in (await s.execute(select(Destination))).scalars()}
            rows = (
                await s.execute(
                    select(HistoryEvent.data)
                    .where(HistoryEvent.type.in_(("imported", "upgraded")))
                    .order_by(HistoryEvent.created_at)
                )
            ).scalars()
            wanted = set(download_ids)
            out: dict[str, tuple[str, str]] = {}
            for data in rows:
                data = data or {}
                did, rel = data.get("download_id"), data.get("path")
                if did in wanted and rel:
                    root = folders.get(data.get("destination") or "")
                    full = str(Path(root) / rel) if root else rel
                    out[did] = (full, str(data.get("link_mode") or ""))
            return out

    async def _symlinked(self, d: Download) -> bool:
        """Was this download imported as a symlink? Then its data is the library file."""
        async with self.db.sessionmaker() as s:
            ids = [w.id for w in await self._items(s, d.grab_id)]
            rows = (
                await s.execute(
                    select(HistoryEvent.data).where(
                        HistoryEvent.wanted_item_id.in_(ids),
                        HistoryEvent.type.in_(("imported", "upgraded")),
                    )
                )
            ).scalars()
            return any(
                (r or {}).get("download_id") == d.id and (r or {}).get("link_mode") == "symlink"
                for r in rows
            )

    async def _update(self, download_id: str, values: dict[str, Any]) -> None:
        """Runtime state: no version bump, so a user's ETag stays valid across polls."""
        if not values:
            return
        async with self.db.sessionmaker() as s:
            await s.execute(
                update(Download)
                .where(Download.id == download_id)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await s.commit()

    async def _schedule(self, row: DownloadClient, client: DownloadClientProvider) -> None:
        async with self.db.sessionmaker() as s:
            q = select(Download).where(
                Download.client_id == row.id, Download.status.in_(("queued", "downloading"))
            )
            ds = list((await s.execute(q)).scalars())
        running = [d for d in ds if d.status == "downloading"]
        waiting = sorted(
            (d for d in ds if d.status == "queued"), key=lambda d: (-d.queue_priority, d.created_at)
        )
        slots = self.policy(row).max_active - len(running)
        for d in waiting[: max(slots, 0)]:
            # its files chosen before it starts, when they're known (a .torrent file):
            # nothing it won't keep is downloaded
            t = self.live.get(d.id)
            if t is not None and await self._choose_files(d, t, client):
                continue
            try:
                await client.resume(d.client_ref)
            except DownloadClientError as exc:
                await self.fail(d.id, exc.message)
                continue
            await self._update(
                d.id,
                {
                    "status": "downloading",
                    "started_at": d.started_at or utcnow(),
                    "last_progress_at": utcnow(),
                },
            )
            await self._emit("download.started", d, name=d.name)

    # ---- user actions -------------------------------------------------------------------------

    async def get(self, download_id: str) -> Download:
        async with self.db.sessionmaker() as s:
            d = await s.get(Download, download_id)
        if d is None:
            raise NotFoundError("download", download_id)
        return d

    async def downloads(self, statuses: Sequence[str] | None) -> list[Download]:
        async with self.db.sessionmaker() as s:
            q = select(Download).order_by(Download.queue_priority.desc(), Download.created_at)
            if statuses:
                q = q.where(Download.status.in_(statuses))
            return list((await s.execute(q)).scalars())

    def _client_for(self, d: Download) -> DownloadClientProvider:
        client = self.clients.get(d.client_id or "")
        if client is None:
            raise ConflictError("the download's client is not running")
        return client

    async def pause(self, download_id: str, *, actor: Actor) -> Download:
        d = await self.get(download_id)
        if d.status not in ("queued", "downloading"):
            raise ConflictError(f"a {d.status} download can't be paused")
        await self._client_for(d).pause(d.client_ref)
        await self._set_status(d, "paused", actor)
        return await self.get(download_id)

    async def resume(self, download_id: str, *, actor: Actor) -> Download:
        d = await self.get(download_id)
        if d.status != "paused":
            raise ConflictError(f"a {d.status} download can't be resumed")
        await self._set_status(d, "queued", actor)  # the queue manager starts it
        self._wake.set()
        return await self.get(download_id)

    async def recheck(self, download_id: str) -> None:
        d = await self.get(download_id)
        await self._client_for(d).recheck(d.client_ref)

    async def _set_status(self, d: Download, status: str, actor: Actor) -> None:
        async with self._lock, self.db.sessionmaker() as s:
            row = await s.get(Download, d.id)
            assert row is not None
            row.status = status
            await s.commit()
        await self._emit(
            f"download.{'paused' if status == 'paused' else 'resumed'}", d, actor=actor, name=d.name
        )

    async def set_priority(
        self, download_id: str, priority: int, *, if_match: str | None, actor: Actor
    ) -> Download:
        async with self.db.sessionmaker() as s:
            row = await s.get(Download, download_id)
            if row is None:
                raise NotFoundError("download", download_id)
            check_if_match(row, if_match)
            row.queue_priority = priority
            await s.commit()
        self._wake.set()
        return await self.get(download_id)

    async def reorder(self, ids: Sequence[str]) -> list[Download]:
        """First id runs first: priorities n..1 in the given order."""
        async with self.db.sessionmaker() as s:
            rows = {
                d.id: d
                for d in (await s.execute(select(Download).where(Download.id.in_(ids)))).scalars()
            }
            if missing := [i for i in ids if i not in rows]:
                raise ProblemError(
                    422,
                    "Validation Failed",
                    slug="validation",
                    errors=[FieldError(field="body.ids", message=f"unknown download(s) {missing}")],
                )
            for n, i in enumerate(reversed(list(dict.fromkeys(ids))), start=1):
                rows[i].queue_priority = n
            await s.commit()
        self._wake.set()
        return await self.downloads(None)

    async def remove(
        self, download_id: str, *, delete_data: bool, blocklist: bool, actor: Actor
    ) -> None:
        d = await self.get(download_id)
        if d.status == "removed":
            return
        # A finished download's data is only deleted once the library has its own copy:
        # before a successful import it is the only copy, and a symlink import points at it.
        if (
            delete_data
            and d.status == "completed"
            and d.import_status != OTHER  # (an Other download: you asked for its files to go)
            and (d.import_status != "imported" or await self._symlinked(d))
        ):
            delete_data = False
        # Imported in place: its files ARE the library's. Stop the torrent, keep the data,
        # and clear only what it left in .incomplete (samples, .nfo...).
        leftovers: list[Path] = []
        if d.status == "completed" and d.import_status == "imported" and in_library(d):
            delete_data = False
            leftovers = await self._leftovers(d)
        client = self.clients.get(d.client_id or "")
        # Under the poll lock: a poll that already listed this download would otherwise
        # find the torrent gone from the client and fail it.
        async with self._lock, self.db.sessionmaker() as s:
            if client is not None:
                with contextlib.suppress(DownloadClientError):
                    await client.remove(d.client_ref, delete_data)
            row = await s.get(Download, d.id)
            grab = await s.get(Grab, d.grab_id)
            assert row is not None and grab is not None
            await asyncio.to_thread(_remove_leftovers, leftovers, d.save_path)
            was_active = row.status in ACTIVE
            unimported = row.status == "completed" and row.import_status not in ("imported", OTHER)
            row.status, row.removed_at = "removed", utcnow()
            if (was_active or unimported) and not is_other(grab):  # the items still want a file
                items = [w.id for w in await self._items(s, grab.id)]
                await self._release_items(
                    s, items, grab,
                    "removed by user" if was_active else "removed before it was imported",
                    block=blocklist and was_active, search_soon=False,
                )  # fmt: skip
            if unimported and row.import_status == "importing":
                row.import_status = "skipped"
            await s.commit()
        self.live.pop(d.id, None)
        await self._emit("download.removed", d, actor=actor, name=d.name, delete_data=delete_data)

    async def fail(self, download_id: str, reason: str) -> None:
        d = await self.get(download_id)
        if d.status not in ACTIVE:  # already removed, failed or completed
            return
        client = self.clients.get(d.client_id or "")
        if client is not None:
            with contextlib.suppress(DownloadClientError):
                await client.remove(d.client_ref, True)
        async with self.db.sessionmaker() as s:
            # Conditional: whoever else touched the row meanwhile (the queue manager), the
            # first to fail it wins and a second call does nothing.
            failed = await s.execute(
                update(Download)
                .where(Download.id == d.id, Download.status.in_(ACTIVE))
                .values(status="failed", error=reason, version=Download.version + 1)
                .execution_options(synchronize_session=False)
            )
            if not failed.rowcount:  # type: ignore[attr-defined]
                return
            grab = await s.get(Grab, d.grab_id)
            assert grab is not None
            other = is_other(grab)
            if not other:  # (an Other download blocks and searches for nothing)
                items = [w.id for w in await self._items(s, grab.id)]
                await self._release_items(s, items, grab, reason)
            await s.commit()
        self.live.pop(d.id, None)
        extra: dict[str, Any] = {"in_library": False} if other else {}
        await self._emit("download.failed", d, name=d.name, error=reason, **extra)

    async def pause_all(self, *, actor: Actor) -> int:
        n = 0
        for d in await self.downloads(("queued", "downloading")):
            with contextlib.suppress(DownloadClientError, ConflictError):
                await self.pause(d.id, actor=actor)
                n += 1
        return n

    async def resume_all(self, *, actor: Actor) -> int:
        n = 0
        for d in await self.downloads(("paused",)):
            await self.resume(d.id, actor=actor)
            n += 1
        return n

    # ---- clients ------------------------------------------------------------------------------

    async def client_rows(self) -> list[DownloadClient]:
        async with self.db.sessionmaker() as s:
            q = select(DownloadClient).order_by(DownloadClient.priority, DownloadClient.name)
            return list((await s.execute(q)).scalars())

    async def client_row(self, client_id: str) -> DownloadClient:
        async with self.db.sessionmaker() as s:
            row = await s.get(DownloadClient, client_id)
        if row is None:
            raise NotFoundError("download client", client_id)
        return row

    def masked(self, row: DownloadClient) -> dict[str, Any]:
        cls = self.providers.get("download_client", row.kind).Settings
        return mask_settings(cls, row.settings)

    def kinds(self) -> list[type[DownloadClientProvider]]:
        return [
            c for c in self.providers.of("download_client") if issubclass(c, DownloadClientProvider)
        ]

    async def create_client(self, data: dict[str, Any], *, actor: Actor) -> DownloadClient:
        """An external client. Its connection is tested; a failure is reported, not fatal
        (the client may simply be off right now)."""
        kind = data["kind"]
        if kind in ("builtin", "direct"):
            raise ConflictError(f"the built-in {kind} client exists already; there is only one")
        try:
            cls = self.providers.get("download_client", kind)
        except LookupError:
            known = ", ".join(c.kind for c in self.kinds() if c.kind != "builtin")
            raise ProblemError(
                422,
                "Validation Failed",
                slug="validation",
                errors=[FieldError(field="body.kind", message=f"unknown kind; known: {known}")],
            ) from None
        try:
            model = cls.Settings.model_validate(data.get("settings") or {})
            policy = _new_policy(data.get("policy") or {})
        except ValidationError as exc:
            raise _invalid(exc, "body") from None
        row = DownloadClient(
            id=new_id(),
            kind=kind,
            name=data["name"],
            enabled=data.get("enabled", True),
            priority=data.get("priority", 1),
            media_kinds=data.get("media_kinds") or [],
            tags=data.get("tags") or [],
            policy=policy.model_dump(),
        )
        row.settings = seal_settings(self.box, model, context=f"download_client:{row.id}")
        async with self.db.sessionmaker() as s:
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                raise ConflictError(f"a download client named {row.name!r} exists") from None
        if row.enabled:
            await self._start_client(row)
        await self.bus.emit(
            "download_client.added",
            subject=Subject(type="download_client", id=row.id),
            actor=actor,
            name=row.name,
            kind=kind,
        )
        self._wake.set()
        return row

    async def delete_client(self, client_id: str, *, if_match: str | None, actor: Actor) -> None:
        async with self.db.sessionmaker() as s:
            row = await s.get(DownloadClient, client_id)
            if row is None:
                raise NotFoundError("download client", client_id)
            check_if_match(row, if_match)
            if row.kind in ("builtin", "direct"):
                raise ConflictError(f"{row.name} is built in; disable it instead")
            busy = await s.scalar(
                select(Download.id).where(
                    Download.client_id == row.id,
                    Download.status.in_(ACTIVE) | (Download.status == "completed"),
                    Download.seeded_at.is_(None),
                )
            )
            if busy:
                raise ConflictError(
                    f"{row.name} still has downloads; remove them or let them finish first"
                )
            await s.delete(row)  # finished downloads keep their rows, client_id NULL
            await s.commit()
        if (c := self.clients.pop(client_id, None)) is not None:
            await c.stop()
        await self.bus.emit(
            "download_client.removed",
            subject=Subject(type="download_client", id=client_id),
            actor=actor,
            name=row.name,
        )

    async def update_client(
        self, client_id: str, changes: dict[str, Any], *, if_match: str | None, actor: Actor
    ) -> DownloadClient:
        async with self.db.sessionmaker() as s:
            row = await s.get(DownloadClient, client_id)
            if row is None:
                raise NotFoundError("download client", client_id)
            check_if_match(row, if_match)
            restart = False
            if "settings" in changes:
                cls = self.providers.get("download_client", row.kind).Settings
                current = open_settings(
                    self.box, cls, row.settings, context=f"download_client:{row.id}"
                ).model_dump(mode="python")
                for k, v in list(changes["settings"].items()):  # MASK sent back = keep it
                    if v == MASK:
                        changes["settings"][k] = current.get(k)
                try:
                    model = cls.model_validate({**current, **changes["settings"]})
                except ValidationError as exc:
                    raise _invalid(exc, "body.settings") from None
                row.settings = seal_settings(self.box, model, context=f"download_client:{row.id}")
                restart = True
            if "policy" in changes:
                try:
                    if row.kind in ("builtin", "direct") and changes["policy"].get("save_path"):
                        raise ProblemError(
                            422, "Validation Failed", slug="validation",
                            errors=[FieldError(
                                field="body.policy.save_path",
                                message="built-in downloads go into the library folders, "
                                "where they're filed: there's no separate folder to set",
                            )],
                        )  # fmt: skip
                    policy = _new_policy({**(row.policy or {}), **changes["policy"]})
                except ValidationError as exc:
                    raise _invalid(exc, "body.policy") from None
                if policy.save_path and row.kind in ("builtin", "direct"):
                    # Fetchbox writes there itself: it must exist (or be creatable).
                    problem = await asyncio.to_thread(_writable, Path(policy.save_path))
                    if problem:
                        raise ProblemError(
                            422,
                            "Validation Failed",
                            slug="validation",
                            errors=[FieldError(field="body.policy.save_path", message=problem)],
                        )
                row.policy = policy.model_dump()
            for f in ("enabled", "priority", "media_kinds", "tags"):
                if f in changes:
                    setattr(row, f, changes[f])
                    restart = restart or f == "enabled"
            await s.commit()
        if restart:
            old = self.clients.pop(row.id, None)
            if old is not None:
                await old.stop()
            if row.enabled:
                await self._start_client(row)
        await self.bus.emit(
            "download_client.updated",
            subject=Subject(type="download_client", id=row.id),
            actor=actor,
            name=row.name,
            fields=sorted(changes),
        )
        self._wake.set()
        return row

    async def test_client(self, client_id: str) -> TestResult:
        await self.client_row(client_id)
        client = self.clients.get(client_id)
        if client is None:
            return TestResult(ok=False, message="this client is disabled or not running")
        return await client.test()

    async def set_limits(self, limits: TransferLimits, *, actor: Actor) -> TransferLimits:
        for row in await self.client_rows():
            if row.kind == "builtin":
                await self.update_client(
                    row.id,
                    {
                        "settings": {
                            "download_limit": limits.download,
                            "upload_limit": limits.upload,
                        }
                    },
                    if_match=None,
                    actor=actor,
                )
        return await self.limits()

    async def limits(self) -> TransferLimits:
        for row in await self.client_rows():
            if row.kind == "builtin":
                s = self._settings(row)
                return TransferLimits(
                    getattr(s, "download_limit", None), getattr(s, "upload_limit", None)
                )
        return TransferLimits()

    async def health(self) -> HealthStatus:
        rows = [r for r in await self.client_rows() if r.enabled]
        if not any(r.kind != "direct" for r in rows):
            return HealthStatus(status="error", message="No torrent client is enabled")
        problems, paused = [], None
        for r in rows:
            c = self.clients.get(r.id)
            if isinstance(c, BuiltinClient) and c.blocked:
                paused = c.blocked  # the VPN guard at work: a warning, not a failure
                continue
            res = await c.test() if c else TestResult(ok=False, message="not running")
            if not res.ok:
                problems.append(f"{r.name}: {res.message}")
        if problems:
            return HealthStatus(status="error", message="; ".join(problems))
        if paused:
            return HealthStatus(status="warning", message=paused)
        builtin = next((c for c in self.clients.values() if isinstance(c, BuiltinClient)), None)
        msg = f"listening on port {builtin.listen_port}" if builtin else f"{len(rows)} client(s)"
        if builtin and (g := builtin.guard())["interface"]:
            now = (
                f"{g['following']}, as {g['interface']} came back"
                if g.get("following")
                else g["interface"]
            )
            msg += f", only through {now} ({g['address']})"
        return HealthStatus(status="ok", message=msg)

    def guard(self, client_id: str) -> dict[str, Any] | None:
        """The built-in engine's VPN guard (None for other clients, or when it isn't running)."""
        c = self.clients.get(client_id)
        return c.guard() if isinstance(c, BuiltinClient) else None

    async def ip_check(self, client_id: str) -> dict[str, Any]:
        """The public address the engine's peers see (through its interface), beside this
        computer's usual one: different means the VPN carries the torrents. Asks an outside
        service (ipify), so only when asked."""
        g = self.guard(client_id)
        if g is None:
            raise ConflictError("only the built-in engine has a VPN guard")
        if not g["interface"]:
            raise ConflictError("the engine isn't limited to a network interface: choose one first")
        if not g["address"]:
            raise ConflictError(f"{g['interface']} is down or has no address")

        async def ask(local: str | None) -> str | None:
            transport = (
                self.ip_transport(local) if self.ip_transport
                else httpx.AsyncHTTPTransport(local_address=local)
            )  # fmt: skip
            try:
                async with httpx.AsyncClient(transport=transport, timeout=15.0) as h:
                    r = await h.get(IP_ECHO)
                    return str(r.json()["ip"]) if r.status_code == 200 else None
            except (httpx.HTTPError, ValueError, KeyError):
                return None

        through, usual = await ask(g["address"]), await ask(None)
        return {"interface": g["interface"], "through_vpn": through, "usual": usual,
                "protected": bool(through and usual and through != usual)}  # fmt: skip

    async def _emit(
        self, type_: str, d: Download, *, actor: Actor | None = None, **data: Any
    ) -> None:
        await self.bus.emit(
            type_, subject=Subject(type="download", id=d.id), actor=actor or Actor(), **data
        )
