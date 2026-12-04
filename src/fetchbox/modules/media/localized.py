"""Titles' words in the languages people read Fetchbox in (other than English): each movie's
and show's name, overview, tagline, genres and episode names, fetched in the background
and kept beside the title (TitleText), for showing only. The title's own name stays what
searching, matching and naming use, so nothing else changes.

Sources, each filling what the ones before had none of: TMDB (with a key), TVDB (with a
key; shows), then Wikidata (name, genres), that language's Wikipedia (overview) and
TVmaze (a show's name there). Fetched when someone first reads Fetchbox in a language,
for each title added after, and again when the text is two weeks old (new episodes)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import and_, delete, or_, select

from fetchbox.core.db import Database, utcnow
from fetchbox.core.events import Event, EventBus
from fetchbox.core.jobs import JobRunner
from fetchbox.core.schedules import ScheduleDef, Scheduler
from fetchbox.modules.auth.models import AppUser
from fetchbox.modules.discovery.service import DiscoveryService
from fetchbox.modules.media.models import Title, TitleText
from fetchbox.providers.metadata import SOURCE_LANGUAGES, LocalText, MediaKind, MetadataError
from fetchbox.providers.metadata.open import OpenProvider
from fetchbox.providers.metadata.tmdb import TmdbProvider
from fetchbox.providers.metadata.tvdb import TvdbError

log = structlog.get_logger(__name__)
JOB = "titles.localize"
STALE = timedelta(days=14)
BATCH = 50  # titles a run; another run follows at once while some are left
KINDS = ("movie", "series")


class Localizer:
    def __init__(self, db: Database, discovery: DiscoveryService) -> None:
        self.db = db
        self.discovery = discovery
        self.jobs: JobRunner | None = None
        self._open: OpenProvider | None = None

    def register(self, jobs: JobRunner, scheduler: Scheduler, bus: EventBus) -> None:
        self.jobs = jobs

        @jobs.handler(JOB, queue="net", max_attempts=1)
        async def _run(_ctx: Any) -> dict[str, Any]:
            return await self.sweep()

        scheduler.define(
            ScheduleDef(
                name=JOB, job_type=JOB, every=timedelta(hours=6),
                description="Titles' names and summaries in the languages people read "
                "Fetchbox in (other than English)",
            )
        )  # fmt: skip

        @bus.on("title.added")
        async def _added(_e: Event) -> None:
            await self.kick()

    async def kick(self) -> None:
        """Run soon (a title added, someone chose a language); once at a time."""
        if self.jobs is not None:
            await self.jobs.enqueue(JOB, dedupe_key=JOB)

    async def languages(self) -> list[str]:
        """The languages people read Fetchbox in that titles can be fetched in."""
        async with self.db.sessionmaker() as s:
            rows = (await s.execute(select(AppUser.language).distinct())).scalars()
            return sorted(lang for lang in rows if lang in SOURCE_LANGUAGES)

    async def sweep(self) -> dict[str, Any]:
        """Fetch the titles' text that's missing or old, a batch at a time."""
        done: dict[str, int] = {}
        more = False
        for lang in await self.languages():
            async with self.db.sessionmaker() as s:
                q = (
                    select(Title)
                    .outerjoin(
                        TitleText, and_(TitleText.title_id == Title.id, TitleText.language == lang)
                    )
                    .where(Title.kind.in_(KINDS))
                    .where(or_(TitleText.id.is_(None), TitleText.fetched_at < utcnow() - STALE))
                    .order_by(Title.added_at.desc())
                    .limit(BATCH + 1)
                )
                titles = list((await s.execute(q)).scalars())
            more = more or len(titles) > BATCH
            done[lang] = 0
            for t in titles[:BATCH]:
                text, failed = await self.fetch(t, lang)
                if failed and not (text.name or text.overview):
                    more = False  # a source is down: the schedule tries again later
                    break
                await self.store(t.id, lang, text)
                done[lang] += 1
        if more:
            await self.kick_after()
        return {"titles": done, "more": more}

    async def kick_after(self) -> None:
        if self.jobs is not None:
            await self.jobs.enqueue(JOB, run_after=utcnow() + timedelta(seconds=30))

    def _open_provider(self) -> OpenProvider:
        if self._open is None:
            self._open = OpenProvider(transport=self.discovery.transport)
        return self._open

    async def fetch(self, t: Title, lang: str) -> tuple[LocalText, bool]:
        """The title's text in ``lang`` from every source in turn; and whether a source
        couldn't be reached (so empty may just mean "not now")."""
        out, failed = LocalText(), False
        kind: MediaKind = "movie" if t.kind == "movie" else "series"
        provider = self.discovery.provider()
        if isinstance(provider, TmdbProvider) and t.tmdb_id:
            try:
                out = await provider.local_text(kind, t.tmdb_id, lang)
            except MetadataError as exc:
                failed = exc.kind != "not_found"
        if kind == "series" and t.tvdb_id and (tvdb := self.discovery.tvdb()) is not None:
            try:
                out = out.fill(await tvdb.local_text(t.tvdb_id, lang))
            except TvdbError:
                failed = True
        if not (out.name and out.overview and out.genres):
            try:
                out = out.fill(await self._open_provider().local_text(
                    kind, lang, tmdb_id=t.tmdb_id, imdb_id=t.imdb_id, tvdb_id=t.tvdb_id,
                ))  # fmt: skip
            except MetadataError as exc:
                failed = failed or exc.kind != "not_found"
        if out.poster_url and out.poster_url == (t.meta or {}).get("poster_url"):
            out.poster_url = None
        if out.name == t.name:
            out.name = None  # the same as its own: nothing to show instead
        return out, failed

    async def store(self, title_id: str, lang: str, text: LocalText) -> None:
        async with self.db.sessionmaker() as s:
            await s.execute(delete(TitleText).where(TitleText.title_id == title_id,
                                                    TitleText.language == lang))  # fmt: skip
            if await s.get(Title, title_id) is not None:  # (not removed meanwhile)
                s.add(TitleText(
                    title_id=title_id, language=lang, name=text.name, overview=text.overview,
                    tagline=text.tagline, genres=text.genres, episodes=text.episodes,
                    poster_url=text.poster_url,
                ))  # fmt: skip
            await s.commit()

    async def names(self, lang: str) -> dict[str, tuple[str | None, str | None]]:
        """Every title's name and poster in ``lang``, where it has either: title id ->
        (name, poster url)."""
        async with self.db.sessionmaker() as s:
            rows = await s.execute(
                select(TitleText.title_id, TitleText.name, TitleText.poster_url)
                .where(TitleText.language == lang)
                .where(or_(TitleText.name.is_not(None), TitleText.poster_url.is_not(None)))
            )  # fmt: skip
            return {tid: (name, poster) for tid, name, poster in rows}

    async def text(self, title_id: str, lang: str) -> TitleText | None:
        async with self.db.sessionmaker() as s:
            return (await s.execute(select(TitleText).where(
                TitleText.title_id == title_id, TitleText.language == lang
            ))).scalar_one_or_none()  # fmt: skip

    async def aclose(self) -> None:
        if self._open is not None:
            await self._open.aclose()
            self._open = None
