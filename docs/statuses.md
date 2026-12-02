# Statuses

What Fetchbox says about your movies, shows, music and plugin media (comics), and what each
word means. The same words are used everywhere: Library posters, title pages, Add's search
results, Trending and the Calendar.

## The setting: Monitored

Every movie, episode, album and plugin item has a **Monitored** tick box.

- **Ticked:** you want it. Fetchbox searches for it once it's out, downloads it, and later
  looks for better copies (upgrades).
- **Unticked:** leave it alone. Fetchbox doesn't search for it.

Monitored is a setting, not a status: the statuses below say where things stand.

## One movie, episode, album or item

| Status | What it means |
|---|---|
| **Not out yet** | Monitored, not released yet. Fetchbox waits for the day it counts as out, then searches. Title pages add the date: *Not out yet (2027-03-16)*. For a movie, that day follows **Start searching** (in cinemas, digital or disc), so a passed cinema date is still *Not out yet* when you wait for digital. |
| **Missing** | Monitored and out, but no file yet. Fetchbox searches for it. |
| **Searching** | Fetchbox is looking through your indexers right now. |
| **Grabbed** | A release was picked and sent to the download client. |
| **Downloading** | That release is downloading. |
| **Importing** | Downloaded; being renamed and moved into your library folder. |
| **In library** | The file is in your library folder. |
| **Not monitored** | Unticked, and no file. Fetchbox won't search for it. |

A file that's there is **In library** whether it's ticked or not: unticking something you
have doesn't make it "Not monitored", it only stops upgrades.

## A whole title

Library posters, Add's search results and Trending sum a title up in one word:

| Status | What it means |
|---|---|
| **In library** | Everything monitored that's out is downloaded (or, with nothing ticked, files are there). |
| **Missing** | Something monitored and out isn't downloaded. A show, artist or plugin title with some of it downloaded says **Missing episodes**, **Missing albums** or **Missing items**. |
| **Downloading** | Some of it is being searched for, grabbed, downloaded or imported. |
| **Not out yet** | Monitored, and nothing of it is out yet: a movie before its start-searching day, a show before its first episode airs. |
| **Not monitored** | Nothing ticked, and no files. |

On a show's page the header counts what's downloaded out of all its episodes: *3 of 19
episodes*. The Library's **status filter** has an option for each of these.

## Before you add something

These describe copies you already have elsewhere; they aren't statuses.

| Label | Where | What it means |
|---|---|---|
| **In Plex** (or Jellyfin, Emby) | Add's search results, Trending, the Add dialog | Your media server already has it. The Add dialog leaves *Search for it right away* unticked. |
| **Already in your library folder** | The Add dialog | Its folder is already in your library folder with video files in it (checked when the media server doesn't have it). |
| **Held** | The title's page | Added while your media server or library folder already had it: Fetchbox doesn't search for it, on its own or from new releases in your indexers' feeds, until you press **Search**. New episodes of a show still come as they air. |
| **Already in Fetchbox** | Importing a library, watchlists | The title is already added to Fetchbox. Says nothing about its files. |

## Requests (friends and family)

A request has its own short life, then its title uses the words above
([how requests work](requests.md)):

| Status | What it means |
|---|---|
| **Waiting for you** / **Waiting for approval** | Asked for; an admin hasn't decided yet. |
| **Approved** | Added: its title then says where it is (Not out yet, Searching, Downloading, In library). |
| **Declined** | Not added; the requester sees the reason, if one was given. |
| **Cancelled** | The requester took it back while it was waiting. |
| **Leaving soon** | Its time is up within 3 days (they can ask to keep it). |
| **Removed** | Its time was up (or it was removed early): files to the recycle folder. |

## Downloads (the Queue)

The Queue is about downloads, not titles: **Queued**, **Downloading**, **Paused**,
**Seeding** (downloaded and sharing), **Failed** and **Removed**.
