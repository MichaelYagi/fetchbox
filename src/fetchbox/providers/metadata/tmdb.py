"""TMDB (themoviedb.org) metadata provider, API v3.

Accepts either a v3 API key (sent as the ``api_key`` query parameter) or a v4 read
access token (sent as ``Authorization: Bearer``). ``core.logging`` keeps the httpx
loggers at WARNING and redacts ``api_key=`` in any URL that is logged anyway.
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel, Field, SecretStr

from fetchbox.core.providers import TestResult, registry
from fetchbox.providers.metadata import (
    SOURCE_LANGUAGES,
    EpisodeDetail,
    ExternalSource,
    LocalText,
    MediaKind,
    MetadataError,
    MetadataProvider,
    MovieDetail,
    SeasonDetail,
    SeriesDetail,
    TitleSummary,
    episode_name,
    score,
)

API_URL = "https://api.themoviedb.org/3"
IMAGE_URL = "https://image.tmdb.org/t/p/w500"
BACKDROP_URL = "https://image.tmdb.org/t/p/w1280"
STILL_URL = "https://image.tmdb.org/t/p/w300"
MAX_BACKDROPS = 8
MAX_POSTERS = 24  # posters offered to choose from
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_RETRY_AFTER = 5.0
ENDED = {"Ended", "Canceled"}
_EXTERNAL_ID = {"imdb": re.compile(r"tt\d{1,10}"), "tvdb": re.compile(r"\d{1,10}")}


class TmdbSettings(BaseModel):
    api_key: SecretStr = Field(
        description="TMDB API key (v3) or API read access token (v4), from "
        "themoviedb.org/settings/api"
    )
    language: str = Field(
        default="en-US",
        pattern=r"^[a-z]{2}(-[A-Z]{2})?$",
        description="Language for titles and overviews",
    )
    include_adult: bool = False


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except (TypeError, ValueError):
        return None


def _poster(path: Any) -> str | None:
    return f"{IMAGE_URL}{path}" if isinstance(path, str) and path else None


def _backdrops(block: Any) -> list[str]:
    """The title's backdrops: ones without text first (a language of null), then best rated."""
    shots = [b for b in (block or {}).get("backdrops") or [] if isinstance(b.get("file_path"), str)]
    shots.sort(key=lambda b: (b.get("iso_639_1") is not None, -(b.get("vote_average") or 0)))
    return [f"{BACKDROP_URL}{b['file_path']}" for b in shots[:MAX_BACKDROPS]]


def _posters(block: Any) -> list[str]:
    """The title's posters to choose from: best rated first (its own first of all)."""
    rows = [p for p in (block or {}).get("posters") or [] if isinstance(p.get("file_path"), str)]
    rows.sort(key=lambda p: -(p.get("vote_average") or 0))
    return list(dict.fromkeys(f"{IMAGE_URL}{p['file_path']}" for p in rows))[:MAX_POSTERS]


def _still(path: Any) -> str | None:
    return f"{STILL_URL}{path}" if isinstance(path, str) and path else None


def _release_dates(block: Any) -> dict[int, date]:
    """TMDB release type -> earliest date in any country (2 limited theatrical,
    3 theatrical, 4 digital, 5 physical)."""
    out: dict[int, date] = {}
    for country in (block or {}).get("results") or []:
        for r in country.get("release_dates") or []:
            kind, when = r.get("type"), _date((r.get("release_date") or "")[:10])
            if isinstance(kind, int) and when and (kind not in out or when < out[kind]):
                out[kind] = when
    return out


PROFILE_URL = "https://image.tmdb.org/t/p/w185"


