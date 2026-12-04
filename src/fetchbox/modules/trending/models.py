"""What Trending remembers: each release seen in an indexer's newest-releases feed (with
the most people seen on it), and what each group of releases was matched to."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from fetchbox.core.db import Base, IdMixin, UTCDateTime, utcnow


class TrendingRelease(IdMixin, Base):
    """A release seen in a feed: its kind, the title it's of (``key``), and the most
    people seen downloading (leechers), sharing (seeders) or having fetched it (grabs)."""

    __tablename__ = "trending_release"
    __table_args__ = (
        UniqueConstraint("kind", "source_id", "name", name="uq_trending_release"),
        Index("ix_trending_release_kind_key", "kind", "key"),
    )

    kind: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(300))  # the title it's of, as a lookup key
    source_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(Text)  # the release name
    label: Mapped[str] = mapped_column(Text)  # the title as written: "Dune Part Two"
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)  # S02E05, an album
    quality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    leechers: Mapped[int] = mapped_column(Integer, default=0)  # the most seen
    seeders: Mapped[int] = mapped_column(Integer, default=0)
    grabs: Mapped[int] = mapped_column(Integer, default=0)
    # which title it is, when the indexer says (more sure than its name)
    imdb_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # the release as the indexer gave it (its link or magnet): to download one by hand
    release: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class TrendingMatch(IdMixin, Base):
    """What a group of releases is: the movie, show, artist or plugin title it was matched
    to (``found``: what Add shows for it), or that nothing was found (tried again later)."""

    __tablename__ = "trending_match"
    __table_args__ = (UniqueConstraint("kind", "key", name="uq_trending_match"),)

    kind: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(300))
    matched: Mapped[bool] = mapped_column(Boolean, default=False)
    found: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    tried_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
