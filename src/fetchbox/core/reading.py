"""The languages people can read Fetchbox in, other than English: everything the server
needs to know about one, in one place. Adding a language is an entry here plus its words
(docs/translating.md); the tests check every other place that lists them agrees.

For each: how the metadata sources name it (TMDB, TVDB, a country for TVmaze), how to tell
a name is written in it (cast names: a person's name in that language's script), and
fixes to what a source has in it (Wikidata's genre labels' "film" ending, a genre TMDB
mistranslates)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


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
    "ja": Reading(
        code="ja", tmdb="ja-JP", tvdb="jpn", country="JP",
        script=re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]"),  # kana, kanji
        own_letters=re.compile(r"[\u3040-\u30ff]"),  # hiragana, katakana
        genre_suffix=re.compile(r"(映画|TVシリーズ|テレビシリーズ|テレビドラマ)$"),
        genre_fixes={"履歴": "歴史"},  # TMDB's "History" as 履歴 (a log)
    ),
}  # fmt: skip

UI_LANGUAGES: tuple[str, ...] = ("en", *READING)
