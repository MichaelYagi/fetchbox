from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from fetchbox.core.errors import FieldError, ProblemError
from fetchbox.core.errors import problem_responses as pr
from fetchbox.core.idempotency import IdempotencyKey, idempotent
from fetchbox.core.state import State
from fetchbox.modules.auth.deps import CurrentPrincipal, require
from fetchbox.modules.releases.decision import Decision
from fetchbox.modules.releases.grabs import GrabsService
from fetchbox.modules.releases.models import Grab
from fetchbox.modules.releases.offered import offered
from fetchbox.modules.releases.rules import preview
from fetchbox.modules.releases.service import ReleasesService
from fetchbox.modules.system.config import RulesConfig
from fetchbox.modules.trending.router import FoundItem, merge_same, trending_item

router = APIRouter(prefix="/releases", tags=["releases"])
_read = [Depends(require("releases:read"))]


def _svc(request: Request) -> ReleasesService:
    svc: ReleasesService = request.app.state.releases
    return svc


class ReleaseOut(Decision):
    release_id: str = Field(description="Refer to this release when grabbing it (1 hour)")


class IndexerFailureOut(BaseModel):
    indexer_id: str
    indexer_name: str
    error: str


class InteractiveOut(BaseModel):
    wanted_item_id: str | None = Field(description="The movie or episode searched")
    title_id: str = ""
    season: int | None = Field(default=None, description="Set for a season search")
    indexers_searched: int
    releases: list[ReleaseOut] = Field(description="Best first; rejected ones last, with reasons")
    picks: list[str] = Field(description="release_ids an automatic search would grab")
    failures: list[IndexerFailureOut]


@router.get("", response_model=InteractiveOut, dependencies=_read, responses=pr(404, 409, 422))
async def interactive_search(
    request: Request,
    p: CurrentPrincipal,
    wanted_item_id: str | None = Query(None, min_length=1, description="A movie or an episode"),
    title_id: str | None = Query(None, min_length=1, description="With season: a season search"),
    season: int | None = Query(None, ge=0),
) -> InteractiveOut:
    """Search every enabled indexer now and return every result, scored and ranked: for
    one movie or episode (`wanted_item_id`), or a whole season (`title_id` + `season`,
    which also finds season packs; grabbing one covers every episode it contains)."""
    svc = _svc(request)
    if wanted_item_id:
        res = await svc.interactive(wanted_item_id, actor=p.actor())
    elif title_id and season is not None:
        res = await svc.interactive_season(title_id, season, actor=p.actor())
    else:
        raise ProblemError(
            422,
            "Validation Failed",
            "give wanted_item_id, or title_id and season",
            slug="validation",
            errors=[FieldError(field="query.wanted_item_id", message="required")],
        )
    by_decision = {
        id(d): rid for d, rid in zip(res.outcome.decisions, res.release_ids, strict=True)
    }
    releases = [
        ReleaseOut(**d.model_dump(), release_id=rid)
        for d, rid in zip(res.outcome.decisions, res.release_ids, strict=True)
    ]
    return InteractiveOut(
        wanted_item_id=res.wanted_item_id,
        title_id=res.title_id,
        season=res.season,
        indexers_searched=res.indexers,
        releases=releases,
        picks=[by_decision[id(d)] for d in res.outcome.picks],
        failures=[
            IndexerFailureOut(indexer_id=f.source_id, indexer_name=f.source_name, error=f.error)
            for f in res.outcome.failures
        ],
    )


# ---- what the indexers have, by any text (to download as it is) ---------------------------


class FailureOut(BaseModel):
    indexer: str
    error: str


class FoundOut(BaseModel):
    indexers_searched: int
    failures: list[FailureOut]
    folder: str | None = Field(description="Where Other downloads go (None: the client's own)")
    items: list[FoundItem] = Field(
        description="As Trending's items, busiest first, each with its releases (best first): "
        "one with a title (summary, artist, hit) is added as usual; one without, unidentified, "
        "is downloaded as it is"
    )


