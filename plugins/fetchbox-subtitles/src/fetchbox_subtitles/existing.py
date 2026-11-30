"""Subtitles a file already has: a subtitle file beside it in a language (``Movie.en.srt``,
``Movie.eng.srt``, ``Movie.English.sdh.srt``), or a subtitle track inside it (MKV). Those
count as there: nothing is downloaded for them, and nothing overwrites them.

A forced track or file (signs and foreign dialogue only) doesn't count. Read-only: nothing
here changes a file."""

from __future__ import annotations

from pathlib import Path

from fetchbox_subtitles.languages import LANGUAGES

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".sup", ".idx")

# OpenSubtitles' codes -> the other ways a language is written in file names and in MKV
# tracks (ISO 639-2, both forms; BCP 47; the name)
_OTHER: dict[str, tuple[str, ...]] = {
    "ar": ("ara",), "bg": ("bul",), "bn": ("ben",), "ca": ("cat",), "cs": ("cze", "ces"),
    "da": ("dan",), "de": ("ger", "deu"), "el": ("gre", "ell"), "en": ("eng",),
    "es": ("spa", "es-es"), "ea": ("es-419", "es-mx", "spa-la"), "et": ("est",),
    "eu": ("baq", "eus"), "fa": ("per", "fas"), "fi": ("fin",), "fr": ("fre", "fra"),
    "gl": ("glg",), "he": ("heb",), "hi": ("hin",), "hr": ("hrv",), "hu": ("hun",),
    "id": ("ind",), "is": ("ice", "isl"), "it": ("ita",), "ja": ("jpn",), "ko": ("kor",),
    "lt": ("lit",), "lv": ("lav",), "mk": ("mac", "mkd"), "ms": ("may", "msa"),
    "nl": ("dut", "nld"), "no": ("nor", "nob", "nb"), "pl": ("pol",),
    "pt-br": ("pob", "pt-br", "ptbr"), "pt-pt": ("por", "pt", "pt-pt"), "ro": ("rum", "ron"),
    "ru": ("rus",), "sk": ("slo", "slk"), "sl": ("slv",), "sq": ("alb", "sqi"),
    "sr": ("srp",), "sv": ("swe",), "ta": ("tam",), "th": ("tha",), "tl": ("tgl", "fil"),
    "tr": ("tur",), "uk": ("ukr",), "ur": ("urd",), "vi": ("vie",),
    "zh-cn": ("chi", "zho", "zh", "zh-hans", "chs"), "zh-tw": ("zh-hant", "cht"),
}  # fmt: skip


def names(lang: str) -> set[str]:
    """Every way ``lang`` (an OpenSubtitles code) may be written, lowercase."""
    out = {lang.lower(), *(x.lower() for x in _OTHER.get(lang, ()))}
    if lang in LANGUAGES:
        out.add(LANGUAGES[lang].split(" (")[0].lower())  # "english", "portuguese"
    return out


def _codes(written: str, wanted: list[str]) -> set[str]:
    w = written.lower().replace("_", "-")
    return {lang for lang in wanted if w in names(lang)}


def beside(video: Path, wanted: list[str]) -> set[str]:
    """The wanted languages with a subtitle file beside ``video`` already."""
    try:
        siblings = list(video.parent.iterdir())
    except OSError:
        return set()
    stem = video.stem.lower()
    found: set[str] = set()
    for p in siblings:
        name = p.name.lower()
        if p == video or not name.startswith(stem + ".") or not name.endswith(SUBTITLE_EXTS):
            continue
        parts = name[len(stem) + 1 : name.rfind(".")].split(".")  # "en", "eng.sdh"
        if "forced" in parts:
            continue  # signs and foreign dialogue only
        for part in parts:
            found |= _codes(part, wanted)
    return found


# ---- inside an MKV: its subtitle tracks' languages -----------------------------------------

_SEGMENT, _CLUSTER, _TRACKS, _ENTRY = 0x18538067, 0x1F43B675, 0x1654AE6B, 0xAE
_TYPE, _LANG, _BCP47, _FORCED = 0x83, 0x22B59C, 0x22B59D, 0x55AA
_SUBTITLE = 17
_READ = 4 * 1024 * 1024  # the tracks come before the video data: the start is enough


def _vint(b: bytes, i: int, *, keep_marker: bool) -> tuple[int, int]:
    """An EBML variable-size integer at ``i``: (value, its length); (-1, 1) on bad data."""
    if i >= len(b) or b[i] == 0:
        return -1, 1
    first = b[i]
    n = 8 - first.bit_length() + 1
    if i + n > len(b):
        return -1, n
    v = first if keep_marker else first & (0xFF >> n)
    for x in b[i + 1 : i + n]:
        v = (v << 8) | x
    return v, n


def _elements(b: bytes, start: int, end: int):  # type: ignore[no-untyped-def]
    i = start
    while i < end:
        eid, n1 = _vint(b, i, keep_marker=True)
        size, n2 = _vint(b, i + n1, keep_marker=False)
        if eid < 0 or size < 0:
            return
        body = i + n1 + n2
        unknown = size == (1 << (7 * n2)) - 1  # "unknown size": runs to the end
        yield eid, body, (end if unknown else min(body + size, end))
        if unknown:
            return
        i = body + size


def inside(video: Path, wanted: list[str]) -> set[str]:
    """The wanted languages with a subtitle track inside ``video`` (MKV; others: none)."""
    if video.suffix.lower() not in (".mkv", ".mka", ".webm"):
        return set()
    try:
        with video.open("rb") as fh:
            b = fh.read(_READ)
    except OSError:
        return set()
    found: set[str] = set()
    for eid, body, end in _elements(b, 0, len(b)):
        if eid != _SEGMENT:
            continue
        for sid, sbody, send in _elements(b, body, end):
            if sid == _CLUSTER:
                return found  # the video data: no tracks after this
            if sid != _TRACKS:
                continue
            for tid, tbody, tend in _elements(b, sbody, send):
                if tid != _ENTRY:
                    continue
                # a track without a language: unknown (MKV's rule makes it English; a wrong
                # guess would keep the subtitles you want from being fetched)
                kind, lang, bcp47, forced = 0, "", "", False
                for fid, fbody, fend in _elements(b, tbody, tend):
                    raw = b[fbody:fend]
                    if fid == _TYPE:
                        kind = int.from_bytes(raw, "big")
                    elif fid == _LANG:
                        lang = raw.decode("ascii", "replace").strip("\0")
                    elif fid == _BCP47:
                        bcp47 = raw.decode("ascii", "replace").strip("\0")
                    elif fid == _FORCED:
                        forced = int.from_bytes(raw, "big") == 1
                if kind == _SUBTITLE and not forced and (lang or bcp47):
                    found |= _codes(bcp47 or lang, wanted) or _codes(lang, wanted)
            return found
    return found
