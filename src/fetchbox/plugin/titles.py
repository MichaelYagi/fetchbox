"""Titles of plugin media kinds (a comic series): found with the kind's search, added with
its title() as items (issues) that are wanted and downloaded like episodes.

Movies, TV and music keep their own code; this is the path for kinds plugins add.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import structlog
from sqlalchemy import select

from fetchbox.core import kinds
from fetchbox.core.errors import ConflictError, NotFoundError, ProblemError
from fetchbox.core.events import Actor
from fetchbox.modules.media.models import PluginItem, Title, WantedItem
from fetchbox.modules.profiles.models import QualityProfile
from fetchbox.modules.storage.models import Destination, StorageNode
from fetchbox.plugin.host import Loaded, PluginHost
from fetchbox_plugin import Hit, MediaKind, TitleDetails

log = structlog.get_logger(__name__)
REFRESH_ALL = "plugins.refresh_titles"  # the daily schedule (and job): new issues appear


def _groups(details: TitleDetails) -> list[dict[str, Any]]:
    """The middle level (volumes), kept with the title: a release of a whole one is its items."""
    return [{"ref": g.ref, "number": g.number, "name": g.name} for g in details.groups]


def _pictures(details: TitleDetails) -> list[dict[str, str]]:
    """Other pictures of it to choose from (Change picture): the kind's, then its items'
    covers (newest first), each once."""
    out: dict[str, str] = {}
    for p in details.pictures:
        if p.url and p.url != details.poster_url:
            out.setdefault(p.url, p.label)
    covered = [i for i in details.items if i.poster_url and i.poster_url != details.poster_url]
    covered.sort(key=lambda i: (i.released is None, i.released or date.min), reverse=True)
    for i in covered:
        label = " ".join(x for x in (f"#{i.number:g}" if i.number is not None else "",
                                     i.name or "") if x)  # fmt: skip
        out.setdefault(str(i.poster_url), label)
    return [{"url": u, "label": lb} for u, lb in list(out.items())[:MAX_PICTURES]]


def _made(details: TitleDetails) -> dict[str, Any]:
    """Who made it and facts about it (API 1.5), its other names (API 1.7); none from a
    kind that doesn't say."""
    return {"byline": getattr(details, "byline", "") or "",
            "facts": list(getattr(details, "facts", None) or []),
            "aliases": [str(a) for a in getattr(details, "aliases", None) or [] if a][:20],
            }  # fmt: skip


ITEM_TEXT = 2000  # an item's overview kept, at most
MAX_PICTURES = 40  # a title's other pictures kept
MAX_SLIDES = 20  # the Add dialog's other pictures, at most


def _item_label(i: Any) -> str:
    """An item's cover's label, as Change picture says it: "#4 Chapter Four"."""
    n = f"#{i.number:g}" if isinstance(i.number, (int, float)) else ""
    return " ".join(x for x in (n, i.name or "") if x)


LOOKUP_SECONDS = 30  # a kind's search or title() that takes longer is stopped
MONITOR = ("all", "future", "none")