def _extras(r: dict[str, Any], certification: str | None) -> dict[str, Any]:
    """Tagline, rating, certification, the first-billed cast, and the trailer."""
    cast = []
    for c in ((r.get("credits") or {}).get("cast") or [])[:12]:
        if isinstance(c, dict) and c.get("name"):
            photo = c.get("profile_path")
            cast.append({"name": c["name"], "character": c.get("character") or None,
                         "photo_url": f"{PROFILE_URL}{photo}" if photo else None,
                         "tmdb_id": c["id"] if isinstance(c.get("id"), int) else None})  # fmt: skip
    trailer = None
    videos = [v for v in (r.get("videos") or {}).get("results") or [] if isinstance(v, dict)]
    for want in ("Trailer", "Teaser"):
        hit = next((v for v in videos if v.get("site") == "YouTube" and v.get("type") == want
                    and v.get("key")), None)  # fmt: skip
        if hit:
            trailer = f"https://www.youtube.com/watch?v={hit['key']}"
            break
    votes = r.get("vote_count")
    return {
        "tagline": (r.get("tagline") or "").strip() or None,
        "rating": score(r.get("vote_average"), votes),
        "votes": votes if isinstance(votes, int) else None,
        "certification": certification,
        "cast": cast,
        "trailer_url": trailer,
    }


def _movie_certification(block: Any) -> str | None:
    """The US certification (PG-13, R…), else the first given anywhere."""
    rows = (block or {}).get("results") or []
    for country in sorted(rows, key=lambda c: c.get("iso_3166_1") != "US"):
        for r in country.get("release_dates") or []:
            if (r.get("certification") or "").strip():
                return str(r["certification"]).strip()
    return None


def _tv_certification(block: Any) -> str | None:
    rows = (block or {}).get("results") or []
    for c in sorted(rows, key=lambda c: c.get("iso_3166_1") != "US"):
        if (c.get("rating") or "").strip():
            return str(c["rating"]).strip()
    return None


