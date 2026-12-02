from __future__ import annotations

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from fetchbox.core.db import Base


class CompatId(Base):
    """A number for each thing the Sonarr/Radarr APIs name by number (a series, movie,
    episode, file, quality profile, root folder), kept so it never changes."""

    __tablename__ = "compat_id"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(12))
    ref: Mapped[str] = mapped_column(String(64))

    __table_args__ = (UniqueConstraint("kind", "ref", name="uq_compat_id_kind_ref"),)
