# Adding a language

Fetchbox is written in English, and each person can choose to read it in another
language (the theme button, top right; kept with their account). English is the source:
every other language is a translation of it, and anything not translated shows in
English. Japanese (`ja`) is the example to copy.

## Two files

A language is two files, named by its code (`ja`, or `pt-BR` with a region; on the
server, `pt_BR.py`). Fetchbox finds them on its own: there's nothing else to edit.

- **`web/src/lib/i18n/ja.ts`**: everything the web page shows in the language.
  - `tmdb`: TMDB's tag for it (`ja-JP`): links to TMDB open in it.
  - `style`: how its text is set: `fonts` (its system fonts first), and line breaking,
    if it needs its own (Japanese: no line starting with 。、」). Leave it out for a
    language the page's own fonts already show well.
  - `messages`: every message in `en.ts`, translated. It's typed against `en.ts`: a
    missing message, or one with different parameters, fails `npm run check`.
  - `server`: the server's English the page rewords (health checks, rejections,
    errors…), and `activity`: the activity log, one line per event. The tests check each
    English text is still one the server writes, and every event is covered.
- **`src/fetchbox/core/lang/ja.py`**: what the server needs for it.
  - `TMDB`, `TVDB`, `COUNTRY`: how TMDB (`fr-FR`) and TVDB (`fra`) name the language, and
    where it's spoken (TVmaze lists shows' other names by country).
  - `SCRIPT`, `OWN_LETTERS`: only for a language not written in Latin letters (they tell
    a person's name written in it from an English one: cast names).
  - `GENRE_SUFFIX`, `GENRE_FIXES`: tidying of what Wikidata and TMDB have in it, if needed.
  - `NOTICES`, `SUBJECTS`, `NOTICE_WORD`: the bell's notices and the subjects of the
    emails and pushes people get of them; `EVENTS`: messages to notification targets
    (Discord, email…), worded from each event's values.

Copy both, rename them, and translate the strings, keeping each `{placeholder}` (its
order may change). The language's name in the menu is its own (日本語, Русский), from
the browser. `tests/test_languages.py` checks each language has both files and that each
says what it needs to.

Titles' names, summaries, posters, episode and cast names then come in that language
from TMDB, TVDB, Wikidata, Wikipedia and TVmaze on their own (fetched in the background
once someone reads Fetchbox in it), with English wherever a source has none.

## Plugins

A plugin can carry its own translations (plugin API 1.4, see `docs/plugins.md`): the
`translations` on its `Plugin`, by language. Optional: a plugin without one shows its
own words in English.

## Checking it

- `npm run check` in `web/`, and the full test suite.
- English must look exactly as before: compare every page's text before and after.
- Read every page in the new language at phone widths (320, 360, 390): longer words can
  push a page wider than the screen.
