"""/plugins: the installed plugins, turning them on and off, their settings, actions,
installing and removing."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from pydantic import BaseModel, Field

from fetchbox.core import kinds
from fetchbox.core.errors import FieldError, NotFoundError, ProblemError
from fetchbox.core.errors import problem_responses as pr
from fetchbox.modules.auth.deps import CurrentPrincipal, require
from fetchbox.modules.media.adding import BACKGROUND, NAME, QUEUED_RESPONSE, queued
from fetchbox.plugin.manager import PluginError, PluginManager
from fetchbox.plugin.titles import PluginTitles

router = APIRouter(prefix="/plugins", tags=["plugins"])
_read = [Depends(require("plugins:read"))]
_write = [Depends(require("plugins:write"))]
MAX_WHEEL = 50 * 1024 * 1024


class PermissionOut(BaseModel):
    id: str
    words: str


class ContributionOut(BaseModel):
    id: str
    name: str
    kind: str = Field(description="media_kind, addon or provider")


class SettingsOut(BaseModel):
    id: str = Field(description="The contribution the settings are for")
    name: str
    kind: str
    json_schema: dict[str, Any] | None = Field(
        alias="schema", description="The settings form, as JSON Schema"
    )
    values: dict[str, Any] = Field(description="Stored values; Secrets as •••••••• when set")
    missing: list[str] = Field(description="Settings still needed before it can run")
    has_test: bool

    model_config = {"populate_by_name": True}


class ActionOut(BaseModel):
    addon: str
    method: str
    label: str
    on: str = Field(description="title, group, item, or library (the plugin's card)")
    kinds: list[str] | None = Field(
        None, description="The media kinds its titles must be (the add-on's applies_to); null: any"
    )
    needs_file: bool = Field(
        False, description="Only where there's a downloaded file (disabled elsewhere)"
    )


class ChoiceOut(BaseModel):
    id: str
    cells: dict[str, Any]
    tags: list[str] = []
    group: str = ""
    mark: str = Field("", description="Shown beside it (Downloaded)")


class ChoicesOut(BaseModel):
    columns: list[str]
    items: list[ChoiceOut]
    filters: list[str] = Field([], description="Tags offered as filters")
    groups: list[str] = Field([], description="The rows' groups, a filter of their own")
    intro: str = ""
    note: str = Field("", description="A count or summary (2 downloaded)")
    confirm: str = "Download"
    empty: str = "Nothing found"


class ChooseIn(BaseModel):
    item: str = Field(description="The title, group or item it's for")
    ids: list[str] = Field(default=[], max_length=200, description="The rows ticked")


class PluginUpdateOut(BaseModel):
    version: str
    url: str = Field(description="Its wheel, in the latest release")


class PluginOut(BaseModel):
    id: str
    name: str
    description: str
    version: str | None
    homepage: str | None
    api: int | None
    api_supported: bool
    permissions: list[PermissionOut]
    contributes: list[ContributionOut]
    source: str
    approved: bool
    enabled: bool
    running: bool
    paused_until: datetime | None = Field(
        None, description="Failing repeatedly: its jobs wait until then"
    )
    last_error: str | None = Field(None, description="Its last failed job's error")
    error: str | None
    settings: list[SettingsOut]
    actions: list[ActionOut]
    choosers: list[ActionOut] = Field(
        [], description="Buttons that open a list to choose from (its dialog)"
    )
    update: PluginUpdateOut | None = Field(
        None,
        description="A newer version in Fetchbox's latest release (the plugins Fetchbox "
        "releases carry: Subtitles, Comics); null: up to date, or not one of those",
    )


class PluginPatch(BaseModel):
    enabled: bool = Field(description="On (approves it) or off")


class SettingsIn(BaseModel):
    values: dict[str, Any]


class TestOut(BaseModel):
    ok: bool
    message: str


class ActionIn(BaseModel):
    item: str | None = Field(None, description="The title, group or item it's run for")


class PluginJobOut(BaseModel):
    job_id: str | None


def _mgr(request: Request) -> PluginManager:
    m: PluginManager = request.app.state.plugins
    return m


def _out(m: PluginManager, pid: str, files: list[dict[str, Any]] | None = None) -> PluginOut:
    if pid not in m.records and pid not in m.found:
        raise NotFoundError("plugin", pid)
    return PluginOut.model_validate({**m.describe(pid), "update": _update(m, pid, files or [])})


def _update(m: PluginManager, pid: str, files: list[dict[str, Any]]) -> dict[str, str] | None:
    """A newer wheel of this plugin among the latest release's files, if there is one."""
    from fetchbox.modules.system.updates import newer

    found = m.found.get(pid)
    if found is None or not found.dist or not found.version:
        return None
    prefix = found.dist.replace("-", "_").lower() + "-"
    best: dict[str, str] | None = None
    for f in files:
        name = str(f.get("name") or "")
        if not (name.lower().startswith(prefix) and name.endswith(".whl")):
            continue
        version = name[len(prefix) :].split("-", 1)[0]
        if newer(version, found.version) and (best is None or newer(version, best["version"])):
            best = {"version": version, "url": str(f["url"])}
    return best


