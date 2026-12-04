"""The languages people can read Fetchbox in, other than English, as the server uses them:
from each language's module in fetchbox.core.lang (how the metadata sources name it, how
to tell a name is written in it, fixes to what a source has in it). Adding a language is
adding its module there, and its web file (docs/translating.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Annotated

from pydantic import AfterValidator, WithJsonSchema

from fetchbox.core import lang


@dataclass(frozen=True)
class Reading:
    code: str  # the language's code people choose ("ja"), ISO 639-1
    tmdb: str  # TMDB's language tag ("ja-JP")
    tvdb: str  # TVDB's language code ("jpn")
    country: str  # where it's spoken, ISO 3166-1 (TVmaze's other names by country)
    # letters of its own script, when that isn't Latin: a name written in it (a person's
    # name in that language); None: names can't be told apart from English ones
    script: re.Pattern[str] | None = None
    # letters only it uses (Japanese: kana; kanji are Chinese too): a name with them is
    # preferred over one only in the shared letters
    own_letters: re.Pattern[str] | None = None
    # the end of Wikidata's genre labels saying "film", "TV series" (taken off, as in
    # English "science fiction film" -> "Science fiction")
    genre_suffix: re.Pattern[str] | None = None
    genre_fixes: dict[str, str] = field(default_factory=dict)  # a source's word -> the right one

    def written_in(self, text: str | None) -> bool:
        """``text`` is written in this language's script (False when it has none)."""
        return bool(text) and self.script is not None and bool(self.script.search(text or ""))


READING: dict[str, Reading] = {
    code: Reading(
        code=code, tmdb=m.TMDB, tvdb=m.TVDB, country=m.COUNTRY,
        script=getattr(m, "SCRIPT", None), own_letters=getattr(m, "OWN_LETTERS", None),
        genre_suffix=getattr(m, "GENRE_SUFFIX", None), genre_fixes=getattr(m, "GENRE_FIXES", {}),
    )
    for code, m in lang.MODULES.items()
}  # fmt: skip

UI_LANGUAGES: tuple[str, ...] = ("en", *READING)


def _known(code: str) -> str:
    if code not in UI_LANGUAGES:
        raise ValueError(f"not a language Fetchbox is read in: {', '.join(UI_LANGUAGES)}")
    return code


# a field taking one of them (a request's "language"): its schema lists them, as a
# Literal's would
UiLanguage = Annotated[
    str,
    AfterValidator(_known),
    WithJsonSchema({"type": "string", "enum": list(UI_LANGUAGES)}),
]