class PluginTitles:
    def __init__(self, host: PluginHost, storage: Any) -> None:
        self.host = host
        self.storage = storage
        self.media = host.services.media
        self.db = self.media.db

    # ---- the kinds plugins add -------------------------------------------------------------

    async def refresh_all(self, *, actor: Actor) -> dict[str, Any]:
        """Daily: every running plugin kind's titles read again from their source, so new
        items (a newly announced issue) appear and are wanted as each title's monitor
        setting says. One that fails is logged and left for the next day."""
        running = {kid for kid, _k, _g in self.running()}
        if not running:
            return {"titles": 0, "refreshed": 0}
        async with self.db.sessionmaker() as s:
            ids = list((await s.execute(select(Title.id).where(Title.kind.in_(running)))).scalars())
        done = 0
        for tid in ids:
            try:
                await self.refresh(tid, actor=actor)
                done += 1
            except Exception as exc:
                log.warning("plugin.refresh_failed", title=tid, error=str(exc))
        return {"titles": len(ids), "refreshed": done}

    def running(self) -> list[tuple[str, MediaKind, Loaded]]:
        return [(kid, k, got) for got in self.host.loaded.values() for kid, k in got.kinds.items()]

    def kind(self, kind_id: str) -> tuple[MediaKind, Loaded]:
        for kid, k, got in self.running():
            if kid == kind_id:
                return k, got
        raise NotFoundError("media kind", kind_id)

    async def search(self, kind_id: str, text: str) -> list[Hit]:
        k, got = self.kind(kind_id)
        try:
            async with asyncio.timeout(LOOKUP_SECONDS):
                return list(await k.search(got.ctx, text))
        except TimeoutError:
            raise ProblemError(
                504, "Timeout", f"{k.name} didn't answer in {LOOKUP_SECONDS} s"
            ) from None
        except Exception as exc:  # the plugin's failure, said as it said it
            raise ProblemError(
                502, "Bad Gateway", f"{k.name}: {exc}", slug="plugin-failed"
            ) from None

    async def _summary(self, kind_id: str, ref: str) -> TitleDetails | None:
        """The kind's summary() (API 1.6): None when it has none, or it fails (then title())."""
        k, got = self.kind(kind_id)
        quick = getattr(k, "summary", None)
        if quick is None:
            return None
        try:
            async with asyncio.timeout(LOOKUP_SECONDS):
                found = await quick(got.ctx, ref)
        except Exception as exc:
            log.info("plugin.summary_failed", kind=kind_id, error=str(exc))
            return None
        return found if isinstance(found, TitleDetails) else None

    async def pictures(self, kind_id: str, ref: str) -> list[dict[str, str]]:
        """A title's pictures beyond its poster, before it's added (the Add dialog's
        slides): the kind's pictures() (API 1.8), else its summary()'s or title()'s
        pictures and items' covers; none when it fails (the poster alone is shown)."""
        k, got = self.kind(kind_id)
        found: list[Any] = []
        try:
            async with asyncio.timeout(LOOKUP_SECONDS):
                own = getattr(k, "pictures", None)
                quick = await own(got.ctx, ref) if own is not None else None
                if quick is not None:
                    found = list(quick)
                else:
                    d = await self._summary(kind_id, ref)
                    if d is None or not getattr(d, "pictures", None):
                        d = await k.title(got.ctx, ref)
                    found = list(getattr(d, "pictures", None) or [])
                    found += [SimpleNamespace(url=i.poster_url, label=_item_label(i))
                              for i in d.items if getattr(i, "poster_url", None)]  # fmt: skip
        except Exception as exc:
            log.info("plugin.pictures_failed", kind=kind_id, error=str(exc))
            return []
        out: list[dict[str, str]] = []
        for p in found:
            url = str(getattr(p, "url", "") or "")
            if url and url not in {o["url"] for o in out}:
                out.append({"url": url, "label": str(getattr(p, "label", "") or "")})
        return out[:MAX_SLIDES]

    async def _details(self, kind_id: str, ref: str) -> TitleDetails:
        k, got = self.kind(kind_id)
        try:
            async with asyncio.timeout(LOOKUP_SECONDS):
                return await k.title(got.ctx, ref)
        except TimeoutError:
            raise ProblemError(
                504, "Timeout", f"{k.name} didn't answer in {LOOKUP_SECONDS} s"
            ) from None
        except Exception as exc:
            raise ProblemError(
                502, "Bad Gateway", f"{k.name}: {exc}", slug="plugin-failed"
            ) from None

    # ---- adding and refreshing ---------------------------------------------------------------

    async def add(
        self,
        kind_id: str,
        ref: str,
        *,
        monitor: str = "all",
        actor: Actor,
        items_later: bool = False,
    ) -> Title:
        """The title and its items, wanted per ``monitor``. ``items_later``: from the kind's
        summary() when it has one (its page opens at once), marked ``items_pending`` in
        its details, for its items to be read next (refresh)."""
        if monitor not in MONITOR:
            raise ProblemError(
                422,
                "Validation Failed",
                f"monitor is one of {', '.join(MONITOR)}",
                slug="validation",
            )
        k, got = self.kind(kind_id)
        if await self._existing(kind_id, ref) is not None:
            raise ConflictError(f"{k.name}: that title is already in the library")
        details = await self._summary(kind_id, ref) if items_later else None
        pending = details is not None
        details = details or await self._details(kind_id, ref)
        await self.folder(kind_id)
        async with self.db.sessionmaker() as s:
            profile = await s.scalar(select(QualityProfile.id).limit(1))
            title = Title(
                kind=kind_id, name=details.name or ref, sort_name=(details.name or ref).lower(),
                year=details.year, profile_id=profile, monitor_mode=monitor,
                meta={"ref": ref, "plugin": got.ctx.plugin_id, "overview": details.overview,
                      "poster_url": details.poster_url, "extra": details.extra,
                      "groups": _groups(details), "pictures": _pictures(details),
                      **_made(details), "items_pending": pending},
            )  # fmt: skip
            s.add(title)
            await s.flush()
            await self._items(s, title, details, monitor)
            await s.commit()
            await s.refresh(title)
        await self.media._emit("title.added", title, actor)
        return title

    async def refresh(self, title_id: str, *, actor: Actor) -> Title:
        title = await self.media.get_title(title_id)
        ref = (title.meta or {}).get("ref")
        if not ref or kinds.find(title.kind) is None or kinds.get(title.kind).core:
            raise ConflictError("not a plugin media kind's title (or its plugin isn't running)")
        details = await self._details(title.kind, ref)
        async with self.db.sessionmaker() as s:
            row = await s.get(Title, title_id)
            assert row is not None
            row.name, row.year = details.name or row.name, details.year or row.year
            row.meta = {**(row.meta or {}), "overview": details.overview,
                        "poster_url": details.poster_url, "extra": details.extra,
                        "groups": _groups(details), "pictures": _pictures(details),
                        **_made(details), "items_pending": False}  # fmt: skip
            await self._items(s, row, details, row.monitor_mode)
            await s.commit()
            await s.refresh(row)
        await self.media._emit("title.updated", row, actor)
        return row

    async def _items(self, s: Any, title: Title, details: TitleDetails, monitor: str) -> None:
        have = {
            p.ref: p
            for p in (
                await s.execute(select(PluginItem).where(PluginItem.title_id == title.id))
            ).scalars()
        }
        today = date.today()
        for it in details.items:
            row = have.get(it.ref)
            if row is None:
                row = PluginItem(title_id=title.id, ref=it.ref)
                s.add(row)
                await s.flush()
                wanted = monitor == "all" or (
                    monitor == "future" and (it.released is None or it.released > today)
                )
                s.add(WantedItem(title_id=title.id, plugin_item_id=row.id, monitored=wanted))
            row.number, row.name, row.released, row.group_ref = (
                it.number,
                it.name,
                it.released,
                it.group,
            )
            row.overview = (it.overview or "").strip()[:ITEM_TEXT] or None
            row.poster_url = it.poster_url or None

    async def _existing(self, kind_id: str, ref: str) -> Title | None:
        async with self.db.sessionmaker() as s:
            for t in (await s.execute(select(Title).where(Title.kind == kind_id))).scalars():
                if (t.meta or {}).get("ref") == ref:
                    return t
        return None

    async def items(self, title_id: str) -> list[dict[str, Any]]:
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(PluginItem, WantedItem)
                    .join(WantedItem, WantedItem.plugin_item_id == PluginItem.id)
                    .where(PluginItem.title_id == title_id)
                )
            ).all()
        from fetchbox.modules.library.models import MediaFile, MediaFileItem

        async with self.db.sessionmaker() as s:
            files = {
                w: (q or {}).get("name")
                for w, q in (
                    await s.execute(
                        select(MediaFileItem.wanted_item_id, MediaFile.quality)
                        .join(MediaFile, MediaFile.id == MediaFileItem.media_file_id)
                        .where(MediaFileItem.wanted_item_id.in_([w.id for _p, w in rows]))
                    )
                ).all()
            }
        out = [
            {"id": w.id, "ref": p.ref, "number": p.number, "name": p.name, "released": p.released,
             "state": w.state, "monitored": w.monitored, "version": w.version,
             "quality": files.get(w.id), "overview": p.overview, "poster_url": p.poster_url}
            for p, w in rows
        ]  # fmt: skip
        out.sort(key=lambda x: (x["number"] is None, x["number"] or 0, x["released"] or date.min))
        return out

    # ---- the kind's library folder ------------------------------------------------------------

    async def folder(self, kind_id: str) -> Destination:
        """The kind's default library folder: made the first time (beside Movies, named after
        the kind), then whatever Settings says."""
        found = await self.storage.destinations(kind_id)
        if found:
            return found[0]  # type: ignore[no-any-return]
        k = kinds.get(kind_id)
        async with self.db.sessionmaker() as s:
            node = await s.scalar(select(StorageNode).where(StorageNode.kind == "local"))
            movies = await s.scalar(
                select(Destination).where(
                    Destination.media_kind == "movie", Destination.is_default.is_(True)
                )
            )
            base = Path(movies.path).parent if movies else Path(self.storage.downloads_root)
            taken = set((await s.execute(select(Destination.name))).scalars())
            name, n = k.plural, 1
            while name in taken:
                n += 1
                name = f"{k.plural} {n}"
            dest = Destination(node_id=node.id if node else None, name=name, media_kind=kind_id,
                               path=str(base / k.plural), is_default=True)  # fmt: skip
            s.add(dest)
            await s.commit()
            await s.refresh(dest)
        await asyncio.to_thread(Path(dest.path).mkdir, parents=True, exist_ok=True)
        return dest
