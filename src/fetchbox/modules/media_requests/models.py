from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from fetchbox.core.db import Base, IdMixin, UTCDateTime, utcnow


class MediaRequest(IdMixin, Base):
    """One person's request for a movie, show or artist.

    ``state``: pending (waiting for an admin), approved (added; its title then says where
    it is), declined, cancelled (by them, while pending), removed (its time was up, or
    removed early), done (their time was up but the title stays: someone else's request
    or an admin keeps it).
    """

    __tablename__ = "media_request"

    user_id: Mapped[str] = mapped_column(
        String(26), ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))  # movie, series, music
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mbid: Mapped[str | None] = mapped_column(String(36), nullable=True)  # an artist's
    name: Mapped[str] = mapped_column(String(500))
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    poster_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    overview: Mapped[str | None] = mapped_column(Text, nullable=True)
    # how: profile_id, monitor_mode (shows), minimum_availability (movies), artist_mode
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="discover")  # or watchlist
    # how long it's kept once it's here: watched (until they've watched it), days, forever
    keep: Mapped[str] = mapped_column(String(10), default="watched")
    keep_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(12), default="pending")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # declined: why
    title_id: Mapped[str | None] = mapped_column(String(26), nullable=True, index=True)
    # the title was already in the library when this was approved: never removed for it
    owned_before: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    available_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    watched_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    warned_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    keep_asked: Mapped[bool] = mapped_column(Boolean, default=False)  # "Ask to keep"
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # removed: what Restore needs (the title's settings; each file, recycled from where)
    restore: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    __table_args__ = (Index("ix_media_request_state", "state"),)


class UserNotice(IdMixin, Base):
    """A line in someone's notifications (the bell): approved, declined, available,
    leaving soon, removed; for admins, new requests and asks to keep."""

    __tablename__ = "user_notice"

    user_id: Mapped[str] = mapped_column(
        String(26), ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(24))
    text: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(26), nullable=True)
    title_id: Mapped[str | None] = mapped_column(String(26), nullable=True)
    poster_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
