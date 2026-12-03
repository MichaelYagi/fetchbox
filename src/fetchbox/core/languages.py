"""Subtitle languages: the codes Fetchbox keeps them by (OpenSubtitles' codes, so the
Subtitles plugin can ask for exactly these), their names, and the other ways a language is
written in file names (ISO 639-2, BCP 47, the name)."""

from __future__ import annotations

LANGUAGES: dict[str, str] = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bn": "Bengali",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "ea": "Spanish (Latin America)",
    "et": "Estonian",
    "eu": "Basque",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "gl": "Galician",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "is": "Icelandic",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "mk": "Macedonian",
    "ms": "Malay",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt-br": "Portuguese (Brazil)",
    "pt-pt": "Portuguese (Portugal)",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sq": "Albanian",
    "sr": "Serbian",
    "sv": "Swedish",
    "ta": "Tamil",
    "th": "Thai",
    "tl": "Tagalog",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh-cn": "Chinese (simplified)",
    "zh-tw": "Chinese (traditional)",
}

# code -> the other ways it's written (ISO 639-2, both forms; BCP 47; common short forms)
_OTHER: dict[str, tuple[str, ...]] = {
    "ar": ("ara",), "bg": ("bul",), "bn": ("ben",), "ca": ("cat",), "cs": ("cze", "ces"),
    "da": ("dan",), "de": ("ger", "deu"), "el": ("gre", "ell"), "en": ("eng",),
    "es": ("spa", "es-es"), "ea": ("es-419", "es-mx", "spa-la", "latino"), "et": ("est",),
    "eu": ("baq", "eus"), "fa": ("per", "fas", "farsi"), "fi": ("fin",), "fr": ("fre", "fra"),
    "gl": ("glg",), "he": ("heb",), "hi": ("hin",), "hr": ("hrv",), "hu": ("hun",),
    "id": ("ind",), "is": ("ice", "isl"), "it": ("ita",), "ja": ("jpn",), "ko": ("kor",),
    "lt": ("lit",), "lv": ("lav",), "mk": ("mac", "mkd"), "ms": ("may", "msa"),
    "nl": ("dut", "nld"), "no": ("nor", "nob", "nb", "norsk"), "pl": ("pol",),
    "pt-br": ("pob", "pt-br", "ptbr", "brazilian"), "pt-pt": ("por", "pt", "pt-pt"),
    "ro": ("rum", "ron"), "ru": ("rus",), "sk": ("slo", "slk"), "sl": ("slv",),
    "sq": ("alb", "sqi"), "sr": ("srp",), "sv": ("swe",), "ta": ("tam",), "th": ("tha",),
    "tl": ("tgl", "fil", "filipino"), "tr": ("tur",), "uk": ("ukr",), "ur": ("urd",),
    "vi": ("vie",), "zh-cn": ("chi", "zho", "zh", "zh-hans", "chs", "chinese"),
    "zh-tw": ("zh-hant", "cht"),
}  # fmt: skip


def _table() -> dict[str, str]:
    """Every way a language is written (lowercase) -> its code."""
    out: dict[str, str] = {}
    for code, name in LANGUAGES.items():
        out.setdefault(name.split(" (")[0].lower(), code)  # "english", "portuguese"
        out[code] = code
        for x in _OTHER.get(code, ()):
            out.setdefault(x, code)
    out["portuguese"] = "pt-pt"
    out["spanish"] = "es"
    return out


_WRITTEN = _table()


def language_code(written: str) -> str | None:
    """The code for a language as written in a file name ("eng", "English", "pt-BR"), or
    None."""
    return _WRITTEN.get(written.lower().replace("_", "-"))


# languages written out ("english", "brazilian"): safe to find anywhere in a long name
NAMES: dict[str, str] = {w: code for w, code in _WRITTEN.items() if len(w) > 3 and w.isalpha()}


def is_code(code: str) -> bool:
    return code in LANGUAGES
