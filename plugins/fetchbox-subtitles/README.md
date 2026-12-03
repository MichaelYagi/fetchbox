# fetchbox-subtitles

Subtitles from [OpenSubtitles](https://www.opensubtitles.com) for movies and episodes, filed beside them. A reference plugin for the [Fetchbox plugin API](../../docs/plugins.md).

- When a movie or an episode is imported or upgraded, subtitles in your languages (chosen in Fetchbox: Settings > Library > Subtitles) are written beside it as `<its name>.<language>.srt`. Fetchbox renames, moves and deletes them together with the file.
- The best match is a subtitle timed to that exact file (OpenSubtitles' file hash), then one made by people rather than machine translated, then the most downloaded.
- A language not found yet is tried again once a day; **Find missing subtitles** tries at once: on an episode, a season, a movie or show, or (Settings > Plugins) the whole library.
- **Find missing subtitles** gets them for files that were there before the plugin: on a movie's or show's page for that title, or on the plugin's card in Settings > Plugins for the whole library. A first batch at once, the rest daily, within OpenSubtitles' limits.
- **Subtitles a file already has count**, and are never overwritten: a subtitle file beside it in that language (`Movie.eng.srt`, `Movie.English.sdh.srt`: any common naming; those a download came with, which Fetchbox keeps), or a subtitle track inside it (MKV; *Count subtitles inside the video* turns this off). Forced ones (signs only) don't count.
- When the day's downloads run out, it waits until OpenSubtitles resets them.

**Needs** Fetchbox 0.10.54 or later (0.4.0 works with older ones). **Install:** in Fetchbox, Settings > Plugins, with its address from a Fetchbox release; see [Plugins](../../docs/plugin-list.md#subtitles).

## Settings

| Setting | |
|---|---|
| OpenSubtitles API key | Free: sign up at opensubtitles.com, then *API Consumers* in your profile |
| Username, password | Optional: signed in, you get more downloads a day |
| Prefer hearing impaired | Off by default |

## Develop

```sh
fetchbox plugin test .     # its tests: a fake OpenSubtitles, a real Fetchbox (offline)
fetchbox plugin check .
fetchbox plugin dev .
```
