from __future__ import annotations

import asyncio
import json
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field

from fetchbox.core.concurrency import etag
from fetchbox.core.errors import ProblemError, problem_responses
from fetchbox.core.health import HealthReport
from fetchbox.core.idempotency import IdempotencyKey, idempotent
from fetchbox.core.state import State
from fetchbox.modules.auth.deps import CurrentPrincipal, public, require
from fetchbox.modules.system import jobs as system_jobs
from fetchbox.modules.system import service
from fetchbox.modules.system.config import ConfigService
from fetchbox.modules.system.jobs_router import JobOut, accepted
from fetchbox.modules.system.schemas import StatusInfo, VersionInfo

router = APIRouter(prefix="/system", tags=["system"])


class Ping(BaseModel):
    status: str = "ok"


@router.get("/ping", response_model=Ping, dependencies=[Depends(public())])
async def ping() -> Ping:
    """Unauthenticated liveness probe for Docker/orchestrators. Reveals nothing else."""
    return Ping()


_read = [Depends(require("system:read"))]
_write = [Depends(require("system:write"))]


@router.get("/health", response_model=HealthReport, dependencies=_read)
async def get_health(state: State) -> HealthReport:
    return await service.health_report(state)


@router.get("/status", response_model=StatusInfo, dependencies=_read)
async def get_status(state: State, request: Request) -> StatusInfo:
    """Includes `host`: the machine Fetchbox runs on; every path it shows is there."""
    return await service.status_info(state, request.app.state.downloads.downloads_root)


@router.get("/version", response_model=VersionInfo, dependencies=_read)
async def get_version() -> VersionInfo:
    return service.version_info()


class SelftestIn(BaseModel):
    seconds: float = Field(default=5, ge=0, le=300)


@router.post(
    "/selftest",
    status_code=202,
    response_model=JobOut,
    dependencies=[Depends(require("system:write"))],
)
async def selftest(
    body: SelftestIn,
    request: Request,
    state: State,
    p: CurrentPrincipal,
    idempotency_key: IdempotencyKey = None,
) -> Response:
    """Queue a diagnostic job that reports progress; watch it on the event stream."""

    async def run() -> Response:
        job = await state.jobs.enqueue(system_jobs.SELFTEST, {"seconds": body.seconds})
        assert job is not None  # no dedupe key
        return accepted(job)

    return await idempotent(state.db, request, actor_id=p.id, key=idempotency_key, run=run)


# ---- runtime config -----------------------------------------------------------------------


class ConfigOut(BaseModel):
    config: dict[str, Any] = Field(description="Effective config; secrets are masked")
    overridden: list[str] = Field(description="Fields set by environment variables")


def _config(request: Request) -> ConfigService:
    svc: ConfigService = request.app.state.config
    return svc


def _config_out(view: dict[str, Any], response: Response) -> ConfigOut:
    response.headers["ETag"] = etag(view["version"])
    return ConfigOut(config=view["config"], overridden=view["overridden"])


@router.get("/config", response_model=ConfigOut, dependencies=_read)
async def get_config(request: Request, response: Response) -> ConfigOut:
    """Runtime settings. Secrets read back as `********`; send that back to keep one."""
    return _config_out(_config(request).view(), response)


@router.patch(
    "/config",
    response_model=ConfigOut,
    dependencies=[Depends(require("system:write"))],
    responses=problem_responses(409, 412, 422),
)
async def patch_config(
    body: dict[str, Any],
    request: Request,
    response: Response,
    p: CurrentPrincipal,
    if_match: Annotated[str | None, Header()] = None,
) -> ConfigOut:
    """Partial update, merged per section, e.g. `{"tmdb": {"api_key": "..."}}`."""
    view = await _config(request).update(body, if_match=if_match, actor=p.actor())
    return _config_out(view, response)


class SetupFolder(BaseModel):
    id: str
    media_kind: str
    name: str
    path: str
    etag: str


class SetupStatus(BaseModel):
    show: bool = Field(description="Open the setup by itself: a fresh install, not skipped")
    dismissed: bool
    tmdb: bool = Field(description="A TMDB key is set (movies and shows need it)")
    indexers: int = Field(description="Indexers added (Prowlarr, Torznab feeds)")
    download_clients: int = Field(description="Clients added besides the built-in ones")
    media_servers: int
    titles: int
    folders: list[SetupFolder] = Field(description="The default library folder of each kind")