async def _release_files(request: Request) -> list[dict[str, Any]]:
    """The latest Fetchbox release's files (the update check's, cached; none when it's off
    or can't be reached)."""
    try:
        cfg = request.app.state.config.current
        info = await request.app.state.updates.check(enabled=cfg.updates.check)
        return list(info.downloads or [])
    except Exception:
        return []


def _problem(exc: PluginError) -> ProblemError:
    return ProblemError(409, "Conflict", str(exc), slug="conflict")


class PanelOut(BaseModel):
    plugin: str
    addon: str
    method: str
    title: str
    status: str
    table: list[dict[str, Any]]
    actions: list[str] = Field(description="Labels of the add-on's actions to offer")
    error: str | None = Field(description="Why the panel couldn't be drawn")
    done: bool = Field(
        default=False,
        description="Nothing left to do for this title: the add-on's buttons aren't offered",
    )


class MediaKindOut(BaseModel):
    id: str
    name: str
    plural: str
    levels: list[str]
    plugin: str
    qualities: list[str] = Field(default=[], description="Its formats, best first")
    sized: bool = Field(
        default=False, description="The plugin declares file sizes for some of its formats"
    )
    sizes: dict[str, list[float | None]] = Field(
        default={},
        description="What the plugin declares: a format's [smallest, largest] size of one "
        "item, MB (largest null: no limit); Download rules may set the type's own",
    )


class HitOut(BaseModel):
    ref: str
    name: str
    year: int | None
    overview: str
    poster_url: str | None
    title_id: str | None = Field(None, description="Already in the library: its title")
    byline: str = Field("", description="Who made it (API 1.5): an author, a series' creators")
    facts: list[str] = Field([], description='Short facts about it (API 1.5): "Image", "72 issues"')


class PluginTitleIn(BaseModel):
    ref: str = Field(description="The kind's id for it, from search")
    monitor: Literal["all", "future", "none"] = "all"


class PluginTitleOut(BaseModel):
    id: str


class PluginItemOut(BaseModel):
    id: str = Field(description="The wanted item")
    ref: str
    number: float | None
    name: str | None
    released: date | None
    state: str
    monitored: bool
    quality: str | None = Field(None, description="Its file's quality, when it has one")
    overview: str | None = Field(None, description="What it's about, from its kind (API 1.5)")
    poster_url: str | None = Field(None, description="Its cover, from its kind (API 1.5)")


class TitleQualities(BaseModel):
    available: list[str] = Field(description="The kind's qualities, best first")
    qualities: list[str] = Field(description="The ones this title accepts, best first")
    cutoff: str = Field(description="Good enough: no upgrade is looked for past it")


class TitleQualitiesIn(BaseModel):
    qualities: list[str] = Field(min_length=1)
    cutoff: str


def _titles(request: Request) -> PluginTitles:
    t: PluginTitles = request.app.state.plugin_titles
    return t


class TranslationsOut(BaseModel):
    language: str
    rules: list[tuple[str, str]] = Field(
        description="[English, translated] pairs from running plugins; {name} is a value"
    )