def _translated_titles(block: Any, *exclude: str | None) -> list[str]:
    """Its title in each language TMDB's people translated it into ("Tony - Diario di un
    giovane cuoco"), once each."""
    rows = (block or {}).get("translations") if isinstance(block, dict) else None
    seen = {e for e in exclude if e}
    out: list[str] = []
    for r in rows or []:
        data = r.get("data") if isinstance(r, dict) else None
        t = ((data or {}).get("title") or (data or {}).get("name") or "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _alt_titles(block: Any, *exclude: str | None) -> list[str]:
    """``alternative_titles`` is {"titles": [...]} for movies, {"results": [...]} for TV."""
    if not isinstance(block, dict):
        return []
    rows = block.get("titles") or block.get("results") or []
    seen = {e for e in exclude if e}
    out: list[str] = []
    for r in rows:
        t = r.get("title") if isinstance(r, dict) else None
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


class TmdbProvider(MetadataProvider):
    kind: ClassVar[str] = "tmdb"
    Settings: ClassVar[type[BaseModel]] = TmdbSettings
    capabilities: ClassVar[frozenset[str]] = frozenset(
        {"search.movie", "search.series", "find.imdb", "find.tvdb", "changes"}
    )

    def __init__(
        self,
        settings: BaseModel,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str = API_URL,
    ) -> None:
        super().__init__(settings)
        assert isinstance(settings, TmdbSettings)
        self.cfg = settings
        key = settings.api_key.get_secret_value().strip()
        headers = {"Accept": "application/json"}
        self._params: dict[str, str] = {"language": settings.language}
        if key.startswith("eyJ"):  # v4 token (a JWT)
            headers["Authorization"] = f"Bearer {key}"
        else:
            self._params["api_key"] = key
        self._http = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=TIMEOUT, transport=transport
        )
        self._genres: dict[tuple[str, str], dict[int, str]] = {}  # genre names by language
        self._people: dict[tuple[int, str], str | None] = {}  # people's names by language

    async def aclose(self) -> None:
        await self._http.aclose()

    def _image_languages(self) -> str:
        """Images without text, then in English and in the chosen language."""
        return ",".join(dict.fromkeys(["null", "en", self._params["language"][:2]]))

    async def _get(self, path: str, **params: Any) -> dict[str, Any]:
        query = {**self._params, **{k: v for k, v in params.items() if v is not None}}
        for attempt in range(2):
            try:
                r = await self._http.get(path, params=query)
            except httpx.HTTPError as exc:
                raise MetadataError(
                    "unavailable", f"TMDB unreachable: {type(exc).__name__}"
                ) from None
            if r.status_code == 429 and attempt == 0:
                try:
                    wait = float(r.headers.get("Retry-After", "1"))
                except ValueError:
                    wait = 1.0
                await asyncio.sleep(min(max(wait, 0.0), MAX_RETRY_AFTER))
                continue
            break
        if r.status_code == 401:
            raise MetadataError("auth", "TMDB rejected the API key")
        if r.status_code == 404:
            raise MetadataError("not_found", f"TMDB has no {path}")
        if r.status_code == 429:
            raise MetadataError("rate_limited", "TMDB rate limit hit; try again shortly")
        if r.status_code >= 400:
            raise MetadataError("unavailable", f"TMDB returned HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError:
            raise MetadataError("unavailable", "TMDB returned invalid JSON") from None
        if not isinstance(data, dict):
            raise MetadataError("unavailable", "TMDB returned an unexpected response")
        return data

    # ---- Provider ---------------------------------------------------------------------------

    async def test(self) -> TestResult:
        try:
            await self._get("/configuration")
        except MetadataError as exc:
            return TestResult(ok=False, message=exc.message, details={"kind": exc.kind})
        return TestResult(ok=True, message="TMDB key works")

    # ---- MetadataProvider -------------------------------------------------------------------

    def _summary(self, kind: MediaKind, r: dict[str, Any]) -> TitleSummary:
        movie = kind == "movie"
        released = _date(r.get("release_date" if movie else "first_air_date"))
        return TitleSummary(
            kind=kind,
            tmdb_id=int(r["id"]),
            name=r.get("title" if movie else "name") or "",
            original_name=r.get("original_title" if movie else "original_name"),
            original_language=r.get("original_language") or None,
            year=released.year if released else None,
            overview=r.get("overview") or "",
            poster_url=_poster(r.get("poster_path")),
            rating=score(r.get("vote_average"), r.get("vote_count")),
            votes=r.get("vote_count") if isinstance(r.get("vote_count"), int) else None,
            animation=16 in r["genre_ids"] if isinstance(r.get("genre_ids"), list) else None,
        )

    async def search(
        self, query: str, kind: MediaKind, year: int | None = None
    ) -> list[TitleSummary]:
        if kind == "movie":
            data = await self._get(
                "/search/movie",
                query=query,
                year=year,
                include_adult=str(self.cfg.include_adult).lower(),
            )
        else:
            data = await self._get(
                "/search/tv",
                query=query,
                first_air_date_year=year,
                include_adult=str(self.cfg.include_adult).lower(),
            )
        return [self._summary(kind, r) for r in data.get("results", []) if r.get("id")]

    async def trending(self, kind: MediaKind, window: str = "week") -> list[TitleSummary]:
        """TMDB's trending movies or shows, today or this week (its own popularity)."""
        what = "movie" if kind == "movie" else "tv"
        data = await self._get(f"/trending/{what}/{'day' if window == 'day' else 'week'}")
        return [self._summary(kind, r) for r in data.get("results", []) if r.get("id")]

    async def get_movie(self, ext_id: str) -> MovieDetail:
        r = await self._get(
            f"/movie/{int(ext_id)}",
            append_to_response="alternative_titles,translations,release_dates,images,credits,videos",
            include_image_language=self._image_languages(),
        )
        dates = _release_dates(r.get("release_dates"))
        base = self._summary("movie", r)
        return MovieDetail(
            **base.model_dump(exclude={"rating", "votes"}),  # (the details say theirs)
            imdb_id=r.get("imdb_id") or None,
            runtime=r.get("runtime") or None,
            status=r.get("status"),
            release_date=_date(r.get("release_date")),
            theatrical_date=dates.get(3) or dates.get(2),
            digital_date=dates.get(4),
            physical_date=dates.get(5),
            genres=[g["name"] for g in r.get("genres", []) if g.get("name")],
            alt_titles=_alt_titles(r.get("alternative_titles"), base.name, base.original_name),
            translated_titles=_translated_titles(
                r.get("translations"), base.name, base.original_name
            ),
            backdrop_urls=_backdrops(r.get("images")),
            poster_urls=_posters(r.get("images")),
            **await self._with_imdb(_extras(r, _movie_certification(r.get("release_dates")))),
        )

    async def get_series(self, ext_id: str, *, episodes: bool = True) -> SeriesDetail:
        """The show; ``episodes`` False: without its seasons' episodes (one request, not one
        a season: its page opens with this, its episodes fill in after)."""
        tv_id = int(ext_id)
        r = await self._get(
            f"/tv/{tv_id}",
            append_to_response=(
                "alternative_titles,translations,external_ids,images,credits,videos,content_ratings"
            ),
            include_image_language=self._image_languages(),
        )
        base = self._summary("series", r)
        ids = r.get("external_ids") or {}
        runtimes = [x for x in r.get("episode_run_time") or [] if isinstance(x, int) and x > 0]
        numbers = [
            s["season_number"]
            for s in r.get("seasons", [])
            if isinstance(s.get("season_number"), int)
        ]
        seasons = (await asyncio.gather(*(self._season(tv_id, n) for n in numbers))
                   if episodes else [])  # fmt: skip
        return SeriesDetail(
            **base.model_dump(exclude={"rating", "votes"}),  # (the details say theirs)
            imdb_id=ids.get("imdb_id") or None,
            tvdb_id=ids.get("tvdb_id") or None,
            status=r.get("status"),
            ended=r.get("status") in ENDED,
            runtime=min(runtimes) if runtimes else None,
            genres=[g["name"] for g in r.get("genres", []) if g.get("name")],
            alt_titles=_alt_titles(r.get("alternative_titles"), base.name, base.original_name),
            translated_titles=_translated_titles(
                r.get("translations"), base.name, base.original_name
            ),
            backdrop_urls=_backdrops(r.get("images")),
            poster_urls=_posters(r.get("images")),
            seasons=list(seasons),
            **await self._with_imdb(_extras(r, _tv_certification(r.get("content_ratings")))),
        )

    async def _with_imdb(self, extras: dict[str, Any]) -> dict[str, Any]:
        """Each cast member's IMDb id (one small lookup each, together; one that fails
        just has none)."""

        async def one(person: dict[str, Any]) -> None:
            if person.get("tmdb_id") is None:
                return
            try:
                ids = await self._get(f"/person/{person['tmdb_id']}/external_ids")
            except MetadataError:
                return
            imdb = ids.get("imdb_id")
            if isinstance(imdb, str) and imdb.startswith("nm"):
                person["imdb_id"] = imdb

        await asyncio.gather(*(one(p) for p in extras["cast"]))
        return extras

    async def _season(self, tv_id: int, number: int) -> SeasonDetail:
        s = await self._get(f"/tv/{tv_id}/season/{number}")
        episodes = [
            EpisodeDetail(
                season=number,
                number=e["episode_number"],
                name=e.get("name"),
                air_date=_date(e.get("air_date")),
                runtime=e.get("runtime") or None,
                still_url=_still(e.get("still_path")),
                overview=(e.get("overview") or "").strip(),
            )
            for e in s.get("episodes", [])
            if isinstance(e.get("episode_number"), int)
        ]
        return SeasonDetail(
            number=number,
            name=s.get("name"),
            air_date=_date(s.get("air_date")),
            episode_count=len(episodes),
            episodes=episodes,
            poster_url=f"{IMAGE_URL}{s['poster_path']}" if s.get("poster_path") else None,
        )

    async def get_changes(self, kind: MediaKind, since: datetime) -> list[str]:
        path = "/movie/changes" if kind == "movie" else "/tv/changes"
        out: list[str] = []
        page, pages = 1, 1
        while page <= pages and page <= 50:
            data = await self._get(path, start_date=since.date().isoformat(), page=page)
            out += [str(r["id"]) for r in data.get("results", []) if r.get("id")]
            pages = int(data.get("total_pages") or 1)
            page += 1
        return out

    async def find_by_external_id(self, source: ExternalSource, value: str) -> TitleSummary | None:
        if not _EXTERNAL_ID[source].fullmatch(value):
            raise MetadataError("not_found", f"{value!r} is not a valid {source} id")
        data = await self._get(f"/find/{value}", external_source=f"{source}_id")
        for kind, key in (("movie", "movie_results"), ("series", "tv_results")):
            rows = data.get(key) or []
            if rows:
                return self._summary(kind, rows[0])  # type: ignore[arg-type]
        return None

    # ---- in another language --------------------------------------------------------------

    async def local_text(
        self, kind: MediaKind, tmdb_id: int, lang: str, *, episodes: bool = True
    ) -> LocalText:
        """The title's name, tagline, overview, genres, poster and (``episodes``) episode
        names as TMDB's people translated them into ``lang`` (empty where nobody has)."""
        tag = SOURCE_LANGUAGES[lang].tmdb
        # TMDB keeps translations by language and country ("pt" + "BR"): the language's,
        # the country's first (pt-BR: Brazil's, else Portugal's)
        base, _, region = tag.partition("-")
        path = f"/movie/{tmdb_id}" if kind == "movie" else f"/tv/{tmdb_id}"
        d = await self._get(path, append_to_response="translations,images",
                            include_image_language=base)  # fmt: skip
        mine = [t for t in (d.get("translations") or {}).get("translations") or []
                if t.get("iso_639_1") == base]  # fmt: skip
        mine.sort(key=lambda t: t.get("iso_3166_1") != region)  # its home country's first
        data: dict[str, Any] = (mine[0].get("data") or {}) if mine else {}
        genres = await self._genre_names("movie" if kind == "movie" else "tv", tag)
        out = LocalText(
            name=(data.get("title") or data.get("name") or "").strip() or None,
            overview=(data.get("overview") or "").strip() or None,
            tagline=(data.get("tagline") or "").strip() or None,
            genres=[genres[g["id"]] for g in d.get("genres") or [] if g.get("id") in genres],
        )
        posters = [p for p in (d.get("images") or {}).get("posters") or []
                   if p.get("iso_639_1") == base and p.get("file_path")]  # fmt: skip
        if posters:
            best = max(
                posters, key=lambda p: (p.get("vote_average") or 0, p.get("vote_count") or 0)
            )
            out.poster_url = f"{IMAGE_URL}{best['file_path']}"
        if kind == "series" and episodes:
            for s in d.get("seasons") or []:
                n = s.get("season_number")
                if not isinstance(n, int):
                    continue
                season = await self._get(f"/tv/{tmdb_id}/season/{n}", language=tag)
                for e in season.get("episodes") or []:
                    if isinstance(e.get("episode_number"), int) and (
                        name := episode_name(e.get("name"))
                    ):
                        out.episodes[f"{n}:{e['episode_number']}"] = name
        return out

    @staticmethod
    def written_in(lang: str, text: str | None) -> bool:
        """``text`` is written in ``lang``'s script (never, for one in Latin letters)."""
        return lang in SOURCE_LANGUAGES and SOURCE_LANGUAGES[lang].written_in(text)

    async def person_name(self, person_id: int, lang: str) -> str | None:
        """A person's name as written in ``lang`` (from the names TMDB knows them by, one
        in that language's own letters first), or None; none for a language in Latin
        letters (their names there can't be told from the English)."""
        key = (person_id, lang)
        if key not in self._people:
            name = None
            how = SOURCE_LANGUAGES.get(lang)
            if how is not None and how.script is not None:
                try:
                    d = await self._get(f"/person/{person_id}", language=how.tmdb)
                except MetadataError:
                    d = {}
                known = [n for n in d.get("also_known_as") or [] if isinstance(n, str)]
                own = how.own_letters or how.script
                name = next((n for n in known if own.search(n)), None) or next(
                    (n for n in known if how.script.search(n)), None)  # fmt: skip
            self._people[key] = name
        return self._people[key]

    async def _genre_names(self, kind: str, tag: str) -> dict[int, str]:
        key = (kind, tag)
        if key not in self._genres:
            d = await self._get(f"/genre/{kind}/list", language=tag)
            fixes = next((r.genre_fixes for r in SOURCE_LANGUAGES.values() if r.tmdb == tag), {})
            self._genres[key] = {g["id"]: fixes.get(g["name"], g["name"])
                                 for g in d.get("genres") or []
                                 if isinstance(g.get("id"), int) and g.get("name")}  # fmt: skip
        return self._genres[key]


registry.register(TmdbProvider)