@router.get("/setup", response_model=SetupStatus, dependencies=_read)
async def setup_status(request: Request) -> SetupStatus:
    """What the first-run setup's steps have set up already, and whether it opens by itself."""
    st = request.app.state
    cfg = _config(request).current
    indexers = sum(
        1 for i in await st.sources.all() if i.kind in ("prowlarr", "torznab", "newznab")
    )
    clients = sum(
        1 for c in await st.downloads.client_rows() if c.kind not in ("builtin", "direct")
    )
    servers = len(await st.integrations.all())
    titles = len(await st.media.all_titles())
    folders = [
        SetupFolder(
            id=d.id, media_kind=d.media_kind, name=d.name, path=d.path, etag=etag(d.version)
        )
        for d in await st.storage.destinations()
        if d.is_default and d.media_kind in ("movie", "series", "music")
    ]
    tmdb = bool(st.discovery.tmdb_key)  # optional now: the fuller experience
    fresh = not tmdb and not indexers and not titles
    return SetupStatus(
        show=fresh and not cfg.setup.dismissed,
        dismissed=cfg.setup.dismissed,
        tmdb=tmdb,
        indexers=indexers,
        download_clients=clients,
        media_servers=servers,
        titles=titles,
        folders=folders,
    )


@router.post(
    "/shutdown",
    status_code=202,
    dependencies=[Depends(require("system:write"))],
    responses=problem_responses(401, 403, 409),
)
async def shutdown(request: Request) -> Response:
    """Stop the server gracefully (running jobs get up to 30 s, downloads save their
    state). The desktop tray uses this with its own per-launch token."""
    stop = getattr(request.app.state, "request_shutdown", None)
    if stop is None:
        raise ProblemError(409, "Conflict", "this server can't stop itself", slug="conflict")
    asyncio.get_running_loop().call_later(0.2, stop)  # after this response is sent
    return Response(status_code=202)


CONFIRM_RESET = "delete all data"


class ResetIn(BaseModel):
    confirm: str = Field(description=f'Must be "{CONFIRM_RESET}": a guard against a stray call')
    delete_files: bool = Field(
        default=False,
        description="Also delete the media files in the library folders (into each folder's "
        "recycle folder when it has one). Off: the files stay, ready to import again",
    )


class ResetOut(BaseModel):
    backup: str = Field(description="The backup made first: restore it to undo the reset")
    downloads_stopped: int
    files_deleted: int
    not_stopped: list[str] = Field(description="Downloads a client couldn't stop (offline?)")
    not_deleted: list[str] = Field(description="Media files that couldn't be deleted")


@router.post(
    "/reset-data",
    response_model=ResetOut,
    dependencies=[Depends(require("system:write"))],
    responses=problem_responses(401, 403, 409, 422),
)
async def reset_data(body: ResetIn, request: Request, p: CurrentPrincipal) -> ResetOut:
    """Delete all data and keep the settings. Titles, the wanted list, history, the queue,
    grabs, the blocklist, activity and jobs go; indexers, clients, library folders,
    profiles, naming, notifications, users and keys stay. A backup is made first.
    Downloads are stopped (unfinished data deleted); media files stay unless asked."""
    from fetchbox.modules.system.reset import ResetError

    if body.confirm.strip().lower() != CONFIRM_RESET:
        raise ProblemError(
            422, "Validation Failed", f'confirm must be "{CONFIRM_RESET}"', slug="validation"
        )
    try:
        r = await request.app.state.reset.run(delete_files=body.delete_files, actor=p.actor())
    except ResetError as exc:
        raise ProblemError(409, "Conflict", exc.message, slug="conflict") from None
    return ResetOut(
        backup=r.backup,
        downloads_stopped=r.downloads_stopped,
        files_deleted=r.files_deleted,
        not_stopped=r.not_stopped,
        not_deleted=r.not_deleted,
    )


class NetworkInterface(BaseModel):
    name: str
    address: str | None = Field(description="Its current address; null: down or none")
    up: bool
    vpn: bool = Field(description="Looks like a VPN (tun, wg, utun, ProtonVPN, …)")
    connected_vpn: bool = Field(
        default=False,
        description="A VPN connection that's connected now (has an address): the one to pick",
    )
    private_network: bool = Field(
        default=False,
        description="Tailscale or ZeroTier: a private network between your own devices, not "
        "a VPN to the internet",
    )


