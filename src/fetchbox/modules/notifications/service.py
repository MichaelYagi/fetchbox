# ruff: noqa: RUF001, E501  (the Japanese wording: full-width punctuation, long lines)
"""Notifications: which events reach which target, and what the message says.

Routing lives here, not in the providers (spec): each target lists the events it wants;
an event turns into one short message (title, body, level) and is sent to every enabled
target that wants it, in the background, so a slow or broken webhook never holds up
imports or downloads. The last error is kept on the target and shown in Settings.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import structlog
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from fetchbox.core.concurrency import check_if_match
from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, FieldError, NotFoundError, ProblemError
from fetchbox.core.events import Actor, Event, EventBus, Subject
from fetchbox.core.ids import new_id
from fetchbox.core.providers import ProviderRegistry, TestResult
from fetchbox.core.secrets import (
    SecretBox,
    mask_settings,
    merge_update,
    open_settings,
    seal_settings,
)
from fetchbox.modules.notifications.models import NotificationTarget
from fetchbox.providers.notifiers import Level, Notification, NotifierError, NotifierProvider

log = structlog.get_logger(__name__)


def _health_level(status: str) -> Level:
    return "success" if status == "ok" else "warning" if status == "warning" else "error"


def _year(d: dict[str, Any]) -> str:
    return f" ({d['year']})" if d.get("year") else ""


def _downloaded(d: dict[str, Any]) -> tuple[str, str, Level]:
    """A movie or episode by its title; music by its album (or song) and artist."""
    al = d.get("album")
    if isinstance(al, dict) and al.get("name"):
        songs = al.get("songs") or []
        what = songs[0] if len(songs) == 1 else f"{al['name']}{_year(al)}"
        n = int(al.get("tracks") or 0)
        count = f"{n} track{'' if n == 1 else 's'}" if n else ""
        line = " · ".join(x for x in (count, d.get("quality")) if x)
        folder = str(d.get("path") or "").rsplit("/", 1)[0]
        return (f"Downloaded {what} by {d.get('name', '')}",
                "\n".join(x for x in (line, folder) if x), "success")  # fmt: skip
    return (f"Downloaded {d.get('name', '')}{_year(d)}",
            "\n".join(x for x in (d.get("path"), d.get("quality")) if x), "success")  # fmt: skip


# event -> (label for Settings, on by default, message maker)
Maker = Callable[[dict[str, Any]], tuple[str, str, Level]]
EVENTS: dict[str, tuple[str, bool, Maker]] = {
    "import.completed": ("Downloaded and added to the library", True, _downloaded),
    "file.upgraded": ("Upgraded to a better copy", True, lambda d: (
        f"Upgraded {d.get('name', '')}", d.get("path") or "", "success")),
    "download.failed": ("A download failed", True, lambda d: (
        f"Download failed: {d.get('name', '')}",
        (d.get("error") or "") + "\nFetchbox looks for another release.", "error")),
    "import.failed": ("A finished download couldn't be imported", True, lambda d: (
        f"Couldn't import {d.get('name', '')}", d.get("error") or "", "warning")),
    "storage.offline": ("A library folder is offline or unmounted", True, lambda d: (
        f"Library folder offline: {d.get('name', '')}",
        f"{d.get('path', '')}\n{d.get('message', '')}".strip(), "error")),
    "storage.low_space": ("A library folder is low on space", True, lambda d: (
        f"Low on space: {d.get('name', '')}", d.get("message") or "", "warning")),
    "search.refused": ("Found but not taken: good releases turned down by a setting", True,
        lambda d: (f"Found {d.get('what', '')} but took none", (d.get("text") or "")
                   + "\nOn its page: allow bigger files for it, or choose a release.",
                   "warning")),
    "release.grabbed": ("A release was grabbed (download starting)", False, lambda d: (
        f"Grabbed {d.get('name', '')}",
        " · ".join(x for x in (d.get("release_title"), d.get("quality"), d.get("indexer")) if x),
        "info")),
    "source.failed": ("An indexer is failing", False, lambda d: (
        f"Indexer failing: {d.get('name', '')}", d.get("error") or "", "warning")),
    "media_server.refresh_failed": ("A media server couldn't rescan", False, lambda d: (
        f"{d.get('name', '')} couldn't rescan", d.get("error") or "", "warning")),
    "system.health_changed": ("Fetchbox's health changed", False, lambda d: (
        f"Fetchbox health: {d.get('status', '')}", "Details under Settings > This computer",
        _health_level(d.get("status", "")))),
}  # fmt: skip
DEFAULT_EVENTS = [k for k, (_, on, _) in EVENTS.items() if on]


def _ja_downloaded(d: dict[str, Any]) -> tuple[str, str]:
    al = d.get("album")
    if isinstance(al, dict) and al.get("name"):
        songs = al.get("songs") or []
        what = songs[0] if len(songs) == 1 else f"{al['name']}{_year(al)}"
        n = int(al.get("tracks") or 0)
        line = " · ".join(x for x in (f"{n} トラック" if n else "", d.get("quality")) if x)
        folder = str(d.get("path") or "").rsplit("/", 1)[0]
        return f"{d.get('name', '')} の {what} をダウンロードしました", "\n".join(
            x for x in (line, folder) if x
        )
    return f"{d.get('name', '')}{_year(d)} をダウンロードしました", "\n".join(
        x for x in (d.get("path"), d.get("quality")) if x
    )


_HEALTH_JA = {"ok": "正常", "warning": "警告", "error": "エラー"}

# event -> (title, body) in Japanese, from the event's values (the same as EVENTS' English)
EVENTS_JA: dict[str, Callable[[dict[str, Any]], tuple[str, str]]] = {
    "import.completed": _ja_downloaded,
    "file.upgraded": lambda d: (f"{d.get('name', '')} をアップグレードしました", d.get("path") or ""),
    "download.failed": lambda d: (
        f"ダウンロードに失敗しました：{d.get('name', '')}",
        (d.get("error") or "") + "\nFetchbox が別のリリースを探します。",
    ),
    "import.failed": lambda d: (f"{d.get('name', '')} を取り込めませんでした", d.get("error") or ""),
    "storage.offline": lambda d: (
        f"ライブラリフォルダがオフラインです：{d.get('name', '')}",
        f"{d.get('path', '')}\n{d.get('message', '')}".strip(),
    ),
    "storage.low_space": lambda d: (
        f"空き容量が不足しています：{d.get('name', '')}", d.get("message") or ""
    ),
    "search.refused": lambda d: (
        f"{d.get('what', '')} が見つかりましたが、どれも取得しませんでした",
        (d.get("text") or "")
        + "\nそのページで、大きいファイルを許可するか、リリースを選んでください。",
    ),
    "release.grabbed": lambda d: (
        f"{d.get('name', '')} を取得しました",
        " · ".join(x for x in (d.get("release_title"), d.get("quality"), d.get("indexer")) if x),
    ),
    "source.failed": lambda d: (
        f"インデクサーが失敗しています：{d.get('name', '')}", d.get("error") or ""
    ),
    "media_server.refresh_failed": lambda d: (
        f"{d.get('name', '')} は再スキャンできませんでした", d.get("error") or ""
    ),
    "system.health_changed": lambda d: (
        f"Fetchbox の状態：{_HEALTH_JA.get(d.get('status', ''), d.get('status', ''))}",
        "詳しくは「設定 > このコンピューター」",
    ),
}  # fmt: skip
_BY_LANGUAGE = {"ja": EVENTS_JA}


def in_language(n: Notification, lang: str | None) -> Notification:
    """``n`` worded in ``lang`` from its event's values (as it is in English, or for an
    event, such as a plugin's, not worded in that language)."""
    maker = _BY_LANGUAGE.get(lang or "en", {}).get(n.event)
    if maker is None:
        return n
    title, body = maker(n.data or {})
    return n.model_copy(update={"title": title.strip(), "body": body.strip()})


