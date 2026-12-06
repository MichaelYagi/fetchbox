"""Requests: friends and family ask, an admin decides, and what they asked for stays for
as long as they asked.

A request is made on Discover (or comes from the requester's Plex watchlist). It waits
for an admin (unless that person's requests are approved without asking), then is added
like Add adds: the same quality, seasons and start-searching choices. Its title then says
where it is (Searching, Downloading, In library), as everywhere else.

Keeping it (``keep``): until they've watched it (removed 7 days after; 90 days at most if
they never do), for some days, or for good (when they may, or an admin says so). The
clock starts when it's in the library. Three days before, they're told (and may ask to
keep it); then its files go to the library's recycle folder (emptied after the days set
in Settings) and the title leaves the library. Never removed for a request: a title that
was in the library before it, one someone else's request still keeps, one an admin kept,
or one someone watched in the last few days.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import func, select, update

from fetchbox.core.db import Database, utcnow
from fetchbox.core.errors import ConflictError, FieldError, NotFoundError, ProblemError
from fetchbox.core.events import Actor, EventBus, Subject
from fetchbox.core.ids import new_id
from fetchbox.core.jobs import JobRunner
from fetchbox.modules.auth.models import AppUser
from fetchbox.modules.media.models import Title, WantedItem
from fetchbox.modules.media_requests.models import MediaRequest, UserNotice

if TYPE_CHECKING:
    from fetchbox.modules.discovery.service import DiscoveryService
    from fetchbox.modules.integrations.service import IntegrationsService
    from fetchbox.modules.library.service import LibraryService
    from fetchbox.modules.media.music import MusicService
    from fetchbox.modules.media.service import MediaService
    from fetchbox.modules.profiles.service import ProfilesService
    from fetchbox.modules.system.config import ConfigService

log = structlog.get_logger(__name__)
ADD_JOB = "requests.add"  # an approved request's title, added in the background
ADD_ATTEMPTS = 12  # (its source busy: asked again, longer between, for hours)

TICK_JOB = "requests.tick"
EVERY = timedelta(minutes=15)
SYSTEM = Actor(type="system", id="requests", name="Requests")

KEEPS = ("watched", "days", "forever")
DAY_CHOICES = (30, 90)  # "For 30 days", "For 90 days"
AFTER_WATCHED = timedelta(days=7)  # removed this long after they've watched it
NEVER_WATCHED = timedelta(days=90)  # "until watched", never watched: at most this long
WARN_BEFORE = timedelta(days=3)  # "Leaving in 3 days"
RECENTLY = timedelta(days=3)  # watched by anyone this recently: not removed yet
OPEN = ("pending", "approved")
PAUSED = (
    "Requests are paused: there's no media server to watch on (the admin connects one "
    "under Settings > Connections)"
)  # still asking, or here (or on its way)


def _bad(field: str, message: str) -> ProblemError:
    return ProblemError(422, "Validation Failed", slug="validation",
                        errors=[FieldError(field=field, message=message)])  # fmt: skip


def _is_mbid(v: object) -> bool:
    import re

    return isinstance(v, str) and bool(
        re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", v)
    )


def _album_of(req: MediaRequest) -> str | None:
    """A music request for one album (or a song of it): the album's id; None: the artist."""
    got = (req.options or {}).get("album_mbid") if req.kind == "music" else None
    return str(got) if got else None


def _ask(options: dict[str, Any]) -> tuple[str | None, str | None]:
    song = options.get("song") or {}
    return options.get("album_mbid"), song.get("recording") if isinstance(song, dict) else None