@router.get("/translations", response_model=TranslationsOut, dependencies=_read)
async def plugin_translations(
    request: Request, language: str = Query("en", max_length=16)
) -> TranslationsOut:
    """Running plugins' words in ``language`` (their ``translations``), for the web page
    to show their settings, buttons and messages in it."""
    rules: list[tuple[str, str]] = []
    host = getattr(request.app.state, "plugin_host", None) or _mgr(request).host
    for got in host.loaded.values():
        words = (getattr(got.plugin, "translations", None) or {}).get(language) or {}
        rules += [(str(en), str(tr)) for en, tr in words.items() if en and tr]
    return TranslationsOut(language=language, rules=rules)


@router.get("/kinds", response_model=list[MediaKindOut], dependencies=_read)
async def media_kinds(request: Request) -> list[MediaKindOut]:
    """The media kinds running plugins add (none without one): Add page buttons, Library tabs."""
    out = []
    for kid, mk, got in _titles(request).running():
        d = kinds.get(kid)
        out.append(MediaKindOut(id=kid, name=d.label, plural=d.plural, levels=list(d.levels),
                           plugin=got.ctx.plugin_id,
                           qualities=list(mk.qualities.names),
                           sized=bool(declared := getattr(mk.qualities, "sizes", {})),
                           sizes={q: list(v) for q, v in declared.items()}))  # fmt: skip
    return out


@router.get(
    "/kinds/{kind}/search",
    response_model=list[HitOut],
    dependencies=_read,
    responses=pr(404, 502, 504),
)
async def search_kind(
    kind: str, request: Request, q: str = Query(..., min_length=1)
) -> list[HitOut]:
    t = _titles(request)
    hits = await t.search(kind, q)
    out = []
    for h in hits:
        mine = await t._existing(kind, h.ref)
        out.append(HitOut(ref=h.ref, name=h.name, year=h.year, overview=h.overview,
                          poster_url=h.poster_url, title_id=mine.id if mine else None,
                          byline=getattr(h, "byline", "") or "",
                          facts=list(getattr(h, "facts", None) or [])))  # fmt: skip
    return out


class SlideOut(BaseModel):
    url: str
    label: str = Field("", description='Which it is ("#61", "2004 edition")')


@router.get(
    "/kinds/{kind}/pictures", response_model=list[SlideOut], dependencies=_read,
    responses=pr(404),
)  # fmt: skip
async def kind_pictures(kind: str, request: Request, ref: str = Query(..., min_length=1)) -> Any:
    """A search result's pictures beyond its poster (other covers, its items' covers), for
    the Add dialog's slides; none when its plugin can't say (the poster alone)."""
    return await _titles(request).pictures(kind, ref)


@router.post(
    "/kinds/{kind}/titles", response_model=PluginTitleOut, status_code=201,
    dependencies=[Depends(require("media:write"))],
    responses={**pr(404, 409, 502, 504), **QUEUED_RESPONSE},
)  # fmt: skip
async def add_title(
    kind: str, body: PluginTitleIn, request: Request, who: CurrentPrincipal,
    background: bool = BACKGROUND, name: str | None = NAME,
) -> Any:  # fmt: skip
    if background:  # checked now, its source asked in the background (as every kind's)
        args = {"kind_id": kind, "ref": body.ref, "monitor": body.monitor}
        if body.monitor not in ("all", "future", "none"):
            raise ProblemError(422, "Validation Failed", "monitor is one of all, future, none")
        return queued(await request.app.state.adds.queue(
            "plugin", args, name=name or body.ref, actor=who.actor(),
            user=str(who.id) if who.type == "user" else None))  # fmt: skip
    title = await _titles(request).add(kind, body.ref, monitor=body.monitor, actor=who.actor())
    return PluginTitleOut(id=title.id)


@router.post(
    "/titles/{title_id}/refresh", response_model=PluginTitleOut,
    dependencies=[Depends(require("media:write"))],
    responses={**pr(404, 409, 502, 504), **QUEUED_RESPONSE},
)  # fmt: skip
async def refresh_title(
    title_id: str, request: Request, who: CurrentPrincipal, background: bool = BACKGROUND
) -> Any:
    if background:  # read again as a job (202), as every kind's refresh can be
        t = await request.app.state.media.get_title(title_id)
        return queued(await request.app.state.adds.queue(
            "plugin_refresh", {"title_id": title_id}, name=t.name, actor=who.actor(),
            user=str(who.id) if who.type == "user" else None))  # fmt: skip
    title = await _titles(request).refresh(title_id, actor=who.actor())
    return PluginTitleOut(id=title.id)


