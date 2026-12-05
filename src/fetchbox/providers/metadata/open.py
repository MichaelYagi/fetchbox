"""Key-free metadata: TV from TVmaze, movies from Wikidata (with Wikipedia's summaries and
Wikimedia Commons' freely licensed pictures). Fetchbox's default when no TMDB key is set;
a TMDB key gives the fuller experience (posters for every movie, backdrops, release dates
by kind).

Titles keep their TMDB ids, read from Wikidata (P4947 a movie's, P4983 a show's), so the
library, Plex, folder names and a later TMDB key all line up. A title Wikidata has no TMDB
id for can't be added this way: search leaves it out, and its details say to add a key.

Credits, as their licences ask: TVmaze's data is CC BY-SA, Wikipedia's text CC BY-SA, and
Commons pictures carry their own licences (each links to its page): see ``credits``.
"""

from __future__ import annotations

import asyncio
import html
import re
import time
from datetime import date, datetime
from typing import Any, ClassVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from fetchbox.core.providers import TestResult, registry
from fetchbox.providers.metadata import (
    SOURCE_LANGUAGES,
    CastMember,
    Credit,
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
    score,
)

TVMAZE = "https://api.tvmaze.com"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
WIKIPEDIA_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/"
COMMONS_FILE = "https://commons.wikimedia.org/wiki/Special:FilePath/"
COMMONS_PAGE = "https://commons.wikimedia.org/wiki/File:"
TIMEOUT = httpx.Timeout(20.0, connect=8.0)
# Wikimedia asks automated clients to say who they are: the app, not the person using it
USER_AGENT = "Fetchbox (https://github.com/MichaelYagi/fetchbox; self-hosted media manager)"
MAX_CAST = 12
TVMAZE_GAP = 0.5  # seconds between TVmaze requests (its limit: 20 in 10 seconds)

# Wikidata properties
P_INSTANCE, P_DATE, P_DURATION, P_GENRE, P_CAST, P_CHARACTER = (
    "P31", "P577", "P2047", "P136", "P161", "P453")  # fmt: skip
P_RATING, P_YOUTUBE, P_POSTER, P_IMAGE, P_IMDB = "P1657", "P1651", "P3383", "P18", "P345"
P_TMDB_MOVIE, P_TMDB_TV, P_TVDB, P_TVMAZE, P_LANGUAGE = "P4947", "P4983", "P4835", "P8600", "P364"
P_LANG_CODE = "P218"
MINUTE = "Q7727"
_TAGS = re.compile(r"<[^>]+>")
_LANGUAGES = {"English": "en", "Japanese": "ja", "Korean": "ko", "Spanish": "es",
              "French": "fr", "German": "de", "Italian": "it", "Chinese": "zh",
              "Hindi": "hi", "Portuguese": "pt", "Danish": "da", "Swedish": "sv",
              "Norwegian": "no", "Dutch": "nl", "Russian": "ru", "Turkish": "tr",
              "Polish": "pl", "Finnish": "fi", "Thai": "th", "Arabic": "ar"}  # fmt: skip


class OpenSettings(BaseModel):
    """Nothing to set: no key."""


def _text(v: Any) -> str:
    return html.unescape(_TAGS.sub("", v or "")).strip()


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _label(d: dict[str, Any] | None) -> str | None:
    """English, else the language-neutral label (Wikidata's "mul")."""
    d = d or {}
    return (d.get("en") or d.get("mul") or {}).get("value")


def _claims(e: dict[str, Any], prop: str) -> list[dict[str, Any]]:
    """A property's statements, best rank first, deprecated ones left out."""
    rows = [c for c in e.get("claims", {}).get(prop, []) if c.get("rank") != "deprecated"]
    return sorted(rows, key=lambda c: c.get("rank") != "preferred")


def _values(e: dict[str, Any], prop: str) -> list[Any]:
    return [v for c in _claims(e, prop) if (v := _snak(c)) is not None]