class SubtitleLanguage(BaseModel):
    code: str
    name: str


@router.get("/subtitle-languages", response_model=list[SubtitleLanguage], dependencies=_read)
async def subtitle_languages() -> list[SubtitleLanguage]:
    """The languages subtitles can be kept in (``subtitles.languages`` in the config)."""
    from fetchbox.core.languages import LANGUAGES

    return [
        SubtitleLanguage(code=c, name=n) for c, n in sorted(LANGUAGES.items(), key=lambda x: x[1])
    ]


@router.get("/network-interfaces", response_model=list[NetworkInterface], dependencies=_read)
async def network_interfaces() -> list[NetworkInterface]:
    """This computer's network interfaces, to bind the torrent engine to one (a VPN)."""

    def collect() -> list[NetworkInterface]:
        import psutil

        from fetchbox.providers.download_clients.builtin import (
            interface_address,
            is_private_overlay,
            looks_like_vpn,
        )

        out = []
        for name, st in psutil.net_if_stats().items():
            addr = interface_address(name)
            vpn = looks_like_vpn(name)
            overlay = is_private_overlay(addr)
            out.append(NetworkInterface(
                name=name, address=addr, up=st.isup, vpn=vpn,
                connected_vpn=vpn and addr is not None and not overlay, private_network=overlay,
            ))  # fmt: skip
        # connected VPNs first; then anything with an address; the rest (no address) last
        return sorted(out, key=lambda i: (not i.connected_vpn, i.address is None, not i.vpn,
                                          i.name.lower()))  # fmt: skip

    return await asyncio.to_thread(collect)


_SECRETISH = re.compile(
    r"(?i)((?:api[_-]?key|apikey|token|password|passkey|secret|authorization)[\"'=:\s]+)"
    r"([^\s\"'&,;]{6,})"
)
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_FB_KEY = re.compile(r"\bfb_[A-Za-z0-9_-]{8,}")


def redact(text: str) -> str:
    """Scrub what looks like a credential: key=value pairs, long hex keys, Fetchbox keys."""
    text = _SECRETISH.sub(lambda m: m.group(1) + "[redacted]", text)
    text = _FB_KEY.sub("fb_[redacted]", text)
    return _LONG_HEX.sub("[redacted-hex]", text)


@router.get(
    "/diagnostics",
    dependencies=[Depends(require("system:read"))],
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
async def diagnostics(request: Request, state: State) -> Response:
    """A zip to attach to a bug report: settings (secrets masked), recent logs (keys
    scrubbed), the health report, versions and a summary of indexers, clients and folders
    (kinds and statuses, no addresses or credentials)."""
    import io
    import platform
    import sqlite3
    import sys
    import zipfile
    from datetime import UTC, datetime

    import fetchbox
    from fetchbox import migrations

    app = request.app
    report = await service.health_report(state)
    try:
        import libtorrent

        lt_version = str(libtorrent.__version__)
    except ImportError:
        lt_version = "not installed"
    versions = {
        "fetchbox": fetchbox.__version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "libtorrent": lt_version,
        "sqlite": sqlite3.sqlite_version,
        "schema_revision": await migrations.current_revision(state.db.engine),
        "schema_head": migrations.head_revision(),
    }
    indexers = [
        {
            "kind": i.kind,
            "enabled": i.enabled,
            "failures": i.failure_count,
            "last_error": redact(i.last_error or ""),
        }
        for i in await app.state.sources.all()
    ]
    running = app.state.downloads.clients
    clients = [
        {"kind": c.kind, "enabled": c.enabled, "running": c.id in running}
        for c in await app.state.downloads.client_rows()
    ]
    folders = [
        {
            "kind": d.media_kind,
            "status": d.status,
            "message": d.status_message,
            "link_mode": d.link_mode,
            "mounted": d.mount_point is not None,
        }
        for d in await app.state.storage.destinations()
    ]
    logs = ""
    log_file = state.data_dir / "logs" / "fetchbox.log"
    if log_file.is_file():
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]
        logs = redact("\n".join(lines))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("versions.json", json.dumps(versions, indent=2))
        z.writestr("health.json", report.model_dump_json(indent=2))
        # plugins: what each is and how it's doing, never its settings
        if (plugins := getattr(app.state, "plugins", None)) is not None:
            keep = ("id", "name", "version", "api", "api_supported", "source", "approved",
                    "enabled", "running", "paused_until", "last_error", "error", "contributes",
                    "permissions")  # fmt: skip
            listed = [{k: p.get(k) for k in keep} for p in plugins.all()]
            z.writestr("plugins.json", json.dumps(listed, indent=2, default=str))
        z.writestr("config.json", json.dumps(_config(request).view(), indent=2, default=str))
        z.writestr("setup.json", json.dumps(
            {"indexers": indexers, "download_clients": clients, "library_folders": folders},
            indent=2))  # fmt: skip
        z.writestr("fetchbox.log", logs)
    name = f"fetchbox-diagnostics-{datetime.now(UTC):%Y%m%d-%H%M%S}.zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})  # fmt: skip