@router.get(
    "/titles/{title_id}/items",
    response_model=list[PluginItemOut],
    dependencies=[Depends(require("media:read"))],
)
async def title_items(title_id: str, request: Request) -> list[PluginItemOut]:
    return [PluginItemOut.model_validate(i) for i in await _titles(request).items(title_id)]


class MonitoredIn(BaseModel):
    monitored: bool = Field(description="Every item of the title wanted, or none")


class MonitoredOut(BaseModel):
    changed: int = Field(description="Items whose wanted flag changed")


@router.put(
    "/titles/{title_id}/monitored", response_model=MonitoredOut,
    dependencies=[Depends(require("media:write"))], responses=pr(404),
)  # fmt: skip
async def set_title_monitored(
    title_id: str, body: MonitoredIn, request: Request, who: CurrentPrincipal
) -> MonitoredOut:
    """All of a plugin kind's title's items wanted, or none (its issues' checkboxes at once),
    by the same rules as one item's."""
    from sqlalchemy import select

    from fetchbox.modules.media.models import WantedItem

    titles = request.app.state.plugin_titles
    await titles.media.get_title(title_id)  # 404 when there's no such title
    async with titles.db.sessionmaker() as s:
        rows = (
            await s.execute(
                select(WantedItem.id).where(
                    WantedItem.title_id == title_id, WantedItem.monitored.is_not(body.monitored)
                )
            )
        ).scalars()
        ids = list(rows)
    for wid in ids:
        await titles.media.update_wanted(
            wid, monitored=body.monitored, if_match=None, actor=who.actor()
        )
    return MonitoredOut(changed=len(ids))


class PluginSearchIn(BaseModel):
    item_ids: list[str] | None = Field(
        None, description="Wanted items to search for (missing or not); none: every missing one"
    )


class PluginSearchOut(BaseModel):
    searched: int = Field(description="Queries asked")
    results: int = Field(description="Releases the indexers gave")
    grabbed: int


@router.post(
    "/titles/{title_id}/search", response_model=PluginSearchOut,
    dependencies=[Depends(require("releases:write"))], responses=pr(404),
)  # fmt: skip
async def search_title(
    title_id: str, request: Request, who: CurrentPrincipal, body: PluginSearchIn | None = None
) -> PluginSearchOut:
    """Search now for a plugin kind's title's missing items (or the ones given), and grab
    the best releases."""
    pipeline = request.app.state.plugin_pipeline
    ids = body.item_ids if body else None
    return PluginSearchOut.model_validate(
        await pipeline.search(title_id, ids or None, actor=who.actor())
    )


async def _title_kind(request: Request, title_id: str) -> tuple[Any, Any]:
    title = await request.app.state.plugin_titles.media.get_title(title_id)
    kind, _got = _titles(request).kind(title.kind)
    return title, kind


@router.get(
    "/titles/{title_id}/qualities",
    response_model=TitleQualities,
    dependencies=[Depends(require("media:read"))],
    responses=pr(404),
)
async def title_qualities(title_id: str, request: Request) -> TitleQualities:
    title, kind = await _title_kind(request, title_id)
    chosen, cutoff = request.app.state.plugin_pipeline.qualities(title, kind)
    return TitleQualities(available=list(kind.qualities.names), qualities=chosen, cutoff=cutoff)


