# Sonarr and Radarr apps with Fetchbox

Fetchbox answers like Sonarr and Radarr (their v3 API), so tools and apps made for them work
with it: **Bazarr** (subtitles), **nzb360** and **LunaSea** (phones), **Home Assistant**.

## Connecting an app

1. Make an API key: **Settings → General → API keys** (a key with *media* read and write;
   read only is enough for Bazarr).
2. In the app, add a **Sonarr** (for shows) and/or **Radarr** (for movies) server:

| Setting | Value |
|---|---|
| Address / host | Fetchbox's address, e.g. `192.168.0.10` |
| Port | Fetchbox's port (`8787` by default) |
| Base URL / URL base | `/sonarr` for Sonarr, `/radarr` for Radarr |
| API key | the key from step 1 |
| SSL | as Fetchbox is reached (off on your home network) |

## What works

- **Reading:** series, seasons and episodes, episode files; movies and movie files (paths,
  quality, sizes, scene names); the calendar, the queue, quality profiles, root folders.
- **Doing:** looking up and adding a show or movie (with a quality profile and root
  folder), deleting one (files stay), and searching: *SeriesSearch*, *EpisodeSearch*,
  *MissingEpisodeSearch*, *MoviesSearch*, *MissingMoviesSearch*.
- **Not (yet):** history, tags, language profiles beyond English, and settings: apps show
  those as empty. Music has no Lidarr-compatible API.

The numbers apps see (a series' id, an episode's) are Fetchbox's own, kept the same.
