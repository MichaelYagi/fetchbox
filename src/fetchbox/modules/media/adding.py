"""Adding a title in the background, for every kind alike: a movie, a series, an artist, a
song or album, a plugin kind's title. Add checks what can be checked at once (a known
quality profile, not already in the library) and queues the rest: asking its source
(TMDB, MusicBrainz, ComicVine...) and adding it, as a job. Add follows the job for a few
seconds, so a quick answer still opens the title's page.

A source that's busy or down (HTTP 502, 503, 504; MusicBrainz not answering) is asked again
later, waiting longer each time, for a few hours; anything else it says (it doesn't know
the title) is final. What can't be added in the end is said in the bell of who added it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import structlog
from fastapi import Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from fetchbox.core.errors import ConflictError, ProblemError
from fetchbox.core.events import Actor
from fetchbox.core.jobs import JobContext, JobRunner

log = structlog.get_logger(__name__)

JOB = "titles.add"
ATTEMPTS = 12  # 10 s, 20 s, ... an hour between: about 3½ hours of trying
RETRYABLE = {502, 503, 504}  # its source busy or down (not: it doesn't know the title)
# what the bell says (fetchbox.core.lang words them)
FAILED = "{name} wasn't added: {why}"
NO_ANSWER = "{name} wasn't added: its source didn't answer for hours. Add it again later"

Notify = Callable[[list[str], str, str], Awaitable[None]]


class QueuedOut(BaseModel):
    job_id: str = Field(description="The job adding it (GET /jobs/{id}: its result says "
                        "added, and the title's id, or why not)")  # fmt: skip


# an add endpoint's ``?background=true``: checked, then added as a job (202)
BACKGROUND = Query(
    False,
    description="Check what can be checked, then add it in the background (202, the job's "
    "id): a busy source is asked again for hours",
)
NAME = Query(None, max_length=500, description="What to call it in the bell, if it can't "
             "be added in the background")  # fmt: skip
QUEUED_RESPONSE: dict[int | str, dict[str, Any]] = {
    202: {"model": QueuedOut, "description": "Queued (?background=true)"}
}


def queued(job_id: str) -> JSONResponse:
    return JSONResponse(status_code=202, content={"job_id": job_id})


def retryable(exc: BaseException) -> bool:
    from fetchbox.modules.media.music import MusicUnavailable

    if isinstance(exc, MusicUnavailable):
        return True
    return isinstance(exc, ProblemError) and exc.problem.status in RETRYABLE


class Adds:
    """The background adds: ``queue`` one, the job runs ``run``."""

    def __init__(self, jobs: JobRunner, media: Any, music: Any) -> None:
        self.jobs = jobs
        self.media = media
        self.music = music
        self.plugins: Any = None  # plugin kinds' titles (set when plugins are on)
        self.watchlist: Any = None  # a watchlist item approved (set at startup)
        self.notify: Notify | None = None  # a line in someone's bell (set at startup)

    def register(self) -> None:
        @self.jobs.handler(JOB, queue="net", max_attempts=ATTEMPTS)
        async def _run(ctx: JobContext) -> dict[str, Any]:
            return await self.run(ctx.payload, last=ctx.attempt >= ATTEMPTS)

    # ---- queueing ------------------------------------------------------------------------

    async def check(self, op: str, args: dict[str, Any]) -> None:
        """What's known at once: refused now (ProblemError), never queued."""
        if op in ("movie", "series", "artist", "release"):
            kind = {"artist": "music", "release": "music"}.get(op, op)
            await self.media._check_profile(args["profile_id"], kind)
        if op in ("movie", "series"):
            async with self.media.db.sessionmaker() as s:
                dup = await self.media._existing(s, op, args["tmdb_id"])
            if dup is not None:
                raise ConflictError(f"{dup.name} ({dup.year}) is already in the library: {dup.id}")
        elif op == "artist":
            for t in await self.music.artists():
                if t.mbid == args["mbid"]:
                    raise ConflictError(f"{t.name} is already in the library: {t.id}")
        elif op == "plugin":
            k, _ = self.plugins.kind(args["kind_id"])  # (no such kind running: 404)
            if await self.plugins._existing(args["kind_id"], args["ref"]) is not None:
                raise ConflictError(f"{k.name}: that title is already in the library")

    async def queue(
        self, op: str, args: dict[str, Any], *, name: str, actor: Actor, user: str | None
    ) -> str:
        """Checked (raises at once), then added in the background: the job's id. Added
        twice before it's done: the first one's."""
        await self.check(op, args)
        key = f"{JOB}:{op}:" + "|".join(
            str(args.get(k) or "").casefold()
            for k in ("tmdb_id", "mbid", "kind_id", "ref", "key", "title_id", "album_id", "item_id")
        )
        job = await self.jobs.enqueue(
            JOB, {"op": op, "args": args, "name": name, "actor": actor.model_dump(),
                  "user": user}, dedupe_key=key,
        )  # fmt: skip
        if job is None:
            found = await self.jobs.latest(key)
            return found.id if found else ""
        return job.id

    # ---- the job -------------------------------------------------------------------------

    async def run(self, payload: dict[str, Any], *, last: bool = False) -> dict[str, Any]:
        op, a = payload["op"], dict(payload.get("args") or {})
        name, user = str(payload.get("name") or ""), payload.get("user")
        actor = Actor(**(payload.get("actor") or {}))
        if op == "release":  # a song or album: found on MusicBrainz first (its own words)
            out: dict[str, Any] = await self.music.add_later(
                {**a, "actor": actor.model_dump(), "user": user}, last=last
            )
            return out
        later = a.pop("search_after", None)
        dest = a.pop("destination_id", None)

        async def folder() -> str | None:
            return str(dest) if dest else None

        common: dict[str, Any] = {"actor": actor}
        if op != "plugin":
            when = datetime.fromisoformat(later) if later else None
            common |= {"folder": folder, "title_folder": a.pop("title_folder", None),
                       "search_after": when}  # fmt: skip
        try:
            if op == "movie":
                t = await self.media.add_movie(a.pop("tmdb_id"), **a, **common)
            elif op == "series":
                only = a.pop("only", None)
                # (its page opens once it's in; its seasons and episodes load after)
                t = await self.media.add_series(a.pop("tmdb_id"), **a, **common,
                                                only=tuple(only) if only else None,
                                                episodes_later=True)  # fmt: skip
            elif op == "artist":
                # (their page opens once they're in; their albums load after)
                t = await self.music.add_artist(a.pop("mbid"), **a, **common,
                                                catalogue_later=True)  # fmt: skip
            elif op == "refresh":  # a title's details read again (its source asked)
                t = await self.media.refresh_title(a["title_id"], actor=actor)
            elif op == "plugin_refresh":
                t = await self.plugins.refresh(a["title_id"], actor=actor)
            elif op == "edition":  # an album's edition chosen: its track list fetched
                await self.music.choose_edition(a["album_id"], a["edition_mbid"])
                return {"added": True, "album_id": a["album_id"]}
            elif op == "watchlist":  # a watchlist item approved: added as approving it does
                item = await self.watchlist.approve(a["item_id"], actor=actor)
                if not item.get("title_id"):
                    return {"added": False, "why": str(item.get("reason") or "")}
                return {"added": True, "title_id": item["title_id"]}
            elif op == "plugin":
                t = await self.plugins.add(a["kind_id"], a["ref"], monitor=a.get("monitor", "all"),
                                           actor=actor, items_later=True)  # fmt: skip
                if (t.meta or {}).get("items_pending"):  # its page now; its items next
                    await self.queue("plugin_refresh", {"title_id": t.id}, name=name,
                                     actor=actor, user=user)  # fmt: skip
            else:
                raise ValueError(f"no such add: {op}")
        except Exception as exc:
            if retryable(exc):
                if last:
                    await self._tell(user, "add_failed", NO_ANSWER.format(name=name))
                raise  # asked again later (the job's retries)
            if not isinstance(exc, ProblemError):
                raise
            why = exc.problem.detail or exc.problem.title
            await self._tell(user, "add_failed", FAILED.format(name=name, why=why))
            return {"added": False, "why": why}
        return {"added": True, "title_id": t.id}

    async def _tell(self, user: Any, kind: str, text: str) -> None:
        if user and self.notify is not None:
            try:
                await self.notify([str(user)], kind, text)
            except Exception:
                log.warning("adds.notice_failed", kind=kind)