def _same_ask(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The same thing asked for twice: the same artist (or title) and album and song."""
    return _ask(a) == _ask(b)


def _covers(other: MediaRequest, req: MediaRequest) -> bool:
    """Does ``other`` (another request for the same title) keep what ``req`` would remove?
    ``req`` for the whole title (a movie, a show, an artist): any other request keeps it
    (removing the title would take theirs too). ``req`` for one album: a request for the
    whole artist, or for that album."""
    if _album_of(req) is None:
        return True
    return _album_of(other) is None or _album_of(other) == _album_of(req)


def _who(user: AppUser) -> str:
    return user.display_name or user.username


class RequestsService:
    def __init__(
        self,
        db: Database,
        bus: EventBus,
        *,
        media: MediaService,
        music: MusicService,
        profiles: ProfilesService,
        config: ConfigService,
        library: LibraryService,
        integrations: IntegrationsService,
        discovery: DiscoveryService | None = None,
    ) -> None:
        self.db = db
        self.bus = bus
        self.media = media
        self.music = music
        self.profiles = profiles
        self.config = config
        self.library = library
        self.integrations = integrations
        self.discovery = discovery
        self.delivery: Any = None  # email and push, beside the bell (set at startup)
        self.jobs: Any = None  # approving one whose title must be added: in the background
        self.existing: Any = None  # the library's rescan (Restore finds the files again)
        self.storage: Any = None  # library folders (a request goes where they can see it)
        self.watchlist: Any = None  # Plex people (what libraries each sees)

    # ---- notifications (the bell) -------------------------------------------------------

    async def notify(
        self, user_ids: Iterable[str], kind: str, text: str, *, req: MediaRequest | None = None
    ) -> None:
        async with self.db.sessionmaker() as s:
            for uid in set(user_ids):
                s.add(UserNotice(
                    id=new_id(), user_id=uid, kind=kind, text=text,
                    request_id=req.id if req else None, title_id=req.title_id if req else None,
                    poster_url=req.poster_url if req else None, created_at=utcnow(),
                ))  # fmt: skip
            await s.commit()
        for uid in set(user_ids):
            await self.bus.emit("requests.notice", subject=Subject(type="user", id=uid),
                                kind=kind)  # fmt: skip
            if self.delivery is not None:
                async with self.db.sessionmaker() as s:
                    user = await s.get(AppUser, uid)
                if user is not None and user.enabled:
                    self.delivery.send(user, kind, text)

    async def _admins(self) -> list[str]:
        async with self.db.sessionmaker() as s:
            q = select(AppUser.id).where(AppUser.role == "admin", AppUser.enabled.is_(True))
            return list((await s.execute(q)).scalars())

    async def notices(self, user_id: str, limit: int = 50) -> list[UserNotice]:
        async with self.db.sessionmaker() as s:
            q = (
                select(UserNotice)
                .where(UserNotice.user_id == user_id)
                .order_by(UserNotice.id.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars())

    async def unread(self, user_id: str) -> int:
        async with self.db.sessionmaker() as s:
            q = (
                select(func.count())
                .select_from(UserNotice)
                .where(UserNotice.user_id == user_id, UserNotice.read_at.is_(None))
            )
            return int((await s.execute(q)).scalar_one())

    async def mark_read(self, user_id: str) -> None:
        async with self.db.sessionmaker() as s:
            await s.execute(
                update(UserNotice)
                .where(UserNotice.user_id == user_id, UserNotice.read_at.is_(None))
                .values(read_at=utcnow())
            )
            await s.commit()

    # ---- reading ------------------------------------------------------------------------

    async def get(self, request_id: str) -> MediaRequest:
        async with self.db.sessionmaker() as s:
            req = await s.get(MediaRequest, request_id)
        if req is None:
            raise NotFoundError("request", request_id)
        return req

    async def _mine(self, request_id: str, user_id: str) -> MediaRequest:
        req = await self.get(request_id)
        if req.user_id != user_id:  # someone else's: as if it weren't there
            raise NotFoundError("request", request_id)
        return req

    async def find(
        self, *, user_id: str | None = None, states: list[str] | None = None,
        title_id: str | None = None,
    ) -> list[tuple[MediaRequest, AppUser]]:  # fmt: skip
        """Requests, newest first, with whose they are."""
        async with self.db.sessionmaker() as s:
            q = (
                select(MediaRequest, AppUser)
                .join(AppUser, AppUser.id == MediaRequest.user_id)
                .order_by(MediaRequest.id.desc())
            )
            if user_id:
                q = q.where(MediaRequest.user_id == user_id)
            if states:
                q = q.where(MediaRequest.state.in_(states))
            if title_id:
                q = q.where(MediaRequest.title_id == title_id)
            return [(r, u) for r, u in (await s.execute(q)).all()]

    async def summary(self) -> dict[str, int]:
        """For the admin's top bar: requesters there are, and requests waiting."""
        async with self.db.sessionmaker() as s:
            people = (
                await s.execute(
                    select(func.count()).select_from(AppUser).where(AppUser.role == "requester")
                )
            ).scalar_one()
            waiting = (
                await s.execute(
                    select(func.count())
                    .select_from(MediaRequest)
                    .where(MediaRequest.state == "pending")
                )
            ).scalar_one()
        return {"requesters": int(people), "pending": int(waiting)}

    async def _title(self, kind: str, tmdb_id: int | None, mbid: str | None) -> Title | None:
        async with self.db.sessionmaker() as s:
            q = select(Title).where(Title.kind == kind)
            q = (
                q.where(Title.mbid == mbid)
                if kind == "music"
                else q.where(Title.tmdb_id == tmdb_id)
            )
            return (await s.execute(q)).scalars().first()

    async def _in_server(self, kind: str, tmdb_id: int | None) -> str | None:
        """The media server's app name ("Plex") when it has this movie or show."""
        if kind not in ("movie", "series") or tmdb_id is None:
            return None
        try:
            app, ids = await self.integrations.have(kind)
        except Exception:
            return None
        return app if f"tmdb://{tmdb_id}" in ids else None

    async def _complete(self, title_id: str) -> bool:
        """Everything wanted of it is here (In library)."""
        async with self.db.sessionmaker() as s:
            rows = (
                await s.execute(
                    select(WantedItem.state, WantedItem.monitored).where(
                        WantedItem.title_id == title_id
                    )
                )
            ).all()
        wanted = [st for st, mon in rows if mon]
        got = [st for st, _ in rows if st == "acquired"]
        return bool(got) and all(st == "acquired" for st in wanted)

    # ---- asking -------------------------------------------------------------------------

    async def create(
        self, user: AppUser, data: dict[str, Any], *, background: bool = False
    ) -> MediaRequest:
        """A request from a requester (or their watchlist). Refused when what they ask for
        is already there to watch; joined to the title when it's on its way already."""
        kind = data["kind"]
        if not (await self.integrations.media_server())[0]:
            raise ConflictError(PAUSED)
        if user.kinds is not None and kind not in user.kinds:
            raise ConflictError("You can't request this kind of media")
        tmdb_id, mbid = data.get("tmdb_id"), data.get("mbid")
        if kind == "music" and not mbid:
            raise _bad("body.mbid", "an artist's MusicBrainz id")
        if kind != "music" and not tmdb_id:
            raise _bad("body.tmdb_id", "a TMDB id")
        keep = data.get("keep") or "watched"
        days = data.get("keep_days")
        if keep not in KEEPS:
            raise _bad("body.keep", "watched, days or forever")
        if keep == "days" and days not in DAY_CHOICES:
            raise _bad("body.keep_days", f"one of {', '.join(map(str, DAY_CHOICES))}")
        if keep == "watched" and not self.can_watch(user, kind):
            raise ConflictError("“Until you've watched it” isn't one of your choices: pick "
                                "a number of days")  # fmt: skip
        if keep == "forever" and not user.keep_forever:
            raise ConflictError("Keeping it for good isn't one of your choices: ask the admin")
        options = {k: v for k, v in (data.get("options") or {}).items() if v is not None}
        album = options.get("album_mbid") if kind == "music" else None
        if album is not None and not _is_mbid(album):
            raise _bad("body.options.album_mbid", "an album's MusicBrainz id")
        song = options.get("song") if album else None
        if song is not None and not (
            isinstance(song, dict)
            and _is_mbid(song.get("recording"))
            and str(song.get("title") or "").strip()
        ):
            raise _bad("body.options.song", "a song: its recording id and title")  # fmt: skip
        async with self.db.sessionmaker() as s:
            dups = list(
                (
                    await s.execute(
                        select(MediaRequest).where(
                            MediaRequest.user_id == user.id, MediaRequest.kind == kind,
                            MediaRequest.state.in_(OPEN),
                            (MediaRequest.mbid == mbid) if kind == "music"
                            else (MediaRequest.tmdb_id == tmdb_id),
                        )
                    )
                ).scalars()
            )  # fmt: skip
        if any(_same_ask(d.options or {}, options) for d in dups):
            raise ConflictError("You've already requested this")
        title = await self._title(kind, tmdb_id, mbid)
        if album is not None:  # a song or an album: is that one here?
            have = await self.music.have(mbid or "", album, (song or {}).get("recording"),
                                         (song or {}).get("title"))  # fmt: skip
            if have in ("album", "song"):
                raise ConflictError(f"{data.get('name') or 'It'} is already in the library")
        elif title is not None and await self._complete(title.id):
            raise ConflictError(f"{title.name} is already in the library")
        if title is None and (app := await self._in_server(kind, tmdb_id)):
            raise ConflictError(f"{data.get('name') or 'This'} is already in {app}")
        req = MediaRequest(
            id=new_id(), user_id=user.id, kind=kind, tmdb_id=tmdb_id, mbid=mbid,
            name=str(data.get("name") or "")[:500] or "?", year=data.get("year"),
            poster_url=data.get("poster_url"), overview=data.get("overview"),
            options=options,
            note=(data.get("note") or "").strip()[:1000] or None,
            source=data.get("source") or "discover", keep=keep,
            keep_days=days if keep == "days" else None, state="pending", created_at=utcnow(),
        )  # fmt: skip
        async with self.db.sessionmaker() as s:
            s.add(req)
            await s.commit()
            await s.refresh(req)
        await self.bus.emit("requests.created", subject=Subject(type="request", id=req.id),
                            actor=Actor(type="user", id=user.id, name=user.username),
                            name=req.name, user=_who(user))  # fmt: skip
        if title is not None:  # already on its way (someone's request, or the admin's)
            return await self._approve(req, {}, SYSTEM, title=title, user=user)
        if user.auto_approve:
            return await self._approve(req, {}, SYSTEM, user=user, background=background)
        await self.notify(await self._admins(), "new_request",
                          f"{_who(user)} requested {req.name}", req=req)  # fmt: skip
        return req

    @staticmethod
    def can_watch(user: AppUser, kind: str) -> bool:
        """ "Keep until watched" works for them: they're linked to their media-server user
        (whose watching Fetchbox reads), and it's something to watch (not music)."""
        return bool(user.media_kind and user.media_user_id) and kind != "music"

    async def from_watchlist(
        self, user_id: str, kind: str, tmdb_id: int, name: str, year: int | None
    ) -> MediaRequest:
        """Something new on a requester's Plex watchlist: their request (as asked on
        Discover, kept until watched). Already there: they're told, and it raises."""
        user = await self._user(user_id)
        if not user.enabled:
            raise ConflictError("switched off")
        poster = overview = None
        if self.discovery is not None:
            try:
                d = await (self.discovery.movie(tmdb_id) if kind == "movie"
                           else self.discovery.series(tmdb_id))  # fmt: skip
                poster, overview = d.poster_url, d.overview
            except Exception:
                pass
        try:
            keep = "watched" if self.can_watch(user, kind) else "days"
            return await self.create(user, {
                "kind": kind, "tmdb_id": tmdb_id, "name": name, "year": year,
                "poster_url": poster, "overview": overview, "source": "watchlist",
                "keep": keep, "keep_days": DAY_CHOICES[0] if keep == "days" else None,
            })  # fmt: skip
        except ConflictError as exc:
            detail = exc.problem.detail or ""
            if "is already in" in detail:  # "… is already in Plex": say so, once
                where = detail[detail.index("is already in") :]
                await self.notify([user.id], "have_it", f"{name} from your watchlist {where}")
            raise

    async def cancel(self, request_id: str, user_id: str) -> MediaRequest:
        req = await self._mine(request_id, user_id)
        if req.state != "pending":
            raise ConflictError("Only a request that's still waiting can be cancelled")
        return await self._end(req, "cancelled")

    async def ask_keep(self, request_id: str, user_id: str) -> MediaRequest:
        """Ask the admin to keep it for good (or longer)."""
        req = await self._mine(request_id, user_id)
        if req.state != "approved":
            raise ConflictError("Only something in the library can be kept")
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.keep_asked = True
            await s.commit()
            await s.refresh(row)
        user = await self._user(req.user_id)
        await self.notify(await self._admins(), "keep_asked",
                          f"{_who(user)} asks to keep {req.name}", req=row)  # fmt: skip
        return row

    async def done(self, request_id: str, user_id: str) -> MediaRequest:
        """They're done with it: removed now (as when its time is up)."""
        req = await self._mine(request_id, user_id)
        if req.state != "approved":
            raise ConflictError("Only something in the library can be removed")
        return await self._expire(req, early=True)

    # ---- deciding (admins) --------------------------------------------------------------

    async def approve(
        self, request_id: str, changes: dict[str, Any], actor: Actor, *, background: bool = False
    ) -> MediaRequest:
        """Approve as asked, or with changes (another quality, seasons, keep)."""
        req = await self.get(request_id)
        if req.state not in ("pending", "declined"):
            raise ConflictError(f"This request is {req.state}")
        return await self._approve(req, changes, actor, background=background)

    async def _user(self, user_id: str) -> AppUser:
        async with self.db.sessionmaker() as s:
            user = await s.get(AppUser, user_id)
        if user is None:
            raise NotFoundError("user", user_id)
        return user

    def register(self, jobs: JobRunner) -> None:
        self.jobs = jobs

        @jobs.handler(ADD_JOB, queue="net", max_attempts=ADD_ATTEMPTS)
        async def _add(ctx: Any) -> dict[str, Any]:
            return await self.add_approved(ctx.payload, last=ctx.attempt >= ADD_ATTEMPTS)

    async def _approve(
        self, req: MediaRequest, changes: dict[str, Any], actor: Actor,
        *, title: Title | None = None, user: AppUser | None = None, background: bool = False,
    ) -> MediaRequest:  # fmt: skip
        options = {**req.options, **{k: v for k, v in (changes.get("options") or {}).items()
                                    if v is not None}}  # fmt: skip
        keep = changes.get("keep") or req.keep
        days = changes.get("keep_days") if "keep_days" in changes else req.keep_days
        if (
            background
            and self.jobs is not None
            and title is None
            and (_album_of(req) or await self._title(req.kind, req.tmdb_id, req.mbid) is None)
        ):
            # its title is to be added (asking TMDB, MusicBrainz): approved now, added by a
            # job; no one waits on its source (the request says "approved · adding")
            async with self.db.sessionmaker() as s:
                row = await s.get(MediaRequest, req.id)
                assert row is not None
                row.state, row.title_id = "approved", None
                row.options, row.keep = options, keep
                row.keep_days = days if keep == "days" else None
                row.decided_at, row.decided_by, row.reason = utcnow(), actor.name, None
                await s.commit()
            await self.jobs.enqueue(ADD_JOB, {"request_id": req.id, "changes": changes,
                                              "actor": actor.model_dump()},
                                    dedupe_key=f"{ADD_JOB}:{req.id}")  # fmt: skip
            return await self.get(req.id)
        owned_before = title is not None
        if _album_of(req):
            title, owned_before = await self._want_album(req, options, actor)
        else:
            if title is None:
                title = await self._title(req.kind, req.tmdb_id, req.mbid)
                owned_before = title is not None
            if title is None:
                title = await self._add(req, options, actor)
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.state, row.title_id, row.owned_before = "approved", title.id, owned_before
            row.options, row.keep = options, keep
            row.keep_days = days if keep == "days" else None
            row.decided_at, row.decided_by = utcnow(), actor.name
            row.reason = None
            await s.commit()
            await s.refresh(row)
        user = user or await self._user(row.user_id)
        await self.bus.emit("requests.approved", subject=Subject(type="request", id=row.id),
                            actor=actor, name=row.name, user=_who(user),
                            title_id=title.id)  # fmt: skip
        if actor is not SYSTEM or not owned_before:
            await self.notify([row.user_id], "approved", f"{row.name} was approved", req=row)
        await self._check_available(row)
        return await self.get(row.id)

    async def add_approved(self, payload: dict[str, Any], *, last: bool = False) -> dict[str, Any]:
        """The job: an approved request's title added (its source asked), then the request
        goes on as approving it always did. Its source busy or down: asked again later; it
        refusing (or never answering): the request is pending again, why said to admins."""
        from fetchbox.modules.media.adding import FAILED, NO_ANSWER, retryable

        req = await self.get(payload["request_id"])
        if req.state != "approved" or req.title_id is not None:
            return {"added": False, "why": "no longer waiting"}  # (declined, cancelled meanwhile)
        actor = Actor(**(payload.get("actor") or {}))
        try:
            await self._approve(req, payload.get("changes") or {}, actor)
            return {"added": True, "title_id": (await self.get(req.id)).title_id}
        except Exception as exc:
            if retryable(exc) and not last:
                raise  # asked again later (the job's retries)
            if not retryable(exc) and not isinstance(exc, ProblemError):
                raise
            why = (exc.problem.detail or exc.problem.title) if isinstance(exc, ProblemError) \
                else ""  # fmt: skip
            text = NO_ANSWER.format(name=req.name) if retryable(exc) else \
                FAILED.format(name=req.name, why=why)  # fmt: skip
            async with self.db.sessionmaker() as s:
                row = await s.get(MediaRequest, req.id)
                if row is not None and row.state == "approved" and row.title_id is None:
                    row.state, row.decided_at, row.decided_by = "pending", None, None
                    row.reason = why or None
                    await s.commit()
            await self.notify(await self._admins(), "add_failed", text, req=req)
            return {"added": False, "why": why}

    async def _want_album(
        self, req: MediaRequest, options: dict[str, Any], actor: Actor
    ) -> tuple[Title, bool]:
        """A song or an album asked for: that, and nothing else of the artist's (as Add's).
        Owned before: that album (or song) was here already."""
        from fetchbox.modules.releases.rules import default_profile_id

        album = _album_of(req) or ""
        song = options.get("song")
        here = await self.music.have(req.mbid or "", album, (song or {}).get("recording"),
                                     (song or {}).get("title"))  # fmt: skip
        cfg = self.config.current
        profile_id = options.get("profile_id") or await default_profile_id(
            self.profiles, cfg.rules, "music"
        )
        if profile_id is None:
            raise ProblemError(422, "Validation Failed", "no quality profile for music")
        later = (
            None
            if cfg.rules.music.search_on_add
            else utcnow() + timedelta(hours=cfg.search.missing_every_hours)
        )
        dest = await self._where(req, "music")

        async def folder() -> str | None:
            return dest

        if here in ("album", "song"):
            title = await self._title("music", None, req.mbid)
            assert title is not None
            return title, True
        title, _ = await self.music.want(
            req.mbid or "", album, song=song, profile_id=profile_id, actor=actor,
            search_after=later, folder=folder if dest else None,
        )  # fmt: skip
        return title, False

    async def _add(self, req: MediaRequest, options: dict[str, Any], actor: Actor) -> Title:
        """Add it as Add would, with the Download rules filling in what wasn't chosen."""
        from fetchbox.modules.releases.rules import default_profile_id

        cfg = self.config.current
        kind = req.kind
        profile_id = options.get("profile_id") or await default_profile_id(
            self.profiles, cfg.rules, kind
        )
        if profile_id is None:
            raise ProblemError(422, "Validation Failed", f"no quality profile for {kind}")
        rules = cfg.rules.of(kind)
        later = (
            None
            if rules.search_on_add
            else utcnow() + timedelta(hours=cfg.search.missing_every_hours)
        )
        tmdb_id, mbid = req.tmdb_id or 0, req.mbid or ""  # (create() made sure of them)
        dest = await self._where(req, kind)

        async def folder() -> str | None:
            return dest

        where = folder if dest else None
        try:
            if kind == "series":
                return await self.media.add_series(
                    tmdb_id, profile_id=profile_id, actor=actor, search_after=later,
                    monitor_mode=options.get("monitor_mode") or rules.series_mode, folder=where,
                )  # fmt: skip
            if kind == "music":
                return await self.music.add_artist(
                    mbid, profile_id=profile_id, actor=actor, search_after=later,
                    monitor_mode=options.get("artist_mode") or "all",
                    album_kinds=list(options.get("album_kinds") or rules.album_kinds),
                    folder=where,
                )  # fmt: skip
            return await self.media.add_movie(
                tmdb_id, profile_id=profile_id, monitored=True, actor=actor,
                search_after=later, folder=where,
                minimum_availability=options.get("minimum_availability")
                or rules.minimum_availability,
            )  # fmt: skip
        except ConflictError:  # added meanwhile
            found = await self._title(kind, req.tmdb_id, req.mbid)
            if found is None:
                raise
            return found

    async def visible(self, user: AppUser) -> set[str] | None:
        """The media-server libraries a requester sees (None: all, or it can't say)."""
        if not user.media_kind or not user.media_user_id:
            return None
        try:
            if user.media_kind == "plex":
                if self.watchlist is None:
                    return None
                got: set[str] | None = await self.watchlist.libraries_for(user.id)
                return got
            seen: set[str] | None = await self.integrations.user_libraries(
                user.media_kind, user.media_user_id
            )
            return seen
        except Exception as exc:
            log.info("requests.visible_failed", user=user.username, error=str(exc))
            return None

    async def _where(self, req: MediaRequest, kind: str) -> str | None:
        """The library folder (destination id) for a request: the default for its kind,
        unless the requester can't see that one in the media server and another folder
        of its kind is in a library they can. None: the default (Settings decides)."""
        if self.storage is None:
            return None
        user = await self._user(req.user_id)
        seen = await self.visible(user)
        if seen is None:
            return None
        folders = await self.storage.destinations(kind)
        if not folders:
            return None
        libs = await self.integrations.folder_libraries(
            user.media_kind or "", [d.path for d in folders]
        )
        for d in folders:  # (the default first)
            if libs.get(d.path) in seen:
                return None if d is folders[0] else str(d.id)
        server = (user.media_kind or "the server").capitalize()
        await self.notify(await self._admins(), "not_visible",
                          f"{_who(user)} can't see the library {req.name} goes to "
                          f"({folders[0].name}): share it with them in {server}",
                          req=req)  # fmt: skip
        return None

    async def decline(self, request_id: str, reason: str | None, actor: Actor) -> MediaRequest:
        req = await self.get(request_id)
        if req.state != "pending":
            raise ConflictError(f"This request is {req.state}")
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.state, row.reason = "declined", (reason or "").strip()[:1000] or None
            row.decided_at, row.decided_by = utcnow(), actor.name
            await s.commit()
            await s.refresh(row)
        why = f": {row.reason}" if row.reason else ""
        await self.notify([row.user_id], "declined", f"{row.name} was declined{why}", req=row)
        return row

    async def keep(
        self, request_id: str, action: str, days: int | None, actor: Actor
    ) -> MediaRequest:
        """An admin's say on how long: forever (every request for the title), extend or
        shorten by days, or remove now."""
        req = await self.get(request_id)
        if req.state != "approved":
            raise ConflictError(f"This request is {req.state}")
        if action == "remove":
            return await self._expire(req, early=True, actor=actor, by_admin=True)
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            if action == "forever":
                await s.execute(
                    update(MediaRequest)
                    .where(MediaRequest.title_id == row.title_id, MediaRequest.state == "approved")
                    .values(keep="forever", keep_days=None, expires_at=None, warned_at=None,
                            keep_asked=False)
                )  # fmt: skip
            elif action in ("extend", "shorten"):
                if not days or days < 1:
                    raise _bad("body.days", "a number of days")
                base = row.expires_at or utcnow()
                row.expires_at = base + timedelta(days=days if action == "extend" else -days)
                if row.keep == "forever":
                    row.keep = "days"
                row.warned_at, row.keep_asked = None, False
            else:
                raise _bad("body.action", "forever, extend, shorten or remove")
            await s.commit()
        out = await self.get(req.id)
        if action == "forever":
            what = "will be kept for good"
        else:
            what = f"is kept until {out.expires_at:%Y-%m-%d}" if out.expires_at else "is kept"
        await self.notify([out.user_id], "kept", f"{out.name} {what}", req=out)
        return out

    async def _end(self, req: MediaRequest, state: str) -> MediaRequest:
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.state, row.ended_at = state, utcnow()
            await s.commit()
            await s.refresh(row)
        return row

    # ---- keeping (every 15 minutes) -----------------------------------------------------

    def _deadline(self, req: MediaRequest) -> datetime | None:
        if req.available_at is None or req.keep == "forever":
            return None
        if req.keep == "days":
            return req.available_at + timedelta(days=req.keep_days or DAY_CHOICES[0])
        if req.watched_at is not None:
            return req.watched_at + AFTER_WATCHED
        return req.available_at + NEVER_WATCHED

    async def _check_available(self, req: MediaRequest) -> None:
        if req.state != "approved" or req.title_id is None or req.available_at is not None:
            return
        if album := _album_of(req):
            song = (req.options or {}).get("song") or {}
            got = await self.music.have(req.mbid or "", album, song.get("recording"),
                                        song.get("title"))  # fmt: skip
            if got not in ("album", "song"):
                return
        elif not await self._complete(req.title_id):
            return
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.available_at = utcnow()
            row.expires_at = None if row.owned_before else self._deadline(row)
            await s.commit()
            await s.refresh(row)
        app = await self._server_app()
        where = f": watch it in {app}" if app else ""
        await self.notify([row.user_id], "available", f"{row.name} is ready{where}", req=row)

    async def _server_app(self) -> str:
        try:
            return (await self.integrations.media_server())[1]
        except Exception:
            return ""

    def _guids(self, t: Title) -> list[str]:
        return [g for g in (
            t.tmdb_id and f"tmdb://{t.tmdb_id}", t.imdb_id and f"imdb://{t.imdb_id}",
            t.tvdb_id and f"tvdb://{t.tvdb_id}", t.mbid and f"mbid://{t.mbid}") if g]  # fmt: skip

    async def tick(self) -> dict[str, int]:
        """Arrived, watched, leaving soon, time up: each approved request moved along."""
        counts = {"available": 0, "watched": 0, "warned": 0, "removed": 0, "kept": 0}
        now = utcnow()
        for req, user in await self.find(states=["approved"]):
            if req.available_at is None:
                await self._check_available(req)
                if (req := await self.get(req.id)).available_at is not None:
                    counts["available"] += 1
                continue
            if req.owned_before or req.keep == "forever":
                continue
            unwatched = req.keep == "watched" and req.watched_at is None and user.media_kind
            if unwatched and (when := await self._watched(req, user)):
                async with self.db.sessionmaker() as s:
                    row = await s.get(MediaRequest, req.id)
                    assert row is not None
                    row.watched_at = when
                    row.expires_at = self._deadline(row)
                    await s.commit()
                req = await self.get(req.id)
                counts["watched"] += 1
            if req.expires_at is None:
                continue
            if req.expires_at <= now:
                ended = await self._expire(req)
                counts["removed" if ended.state == "removed" else "kept"] += 1
            elif req.expires_at - now <= WARN_BEFORE and req.warned_at is None:
                async with self.db.sessionmaker() as s:
                    row = await s.get(MediaRequest, req.id)
                    assert row is not None
                    row.warned_at = now
                    await s.commit()
                left = max(1, round((req.expires_at - now).total_seconds() / 86400))
                await self.notify([req.user_id], "leaving",
                                  f"{req.name} leaves in {left} day{'s' if left != 1 else ''}",
                                  req=req)  # fmt: skip
                counts["warned"] += 1
        return counts

    async def _watched(self, req: MediaRequest, user: AppUser) -> datetime | None:
        if req.title_id is None or not user.media_kind or not user.media_user_id:
            return None
        title = await self.media.get_title(req.title_id)
        when: datetime | None = await self.integrations.watched(
            title.kind, self._guids(title), title.name, title.year,
            media_kind=user.media_kind, user_id=user.media_user_id,
            user_name=user.media_user_name or user.username,
        )  # fmt: skip
        return when

    async def _keeps(self, req: MediaRequest, *, by_admin: bool) -> str | None:
        """Why the title stays though this request ends (None: nothing keeps it). An
        admin's "Remove now" overrides other people's requests, never a title that was
        in the library before."""
        if req.owned_before:
            return "it was in the library before"
        if by_admin:
            return None
        others = [r for r, _ in await self.find(states=["approved"], title_id=req.title_id)
                  if r.id != req.id and _covers(r, req)]  # fmt: skip
        for r in others:
            if r.owned_before or r.keep == "forever":
                return "it's kept for good"
            if r.expires_at is None or r.expires_at > utcnow():
                return "someone else's request keeps it"
        return None

    async def _watched_lately(self, title_id: str) -> bool:
        title = await self.media.get_title(title_id)
        try:
            last = await self.integrations.last_watched(
                title.kind, self._guids(title), title.name, title.year
            )
        except Exception:
            return False
        return last is not None and utcnow() - last < RECENTLY

    async def _expire(
        self, req: MediaRequest, *, early: bool = False, actor: Actor = SYSTEM,
        by_admin: bool = False,
    ) -> MediaRequest:  # fmt: skip
        """Its time is up; or they're done with it, or an admin said remove it now."""
        if why := await self._keeps(req, by_admin=by_admin):
            log.info("requests.kept", request=req.id, name=req.name, why=why)
            return await self._end(req, "done")
        if not early and req.title_id and await self._watched_lately(req.title_id):
            async with self.db.sessionmaker() as s:  # someone's watching: look again later
                row = await s.get(MediaRequest, req.id)
                assert row is not None
                row.expires_at = utcnow() + RECENTLY
                await s.commit()
            return await self.get(req.id)
        if req.title_id and _album_of(req):
            snap: dict[str, Any] | None = await self._recycle_album(req, actor)
        else:
            snap = await self._recycle(req.title_id, actor) if req.title_id else None
        ended = await self._end(req, "removed")
        if snap is not None:
            async with self.db.sessionmaker() as s:
                row = await s.get(MediaRequest, req.id)
                assert row is not None
                row.restore = snap
                await s.commit()
        for r, _ in await self.find(states=["approved"], title_id=req.title_id):
            if _album_of(req) and _album_of(r) != _album_of(req):
                continue  # (another album of theirs: still here)
            await self._end(r, "removed")
            await self.notify([r.user_id], "removed", f"{r.name} was removed", req=r)
        await self.notify([req.user_id], "removed", f"{req.name} was removed", req=ended)
        await self.bus.emit("requests.removed", subject=Subject(type="request", id=req.id),
                            actor=actor, name=req.name)  # fmt: skip
        return ended

    async def _recycle(self, title_id: str, actor: Actor) -> dict[str, Any]:
        """Its files to the recycle folder, then the title out of the library. Returns what
        Restore needs: the title's settings, and each file (recycled from where)."""
        from fetchbox.modules.library.models import MediaFileItem

        title = await self.media.get_title(title_id)
        snap: dict[str, Any] = {
            "kind": title.kind, "tmdb_id": title.tmdb_id, "mbid": title.mbid,
            "profile_id": title.profile_id, "monitor_mode": title.monitor_mode,
            "minimum_availability": title.minimum_availability,
            "destination_id": title.destination_id, "folder": title.folder, "files": [],
        }  # fmt: skip
        async with self.db.sessionmaker() as s:
            files = set(
                (
                    await s.execute(
                        select(MediaFileItem.media_file_id)
                        .join(WantedItem, WantedItem.id == MediaFileItem.wanted_item_id)
                        .where(WantedItem.title_id == title_id)
                    )
                ).scalars()
            )
        for file_id in files:
            try:
                moved = await self.library.delete_file(file_id, delete_from_disk=True, actor=actor)
            except NotFoundError:
                continue
            if moved:
                snap["files"].append({"to": moved[0], "from": moved[1]})
        with contextlib.suppress(NotFoundError):
            await self.media.delete_title(title_id, if_match=None, actor=actor)
        return snap

    async def _recycle_album(self, req: MediaRequest, actor: Actor) -> dict[str, Any]:
        """A song's or an album's files to the recycle folder, and that album no longer
        wanted: the artist, and anything else of theirs, stay. Returns what Restore needs."""
        from fetchbox.modules.library.models import MediaFileItem
        from fetchbox.modules.media.models import Album

        album = _album_of(req) or ""
        snap: dict[str, Any] = {"kind": "music", "album_mbid": album,
                                "song": (req.options or {}).get("song"), "files": []}  # fmt: skip
        async with self.db.sessionmaker() as s:
            w = (
                await s.execute(
                    select(WantedItem)
                    .join(Album, Album.id == WantedItem.album_id)
                    .where(WantedItem.title_id == req.title_id, Album.mbid == album)
                )
            ).scalar_one_or_none()
            files = (
                set(
                    (
                        await s.execute(
                            select(MediaFileItem.media_file_id).where(
                                MediaFileItem.wanted_item_id == w.id
                            )
                        )
                    ).scalars()
                )
                if w is not None
                else set()
            )
        for file_id in files:
            try:
                moved = await self.library.delete_file(file_id, delete_from_disk=True, actor=actor)
            except NotFoundError:
                continue
            if moved:
                snap["files"].append({"to": moved[0], "from": moved[1]})
        if w is not None:
            async with self.db.sessionmaker() as s:
                row = await s.get(WantedItem, w.id)
                if row is not None:
                    row.monitored, row.state, row.lock = False, "missing", None
                    await s.commit()
        return snap

    async def restore(self, request_id: str, actor: Actor) -> MediaRequest:
        """A removed request, back: its files out of the recycle folder (while it still has
        them), its title added again (not searched for: its files are back) and found in
        its folder; kept as asked, from now."""
        import asyncio
        import shutil
        from pathlib import Path

        req = await self.get(request_id)
        snap = req.restore
        if req.state != "removed" or not snap:
            raise ConflictError("Only a removed request can be restored")
        back = 0
        for f in snap.get("files") or []:
            src, dst = Path(f["from"]), Path(f["to"])
            if not await asyncio.to_thread(src.exists) or await asyncio.to_thread(dst.exists):
                continue
            await asyncio.to_thread(dst.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.move, str(src), str(dst))
            back += 1
        if snap.get("files") and not back:
            raise ConflictError("Its files are no longer in the recycle folder (emptied after "
                                "the days set in Settings): request it again instead")  # fmt: skip
        title = await self._title(req.kind, req.tmdb_id, req.mbid)
        if snap.get("album_mbid"):
            title, _ = await self.music.want(
                req.mbid or "", str(snap["album_mbid"]), song=snap.get("song"),
                profile_id=title.profile_id if title else await self._music_profile(),
                actor=actor, search_after=utcnow() + timedelta(days=3650),
            )  # fmt: skip
        elif title is None:
            title = await self._re_add(req, snap, actor)
        if self.existing is not None:
            try:
                await self.existing.rescan(title.id, actor=actor)
            except Exception as exc:
                log.warning("requests.restore_rescan_failed", title=title.id, error=str(exc))
        async with self.db.sessionmaker() as s:
            row = await s.get(MediaRequest, req.id)
            assert row is not None
            row.state, row.title_id, row.ended_at, row.restore = "approved", title.id, None, None
            row.available_at, row.watched_at, row.warned_at = utcnow(), None, None
            row.keep_asked = False
            row.expires_at = self._deadline(row)
            await s.commit()
            await s.refresh(row)
        await self.notify([row.user_id], "available", f"{row.name} is back", req=row)
        return row

    async def _music_profile(self) -> str:
        from fetchbox.modules.releases.rules import default_profile_id

        got = await default_profile_id(self.profiles, self.config.current.rules, "music")
        if got is None:
            raise ProblemError(422, "Validation Failed", "no quality profile for music")
        return str(got)

    async def _re_add(self, req: MediaRequest, snap: dict[str, Any], actor: Actor) -> Title:
        later = utcnow() + timedelta(days=3650)  # (its files are back: no search)
        dest = snap.get("destination_id")

        async def folder() -> str | None:
            return str(dest) if dest else None

        kw: dict[str, Any] = {"profile_id": snap["profile_id"], "actor": actor,
                              "search_after": later, "folder": folder if dest else None,
                              "title_folder": snap.get("folder")}  # fmt: skip
        if req.kind == "series":
            return await self.media.add_series(req.tmdb_id or 0,
                                               monitor_mode=snap.get("monitor_mode") or "all",
                                               **kw)  # fmt: skip
        if req.kind == "music":
            return await self.music.add_artist(req.mbid or "",
                                               monitor_mode=snap.get("monitor_mode") or "all",
                                               **kw)  # fmt: skip
        return await self.media.add_movie(
            req.tmdb_id or 0, monitored=True,
            minimum_availability=snap.get("minimum_availability") or "released", **kw,
        )  # fmt: skip
