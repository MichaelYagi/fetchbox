"""Activity log: one human-readable audit line per meaningful event.

The writer subscribes to the bus and inserts entries in batches from a background task,
so publishing an event never waits on a database write. High-frequency events (progress
ticks, routine job lifecycle) are skipped; failures and every auth change are kept.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import JSON, Index, String, Text, delete
from sqlalchemy.orm import Mapped, mapped_column

from fetchbox.core.db import Base, Database, IdMixin, UTCDateTime, utcnow
from fetchbox.core.events import Event, EventBus, Subscription, matches

log = structlog.get_logger(__name__)

SKIP = (
    "*.progress",
    "job.queued",
    "job.started",
    "job.succeeded",
    "search.started",
    "download.started",
    "import.started",
    "file.renamed",  # per file; library.renamed is the one line for a rename
)
BATCH = 200
DEFAULT_RETENTION = timedelta(days=90)

FAILURE_ACTIONS = {"failed", "rejected", "offline", "low_space"}

# event type -> message template over event.data (missing keys render as "?")
MESSAGES: dict[str, str] = {
    "system.started": "Fetchbox {version} started",
    "system.stopping": "Fetchbox is shutting down",
    "system.health_changed": "Overall health is now {status}",
    "auth.key_created": "API key '{name}' ({prefix}) created",
    "auth.key_rotated": "API key '{name}' rotated (new prefix {prefix})",
    "auth.key_revoked": "API key '{name}' ({prefix}) revoked",
    "auth.key_deleted": "API key '{name}' ({prefix}) deleted",
    "auth.key_scopes_changed": "API key '{name}' scopes changed",
    "auth.password_changed": "Admin password changed for '{username}'",
    "auth.user_added": "User '{username}' added ({role})",
    "auth.user_deleted": "User '{username}' deleted",
    "requests.created": "{user} requested {name}",
    "requests.approved": "{user}'s request for {name} approved",
    "requests.removed": "{name} removed: its request's time was up",
    "job.failed": "Job {job_type} failed: {error}",
    "job.cancelled": "Job {job_type} cancelled",
    "profiles.profile_created": "Quality profile '{name}' created",
    "profiles.profile_updated": "Quality profile '{name}' updated",
    "profiles.profile_deleted": "Quality profile '{name}' deleted",
    "profiles.format_created": "Custom format '{name}' created",
    "profiles.format_updated": "Custom format '{name}' updated",
    "profiles.format_deleted": "Custom format '{name}' deleted",
    "system.config_changed": "Settings changed: {fields}",
    "system.data_reset": "All data deleted, settings kept ({downloads} downloads stopped, "
    "{files} media files deleted); backup {backup}",
    "title.added": "Added {name} ({year})",
    "title.updated": "Updated {name} ({year})",
    "album.wanted": "Wanted {album} by {name}",
    "title.refreshed": "Refreshed metadata for {name} ({year})",
    "title.removed": "Removed {name} ({year})",
    "wanted.updated": "Monitoring for {name} set to {monitored}",
    "source.added": "Indexer '{name}' added",
    "source.updated": "Indexer '{name}' updated",
    "source.removed": "Indexer '{name}' removed",
    "source.reordered": "Indexer priorities changed",
    "source.failed": "Indexer '{name}' failed: {error} (retrying after {disabled_until})",
    "source.recovered": "Indexer '{name}' is working again",
    "release.grabbed": "Grabbed {release_title} for {name} ({quality}, {reason})",
    "release.blocklisted": "Blocklisted {release_title}",
    "release.unblocklisted": "Removed {release_title} from the blocklist",
    "download.queued": "Queued download of {name}",
    "download.completed": "Downloaded {name}",
    "download.failed": "Download of {name} failed: {error}",
    "download.stalled": "Download of {name} stalled (no peers); back in the queue",
    "download.removed": "Removed download {name}",
    "download.paused": "Paused download {name}",
    "download.resumed": "Resumed download {name}",
    "download_client.updated": "Download client '{name}' updated",
    "import.completed": "Imported {name} ({year}) to {destination}: {path}",
    "import.failed": "Import of {name} needs attention: {error}",
    "file.upgraded": "Upgraded {name}: {path}",
    "file.deleted": "Deleted file {path}",
    "storage.offline": "Destination {name} is offline: {message}",
    "storage.online": "Destination {name} is online",
    "storage.low_space": "Destination {name} is low on space: {message}",
    "storage.destination_added": "Destination {name} added ({path})",
    "storage.destination_updated": "Destination {name} updated",
    "storage.destination_removed": "Destination {name} removed",
    "library.template_created": "Naming template '{name}' created",
    "library.template_updated": "Naming template '{name}' updated",
    "library.folder_changed": "Folder changed to {path} ({moved} files moved)",
    "wanted.unlocked": "Unlocked {name}: automatic search may grab it again",
    "wanted.redownload": "Redownloading {name}",
    "download.seeded": "Finished seeding {name} (ratio {ratio}, {hours} h): {action}d",
    "source.definition_added": "Indexer definition {name} added",
    "source.definition_removed": "Indexer definition {name} removed",
    "download_client.added": "Download client {name} added ({kind})",
    "download_client.removed": "Download client {name} removed",
    "search.completed": "Searched for {name}: {results} results, {accepted} acceptable",
    "recycle.failed": "Couldn't move the replaced {name} to the recycle folder ({error}); "
    "it's still in the library folder",
    "search.refused": "Found {what} but took none: {text}",
    "plugin.action_done": "{plugin}: {label}: {message}",
    "file.sidecar_added": "{plugin} added {name}",
    "file.sidecar_removed": "{plugin} removed {name}",
    "library.imported_existing": "Imported what was already there: {files} files, {count} titles",
    "library.missing_forgotten": "Forgot {count} files that were gone from disk",
    "library.naming_updated": "Naming changed ({kind})",
    "library.renamed": "Renamed {count} files to the new naming ({kind})",
    "media_server.added": "Media server {name} added ({kind})",
    "media_server.updated": "Media server {name} changed",
    "media_server.removed": "Media server {name} removed",
    "media_server.refreshed": "{name} told to rescan",
    "media_server.refresh_failed": "{name} couldn't be told to rescan: {error}",
    "notifications.target_added": "Notification {name} added ({kind})",
    "system.config_imported": "Settings imported",
    "system.restore_staged": "Backup restore ready: it happens at the next restart",
    "watchlist.added": "Added {name} ({year}) from {account}'s {source} watchlist",
    "watchlist.waiting": "{name} ({year}) on {account}'s {source} watchlist: waiting for approval",
    "watchlist.account_added": "Following {name}'s Plex watchlist",
    "watchlist.account_removed": "No longer following {name}'s Plex watchlist",
    "watchlist.trakt_added": "Following {name}'s Trakt watchlist",
    "watchlist.trakt_removed": "No longer following {name}'s Trakt watchlist",
}


class ActivityEntry(IdMixin, Base):
    __tablename__ = "activity"

    category: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str | None] = mapped_column(String(100), nullable=True)
    subject_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    __table_args__ = (
        Index("ix_activity_category", "category"),
        Index("ix_activity_subject", "subject_type", "subject_id"),
        Index("ix_activity_created_at", "created_at"),
    )


class _Default(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "?"


def entry_for(ev: Event) -> ActivityEntry | None:
    if matches(ev.type, SKIP):
        return None
    category, _, action = ev.type.partition(".")
    action = action or "event"
    template = MESSAGES.get(ev.type)
    # an event without its own text still reads as words, not a code
    fallback = f"{category.replace('_', ' ').capitalize()}: {action.replace('_', ' ')}"
    message = template.format_map(_Default(ev.data)) if template else fallback
    actor = ev.actor.name or ev.actor.type
    return ActivityEntry(
        id=ev.id,  # one entry per event; also makes writes idempotent
        category=category,
        action=action,
        actor=actor,
        subject_type=ev.subject.type if ev.subject else None,
        subject_id=ev.subject.id if ev.subject else None,
        outcome="failure" if action in FAILURE_ACTIONS else "success",
        message=message,
        data={**ev.data, "actor": ev.actor.model_dump(exclude_none=True)},
        created_at=ev.occurred_at,
    )


class ActivityWriter:
    def __init__(self, db: Database, bus: EventBus) -> None:
        self.db = db
        self.bus = bus
        self._sub: Subscription | None = None
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._in_hand: list[Event] = []  # taken off the queue, not yet written
        self.written = 0

    def start(self) -> None:
        self._sub = self.bus.subscribe("*")
        self._task = asyncio.create_task(self._run(), name="activity-writer")

    async def stop(self) -> None:
        """Flush everything queued or in hand, then stop. Never drops a taken event."""
        if self._task is not None:
            async with self._lock:  # never cancel in the middle of a write
                self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._sub is not None:
            while self._in_hand or not self._sub.queue.empty():
                self._in_hand.extend(self._drain())
                await self._write_in_hand()
            self._sub.close()
            self._sub = None

    async def settle(self) -> None:
        """Write everything emitted so far, now (after any write in progress)."""
        if self._sub is None:
            return
        async with self._lock:
            while self._in_hand or not self._sub.queue.empty():
                self._in_hand.extend(self._drain())
                await self._write_in_hand()

    def _drain(self) -> list[Event]:
        assert self._sub is not None
        out: list[Event] = []
        while not self._sub.queue.empty() and len(out) < BATCH:
            out.append(self._sub.queue.get_nowait())
        return out

    async def _run(self) -> None:
        assert self._sub is not None
        while True:
            self._in_hand.append(await self._sub.queue.get())
            self._in_hand.extend(self._drain())
            async with self._lock:
                await self._write_in_hand()

    async def _write_in_hand(self) -> None:
        batch, self._in_hand = self._in_hand, []
        await self._flush(batch)

    async def _flush(self, events: list[Event]) -> None:
        entries = [e for e in (entry_for(ev) for ev in events) if e is not None]
        if not entries:
            return
        try:
            async with self.db.sessionmaker() as s:
                for entry in entries:
                    await s.merge(entry)
                await s.commit()
            self.written += len(entries)
        except Exception:
            log.exception("activity_write_failed", count=len(entries))


async def prune(db: Database, older_than: timedelta = DEFAULT_RETENTION) -> int:
    async with db.sessionmaker() as s:
        res = await s.execute(
            delete(ActivityEntry).where(ActivityEntry.created_at < utcnow() - older_than)
        )
        await s.commit()
    return int(res.rowcount or 0)  # type: ignore[attr-defined]