class ReleaseFileOut(BaseModel):
    name: str
    url: str
    size: int | None = None


class UpdateOut(BaseModel):
    current: str
    latest: str | None
    update_available: bool
    url: str | None = Field(description="The release page")
    published_at: str | None
    checked: bool = Field(description="False: checking is off, or GitHub couldn't be reached")
    error: str | None = None
    downloads: list[ReleaseFileOut] = Field(default=[], description="The release's files")
    can_install: bool = Field(
        default=False,
        description="It can be installed from here: the desktop app, started by its tray, "
        "with an installer for this computer in the release",
    )
    installing: str | None = Field(
        default=None, description="Asked to install this version: the tray is on it"
    )


def _installable(info: Any) -> bool:
    """The desktop app (its tray started this server), installed where an update can
    replace it, and the release has its installer: the tray can install it."""
    import os

    from fetchbox import updater
    from fetchbox.modules.auth.deps import TRAY_ENV

    if not info.update_available or not os.environ.get(TRAY_ENV):
        return False
    if updater.installed_app() is None:
        return False
    found = [updater.Download(d["name"], d["url"], d.get("size")) for d in info.downloads]
    return updater.pick(found) is not None


@router.get("/updates", response_model=UpdateOut, dependencies=_read)
async def check_updates(request: Request, fresh: bool = False) -> UpdateOut:
    """Is a newer Fetchbox released? (Settings: updates.check.)"""
    from dataclasses import asdict

    checker = request.app.state.updates
    info = await checker.check(enabled=_config(request).current.updates.check, fresh=fresh)
    return UpdateOut(
        **asdict(info),
        can_install=_installable(info),
        installing=getattr(request.app.state, "install_requested", None),
    )


class InstallOut(BaseModel):
    version: str = Field(description="The version being installed")


@router.post(
    "/updates/install",
    status_code=202,
    response_model=InstallOut,
    dependencies=_write,
    responses=problem_responses(409),
)
async def install_update(request: Request) -> InstallOut:
    """Install the newer version (the desktop app): the tray downloads it, stops
    Fetchbox, replaces the app and opens it again. Poll /system/status for the version."""
    checker = request.app.state.updates
    info = await checker.check(enabled=_config(request).current.updates.check)
    if not _installable(info):
        raise ProblemError(
            409,
            "Conflict",
            "Nothing to install from here: no newer version, or Fetchbox isn't the desktop "
            "app started by its tray (update it the way it was installed)",
            slug="update-not-installable",
        )
    request.app.state.install_requested = info.latest
    return InstallOut(version=str(info.latest))


class TrayRequestsOut(BaseModel):
    install: str | None = Field(description="A version to install now")


@router.post("/tray/requests", response_model=TrayRequestsOut, dependencies=_write)
async def tray_requests(request: Request, p: CurrentPrincipal) -> TrayRequestsOut:
    """For the desktop tray (polled): what the web UI asked it to do. Taken once."""
    if p.id != "tray":
        raise ProblemError(403, "Forbidden", "only the desktop tray asks this", slug="forbidden")
    asked = getattr(request.app.state, "install_requested", None)
    request.app.state.install_requested = None
    return TrayRequestsOut(install=asked)
