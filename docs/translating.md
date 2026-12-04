# Adding a language

Fetchbox is written in English, and each person can choose to read it in another
language (the theme button, top right; kept with their account). English is the source:
every other language is a translation of it, and anything not translated shows in
English. Japanese (`ja`) is the example to copy.

`tests/test_languages.py` checks that every place below agrees, so a language can't be
added halfway; `npm run check` (in `web/`) checks the messages.

## The server

1. **`src/fetchbox/core/reading.py`**: an entry in `READING`:
   - `tmdb`, `tvdb`: how TMDB (`fr-FR`) and TVDB (`fra`) name the language.
   - `country`: where it's spoken (TVmaze lists a show's other names by country).
   - `script`, `own_letters`: only for a language not written in Latin letters (they
     tell a name written in it from an English one: cast names).
   - `genre_suffix`, `genre_fixes`: tidying of what Wikidata and TMDB have in it, if needed.
2. **The `Literal` lists** of languages: `MePatch.language`
   (`modules/auth/schemas.py`), `TargetIn.language` and `TargetPatch.language`
   (`modules/notifications/router.py`).
3. **`src/fetchbox/core/wording.py`**: the bell's notices (`RULES`), email and push
   subjects (`SUBJECTS`, `NOTICE_WORD`).
4. **`src/fetchbox/modules/notifications/service.py`**: `_BY_LANGUAGE`, the
   notification targets' messages (Discord, email…), worded from each event's values.

Titles' names, summaries, posters, episode and cast names then come in that language
from TMDB, TVDB, Wikidata, Wikipedia and TVmaze on their own (fetched in the background
once someone reads Fetchbox in it), with English wherever a source has none.

## The web page (`web/src/lib/i18n/`)

1. **`index.svelte.ts`**: an entry in `LANGUAGES` (its name written in itself, and TMDB's
   tag), and its pack in `PACKS`.
2. **`xx.ts`**: every message in `en.ts`, translated. It's typed against `en.ts`: a
   missing message, or one with different parameters, fails `npm run check`.
3. **`serverText_xx.ts`**: the server's English it rewords (`SERVER_XX`: health checks,
   rejections, errors…; `ACTIVITY_XX`: the activity log, one line per event). The tests
   check each English text is still one the server writes, and every event is covered.
4. **`../app.css`**: a font rule like `html:lang(ja)`, for a language whose letters need
   their own fonts.

## Plugins

A plugin can carry its own translations (plugin API 1.4, see `docs/plugins.md`): the
`translations` on its `Plugin`, by language. Optional: a plugin without one shows its
own words in English.

## Checking it

- `npm run check` in `web/`, and the full test suite.
- English must look exactly as before: compare every page's text before and after.
- Read every page in the new language at phone widths (320, 360, 390): longer words can
  push a page wider than the screen.