def _snak(c: dict[str, Any]) -> Any:
    """A statement's (or qualifier's) value."""
    return (c.get("mainsnak", c) or {}).get("datavalue", {}).get("value")


def _first(e: dict[str, Any], prop: str) -> Any:
    v = _values(e, prop)
    return v[0] if v else None


def _qid(v: Any) -> str | None:
    return v.get("id") if isinstance(v, dict) else None


def _wd_date(v: Any) -> date | None:
    """A Wikidata time to a day (a year- or month-precise one to its first day)."""
    if not isinstance(v, dict) or not v.get("time"):
        return None
    m = re.match(r"[+-]?(\d{4})-(\d\d)-(\d\d)", v["time"])
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    try:
        return date(y, max(mo, 1), max(d, 1))
    except ValueError:
        return None


def _fold(text: str) -> str:
    """For comparing names: lower case, without accents or punctuation."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


def _genre(label: str) -> str:
    """Wikidata's "science fiction film" as "Science fiction"."""
    g = re.sub(r"\s+(film|movie|television series)$", "", label.strip(), flags=re.I)
    return g[:1].upper() + g[1:]


def _image(img: Any) -> str | None:
    """A TVmaze picture: the original size, else the medium one."""
    img = img if isinstance(img, dict) else {}
    url = img.get("original") or img.get("medium")
    return str(url) if url else None


def _commons(name: str | None, width: int = 500) -> str | None:
    return f"{COMMONS_FILE}{quote(name.replace(' ', '_'))}?width={width}" if name else None


