# Requests from friends and family

Friends and family can ask for movies, shows and music. You approve, Fetchbox downloads,
and they watch in your media server (Plex, Jellyfin or Emby), as they already do.

Requests need a connected media server: it's where people watch what they asked for.

- [For you (the owner)](#for-you-the-owner)
- [For them (friends and family)](#for-them-friends-and-family)
- [How long things are kept](#how-long-things-are-kept)
- [Questions](#questions)

## For you (the owner)

### Letting someone in

**They use your Plex** (the easy way):

1. Share Plex with them: in Plex, **Manage Library Access** → **Grant Library Access** →
   their Plex username or email.
2. In Fetchbox, **Settings → Users → Add from Plex** → **Add** beside their name.

They sign in with Plex. That's it.

> Want to skip step 2? Switch on **Anyone I share Plex with can sign in** (Settings →
> Users). Then everyone you share Plex with can sign in by themselves.

**They don't use your Plex, or they're a managed Plex Home user** (no Plex sign-in of
their own, like a child's profile):

1. **Settings → Users → Invite someone**: their name (and email, if you want to email the
   link).
2. Send them the message Fetchbox writes: **Copy message**, **Share…**, or **Send by email**
   (when email is set up under Settings → Connections → Notifications).

They open the link and choose a password. The link works once, for 7 days.

### Approving requests

The **Requests** tab (it appears once someone can request) shows what's waiting for you
first. For each request: **Approve**, **Approve with changes…** (another quality, other
episodes, how long to keep it) or **Decline…** (they see your reason).

To skip approving for someone, open their row in Settings → Users and set **When they
request something** to **Approve it automatically**.

### Each person's settings

Click someone in **Settings → Users** to open their row:

| Group | What's there |
|---|---|
| **Plex** (or your server) | **Who they are there**: links them to their account on your server, so "keep until watched" can follow what they watch and their Plex watchlist becomes their requests. **Check now** reads their watchlist straight away. **Show titles** lists what's on it and what became of each title. |
| **Requests** | Ask me first or approve automatically; what they can request (movies, TV, music); whether they can keep things for good. |
| **Account** | Allowed to sign in; a new link (a forgotten password); sign out everywhere; make admin; delete. |

### What they can't see

Requesters only see **Discover** and **My requests** (and their notifications). They never
see your library, downloads, folders, settings, or other people's requests. Admins always
sign in with their password.

### Reaching Fetchbox from outside your home

Invite links and "Sign in with Plex" only work where people can open Fetchbox. If friends
are away from your home network, set **Settings → Network → Public address** to the
address they use (your own domain behind a reverse proxy, or a Tailscale name). Fetchbox
warns you when a link would only work at home.

## For them (friends and family)

### Signing in

- **Plex is shared with you:** go to the Fetchbox address and press **Sign in with Plex**.
  If you got a Plex invite, accept it first.
- **You got an invite link:** open it, choose a password, and sign in with that username
  and password from then on.

### Asking for something

1. On **Discover**, search, or pick from **Trending**. For music: a song, an album, or an
   artist. A song or an album asks for just that.
2. Press it, check the dialog (when it's out, which episodes, how long to keep it), and press
   **Request**.

**Using Plex?** Anything you add to your **Plex watchlist** is asked for too, unless your
Plex already has it.

### Hearing back

The **bell** tells you when a request is approved, declined, ready to watch, or leaving
soon. **My requests** shows each one: waiting, on its way, in the library. Watch it in Plex
(or Jellyfin, Emby) as usual.

## How long things are kept

When you request something you choose how long it stays:

| Choice | It's removed… |
|---|---|
| **Until I've watched it** | a week after you finish it (or after 90 days if you never do). Only when the owner has linked you to your media-server account; never for music. |
| **For 30 / 90 days** | that long after it's ready (a song or an album: just its files; the artist and anything else of theirs stay). |
| **Keep it for good** | never (only if the owner allows it for you). |

Three days before, you're told it's **leaving soon**, and you can **ask to keep it**. The
owner can keep anything for good, extend it, or remove it now. Nothing is removed while
someone else's request still keeps it, if the owner had it before, or if someone watched it
in the last few days. Removed files go to the library's recycle folder first (emptied after
the days set in Settings).

## Questions

**"This Plex account isn't invited to Fetchbox."** The owner hasn't added you yet (Add
from Plex), or hasn't switched on "Anyone I share Plex with can sign in". Ask them.

**"This Plex account can't see the Plex server."** Plex isn't shared with that account yet,
or the invite wasn't accepted.

**A watchlist title didn't become a request.** Your Plex already has it (nothing to
download), or Plex doesn't say which movie or show it is. The owner can see why under
**Settings → Users → your row → Show titles**.

**Someone's watchlist isn't read** (for a friend linked by the owner, without their own
Plex sign-in): their Plex **Privacy → Watchlist** must be **Friends**. Signing in with Plex
reads it even when private.