@router.put(
    "/titles/{title_id}/qualities",
    response_model=TitleQualities,
    dependencies=[Depends(require("media:write"))],
    responses=pr(404, 422),
)
async def set_title_qualities(
    title_id: str, body: TitleQualitiesIn, request: Request
) -> TitleQualities:
    """Which of the kind's qualities this title accepts (best first) and when it's good
    enough. A file below the cutoff is upgraded when a better release turns up."""
    title, kind = await _title_kind(request, title_id)
    names = list(kind.qualities.names)
    bad = [q for q in body.qualities if q not in names]
    if bad or body.cutoff not in body.qualities:
        raise ProblemError(
            422,
            "Validation Failed",
            slug="validation",
            errors=[
                FieldError(
                    field="body",
                    message=f"qualities are among {', '.join(names)}; the cutoff is one of them",
                )
            ],
        )
    ordered = [q for q in names if q in body.qualities]  # the kind's order: best first
    from fetchbox.modules.media.models import Title

    async with request.app.state.plugin_titles.db.sessionmaker() as s:
        row = await s.get(Title, title.id)
        row.meta = {**(row.meta or {}), "qualities": ordered, "cutoff": body.cutoff}
        await s.commit()
    return TitleQualities(available=names, qualities=ordered, cutoff=body.cutoff)


@router.get("/panels", response_model=list[PanelOut], dependencies=_read)
async def panels(
    request: Request,
    on: Literal["title", "group", "item"] = Query("title"),
    id: str = Query(..., description="The title's, group's or item's id"),
) -> list[PanelOut]:
    """The running add-ons' panels for a title page (none when no plugin has one)."""
    return [PanelOut.model_validate(p) for p in await _mgr(request).panels(on, id)]


@router.get("", response_model=list[PluginOut], dependencies=_read)
async def list_plugins(request: Request) -> list[PluginOut]:
    m, files = _mgr(request), await _release_files(request)
    return [PluginOut.model_validate({**p, "update": _update(m, p["id"], files)}) for p in m.all()]


@router.get("/{plugin_id}", response_model=PluginOut, dependencies=_read, responses=pr(404))
async def get_plugin(plugin_id: str, request: Request) -> PluginOut:
    return _out(_mgr(request), plugin_id, await _release_files(request))


@router.patch("/{plugin_id}", response_model=PluginOut, dependencies=_write, responses=pr(404, 409))
async def set_plugin(plugin_id: str, body: PluginPatch, request: Request) -> PluginOut:
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        await m.set_enabled(plugin_id, body.enabled)
    except PluginError as exc:
        raise _problem(exc) from None
    return _out(m, plugin_id)


@router.put(
    "/{plugin_id}/settings/{part}",
    response_model=PluginOut,
    dependencies=_write,
    responses=pr(404, 409, 422),
)
async def save_settings(plugin_id: str, part: str, body: SettingsIn, request: Request) -> PluginOut:
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        problems = await m.save_settings(plugin_id, part, body.values)
    except PluginError as exc:
        raise _problem(exc) from None
    if problems:
        raise ProblemError(
            422,
            "Validation Failed",
            slug="validation",
            errors=[
                FieldError(field=f"body.values.{p.split(':')[0]}", message=p) for p in problems
            ],
        )
    return _out(m, plugin_id)


@router.post(
    "/{plugin_id}/settings/{part}/test",
    response_model=TestOut,
    dependencies=_write,
    responses=pr(404, 409),
)
async def test_settings(plugin_id: str, part: str, body: SettingsIn, request: Request) -> TestOut:
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        ok, message = await m.test_settings(plugin_id, part, body.values)
    except PluginError as exc:
        raise _problem(exc) from None
    return TestOut(ok=ok, message=message)


@router.post(
    "/{plugin_id}/actions/{addon}/{method}",
    response_model=PluginJobOut,
    status_code=202,
    dependencies=_write,
    responses=pr(404, 409),
)
async def run_action(
    plugin_id: str, addon: str, method: str, body: ActionIn, request: Request
) -> PluginJobOut:
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        job = await m.host.run_action(plugin_id, addon, method, body.item)
    except LookupError as exc:
        raise ProblemError(
            409, "Conflict", f"{exc} (is the plugin running?)", slug="conflict"
        ) from None
    return PluginJobOut(job_id=job)


