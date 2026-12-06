# Plugins

Plugins add to Fetchbox: a new kind of media, something extra for what you already have,
or one more service. Install one in **Settings > Plugins**: paste its address and click
**Install** (or *Install from a file* with its `.whl`), then fill in its settings and turn
it on. Plugins run with Fetchbox's full access, so install only ones you trust. To write
your own, see [Writing Fetchbox plugins](plugins.md).

**Updates:** when Fetchbox's latest release carries a newer version of one you have,
Settings > Plugins says so on its card (*0.4.0 available*) with an **Update** button: it
replaces the old one, keeps its settings and stays on or off as it was. (This uses
Fetchbox's own update check: with that off, update by installing the new address.)

The addresses below always point to Fetchbox's latest release, which carries the newest
version of each of these. (Or, on the [releases page](https://github.com/MichaelYagi/fetchbox/releases),
under *Assets*, copy the plugin's `.whl` link, e.g. `fetchbox_books-…whl`.)

## Subtitles

Subtitles from [OpenSubtitles](https://www.opensubtitles.com) for your movies and episodes,
in your languages (chosen in Settings > Library > Subtitles), saved next to each file (`Movie.en.srt`) so Plex and other
players find them. New files get theirs when they're imported; files still missing one are
tried again daily. *Find missing subtitles* gets them at once, for an episode, a season, a
movie or show, or the whole library (on its card in Settings > Plugins), files that were there
before the plugin included. Subtitles a file already has count and are never overwritten: a
subtitle file beside it in that language (`Movie.eng.srt`, `Movie.English.sdh.srt` too; those
a download came with, which Fetchbox keeps), or, unless turned off, a subtitle track inside it
(MKV); forced ones (signs only) don't count.
*Choose subtitles…* on a movie or an episode lists OpenSubtitles' subtitles in your
languages, with filters (language, timed to this file, by people, hearing impaired): tick
any, several of a language included (`Movie.en.2.srt`, …: Plex shows each); those already
downloaded are marked and counted. Version 0.7.0 needs Fetchbox 0.10.54 or later (the
languages are Fetchbox's); with an older Fetchbox, use 0.4.0 from its release.

- **Needs:** a free OpenSubtitles account's API key (Profile > API consumers > New
  consumer). Your username and password are optional: they raise the daily download limit.
- **Address:**
  `https://github.com/MichaelYagi/fetchbox/releases/latest/download/fetchbox_subtitles-0.7.0-py3-none-any.whl`
- **Source:** [`plugins/fetchbox-subtitles`](../plugins/fetchbox-subtitles)

## Comics

Comic series as a media kind of their own: added from the Add page's **Comics** button,
issues on the Calendar, searched for on your indexers, downloaded, filed as
`Saga (2012)/Saga #054 (2018).cbz` and upgraded (CBZ, CB7, CBR, PDF). A release of a whole
volume counts for its issues.

Manga ComicVine doesn't have come from [AniList](https://anilist.co) (no key), found by
their English, Japanese or romanised names, with their volumes as issues ("v01" is #1).

- **Needs:** a free [ComicVine](https://comicvine.gamespot.com/api/) API key (for series and
  issues), and indexers that carry comics (the Comics category, 7030).
- **Address:**
  `https://github.com/MichaelYagi/fetchbox/releases/latest/download/fetchbox_comics-0.6.1-py3-none-any.whl`
- **Source:** [`plugins/fetchbox-comics`](../plugins/fetchbox-comics)

## Books

Ebooks as a media kind of their own: added from the Add page's **Books** button (found by
title or author on [Open Library](https://openlibrary.org)), searched for in your indexers'
Books categories, downloaded and filed as `Author/Title (Year).epub`. EPUB, AZW3, MOBI and
PDF, best first; choose per book which you accept. Not audiobooks: MP3 and M4B releases are
skipped.

- **Needs:** no key; indexers that carry ebooks (the Books categories, 7020 EBook and 7000).
- **Address:**
  `https://github.com/MichaelYagi/fetchbox/releases/latest/download/fetchbox_books-0.4.1-py3-none-any.whl`
- **Source:** [`plugins/fetchbox-books`](../plugins/fetchbox-books)

## Copying the file instead

Copy a plugin's `.whl` into the `plugins/drop` folder of Fetchbox's data folder (Settings >
General shows where that is; in Docker, `/config/plugins/drop`). Fetchbox installs it within
a minute and lists it in Settings > Plugins, where you turn it on. A newer version of a
plugin you have replaces it, on or off as it was. Installed files move to `drop/installed`;
one that can't be installed moves to `drop/failed`, and Health says why.

## In Docker

`FETCHBOX_PLUGINS` installs plugins when the container starts, into `/config`, so they come
back after an image update (one already installed isn't fetched again):

```sh
-e FETCHBOX_PLUGINS=https://github.com/MichaelYagi/fetchbox/releases/latest/download/fetchbox_comics-0.6.1-py3-none-any.whl
```

Several are separated by commas. Being listed approves them: they run once installed, and
ask for their settings in Settings > Plugins.

## Adding yours

Written one? Open a pull request adding it to this page, with what it does, what it needs,
where to get its wheel and its source.
