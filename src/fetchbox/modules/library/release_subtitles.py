"""The subtitle files a release comes with: which belong to a video, in which language, and
the name each gets beside it in the library (Plex's way: ``Movie (2020).en.srt``,
``.en.forced.srt``, ``.en.sdh.srt``, a second one ``.en.2.srt``).

A subtitle file belongs to a video when its name starts with the video's (``Show.S01E01.en.srt``),
when it's in a folder named after the video (``Subs/Show.S01E01/2_English.srt``), when it
names the same episode (``S01E01``), or, not being another video's, to a movie (or the
release's only episode). Its language
is read from its name (``eng``, ``en``, ``English``, ``pt-BR``), else its folder's; one with
no language in its name is kept only when it's the video's only subtitle file, as the first
of your languages (almost always what it is: a guess among several would mislabel them)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise
from pathlib import PurePosixPath

from fetchbox.core.languages import NAMES, language_code

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx")
MAX_SIZE = 100 * 1024 * 1024  # a subtitle file bigger than this isn't one

_SPLIT = re.compile(r"[\s._\-\[\]()]+")
_EPISODE = re.compile(r"s(\d{1,2})[ ._-]?e(\d{1,3})", re.I)
_FORCED = {"forced", "foreign"}
_SDH = {"sdh", "cc", "hearing", "impaired", "hi"}


@dataclass(frozen=True)
class Keep:
    path: str  # in the download
    suffix: str  # its name beside the video: "en.srt", "en.forced.srt", "en.2.srt"


def _p(path: str) -> PurePosixPath:
    return PurePosixPath(path.replace("\\", "/"))


def is_subtitle(path: str) -> bool:
    p = _p(path)
    return p.suffix.lower() in SUBTITLE_EXTS and "sample" not in (x.lower() for x in p.parts)


def _episode(path: str) -> tuple[int, int] | None:
    m = _EPISODE.search(_p(path).name)
    return (int(m[1]), int(m[2])) if m else None


def _named_for(sub: str, video: str) -> bool:
    """Named after the video, or in a folder named after it."""
    s, stem = _p(sub), _p(video).stem.lower()
    if s.name.lower().startswith(stem + ".") or s.stem.lower() == stem:
        return True
    return any(part.lower() == stem for part in s.parent.parts)


def _belongs(sub: str, video: str, others: list[str], loose: bool) -> bool:
    if _named_for(sub, video):
        return True
    if any(_named_for(sub, o) for o in others):
        return False  # another video's
    ep = _episode(video)
    if ep is not None and _episode(sub) is not None:
        return _episode(sub) == ep
    return loose


def _words(text: str) -> list[str]:
    return [w for w in _SPLIT.split(text.lower()) if w]


def _language(words: list[str], *, short_ok: bool) -> str | None:
    """The language among ``words`` ("pt-br" written as two words too). In a long name
    (``short_ok`` false: a title's words, where "it", "cat" or "the" are words, not
    languages) a code counts only in its last two words, a language's name anywhere."""
    for a, b in pairwise(words):
        if (code := language_code(f"{a}-{b}")) and "-" in code:
            return code
    for w in words if short_ok else words[-2:]:
        if code := language_code(w):
            return code
    if not short_ok:
        for w in words:
            if code := NAMES.get(w):
                return code
    return None


def describe(sub: str, video: str) -> tuple[str | None, bool, bool]:
    """(language, forced, hearing impaired) of a subtitle file, from its name."""
    s, stem = _p(sub), _p(video).stem.lower()
    name = s.stem.lower()
    if name.startswith(stem + "."):  # Show.S01E01.eng.forced: only what follows the name
        words, short_ok = _words(name[len(stem) + 1 :]), True
    elif name == stem:
        words, short_ok = [], True
    else:  # 2_English, English.sdh, Show.S01E01.English (its own name)
        words = _words(name)
        short_ok = len(words) <= 3
    # "hi" is hearing impaired beside a language (en.hi), Hindi on its own
    lang = _language([w for w in words if w != "hi"], short_ok=short_ok)
    hindi = lang is None and "hi" in words and short_ok
    if hindi:
        lang = "hi"
    if lang is None:  # the folder may say it: Subs/English/1.srt
        lang = _language(_words(s.parent.name), short_ok=False)
    flags = set(words) - ({"hi"} if hindi else set())
    return lang, bool(_FORCED & flags), bool(_SDH & flags)


def pick(
    files: list[str], video: str, videos: list[str], languages: list[str], *, movie: bool
) -> list[Keep]:
    """The release's subtitle files to keep beside ``video`` (one of ``videos``, the
    release's videos), in ``languages`` (codes; the first is the main one). A movie's
    release takes the subtitles not named for another video (extras); an episode's, those
    for its episode, or all when it's the release's only video."""
    if not languages:
        return []
    others = [v for v in videos if v != video]
    loose = movie or not others
    subs = [f for f in files if is_subtitle(f) and _belongs(f, video, others, loose)]
    if not subs:
        return []
    # a .sub and its .idx are one subtitle: grouped by folder and name
    groups: dict[tuple[str, str], list[str]] = {}
    for f in subs:
        p = _p(f)
        groups.setdefault((str(p.parent).lower(), p.stem.lower()), []).append(f)
    found: list[tuple[str, bool, bool, list[str]]] = []
    for members in groups.values():
        lang, forced, sdh = describe(members[0], video)
        if lang is None and len(groups) == 1:
            lang = languages[0]  # its only subtitle: in your main language
        if lang in languages:
            found.append((lang, forced, sdh, sorted(members)))
    found.sort(key=lambda x: (languages.index(x[0]), x[1], x[2], x[3][0].lower()))
    out: list[Keep] = []
    taken: set[str] = set()
    for lang, forced, sdh, members in found:
        base = lang + (".forced" if forced else "") + (".sdh" if sdh else "")
        name, n = base, 1
        while name in taken:
            n += 1
            name = f"{base}.{n}"
        taken.add(name)
        out.extend(Keep(m, f"{name}{_p(m).suffix.lower()}") for m in members)
    return out
