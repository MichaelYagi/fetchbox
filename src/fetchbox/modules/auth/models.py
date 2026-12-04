from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from fetchbox.core.concurrency import VersionMixin
from fetchbox.core.db import Base, IdMixin, UTCDateTime, utcnow


class AppUser(IdMixin, Base):
    """Someone who signs in. The first is the admin (who runs Fetchbox); an admin can add
    more: other admins, or requesters (friends and family), who only ask for movies, shows
    and music (Discover, My requests) and see nothing else."""

    __tablename__ = "app_user"

    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    role: Mapped[str] = mapped_column(String(16), default="admin", server_default="admin")
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # switched off: can't sign in or request (nothing of theirs is removed)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # a requester's requests start without asking the admin
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # may pick "Keep forever" for a request (else only until watched / for some days)
    keep_forever: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # the media kinds they may request (movie, series, music); None: every one
    kinds: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # an invite not yet used: sha256 of its link's token, and until when it works
    invite_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # who they are on the media server (chosen by an admin from its users): what they've
    # watched, which libraries they see. Not how they sign in (see UserLogin)
    media_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    media_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media_user_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)  # (invites)
    # their notifications (the bell) also reach them: by email (to ``email``), and pushed
    # to an ntfy topic (https://ntfy.sh/their-topic, or your own ntfy server)
    notify_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ntfy_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # the language they read Fetchbox in ("ja"); None: English
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)


class UserLogin(IdMixin, Base):
    """Another way someone signs in, besides their password: their Plex account (on
    plex.tv), or their Jellyfin or Emby account (checked by the server). Only when an
    admin turned that way on (Settings: requests.sign_in); a password needs none."""

    __tablename__ = "user_login"

    user_id: Mapped[str] = mapped_column(
        String(26), ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))  # plex, jellyfin, emby
    external_id: Mapped[str] = mapped_column(String(64))  # their id there
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)  # sealed (a token)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    __table_args__ = (UniqueConstraint("kind", "external_id", name="uq_user_login_kind"),)


class ApiKey(IdMixin, VersionMixin, Base):
    __tablename__ = "api_key"

    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    key_hash: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(JSON)
    created_by: Mapped[str | None] = mapped_column(String(26), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_used_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AuthSession(IdMixin, Base):
    """Web UI login session. Only a SHA-256 of the cookie token is stored."""

    __tablename__ = "auth_session"

    user_id: Mapped[str] = mapped_column(
        String(26), ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "Remember me": kept 14 days after its last use (its cookie renewed); otherwise it
    # ends with the browser (or after 12 idle hours)
    persistent: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
