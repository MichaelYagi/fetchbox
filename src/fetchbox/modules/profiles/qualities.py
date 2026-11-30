"""The quality catalog: every quality name the parser can produce, in base order.

Names are what ``releases.parser.quality_name`` returns. Profiles arrange these into a
ladder of tiers; the catalog only provides the names, a stable base order (used for
display and for sorting within a tier) and default size bounds.

Size bounds are MB per minute of runtime, like Radarr/Sonarr "quality definitions":
a 2-hour movie at 1080p WEB between 4 and 137 MB/min is 0.5-16 GB. ``None`` means
unbounded. Profiles may override them per quality.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field, model_validator


@dataclass(frozen=True)
class Quality:
    name: str
    resolution: int | None
    min_mb_per_min: float
    max_mb_per_min: float | None
    preferred_mb_per_min: float | None = None  # the ideal size: closest wins among equals


def _q(
    name: str, res: int | None, lo: float, hi: float | None, ideal: float | None = None
) -> Quality:
    return Quality(name, res, lo, hi, ideal)


def _gb(
    lo: float, ideal: float | None, hi: float | None
) -> tuple[float, float | None, float | None]:
    """Sizes as GB for a 2-hour movie (how the settings show them: 1 GB = 1024 MB) to MB
    per minute."""

    def per(gb: float) -> float:
        return gb * 1024 / 120

    return (
        per(lo),
        (per(ideal) if ideal is not None else None),
        (per(hi) if hi is not None else None),
    )


def _v(name: str, res: int | None, lo: float, ideal: float | None, hi: float | None) -> Quality:
    """A video quality, its sizes in GB for a 2-hour movie: smallest, ideal, largest."""
    mn, pref, mx = _gb(lo, ideal, hi)
    return Quality(name, res, mn, mx, pref)


CATALOG: tuple[Quality, ...] = (
    _q("Unknown", None, 0, None),
    _q("WORKPRINT", None, 0, 100),
    _q("CAM", None, 0, 100),
    _q("TELESYNC", None, 0, 100),
    _q("TELECINE", None, 0, 100),
    _q("REGIONAL", 480, 0, 100),
    _q("DVDSCR", 480, 0, 100),
    _v("SDTV", 480, 0.3, 0.7, 2),
    _v("DVD", 480, 0.7, 1.5, 4.5),
    _v("Unknown-480p", 480, 0.4, 1, 2.5),
    _v("WEBRip-480p", 480, 0.4, 1, 2.5),
    _v("WEBDL-480p", 480, 0.4, 1, 2.5),
    _v("Bluray-480p", 480, 0.7, 1.5, 4.5),
    _v("Bluray-576p", 576, 0.8, 2, 5),
    _v("DVD-Remux", 480, 3, 6, 9),
    _v("Unknown-720p", 720, 0.7, 2, 4),
    _v("HDTV-720p", 720, 0.7, 1.5, 3),
    _v("WEBRip-720p", 720, 0.7, 2, 4),
    _v("WEBDL-720p", 720, 0.7, 2, 4),
    _v("Bluray-720p", 720, 2, 4, 7),
    _q("Raw-HD", 1080, 4, None),
    _v("Unknown-1080p", 1080, 1, 4, 8),
    _v("HDTV-1080p", 1080, 1, 3, 6),
    _v("WEBRip-1080p", 1080, 1, 4, 8),
    _v("WEBDL-1080p", 1080, 1, 4, 8),
    _v("Bluray-1080p", 1080, 4, 8, 15),
    _v("Remux-1080p", 1080, 15, 25, 40),
    _v("Unknown-2160p", 2160, 10, 20, 50),
    _v("HDTV-2160p", 2160, 10, 20, 50),
    _v("WEBRip-2160p", 2160, 10, 20, 50),
    _v("WEBDL-2160p", 2160, 10, 20, 50),
    _v("Bluray-2160p", 2160, 15, 30, 60),
    _v("Remux-2160p", 2160, 40, 60, 100),
    _q("BR-DISK", None, 20, None),
    # Music, worst first. Size bounds are MB per minute of the album's running time.
    _q("Unknown-Audio", None, 0, None),
    _q("MP3-128", None, 0.6, 1.4),
    _q("MP3-192", None, 0.9, 2.0),
    _q("MP3-256", None, 1.2, 2.6),
    _q("MP3-VBR-V2", None, 0.8, 2.2),
    _q("AAC", None, 0.5, 3.2),
    _q("MP3-VBR-V0", None, 1.1, 2.8),
    _q("MP3-320", None, 1.8, 3.4),
    _q("ALAC", None, 2.5, 16),
    _q("FLAC", None, 2.5, 16),
    _q("FLAC-24bit", None, 5, 70),
)
AUDIO: frozenset[str] = frozenset(
    {"Unknown-Audio", "MP3-128", "MP3-192", "MP3-256", "MP3-VBR-V2", "AAC", "MP3-VBR-V0",
     "MP3-320", "ALAC", "FLAC", "FLAC-24bit"}
)  # fmt: skip


def media_of(quality: str) -> str:
    """'music' for audio qualities, 'video' for the rest."""
    return "music" if quality in AUDIO else "video"


BY_NAME: dict[str, Quality] = {q.name: q for q in CATALOG}
RANK: dict[str, int] = {q.name: i for i, q in enumerate(CATALOG)}


class SizeLimit(BaseModel):
    """Per-quality override, MB per minute of runtime."""

    min: float = Field(ge=0)
    preferred: float | None = Field(default=None, ge=0)
    max: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> SizeLimit:
        if self.max is not None and self.max < self.min:
            raise ValueError("max must be >= min")
        if self.preferred is not None and not (
            self.min <= self.preferred <= (self.max if self.max is not None else self.preferred)
        ):
            raise ValueError("preferred must be between min and max")
        return self


def default_size(name: str) -> SizeLimit:
    q = BY_NAME[name]
    return SizeLimit(min=q.min_mb_per_min, preferred=q.preferred_mb_per_min, max=q.max_mb_per_min)


def scaled(limit: SizeLimit, allowance: float) -> SizeLimit:
    """A limit times a media type's size allowance (TV: 1.5 by default)."""
    if allowance == 1:
        return limit
    return SizeLimit(
        min=limit.min * allowance,
        preferred=None if limit.preferred is None else limit.preferred * allowance,
        max=None if limit.max is None else limit.max * allowance,
    )


def size_ok(limit: SizeLimit, size_bytes: int, runtime_minutes: int) -> bool:
    if runtime_minutes <= 0:
        return True  # unknown runtime: don't reject on size
    mb_per_min = size_bytes / 1_000_000 / runtime_minutes
    return mb_per_min >= limit.min and (limit.max is None or mb_per_min <= limit.max)