@router.get(
    "/{plugin_id}/choosers/{addon}/{method}",
    response_model=ChoicesOut,
    dependencies=_read,
    responses=pr(404, 409, 502),
)
async def chooser_choices(
    plugin_id: str, addon: str, method: str, request: Request, item: str
) -> ChoicesOut:
    """A chooser's list for an item: what its dialog shows."""
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        got = await m.host.choices(plugin_id, addon, method, item)
    except LookupError as exc:
        raise ProblemError(409, "Conflict", f"{exc} (is the plugin running?)",
                           slug="conflict") from None  # fmt: skip
    except TimeoutError:
        raise ProblemError(502, "Bad Gateway", "the plugin didn't answer in time",
                           slug="plugin-failed") from None  # fmt: skip
    except Exception as exc:  # the plugin's failure (a service down): said in the dialog
        raise ProblemError(502, "Bad Gateway", f"{type(exc).__name__}: {exc}",
                           slug="plugin-failed") from None  # fmt: skip
    items = [ChoiceOut(id=str(c.id), cells=dict(c.cells), tags=list(c.tags),
                       group=c.group, mark=c.mark) for c in got.items][:500]  # fmt: skip
    groups = list(dict.fromkeys(c.group for c in items if c.group))
    return ChoicesOut(columns=list(got.columns), items=items, filters=list(got.filters),
                      groups=groups, intro=got.intro, note=got.note, confirm=got.confirm,
                      empty=got.empty)  # fmt: skip


@router.post(
    "/{plugin_id}/choosers/{addon}/{method}",
    response_model=PluginJobOut,
    status_code=202,
    dependencies=_write,
    responses=pr(404, 409),
)
async def chooser_choose(
    plugin_id: str, addon: str, method: str, body: ChooseIn, request: Request
) -> PluginJobOut:
    """The ticked rows to the plugin, as a job (wait for it as for an action)."""
    m = _mgr(request)
    _out(m, plugin_id)
    try:
        job = await m.host.choose(plugin_id, addon, method, body.item, body.ids)
    except LookupError as exc:
        raise ProblemError(409, "Conflict", f"{exc} (is the plugin running?)",
                           slug="conflict") from None  # fmt: skip
    return PluginJobOut(job_id=job)


@router.post(
    "/install",
    response_model=PluginOut,
    status_code=201,
    dependencies=_write,
    responses=pr(409),  # (413 for a too large file: its name differs by Python version)
)
async def install(request: Request, file: UploadFile = File(...)) -> PluginOut:  # noqa: B008
    """Install a plugin from its wheel (.whl). It's approved and turned on; plugins run
    with Fetchbox's full access, so install only those from people you trust."""
    data = await file.read(MAX_WHEEL + 1)
    if len(data) > MAX_WHEEL:
        raise ProblemError(413, "Too Large", "a plugin wheel is at most 50 MB", slug="too-large")
    m = _mgr(request)
    try:
        pid = await m.install_wheel(data, file.filename or "plugin.whl")
    except PluginError as exc:
        raise _problem(exc) from None
    return _out(m, pid)


class InstallUrlIn(BaseModel):
    url: str = Field(description="The plugin's wheel (.whl) address")


@router.post(
    "/install-url", response_model=PluginOut, status_code=201, dependencies=_write,
    responses=pr(409),
)  # fmt: skip
async def install_url(body: InstallUrlIn, request: Request) -> PluginOut:
    """Install a plugin from its wheel's address (a release page's .whl link)."""
    m = _mgr(request)
    try:
        pid = await m.install_url(body.url)
    except PluginError as exc:
        raise _problem(exc) from None
    return _out(m, pid)


@router.post(
    "/{plugin_id}/update", response_model=PluginOut, dependencies=_write, responses=pr(404, 409)
)
async def update_plugin(plugin_id: str, request: Request) -> PluginOut:
    """Install the newer version from Fetchbox's latest release: it replaces this one,
    keeps its settings and stays on or off as it was."""
    m = _mgr(request)
    _out(m, plugin_id)
    found = _update(m, plugin_id, await _release_files(request))
    if found is None:
        raise ProblemError(409, "Conflict", "no newer version to install", slug="conflict")
    try:
        pid = await m.install_url(found["url"])
    except PluginError as exc:
        raise _problem(exc) from None
    return _out(m, pid)


@router.delete("/{plugin_id}", status_code=204, dependencies=_write, responses=pr(404))
async def remove(plugin_id: str, request: Request, keep_settings: bool = False) -> None:
    m = _mgr(request)
    _out(m, plugin_id)
    await m.remove(plugin_id, keep_settings=keep_settings)