@router.get("/find", response_model=FoundOut, dependencies=_read)
async def find_releases(
    request: Request,
    q: str = Query(min_length=2, max_length=200, description="Any text"),
    kind: str = Query("movie", max_length=40, description="movie, series, music, a plugin kind"),
) -> FoundOut:
    """Search every enabled indexer for any text: what they have, as titles. A title
    Fetchbox recognises is added as usual; one it doesn't can be downloaded as it is."""
    trending = request.app.state.trending
    cats = next((c for k, _, c in trending.kinds() if k == kind), ())
    svc = _svc(request)
    n, found, failures = await svc.find_text(q.strip(), kind, tuple(cats))
    owned: dict[str, dict[str, str]] = {}
    items = []
    for g, members, m, gk in await trending.identify(kind, found):
        if gk not in owned:
            owned[gk] = await trending.owned(gk)
        item = trending_item(g, m or {}, owned[gk], unidentified=not m, kind=gk)
        items.append(
            FoundItem(**item.model_dump(), offered=[offered(svc, c, kind) for c in members])
        )
    for gk in {i.kind for i in items if i.unidentified}:
        maybe = await trending.guesses(
            gk, [i.key for i in items if i.unidentified and i.kind == gk]
        )
        for i in items:
            if i.kind == gk:
                i.guesses = maybe.get(i.key, [])
    return FoundOut(
        indexers_searched=n,
        failures=[FailureOut(indexer=f.source_name, error=f.error) for f in failures],
        folder=await request.app.state.downloads.other_folder(),
        items=merge_same(items),
    )


# ---- grabs --------------------------------------------------------------------------------

grabs_router = APIRouter(tags=["releases"])
_write = [Depends(require("releases:write"))]


class GrabIn(BaseModel):
    release_id: str = Field(description="From GET /releases")
    wanted_item_ids: list[str] | None = Field(
        default=None, description="Defaults to the item the search was for"
    )
    reason: Literal["manual", "rss", "search", "upgrade"] = "manual"
    allow_rejected: bool = Field(default=False, description="Grab even though it was rejected")


class GrabOut(BaseModel):
    id: str
    release_title: str
    info_hash: str | None
    indexer_id: str | None
    reason: str
    score: int | None
    actor: str
    wanted_item_ids: list[str]
    release: dict[str, Any] = Field(description="Snapshot of the decision at grab time")
    created_at: datetime


def _grab_out(g: Grab, items: list[str]) -> GrabOut:
    return GrabOut(
        id=g.id,
        release_title=g.release_title,
        info_hash=g.info_hash,
        indexer_id=g.indexer_id,
        reason=g.reason,
        score=g.score,
        actor=g.actor,
        wanted_item_ids=items,
        release=g.release,
        created_at=g.created_at,
    )


def _grabs(request: Request) -> GrabsService:
    svc: GrabsService = request.app.state.grabs
    return svc


@grabs_router.post(
    "/grabs",
    response_model=GrabOut,
    status_code=201,
    dependencies=_write,
    responses={
        200: {"description": "Already grabbed: the existing grab"},
        **pr(404, 409, 410, 422),
    },
)
async def create_grab(
    body: GrabIn,
    request: Request,
    state: State,
    p: CurrentPrincipal,
    idempotency_key: IdempotencyKey = None,
) -> Response:
    """Grab a release from a recent interactive search. Moves the items to `grabbed`."""

    async def run() -> Response:
        grab, created = await _svc(request).grab(
            body.release_id,
            wanted_item_ids=body.wanted_item_ids,
            reason=body.reason,
            allow_rejected=body.allow_rejected,
            actor=p.actor(),
        )
        _, items = await _grabs(request).get(grab.id)
        out = _grab_out(grab, items).model_dump(mode="json")
        return JSONResponse(
            out,
            status_code=201 if created else 200,
            headers={"Location": f"/api/v1/grabs/{grab.id}"},
        )

    return await idempotent(state.db, request, actor_id=p.id, key=idempotency_key, run=run)


@grabs_router.get("/grabs", response_model=list[GrabOut], dependencies=_read)
async def list_grabs(request: Request, wanted_item_id: str = Query(min_length=1)) -> list[GrabOut]:
    """Grabs for one wanted item, newest first."""
    return [_grab_out(g, i) for g, i in await _grabs(request).for_wanted(wanted_item_id)]