class OpenProvider(MetadataProvider):
    kind: ClassVar[str] = "open"
    Settings: ClassVar[type[BaseModel]] = OpenSettings
    capabilities: ClassVar[frozenset[str]] = frozenset(
        {"search.movie", "search.series", "find.imdb", "find.tvdb"}
    )
    # tests: a fake TVmaze/Wikidata for every server, so none reaches the internet
    default_transport: ClassVar[httpx.AsyncBaseTransport | None] = None

    def __init__(
        self,
        settings: BaseModel | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(settings or OpenSettings())
        self._http = httpx.AsyncClient(
            timeout=TIMEOUT, transport=transport or self.default_transport, follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )  # fmt: skip
        self._tvmaze_lock = asyncio.Lock()
        self._tvmaze_last = 0.0
        self._ids: dict[tuple[str, str], str | None] = {}  # (property, value) -> Wikidata item

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---- requests ---------------------------------------------------------------------------

    async def _get(
        self, url: str, source: str, *, _headers: dict[str, str] | None = None, **params: Any
    ) -> Any:
        for attempt in range(2):
            try:
                r = await self._http.get(url, params=params or None, headers=_headers)
            except httpx.HTTPError as exc:
                raise MetadataError(
                    "unavailable", f"{source} unreachable: {type(exc).__name__}"
                ) from None
            if r.status_code == 429 and attempt == 0:
                try:
                    wait = float(r.headers.get("Retry-After", "2"))
                except ValueError:
                    wait = 2.0
                await asyncio.sleep(min(max(wait, 0.5), 10.0))
                continue
            break
        if r.status_code == 404:
            raise MetadataError("not_found", f"{source} has no such title")
        if r.status_code == 429:
            raise MetadataError("rate_limited", f"{source} asked to slow down; try again shortly")
        if r.status_code >= 400:
            raise MetadataError("unavailable", f"{source} returned HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise MetadataError("unavailable", f"{source} returned invalid JSON") from None

    async def _tvmaze(self, path: str, **params: Any) -> Any:
        async with self._tvmaze_lock:  # kept under TVmaze's limit
            wait = TVMAZE_GAP - (time.monotonic() - self._tvmaze_last)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                return await self._get(f"{TVMAZE}{path}", "TVmaze", **params)
            finally:
                self._tvmaze_last = time.monotonic()

    async def _sparql(self, query: str) -> list[dict[str, Any]]:
        data = await self._get(WIKIDATA_SPARQL, "Wikidata", query=query, format="json")
        return [{k: v.get("value") for k, v in b.items()}
                for b in (data.get("results") or {}).get("bindings") or []]  # fmt: skip

    async def _entities(
        self, ids: list[str], props: str = "labels|claims", *, all_sites: bool = False
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        ids = list(dict.fromkeys(i for i in ids if i))
        sites: dict[str, Any] = {} if all_sites else {"sitefilter": "enwiki"}
        for i in range(0, len(ids), 50):
            data = await self._get(
                WIKIDATA_API, "Wikidata", action="wbgetentities", ids="|".join(ids[i:i + 50]),
                props=props, languages="en|mul", format="json", **sites,
            )  # fmt: skip
            out.update(data.get("entities") or {})
        return out

    async def _item_by(self, prop: str, value: str) -> str | None:
        """The Wikidata item with this id (e.g. P4947 "693134"), or None."""
        key = (prop, value)
        if key not in self._ids:
            safe = value.replace('"', "")
            rows = await self._sparql(f'SELECT ?item WHERE {{ ?item wdt:{prop} "{safe}" }} LIMIT 1')
            self._ids[key] = rows[0]["item"].rsplit("/", 1)[-1] if rows else None
        return self._ids[key]

    async def test(self) -> TestResult:
        try:
            await self._tvmaze("/shows/1")
            await self._get(WIKIDATA_API, "Wikidata", action="wbgetentities", ids="Q42",
                            props="info", format="json")  # fmt: skip
        except MetadataError as exc:
            return TestResult(ok=False, message=exc.message, details={"kind": exc.kind})
        return TestResult(ok=True, message="TVmaze and Wikidata answer (no key needed)")

    # ---- search -----------------------------------------------------------------------------

    async def search(
        self, query: str, kind: MediaKind, year: int | None = None
    ) -> list[TitleSummary]:
        return await (self._search_movies if kind == "movie" else self._search_shows)(query, year)

    async def _search_movies(self, query: str, year: int | None) -> list[TitleSummary]:
        """Two Wikidata searches together (by name and alias; and full text among items with
        a TMDB movie id), kept to movies TMDB knows, ranked by how well the name matches,
        then how widely known the film is (Wikipedias with an article on it)."""
        by_name = await self._get(
            WIKIDATA_API, "Wikidata", action="wbsearchentities", search=query, language="en",
            uselang="en", type="item", limit=50, format="json",
        )  # fmt: skip
        full_text = await self._get(
            WIKIDATA_API, "Wikidata", action="query", list="search", format="json",
            srsearch=f"{query} haswbstatement:{P_TMDB_MOVIE}", srlimit=30,
        )  # fmt: skip
        ids = [h["id"] for h in by_name.get("search") or []]
        ids += [h["title"] for h in (full_text.get("query") or {}).get("search") or []]
        ents = await self._entities(ids, "labels|aliases|descriptions|claims|sitelinks",
                                    all_sites=True)  # fmt: skip
        want = _fold(query)
        scored: list[tuple[int, int, TitleSummary]] = []
        for qid in dict.fromkeys(ids):
            e = ents.get(qid) or {}
            tmdb = _first(e, P_TMDB_MOVIE)
            if not tmdb or not str(tmdb).isdigit():
                continue  # not a movie TMDB knows
            released = min((d for v in _values(e, P_DATE) if (d := _wd_date(v))), default=None)
            if year and released and abs(released.year - year) > 1:
                continue
            name = _label(e.get("labels")) or ""
            names = [_fold(name)] + [
                _fold(a["value"]) for a in (e.get("aliases") or {}).get("en", [])
            ]
            match = max((3 if n == want else 2 if n.startswith(want) else 1 if want in n else 0)
                        for n in names)  # fmt: skip
            known = len(e.get("sitelinks") or {})
            scored.append((match, known, TitleSummary(
                kind="movie", tmdb_id=int(tmdb), name=name,
                year=released.year if released else None,
                overview=_label(e.get("descriptions")) or "",
                poster_url=_commons(_first(e, P_POSTER) or _first(e, P_IMAGE)),
            )))  # fmt: skip
        scored.sort(key=lambda x: (-(x[2].year == year if year else 0), -x[0], -x[1]))
        return [t for _, _, t in scored[:20]]

    async def _tmdb_for_shows(self, shows: list[dict[str, Any]]) -> dict[int, int]:
        """TVmaze show id -> TMDB id, through Wikidata (by TVDB, IMDb or TVmaze id)."""
        tvdb = {str(s["externals"]["thetvdb"]): s["id"] for s in shows
                if (s.get("externals") or {}).get("thetvdb")}  # fmt: skip
        imdb = {s["externals"]["imdb"]: s["id"] for s in shows
                if (s.get("externals") or {}).get("imdb")}  # fmt: skip
        maze = {str(s["id"]): s["id"] for s in shows}
        if not (tvdb or imdb or maze):
            return {}

        def q(vals: dict[str, int]) -> str:
            return " ".join(f'"{v}"' for v in vals)

        query = f"""SELECT ?tvdb ?imdb ?maze ?tmdb WHERE {{
          {{ VALUES ?tvdb {{ {q(tvdb)} }} ?item wdt:{P_TVDB} ?tvdb . }}
          UNION {{ VALUES ?imdb {{ {q(imdb)} }} ?item wdt:{P_IMDB} ?imdb . }}
          UNION {{ VALUES ?maze {{ {q(maze)} }} ?item wdt:{P_TVMAZE} ?maze . }}
          ?item wdt:{P_TMDB_TV} ?tmdb . }}"""
        out: dict[int, int] = {}
        for row in await self._sparql(query):
            sid = (tvdb.get(row.get("tvdb") or "") or imdb.get(row.get("imdb") or "")
                   or maze.get(row.get("maze") or ""))  # fmt: skip
            if sid and (row.get("tmdb") or "").isdigit():
                out.setdefault(sid, int(row["tmdb"]))
        return out

    async def _search_shows(self, query: str, year: int | None) -> list[TitleSummary]:
        rows = await self._tvmaze("/search/shows", q=query)
        shows = [r["show"] for r in rows if isinstance(r, dict) and r.get("show")]
        ids = await self._tmdb_for_shows(shows)
        out = []
        for s in shows:
            if s["id"] not in ids:
                continue
            first = _date(s.get("premiered"))
            if year and first and abs(first.year - year) > 1:
                continue
            out.append(self._show_summary(s, ids[s["id"]]))
        if year:
            out.sort(key=lambda t: t.year != year)
        return out

    def _show_summary(self, s: dict[str, Any], tmdb_id: int) -> TitleSummary:
        first = _date(s.get("premiered"))
        return TitleSummary(
            kind="series", tmdb_id=tmdb_id, name=s.get("name") or "",
            original_language=_LANGUAGES.get(s.get("language") or ""),
            year=first.year if first else None, overview=_text(s.get("summary")),
            poster_url=_image(s.get("image")),
            rating=score((s.get("rating") or {}).get("average")),  # (TVmaze: no vote count)
        )  # fmt: skip

    # ---- details ----------------------------------------------------------------------------

    async def get_movie(self, ext_id: str) -> MovieDetail:
        qid = await self._item_by(P_TMDB_MOVIE, str(int(ext_id)))
        if qid is None:
            raise MetadataError("not_found", "Wikidata doesn't know this movie: add a TMDB key "
                                "in Settings to look it up there")  # fmt: skip
        e = (await self._entities([qid], "labels|aliases|descriptions|claims|sitelinks")).get(
            qid
        ) or {}
        cast_rows = _claims(e, P_CAST)[:MAX_CAST]
        linked = [_qid(v) for v in _values(e, P_GENRE)] + [
            _qid(_first(e, P_RATING)),
            _qid(_first(e, P_LANGUAGE)),
        ]
        for c in cast_rows:
            linked.append(_qid(_snak(c)))
            linked += [_qid(_snak(q)) for q in c.get("qualifiers", {}).get(P_CHARACTER, [])]
        others = await self._entities([i for i in linked if i])

        def name_of(q: str | None) -> str | None:
            return _label((others.get(q) or {}).get("labels")) if q else None

        dates = sorted(d for v in _values(e, P_DATE) if (d := _wd_date(v)))
        released = dates[0] if dates else None
        minutes = next(
            (int(float(v["amount"])) for v in _values(e, P_DURATION)
             if isinstance(v, dict) and str(v.get("unit", "")).endswith(MINUTE)),
            None,
        )  # fmt: skip
        cast = []
        for c in cast_rows:
            pq = _qid(c.get("mainsnak", {}).get("datavalue", {}).get("value"))
            person = others.get(pq or "") or {}
            if not (nm := _label(person.get("labels"))):
                continue
            roles = [name_of(_qid(q.get("datavalue", {}).get("value")))
                     for q in c.get("qualifiers", {}).get(P_CHARACTER, [])]  # fmt: skip
            cast.append(CastMember(
                name=nm, character=next((r for r in roles if r), None),
                photo_url=_commons(_first(person, P_IMAGE), 185), imdb_id=_first(person, P_IMDB),
            ))  # fmt: skip
        lang = others.get(_qid(_first(e, P_LANGUAGE)) or "") or {}
        wiki = (e.get("sitelinks") or {}).get("enwiki", {}).get("title")
        overview, credits = _label(e.get("descriptions")) or "", []
        if wiki:
            try:
                s = await self._get(WIKIPEDIA_SUMMARY + quote(wiki.replace(" ", "_"), safe=""),
                                    "Wikipedia")  # fmt: skip
                overview = (s.get("extract") or overview).strip()
                page = f"https://en.wikipedia.org/wiki/{quote(wiki.replace(' ', '_'))}"
                credits.append(Credit(name="Wikipedia", url=page, what="summary, CC BY-SA"))
            except MetadataError:
                pass
        poster = _first(e, P_POSTER) or _first(e, P_IMAGE)
        if poster:
            file_page = COMMONS_PAGE + quote(poster.replace(" ", "_"))
            credits.append(
                Credit(name="Wikimedia Commons", url=file_page, what="poster (see its licence)")
            )
        credits.append(
            Credit(name="Wikidata", url=f"https://www.wikidata.org/wiki/{qid}", what="details, CC0")
        )
        trailer = _first(e, P_YOUTUBE)
        today = date.today()
        genres = list(
            dict.fromkeys(_genre(g) for v in _values(e, P_GENRE) if (g := name_of(_qid(v))))
        )
        return MovieDetail(
            tmdb_id=int(ext_id), name=_label(e.get("labels")) or "",
            original_language=_first(lang, P_LANG_CODE) if lang else None,
            year=released.year if released else None, overview=overview,
            poster_url=_commons(poster), imdb_id=_first(e, P_IMDB), runtime=minutes,
            status=None if not released else "Released" if released <= today else "Planned",
            release_date=released, theatrical_date=released,
            genres=genres,
            alt_titles=[a["value"] for a in (e.get("aliases") or {}).get("en", [])][:20],
            certification=name_of(_qid(_first(e, P_RATING))),
            cast=cast,
            trailer_url=f"https://www.youtube.com/watch?v={trailer}" if trailer else None,
            credits=credits,
        )  # fmt: skip

    async def get_series(self, ext_id: str) -> SeriesDetail:
        tmdb_id = int(ext_id)
        qid = await self._item_by(P_TMDB_TV, str(tmdb_id))
        if qid is None:
            raise MetadataError("not_found", "Wikidata doesn't know this show: add a TMDB key "
                                "in Settings to look it up there")  # fmt: skip
        e = (await self._entities([qid], "claims")).get(qid) or {}
        maze_id = _first(e, P_TVMAZE)
        show: Any = None
        if maze_id:
            show = await self._tvmaze(f"/shows/{int(maze_id)}")
        for key, prop in (("thetvdb", P_TVDB), ("imdb", P_IMDB)):
            if show is None and (v := _first(e, prop)):
                try:
                    show = await self._tvmaze("/lookup/shows", **{key: v})
                except MetadataError as exc:
                    if exc.kind != "not_found":
                        raise
        if not show:
            raise MetadataError("not_found", "TVmaze doesn't have this show: add a TMDB key in "
                                "Settings to look it up there")  # fmt: skip
        sid = show["id"]
        full = await self._tvmaze(f"/shows/{sid}", **{"embed[]": ["episodes", "cast", "seasons"]})
        emb = full.get("_embedded") or {}
        try:
            images = await self._tvmaze(f"/shows/{sid}/images")
        except MetadataError:
            images = []
        try:
            akas = await self._tvmaze(f"/shows/{sid}/akas")
        except MetadataError:
            akas = []
        season_meta = {s.get("number"): s for s in emb.get("seasons") or []}
        by_season: dict[int, list[EpisodeDetail]] = {}
        for ep in emb.get("episodes") or []:
            if not isinstance(ep.get("season"), int) or not isinstance(ep.get("number"), int):
                continue  # specials without a number
            by_season.setdefault(ep["season"], []).append(EpisodeDetail(
                season=ep["season"], number=ep["number"], name=ep.get("name"),
                air_date=_date(ep.get("airdate")), runtime=ep.get("runtime"),
                still_url=_image(ep.get("image")), overview=_text(ep.get("summary")),
            ))  # fmt: skip
        seasons = []
        for n in sorted(by_season):
            meta = season_meta.get(n) or {}
            eps = sorted(by_season[n], key=lambda x: x.number)
            seasons.append(SeasonDetail(
                number=n, name=meta.get("name") or f"Season {n}",
                air_date=_date(meta.get("premiereDate")) or (eps[0].air_date if eps else None),
                episode_count=len(eps), episodes=eps, poster_url=_image(meta.get("image")),
            ))  # fmt: skip
        backdrops = [
            ((i.get("resolutions") or {}).get("original") or {}).get("url")
            for i in images
            if isinstance(i, dict) and i.get("type") == "background"
        ]
        cast = []
        for c in (emb.get("cast") or [])[:MAX_CAST]:
            p, ch = c.get("person") or {}, c.get("character") or {}
            if p.get("name"):
                cast.append(CastMember(name=p["name"], character=ch.get("name"),
                                       photo_url=(p.get("image") or {}).get("medium")))  # fmt: skip
        base = self._show_summary(full, tmdb_id)
        rating = (full.get("rating") or {}).get("average")
        status = full.get("status")
        ext = full.get("externals") or {}
        return SeriesDetail(
            **base.model_dump(exclude={"kind", "rating", "votes"}),
            imdb_id=ext.get("imdb"), tvdb_id=ext.get("thetvdb"),
            status={"Running": "Returning Series", "To Be Determined": "Returning Series",
                    "In Development": "In Production"}.get(status or "", status),
            ended=status == "Ended", runtime=full.get("averageRuntime") or full.get("runtime"),
            genres=list(full.get("genres") or []),
            alt_titles=[a["name"] for a in akas if isinstance(a, dict) and a.get("name")][:20],
            backdrop_urls=[u for u in backdrops if u][:8], seasons=seasons, cast=cast,
            rating=score(rating),
            credits=[Credit(name="TVmaze", url=full.get("url") or f"https://www.tvmaze.com/shows/{sid}",
                            what="show, episodes, pictures, CC BY-SA")],
        )  # fmt: skip

    # ---- in another language --------------------------------------------------------------

    async def local_text(
        self, kind: MediaKind, lang: str, *,
        tmdb_id: int | None = None, imdb_id: str | None = None, tvdb_id: int | None = None,
    ) -> LocalText:  # fmt: skip
        """The title's name and genres in ``lang`` from Wikidata, its summary from that
        language's Wikipedia, and (a show) its name there from TVmaze; empty where none."""
        ids = [(P_TMDB_MOVIE if kind == "movie" else P_TMDB_TV, tmdb_id), (P_IMDB, imdb_id)]
        if kind == "series":
            ids.append((P_TVDB, tvdb_id))
        item = None
        for prop, value in ids:
            if value and (item := await self._item_by(prop, str(value))):
                break
        out = LocalText()
        if item is None:
            return out
        # Wikipedia is by language ("pt", "zh"); Wikidata's labels by language and region
        # too ("pt-br", "zh-cn"): the region's first, else the language's
        base = lang.split("-")[0]
        wanted = list(dict.fromkeys([lang.lower(), base]))
        wiki = f"{base}wiki"

        def label(ent: dict[str, Any]) -> str | None:
            labels = ent.get("labels") or {}
            return next(
                (labels[c]["value"] for c in wanted if (labels.get(c) or {}).get("value")), None
            )

        data = await self._get(
            WIKIDATA_API, "Wikidata", action="wbgetentities", ids=item,
            props="labels|claims|sitelinks", languages="|".join(wanted), sitefilter=wiki,
            format="json",
        )  # fmt: skip
        e = (data.get("entities") or {}).get(item) or {}
        out.name = label(e)
        genres = [g for v in _values(e, P_GENRE) if (g := _qid(v))]
        if genres:
            labels = await self._get(
                WIKIDATA_API, "Wikidata", action="wbgetentities", ids="|".join(genres[:20]),
                props="labels", languages="|".join(wanted), format="json",
            )  # fmt: skip
            for g in genres[:20]:
                ent = (labels.get("entities") or {}).get(g) or {}
                name = label(ent) or ""
                # "SF映画" (SF film), "スリラーTVシリーズ": the genre itself, as in English
                if suffix := SOURCE_LANGUAGES[lang].genre_suffix:
                    name = suffix.sub("", name).strip()
                if name and name not in out.genres:
                    out.genres.append(name)
        if page := ((e.get("sitelinks") or {}).get(wiki) or {}).get("title"):
            try:
                summary = await self._get(
                    f"https://{base}.wikipedia.org/api/rest_v1/page/summary/"
                    + quote(page.replace(" ", "_"), safe=""),
                    "Wikipedia",
                    _headers={"Accept-Language": lang.lower()},  # (zh-cn: simplified)
                )
                out.overview = (summary.get("extract") or "").strip() or None
            except MetadataError:
                pass
        if kind == "series" and (maze := next(iter(_values(e, P_TVMAZE)), None)):
            try:
                akas = await self._tvmaze(f"/shows/{maze}/akas")
            except MetadataError:
                akas = []
            country = SOURCE_LANGUAGES[lang].country
            for a in akas if isinstance(akas, list) else []:
                if ((a.get("country") or {}).get("code") == country) and a.get("name"):
                    out.name = out.name or a["name"]
                    break
        return out

    async def get_changes(self, kind: MediaKind, since: datetime) -> list[str]:
        return []  # no change feed: titles are refreshed on their own schedule

    async def find_by_external_id(self, source: ExternalSource, value: str) -> TitleSummary | None:
        prop = P_IMDB if source == "imdb" else P_TVDB
        qid = await self._item_by(prop, value)
        if qid is None:
            return None
        e = (await self._entities([qid], "labels|claims")).get(qid) or {}
        for kind, p in (("movie", P_TMDB_MOVIE), ("series", P_TMDB_TV)):
            tmdb = _first(e, p)
            if tmdb and str(tmdb).isdigit():
                released = min((d for v in _values(e, P_DATE) if (d := _wd_date(v))), default=None)
                return TitleSummary(
                    kind=kind,
                    tmdb_id=int(tmdb),
                    name=_label(e.get("labels")) or "",
                    year=released.year if released else None,
                )
        return None


registry.register(OpenProvider)
