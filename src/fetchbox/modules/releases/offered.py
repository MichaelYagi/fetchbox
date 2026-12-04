"""A release offered to download as it is, with no title (Other downloads): from a search
of the indexers by any text, or Trending's titles Fetchbox couldn't identify."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from fetchbox.modules.releases.parser import parse_release
from fetchbox.modules.releases.service import ReleasesService
from fetchbox.providers.indexers import ReleaseCandidate


class OfferedOut(BaseModel):
    """A release to download as it is (no title)."""

    release_id: str = Field(description="POST /downloads/other with it (1 hour)")
    name: str
    indexer: str
    size: int | None
    downloading: int | None = Field(description="Leechers")
    sharing: int | None = Field(description="Seeders")
    grabs: int | None = Field(description="Usenet: times fetched")
    quality: str | None = Field(description="As its name says (movies and TV)")
    protocol: Literal["torrent", "usenet"]
    published_at: datetime | None
    info_url: str | None = Field(description="The indexer's page for it")


def offered(svc: ReleasesService, c: ReleaseCandidate, kind: str) -> OfferedOut:
    """Offer a release to download (kept an hour under its release_id)."""
    return OfferedOut(
        release_id=svc.offered.put(c, kind),
        name=c.title,
        indexer=c.source_name,
        size=c.size,
        downloading=c.leechers,
        sharing=c.seeders,
        grabs=c.grabs,
        quality=parse_release(c.title).quality if kind in ("movie", "series") else None,
        protocol=c.protocol,
        published_at=c.published_at,
        info_url=c.info_url,
    )