@grabs_router.get("/grabs/{grab_id}", response_model=GrabOut, dependencies=_read, responses=pr(404))
async def get_grab(grab_id: str, request: Request) -> GrabOut:
    return _grab_out(*await _grabs(request).get(grab_id))


# ---- blocklist ----------------------------------------------------------------------------


class BlockIn(BaseModel):
    release_id: str | None = Field(default=None, description="Block a release from a search")
    title_id: str | None = None
    info_hash: str | None = Field(default=None, pattern="^[0-9a-fA-F]{40}$")
    guid: str | None = Field(default=None, max_length=2000)
    release_title: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=500)


class BlockOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title_id: str | None
    info_hash: str | None
    guid: str | None
    release_title: str | None
    indexer_id: str | None
    reason: str | None
    created_at: datetime


@grabs_router.get("/blocklist", response_model=list[BlockOut], dependencies=_read)
async def list_blocklist(request: Request, title_id: str | None = None) -> list[BlockOut]:
    return [BlockOut.model_validate(b) for b in await _grabs(request).blocklist(title_id)]


@grabs_router.post(
    "/blocklist",
    response_model=BlockOut,
    status_code=201,
    dependencies=_write,
    responses={200: {"description": "Already blocklisted"}, **pr(410, 422)},
)
async def add_blocklist(body: BlockIn, request: Request, p: CurrentPrincipal) -> Response:
    """Never grab this release again (for its title, or everywhere without a title)."""
    fields = body.model_dump(exclude={"release_id"})
    if body.release_id:
        hit = _svc(request).cached(body.release_id)
        if hit is None:
            raise ProblemError(410, "Gone", "release is unknown or expired", slug="release-expired")
        c = hit.decision.candidate
        wanted = await request.app.state.media.get_wanted(hit.wanted_item_id)
        fields.update(
            title_id=body.title_id or wanted.title_id,
            info_hash=body.info_hash or c.info_hash,
            guid=body.guid or c.guid,
            release_title=body.release_title or c.title,
        )
        indexer_id = c.source_id or None
    else:
        indexer_id = None
    entry, created = await _grabs(request).block(**fields, indexer_id=indexer_id, actor=p.actor())
    return JSONResponse(
        BlockOut.model_validate(entry).model_dump(mode="json"), status_code=201 if created else 200
    )


@grabs_router.delete(
    "/blocklist/{entry_id}", status_code=204, dependencies=_write, responses=pr(404)
)
async def delete_blocklist(entry_id: str, request: Request, p: CurrentPrincipal) -> Response:
    await _grabs(request).unblock(entry_id, actor=p.actor())
    return Response(status_code=204)


# ---- Download rules ------------------------------------------------------------------------

rules_router = APIRouter(prefix="/download-rules", tags=["releases"])


class RulesPreviewIn(BaseModel):
    kind: str = Field(
        min_length=2, max_length=10, description="movie, series, music, or a plugin's"
    )
    rules: RulesConfig | None = Field(
        default=None, description="Rules to try (unsaved); empty: the saved ones"
    )
    titles: list[str] | None = Field(
        default=None, max_length=200, description="Release names to try; empty: recent ones"
    )


class RulesPreviewRow(BaseModel):
    title: str
    rejected: str | None = Field(description="Why the rules would never take it")
    bonus: int = Field(description="What Prefer words and patterns add to its rank")
    matched: list[str]


@rules_router.post("/preview", response_model=list[RulesPreviewRow], dependencies=_read)
async def preview_rules(body: RulesPreviewIn, request: Request) -> list[RulesPreviewRow]:
    """What some Download rules (saved, or a draft) make of release names: recent ones of
    that media type, or the ones given."""
    svc = _svc(request)
    rules = body.rules or request.app.state.config.current.rules
    titles = body.titles if body.titles is not None else await svc.recent_names(body.kind)
    return [RulesPreviewRow(**r) for r in preview(rules, body.kind, titles)]