def message(ev: Event) -> Notification | None:
    spec = EVENTS.get(ev.type)
    if spec is None:
        return None
    title, body, level = spec[2](ev.data)
    return Notification(
        event=ev.type, title=title.strip(), body=body.strip(), level=level,
        occurred_at=ev.occurred_at, data=ev.data,
    )  # fmt: skip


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


class NotificationsService:
    def __init__(
        self, db: Database, bus: EventBus, box: SecretBox, providers: ProviderRegistry
    ) -> None:
        self.db = db
        self.bus = bus
        self.box = box
        self.providers = providers
        self.provider_kwargs: dict[str, Any] = {}  # tests: a fake transport
        self.public_only: Callable[[], bool] = lambda: False  # Settings > Network
        # events plugins add (plugin messages): offered while a plugin is running
        self.extra_events: Callable[[], dict[str, str]] = dict
        self._tasks: set[asyncio.Task[None]] = set()

        @bus.on(*EVENTS)
        async def on_event(ev: Event) -> None:
            n = message(ev)
            if n is None:
                return
            for t in await self.all():
                if t.enabled and ev.type in (t.events or []):
                    task = asyncio.create_task(self._send(t, n), name=f"notify:{t.name}")
                    self._tasks.add(task)
                    task.add_done_callback(self._done)

    async def send(self, n: Notification) -> int:
        """Send a message (a plugin's) to the enabled targets that chose its event; how many
        it went to. Sent in the background, like event messages."""
        count = 0
        for t in await self.all():
            if t.enabled and n.event in (t.events or []):
                task = asyncio.create_task(self._send(t, n), name=f"notify:{t.name}")
                self._tasks.add(task)
                task.add_done_callback(self._done)
                count += 1
        return count

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("notify.task_failed", error=repr(task.exception()))

    async def stop(self) -> None:
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=10)

    async def _send(self, t: NotificationTarget, n: Notification) -> None:
        error: str | None = None
        n = in_language(n, t.language)
        try:
            await self._provider(t).send(n)
        except NotifierError as exc:
            error = exc.message
        except Exception as exc:  # never let a notifier break the event bus
            log.exception("notify.failed", target=t.name)
            error = f"{type(exc).__name__}: {exc}"
        if error:
            log.warning("notify.failed", target=t.name, event_type=n.event, error=error)
        await self._record(t.id, error)

    async def _record(self, target_id: str, error: str | None) -> None:
        """Keep a send's outcome on the target. It's bookkeeping, not an edit: written
        without bumping the version, so it never makes a save of the target fail (412)."""
        values: dict[str, Any] = {"last_error": error}
        if error is None:
            values["last_sent_at"] = utcnow()
        async with self.db.sessionmaker() as s:
            await s.execute(
                update(NotificationTarget)
                .where(NotificationTarget.id == target_id)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await s.commit()

    def _provider(self, row: NotificationTarget) -> NotifierProvider:
        cls = self.providers.get("notifier", row.kind)
        settings = open_settings(
            self.box, cls.Settings, row.settings, context=f"notification_target:{row.id}"
        )
        kwargs: dict[str, Any] = {"public_only": self.public_only(), **self.provider_kwargs}
        p = cls(settings, **kwargs)
        assert isinstance(p, NotifierProvider)
        return p

    async def mailer(self) -> NotifierProvider | None:
        """The mail server set up for email notifications (the first one that's on): other
        emails (invites) go through it too. None: email isn't set up."""
        for row in await self.all():
            if row.kind == "email" and row.enabled:
                return self._provider(row)
        return None

    # ---- targets ------------------------------------------------------------------------------

    def kinds(self) -> list[str]:
        return [c.kind for c in self.providers.of("notifier")]

    def view(self, row: NotificationTarget) -> dict[str, Any]:
        return mask_settings(self.providers.get("notifier", row.kind).Settings, row.settings)

    def event_kinds(self) -> list[tuple[str, str, bool]]:
        """(event, label, chosen by default): Fetchbox's, then plugins'."""
        core = [(k, v[0], v[1]) for k, v in EVENTS.items()]
        return core + [(k, label, False) for k, label in self.extra_events().items()]

    def _events(self, events: list[str] | None) -> list[str]:
        if events is None:
            return list(DEFAULT_EVENTS)
        known = [k for k, _, _ in self.event_kinds()]
        unknown = sorted(set(events) - set(known))
        if unknown:
            raise ProblemError(
                422, "Validation Failed", slug="validation",
                errors=[FieldError(field="body.events",
                                   message=f"unknown event(s) {', '.join(unknown)}")],
            )  # fmt: skip
        return [e for e in known if e in events]  # catalogue order

    async def all(self) -> list[NotificationTarget]:
        async with self.db.sessionmaker() as s:
            q = select(NotificationTarget).order_by(NotificationTarget.name)
            return list((await s.execute(q)).scalars())

    async def get(self, target_id: str) -> NotificationTarget:
        async with self.db.sessionmaker() as s:
            row = await s.get(NotificationTarget, target_id)
        if row is None:
            raise NotFoundError("notification target", target_id)
        return row

    async def create(self, data: dict[str, Any], *, actor: Actor) -> NotificationTarget:
        try:
            cls = self.providers.get("notifier", data["kind"])
        except LookupError:
            raise ProblemError(
                422, "Validation Failed", slug="validation",
                errors=[FieldError(field="body.kind",
                                   message=f"unknown kind; known: {', '.join(self.kinds())}")],
            ) from None  # fmt: skip
        try:
            model = cls.Settings.model_validate(data.get("settings") or {})
        except ValidationError as exc:
            raise _invalid(exc, "body.settings") from None
        row = NotificationTarget(
            id=new_id(),
            kind=data["kind"],
            name=data["name"],
            enabled=data.get("enabled", True),
            events=self._events(data.get("events")),
            language=None if data.get("language", "en") == "en" else data["language"],
        )
        row.settings = seal_settings(self.box, model, context=f"notification_target:{row.id}")
        async with self.db.sessionmaker() as s:
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                raise ConflictError(f"a notification target named {row.name!r} exists") from None
        await self.bus.emit(
            "notifications.target_added",
            subject=Subject(type="notification_target", id=row.id),
            actor=actor,
            name=row.name,
            kind=row.kind,
        )
        return row

    async def update(
        self, target_id: str, changes: dict[str, Any], *, if_match: str | None, actor: Actor
    ) -> NotificationTarget:
        async with self.db.sessionmaker() as s:
            row = await s.get(NotificationTarget, target_id)
            if row is None:
                raise NotFoundError("notification target", target_id)
            check_if_match(row, if_match)
            cls = self.providers.get("notifier", row.kind)
            if "settings" in changes:
                current = open_settings(
                    self.box, cls.Settings, row.settings, context=f"notification_target:{row.id}"
                ).model_dump(mode="python")
                current = {k: (v.get_secret_value() if hasattr(v, "get_secret_value") else v)
                           for k, v in current.items()}  # fmt: skip
                try:
                    model = cls.Settings.model_validate(
                        merge_update(cls.Settings, current, changes["settings"])
                    )
                except ValidationError as exc:
                    raise _invalid(exc, "body.settings") from None
                row.settings = seal_settings(
                    self.box, model, context=f"notification_target:{row.id}"
                )
            if "events" in changes:
                row.events = self._events(changes["events"])
            for key in ("name", "enabled"):
                if key in changes:
                    setattr(row, key, changes[key])
            if changes.get("language"):
                row.language = None if changes["language"] == "en" else changes["language"]
            try:
                await s.commit()
            except IntegrityError:
                raise ConflictError(f"a target named {changes.get('name')!r} exists") from None
        return row

    async def delete(self, target_id: str, *, if_match: str | None, actor: Actor) -> None:
        async with self.db.sessionmaker() as s:
            row = await s.get(NotificationTarget, target_id)
            if row is None:
                raise NotFoundError("notification target", target_id)
            check_if_match(row, if_match)
            await s.delete(row)
            await s.commit()

    async def test(self, target_id: str) -> TestResult:
        res = await self._provider(await self.get(target_id)).test()
        await self._record(target_id, None if res.ok else res.message)
        return res
