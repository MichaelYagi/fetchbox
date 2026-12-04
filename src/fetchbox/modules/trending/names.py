"""Reading a release name for Trending: which title it's of (the group's key, the title as
written, its year) and a detail to show (the episode, the album).

Movies and shows use the release parser. Music names follow no convention, so the artist
and album are a guess ("Artist - Album (2024) [FLAC]", "Artist-Album-WEB-2024-GRP"),
checked against MusicBrainz before anything is shown."""

from __future__ import annotations

import re
from dataclasses import dataclass

from fetchbox.modules.releases.decision import title_key
from fetchbox.modules.releases.music import norm, parse_music
from fetchbox.modules.releases.parser import ParsedRelease, latin, names_in, parse_release


@dataclass(frozen=True)
class Read:
    key: str  # the title it's of, as a lookup key
    label: str  # the title as written
    year: int | None = None
    detail: str | None = None  # S02E05, Season 2, an album's name
    quality: str | None = None
    artist: str | None = None  # music: the artist as written
    album: str | None = None  # music: the album as written


def _is_episode(p: ParsedRelease) -> bool:
    return bool(p.seasons or p.episodes or p.air_date or p.absolute_episodes or p.complete_series)


def read_video(kind: str, name: str) -> Read | None:
    """A movie's or a show's release (None: not one of this kind, a sample, unreadable)."""
    p = parse_release(name)
    if p.sample or not p.title.strip():
        return None
    episode = _is_episode(p)
    if (kind == "series") != episode:
        return None
    key = title_key(p.title)
    if not key:
        return None
    if kind == "movie":
        return Read(f"{key}|{p.year or ''}", p.title, p.year, None, p.quality)
    detail = None
    if len(p.seasons) == 1 and len(p.episodes) == 1:
        detail = f"S{p.seasons[0]:02d}E{p.episodes[0]:02d}"
    elif len(p.seasons) == 1 and not p.episodes:
        detail = f"Season {p.seasons[0]}"
    elif p.air_date:
        detail = p.air_date.isoformat()
    return Read(key, p.title, p.year, detail, p.quality)


def search_text(label: str) -> str:
    """What an unmatched title is searched for on Add: of a name in two scripts, the one in
    Latin letters ("殭屍搜尋中 / Zombie Sagashitemasu": Zombie Sagashitemasu), else as is."""
    return (
        next((n for n in names_in(label) if latin(n)), label) if len(names_in(label)) > 1 else label
    )


# where a music name's album ends: a year, a bracket, a format or source word
_ALBUM_END = re.compile(
    r"[\[(]|\b(19|20)\d{2}\b|\b(flac|mp3|aac|alac|ogg|opus|wav|web|cd|cdda|vinyl|lp|"
    r"\d{2,3}\s?kbps|\d{3}|v0|v2|24\s?bit|16\s?bit|24-\d{2,3}|hi-?res|lossless|"
    r"retail|promo|bonus|deluxe edition|remastered)\b",
    re.I,
)
_VARIOUS = {"va", "various", "various artists", "v a"}
_MANY = re.compile(
    r"\b(discography|complete (albums|works|collection)|collection|anthology box)\b", re.I
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(".", " ").replace("_", " ")).strip(" -\u2013\u2014:")


def split_music(name: str) -> tuple[str, str] | None:
    """A guess at (artist, album) from a music release name, or None."""
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", name.strip())  # a leading [tag]
    if " - " in text or " \u2013 " in text:  # a hyphen or an en dash
        artist, rest = re.split(" [-\u2013] ", text, maxsplit=1)
    elif text.count("-") >= 2:  # scene: Artist-Album-WEB-2024-GRP (words joined by _ or .)
        artist, rest = text.split("-", 1)
        rest = rest.replace("-", " - ", 1)
    else:
        return None
    m = _ALBUM_END.search(rest)
    album = _clean(rest[: m.start()] if m else rest)
    album = album.split(" - ")[0].strip()
    artist = _clean(artist)
    if not artist or not album or norm(artist) in _VARIOUS or len(album) < 2:
        return None
    if _MANY.search(album):  # a discography or a box of everything: not one album
        return None
    return artist, album


def read_music(name: str) -> Read | None:
    parts = split_music(name)
    if parts is None:
        return None
    artist, album = parts
    info = parse_music(name)
    if info.many_albums:  # a discography: not one album's
        return None
    key = f"{norm(artist)}|{norm(album)}"
    quality = None if info.quality == "Unknown-Audio" else info.quality
    return Read(key, artist, info.year, album, quality, artist=artist, album=album)
