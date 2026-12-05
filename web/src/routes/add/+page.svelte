<script lang="ts">
	import { loadFound, local } from '#lib/i18n/found.svelte.ts';
	import { localUrl } from '#lib/i18n/links.ts';
	import { localKind } from '#lib/i18n/serverText.ts';
	import { i18n, tx } from '#lib/i18n/index.svelte.ts';
	import { goto } from '$app/navigation';
	import { ApiError, get, post, type S, type Title } from '#lib/api.ts';
	import FolderTest from '#lib/FolderTest.svelte';
	import Cover from '#lib/Cover.svelte';
	import Blurb from '#lib/Blurb.svelte';
	import { addInBackground, follow, type Added } from '#lib/addInBackground.ts';
	import PluginKindAdd from '#lib/PluginKindAdd.svelte';
	import { statusOf } from '#lib/PosterCard.svelte';
	import { loadTitles } from '#lib/libraryIndex.ts';
	import Trending from '#lib/Trending.svelte';
	import ResultCard from '#lib/ResultCard.svelte';
	import OtherDownload, { type OtherPick } from '#lib/OtherDownload.svelte';
	import ChooseTitle, { type ChoosePick } from '#lib/ChooseTitle.svelte';
	import CastList from '#lib/CastList.svelte';
	import ReleaseDates from '#lib/ReleaseDates.svelte';
	import { CORE_KINDS, defaultProfileId, kindOf, ownProfiles, type CoreKind } from '#lib/kinds.ts';

	let q = $state('');
	let results = $state<S['TitleSummary'][] | null>(null);
	let profiles = $state<S['ProfileOut'][]>([]);
	let profile = $state('');
	let searchNow = $state(true);
	let kind = $state<CoreKind>('movie');
	// Media kinds running plugins add (a button each, beside Music; none without one)
	let pluginKinds = $state<S['MediaKindOut'][]>([]);
	let plugin = $state<string | null>(null);
	const pluginKind = $derived(pluginKinds.find((k) => k.id === plugin) ?? null);
	$effect(() => {
		get<S['MediaKindOut'][]>('/plugins/kinds')
			.then((k) => (pluginKinds = k.map(localKind)))
			.catch(() => (pluginKinds = []));
	});
	let artists = $state<S['ArtistFound'][] | null>(null);
	// music: songs and albums too (Deezer's search), and which group answers it best
	let songs = $state<S['SongHit'][]>([]);
	let records = $state<S['RecordHit'][]>([]);
	let musicFirst = $state<'songs' | 'albums' | 'artists'>('songs');
	let musicProblem = $state<string | null>(null);
	let artistMode = $state('future');
	let albumKinds = $state<string[]>(['album']);
	let addingArtist = $state<string | null>(null);
	const ARTIST_MODES: [string, string][] = $derived([
		['all', tx.artist_all_albums],
		['future', tx.artist_new_albums],
		['latest', tx.artist_latest_album],
		['none', tx.nothing_for_now]
	]);
	const KINDS: [string, string][] = $derived([
		['album', tx.albums_album],
		['ep', tx.albums_ep],
		['single', tx.albums_single],
		['live', tx.albums_live],
		['compilation', tx.albums_compilation],
		['other', tx.remixes_soundtracks]
	]);
	let monitorMode = $state('future');
	let availability = $state('released');
	const MODES: [string, string][] = $derived([
		['all', tx.import_mode_all],
		['future', tx.import_mode_future],
		['missing', tx.import_mode_missing],
		['first_season', tx.first_season],
		['latest_season', tx.latest_season_opt],
		['none', tx.nothing_for_now]
	]);
	const AVAIL: [string, string][] = $derived([
		['released', tx.when_released],
		['in_cinemas', tx.when_in_cinemas],
		['announced', tx.right_away]
	]);
	const info = $derived(kindOf(kind));
	const noun = $derived(info.noun);
	let error = $state<ApiError | null>(null);
	let busy = $state(false);
	let adding = $state<number | null>(null);
	// what's in the library already, by "movie:438631" / "series:95396" (TMDB numbers movies
	// and shows separately: the same number can be both)
	let owned = $state(new Map<string, string>());
	// each one's state, for its card (In library, Missing, Downloading, Not monitored)
	let titles = $state(new Map<string, Title>());
	const status = (id: string) => {
		const t = titles.get(id);
		return t ? statusOf(t) : { label: tx.chip_in_library, tone: 'acquired' as const };
	};
	// what Plex (or Jellyfin, Emby) has, by "movie:438631": marked "In Plex", and adding one
	// leaves "Search now" off (nothing downloads that the server already has)
	let server = $state<{ app: string; ids: Set<string> }>({ app: '', ids: new Set() });
	$effect(() => {
		Promise.all(
			(['movie', 'series'] as const).map((k) =>
				get<S['HaveOut']>('/media-servers/have', { kind: k }).then((h) => ({ k, h })).catch(() => null)
			)
		).then((all) => {
			const ids = new Set<string>();
			let app = '';
			for (const got of all) {
				if (!got) continue;
				app ||= got.h.app;
				for (const id of got.h.tmdb_ids) ids.add(`${got.k}:${id}`);
			}
			server = { app, ids };
		});
	});
	const inServer = (k: string, tmdbId: number | null | undefined) => !!tmdbId && server.ids.has(`${k}:${tmdbId}`);
	// the second check, when the media server doesn't say: the folder chosen for it is already
	// in the library folder with video files in it
	const onDisk = $derived.by(() => {
		const p = pending;
		if (!p || p.kind === 'music' || inServer(p.kind, p.r.tmdb_id) || !own) return null;
		return own.choices.find((c) => c.files > 0 && ownPick === `use:${c.name}`) ?? null;
	});
	// What "Add" was clicked on: the dialog asks how before anything is added or downloaded.
	// A song or an album on its own (music): what was clicked, then where MusicBrainz says it
	// comes from (its single, else its album: what downloads)
	type Release = {
		what: 'song' | 'album';
		name: string;
		artist: string;
		cover: string | null;
		find: Record<string, string>; // what /music/song or /music/album is asked with
		pick: S['PickOut'] | null;
		problem: string | null;
		missing?: boolean; // MusicBrainz answered: it doesn't have it (else busy: added later)
		token: number; // which click (a lookup answering late is for an earlier one)
	};
	let pending = $state<
		| { kind: 'movie' | 'series'; r: S['TitleSummary']; episode?: string | null } // (from a card naming one: "S03E10")
		| { kind: 'music'; a: S['ArtistHit']; release?: Release }
		| null
	>(null);
	const someone = (name: string): S['ArtistHit'] => ({
		mbid: '',
		name,
		sort_name: name,
		type: null,
		country: null,
		disambiguation: '',
		begin_year: null,
		in_library: null
	});
	let clicks = 0;
	function askRelease(release: Omit<Release, 'pick' | 'problem' | 'token'>) {
		const token = ++clicks;
		const r: Release = { ...release, pick: null, problem: null, token };
		ask({ kind: 'music', a: someone(release.artist), release: r });
		searchNow = true; // (picked to download: now)
		get<S['PickOut']>(release.what === 'song' ? '/music/song' : '/music/album', release.find)
			.then((pick) => {
				const p = pending;
				if (p?.kind !== 'music' || p.release?.token !== token) return;
				p.release.pick = pick;
				p.a.mbid = pick.artist_mbid;
				p.a.name = pick.artist;
			})
			.catch((err) => {
				const p = pending;
				if (p?.kind !== 'music' || p.release?.token !== token) return;
				p.release.problem = err instanceof ApiError ? err.message : String(err);
				p.release.missing = err instanceof ApiError && err.status === 404;
			});
	}
	// Added while MusicBrainz is busy or still looking: done in the background (it appears
	// under its artist once found; the bell says if it can't be)
	async function addLater(r: Release, pick: S['PickOut'] | null) {
		const name = `${r.name} · ${pick?.artist ?? r.artist}`;
		const { job_id } = await post<S['WantLaterOut']>('/music/want-later', {
			what: r.what,
			find: r.find,
			pick: pick ? { artist_mbid: pick.artist_mbid, album_mbid: pick.album_mbid, song: pick.recording && pick.title ? { recording: pick.recording, title: pick.title } : null } : null,
			profile_id: profile,
			search: searchNow,
			...folderChoice('music'),
			...ownChoice()
		});
		await finish(await follow(job_id, open), name);
	}
	const open = () => !!dialog?.open; // (closed: the add carries on, unwatched)
	// How a background add went: added (its page), still going (said; the dialog closes),
	// or refused by its source (why, in the dialog)
	async function finish(done: Added, name: string, then?: (id: string) => Promise<unknown>) {
		if ('titleId' in done) {
			await then?.(done.titleId);
			await goto(`/title/${done.titleId}`);
		} else if ('failed' in done) error = new ApiError(0, done.failed || tx.couldnt_add(name));
	}
	const KIND_WORD: Record<string, string> = $derived({ album: tx.kw_album, ep: tx.kw_ep, single: tx.kw_single, live: tx.kw_live, compilation: tx.kw_compilation, other: tx.kw_release });
	const minutes = (s: number | null | undefined) => (s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : '');
	let dialog = $state<HTMLDialogElement | null>(null);
	// Library folders from Settings: the dialog's Folder starts at the default for the kind.
	let folders = $state<S['DestinationOut'][]>([]);
	let folder = $state('');
	const foldersFor = (k: string) => folders.filter((d) => d.media_kind === k);
	const defaultFolder = (k: string) => foldersFor(k).find((d) => d.is_default) ?? foldersFor(k)[0];
	// only sent when changed: left as is, the title follows Settings
	const folderChoice = (k: string) => {
		const f = folder.trim();
		return f && f !== defaultFolder(k)?.path ? { folder: f } : {};
	};
	$effect(() => {
		if (pending && dialog && !dialog.open) dialog.showModal();
	});
	// A few scenes from the movie or show (TMDB backdrops), and its cast (as on its page),
	// to tell it apart from others with the same name. Shown when TMDB has them; the dialog
	// never waits for them.
	let shots = $state<string[]>([]);
	let cast = $state<S['CastMember'][]>([]);
	let detail = $state<S['MovieDetail'] | S['SeriesDetail'] | null>(null);
	$effect(() => {
		const p = pending;
		shots = [];
		cast = [];
		detail = null;
		if (!p || p.kind === 'music') return;
		const path = p.kind === 'movie' ? `/discovery/movies/${p.r.tmdb_id}` : `/discovery/series/${p.r.tmdb_id}`;
		get<S['MovieDetail'] | S['SeriesDetail']>(path, i18n.lang === 'en' ? undefined : { language: i18n.lang })
			.then((d) => {
				if (pending !== p) return;
				detail = d;
				shots = (d.backdrop_urls ?? []).slice(0, 4);
				cast = d.cast ?? [];
			})
			.catch(() => {});
	});
	// Music: what Wikipedia says about the artist and the album (or the song's release),
	// once MusicBrainz has them; never waited for
	let musicAbout = $state<S['AboutOut'] | null>(null);
	const aboutKey = $derived.by(() => {
		const p = pending;
		if (p?.kind !== 'music') return '';
		if (p.release) return p.release.pick ? `${p.release.pick.artist_mbid}|${p.release.pick.album_mbid}` : '';
		return p.a.mbid ? `${p.a.mbid}|` : '';
	});
	$effect(() => {
		const key = aboutKey;
		musicAbout = null;
		if (!key) return;
		const [artist, album] = key.split('|');
		get<S['AboutOut']>('/music/about', album ? { artist, album } : { artist })
			.then((a) => aboutKey === key && (musicAbout = a))
			.catch(() => {});
	});
	const inLang = (m: Record<string, S['AboutText']> | undefined | null) => m?.[i18n.lang] ?? m?.en ?? null;
	// A scene opened large over everything (the Add dialog stays as it is behind it):
	// ‹ › and the arrow keys step through the scenes; a click outside it or Esc closes it.
	let viewing = $state<number | null>(null);
	let viewer = $state<HTMLDialogElement | null>(null);
	$effect(() => {
		if (viewing !== null && viewer && !viewer.open) viewer.showModal();
	});
	$effect(() => {
		if (!pending) viewing = null; // the Add dialog closed: so does the scene
	});
	const step = (by: number) => {
		if (viewing !== null && shots.length) viewing = (viewing + by + shots.length) % shots.length;
	};
	// A search result is one big button: a click, Enter or Space opens the Add dialog
	// (not while an add is running). One already in the library links to its page instead.
	const pickIf = (ok: boolean, open: () => void) => {
		if (ok) open();
	};
	const pickKey = (e: KeyboardEvent, ok: boolean, open: () => void) => {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			pickIf(ok, open);
		}
	};
	const viewerKey = (e: KeyboardEvent) => {
		if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
			e.preventDefault();
			step(e.key === 'ArrowLeft' ? -1 : 1);
		}
	};
	// The title's own folder in the library folder: one already there (its id or title in
	// the name) is offered first, so new files join it; else the naming's new folder.
	let own = $state<S['FolderChoicesOut'] | null>(null);
	let ownPick = $state('new'); // 'new' | 'other' | 'use:<name>'
	let ownOther = $state('');
	$effect(() => {
		const p = pending;
		const f = folder.trim();
		if (!p) return;
		const lib = f && f !== defaultFolder(p.kind)?.path ? { folder: f } : {};
		const who =
			p.kind === 'music'
				? { kind: 'music', name: p.a.name }
				: { kind: p.kind, name: p.r.name, year: p.r.year, tmdb_id: p.r.tmdb_id };
		const t = setTimeout(async () => {
			try {
				const r = await get<S['FolderChoicesOut']>('/library/folder-choices', { ...who, ...lib });
				if (pending !== p) return;
				own = r;
				ownPick = r.choices.length ? `use:${r.choices[0].name}` : 'new';
				// the second check (the media server didn't say it has it): its folder is already
				// there with files in it: not searched for now either
				if (p.kind !== 'music' && !inServer(p.kind, p.r.tmdb_id) && r.choices.some((c) => c.files > 0)) searchNow = false;
			} catch {
				if (pending === p) own = null;
			}
		}, 300);
		return () => clearTimeout(t);
	});
	const ownChoice = () =>
		ownPick.startsWith('use:')
			? { title_folder: ownPick.slice(4) }
			: ownPick === 'other' && ownOther.trim()
				? { title_folder: ownOther.trim() }
				: {};
	const found = (k: string, c: S['FolderChoiceOut']) => {
		if (k === 'series') return c.seasons ? `${tx.n_seasons(c.seasons)}, ${tx.n_episodes(c.files)}` : tx.n_episodes(c.files);
		return k === 'music' ? tx.n_tracks(c.files) : tx.n_video_files(c.files);
	};

	// Settings > Download rules: what a new title of each type gets (changeable per title)
	type KindRules = { default_profile_id: string | null; series_mode: string; minimum_availability: string; album_kinds: string[]; search_on_add: boolean };
	let rules = $state<Record<string, KindRules> | null>(null);
	let tmdbKey = $state(true); // a TMDB key set (else TVmaze and Wikidata are searched)
	$effect(() => {
		get<S['ConfigOut']>('/system/config')
			.then((c) => {
				rules = c.config.rules as Record<string, KindRules>;
				tmdbKey = !!(c.config.tmdb as { api_key?: string | null } | undefined)?.api_key;
			})
			.catch(() => {});
	});

	function ask(p: NonNullable<typeof pending>) {
		error = null;
		// each time: the Download rules' defaults for its type, unless you change them here
		const r = rules?.[p.kind];
		monitorMode = p.kind === 'series' && p.episode ? 'episode' : (r?.series_mode ?? 'all');
		artistMode = 'future';
		availability = r?.minimum_availability ?? 'released';
		albumKinds = r?.album_kinds ? [...r.album_kinds] : ['album'];
		searchNow = r?.search_on_add ?? p.kind !== 'music';
		if (p.kind !== 'music' && inServer(p.kind, p.r.tmdb_id)) searchNow = false; // in Plex already
		profile = defaultProfileId(p.kind, profiles, rules);
		folder = defaultFolder(p.kind)?.path ?? '';
		own = null;
		ownPick = 'new';
		ownOther = '';
		pending = p;
		// fresh, in case Settings changed since the page opened
		get<S['DestinationOut'][]>('/destinations').then((d) => {
			const before = defaultFolder(p.kind)?.path ?? '';
			folders = d;
			if (pending === p && folder === before) folder = defaultFolder(p.kind)?.path ?? '';
		});
	}

	function close() {
		dialog?.close();
		pending = null;
	}
	// Esc is Cancel: the same close (while it's adding too: the add carries on without it)
	function cancelKey(e: Event) {
		e.preventDefault();
		close();
	}
	// Closing gives the focus back to the result box that opened the dialog, which then
	// shows as highlighted (after a key, the browser shows focus): let it go
	function closed() {
		pending = null;
		setTimeout(() => {
			const el = document.activeElement;
			if (el instanceof HTMLElement && el.classList.contains('pick')) el.blur();
		}, 0);
	}

	async function confirmAdd(e: SubmitEvent) {
		e.preventDefault();
		const p = pending;
		if (!p) return;
		if (p.kind === 'music' && p.release) await addRelease(p.release);
		else if (p.kind === 'music') await addArtist(p.a);
		else await add(p.r);
		if (!error) close();
	}

	$effect(() => {
		const { profileMedia: media } = info;
		const key = kind;
		get<S['ProfileOut'][]>('/quality-profiles', { media }).then((p) => {
			profiles = ownProfiles(key, p); // best first; the type's own
			profile = defaultProfileId(key, p, rules);
		});
	});
	$effect(() => {
		get<S['DestinationOut'][]>('/destinations').then((d) => (folders = d));
	});
	$effect(() => {
		// every title (all its pages), by id and by "movie:438631"
		loadTitles()
			.then((byId) => {
				const all = new Map<string, string>();
				for (const t of byId.values()) if (t.tmdb_id) all.set(`${t.kind}:${t.tmdb_id}`, t.id);
				owned = all;
				titles = byId;
			})
			.catch(() => {});
	});

	// Movies and TV search as you type (TMDB is quick, and the server caches); music only on
	// Enter, since MusicBrainz allows one request a second. Only the latest search shows.
	const LIVE_MIN = 2;
	const LIVE_PAUSE = 250; // ms after the last key
	let seq = 0;
	let searched = $state(''); // the query the results on screen are for
	let liveTimer: ReturnType<typeof setTimeout> | undefined;

	async function run(query: string, k: typeof kind) {
		const mine = ++seq;
		busy = true;
		error = null;
		forgetFound();
		try {
			if (k === 'music') {
				const f = await get<S['MusicFound']>('/music/find', { q: query });
				if (mine === seq) {
					artists = f.artists;
					songs = f.songs;
					records = f.albums;
					musicFirst = f.first;
					musicProblem = f.problem;
				}
			} else {
				const r = await get<S['TitleSummary'][]>('/discovery/search', { q: query, kind: k });
				if (mine === seq) results = r;
				if (mine === seq) void loadFound(r);
			}
			if (mine === seq) searched = query;
		} catch (err) {
			if (mine !== seq) return;
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
			results = null;
		} finally {
			if (mine === seq) busy = false;
		}
	}

	// What the indexers have for the text (when the search finds nothing, or not the one):
	// as titles; one Fetchbox recognises is added as usual, one it doesn't is downloaded as
	// it is (the Other downloads dialog).
	let fromIndexers = $state<S['FoundOut'] | null>(null);
	let finding = $state(false);
	let findError = $state('');
	let otherPick = $state<OtherPick | null>(null);
	let choosing = $state<ChoosePick | null>(null);
	async function findIndexers(query: string) {
		const k = kind;
		const mine = ++findSeq;
		finding = true;
		findError = '';
		fromIndexers = null;
		try {
			const r = await get<S['FoundOut']>('/releases/find', { q: query, kind: k });
			if (mine === findSeq && kind === k) {
				fromIndexers = r;
				if (k !== 'music') void loadFound(r.items.map((i) => i.summary));
			}
		} catch (err) {
			if (mine === findSeq) findError = err instanceof ApiError ? err.message : String(err);
		} finally {
			if (mine === findSeq) finding = false;
		}
	}
	let findSeq = 0;
	function forgetFound() {
		findSeq++;
		fromIndexers = null;
		finding = false;
		findError = '';
	}
	// a Trending card or an indexer result with a title: Add's usual dialog
	function pickTitle(i: { summary?: S['TitleSummary'] | null; artist?: S['TrendingArtist'] | null; album?: S['TrendingAlbum'] | null; episode?: string | null }) {
		// an album (or single): that, not all of the artist's music
		if (i.artist && i.album?.mbid)
			askRelease({ what: 'album', name: i.album.name, artist: i.artist.name, cover: `https://coverartarchive.org/release-group/${i.album.mbid}/front-250`, find: { mbid: i.album.mbid } });
		else if (i.artist) ask({ kind: 'music', a: i.artist });
		else if (i.summary) ask({ kind: i.summary.kind === 'series' ? 'series' : 'movie', r: i.summary, episode: i.summary.kind === 'series' ? i.episode : null }); // (a show found searching movies: a show)
	}
	const people = (i: S['FoundItem']) =>
		[i.downloading ? tx.n_downloading(i.downloading) : i.sharing ? tx.n_sharing(i.sharing) : '', [...new Set(i.qualities.map((t) => t.split('-').pop()))].slice(0, 2).join(' · ')]
			.filter(Boolean)
			.join(' · ');

	// the box emptied: back to Trending (a search still on its way is dropped)
	$effect(() => {
		if (q.trim()) return;
		seq++;
		results = null;
		artists = null;
		songs = [];
		records = [];
		searched = '';
		busy = false;
		error = null;
		forgetFound();
	});

	$effect(() => {
		const query = q.trim();
		const k = kind;
		clearTimeout(liveTimer);
		if (k === 'music' || query.length < LIVE_MIN) return;
		liveTimer = setTimeout(() => {
			if (query !== searched || results === null) run(query, k);
		}, LIVE_PAUSE);
		return () => clearTimeout(liveTimer);
	});

	function search(e: SubmitEvent) {
		e.preventDefault();
		clearTimeout(liveTimer); // Enter doesn't wait for the pause
		const query = q.trim();
		if (!query) return;
		if (kind !== 'music' && query === searched && results !== null && !busy) return;
		run(query, kind);
	}

	async function addArtist(a: S['ArtistHit']) {
		addingArtist = a.mbid;
		error = null;
		try {
			const body = {
				mbid: a.mbid,
				profile_id: profile,
				monitor_mode: artistMode,
				album_kinds: albumKinds,
				search: searchNow,
				...folderChoice('music'),
				...ownChoice()
			};
			await finish(await addInBackground('/music/artists', body, a.name, open), a.name);
		} catch (err) {
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
		} finally {
			addingArtist = null;
		}
	}

	async function addRelease(r: Release) {
		addingArtist = r.pick?.artist_mbid ?? r.name;
		error = null;
		try {
			// always through the background (followed a moment): the button never waits on
			// MusicBrainz (an artist's whole catalogue is many of its requests)
			await addLater(r, r.pick);
		} catch (err) {
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
		} finally {
			addingArtist = null;
		}
	}

	async function add(r: S['TitleSummary']) {
		const kind = r.kind === 'series' ? 'series' : 'movie'; // the title's own (a show found searching movies)
		const ep = pending?.kind !== 'music' && monitorMode === 'episode' ? /^S(\d+)E(\d+)$/.exec(pending?.episode ?? '') : null;
		adding = r.tmdb_id;
		error = null;
		try {
			const body = {
				kind,
				tmdb_id: r.tmdb_id,
				profile_id: profile,
				search: searchNow,
				// in Plex already and not searched now: never searched for by itself either
				hold: !searchNow && (inServer(kind, r.tmdb_id) || !!onDisk),
				...folderChoice(kind),
				...ownChoice(),
				...(kind === 'series'
					? ep
						? { monitor_episode: { season: Number(ep[1]), episode: Number(ep[2]) } }
						: { monitor_mode: monitorMode }
					: { minimum_availability: availability })
			};
			const name = `${local(r)?.name || r.name}${r.year ? ` (${r.year})` : ''}`;
			// in Plex already: count the file in its folder now (if it's in one of Fetchbox's
			// library folders), rather than at the next library check
			const have = inServer(kind, r.tmdb_id) || !!onDisk;
			await finish(await addInBackground('/titles', body, name, open), name, have ? (id) => post(`/titles/${id}/rescan`, {}).catch(() => {}) : undefined);
		} catch (err) {
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
		} finally {
			adding = null;
		}
	}
</script>

<main>
	<h1>{pluginKind ? tx.add_to_kind(pluginKind.name) : kind === 'music' ? tx.add_music : tx.add_a_noun(noun)}</h1>
	<div class="tabs" role="tablist">
		{#each CORE_KINDS as { key: k, tab: label } (k)}
			<button
				role="tab"
				aria-selected={!pluginKind && kind === k}
				class:active={!pluginKind && kind === k}
				onclick={() => {
					plugin = null;
					kind = k;
					results = null;
					artists = null;
					searched = '';
					seq++; // a search still on its way is for the other kind
					busy = false;
					forgetFound();
				}}>{label}</button
			>
		{/each}
		{#each pluginKinds as pk (pk.id)}
			<button role="tab" aria-selected={plugin === pk.id} class:active={plugin === pk.id} onclick={() => (plugin = pk.id)}>{pk.name}</button>
		{/each}
	</div>
	{#if pluginKind}
		<PluginKindAdd kind={pluginKind} />
	{:else}
	<form class="card stack" onsubmit={search}>
		<div class="row">
			<input
				class="grow"
				placeholder={info.placeholder}
				bind:value={q}
				aria-label={tx.search}
			/>
			<button class="primary" disabled={!q.trim()}>{busy ? tx.searching_ellipsis : tx.search}</button>
		</div>
		{#if kind === 'music'}
			<p class="muted small hint">{tx.a_song_or_an_album_downloads}</p>
		{:else if !tmdbKey && (kind === 'movie' || kind === 'series')}
			<p class="muted small hint">
				{tx.no_key_needed_not_finding_it(kind === 'series' ? tx.shows_from_tvmaze : tx.movies_from_wikidata)} <a href="/settings/sources#tmdb">{tx.add_a_tmdb_key}</a> {tx.optional}
			</p>
		{/if}
	</form>

	{#if error}
		<div class="notice error">
			{error.message}
			{#if error.slug === 'metadata-not-configured'}
				{tx.get_a_free_key_at}
				<a href={localUrl('https://www.themoviedb.org/settings/api')} target="_blank" rel="noreferrer"
					>{tx.themoviedb_org_settings_api}</a
				>{tx.then} <a href="/settings/sources#tmdb">{tx.paste_it_in_settings}</a>.
			{/if}
		</div>
	{/if}

	{#snippet songGroup()}
		{#if songs.length}
			<h2 class="group">{tx.songs}</h2>
			<div class="results">
				{#each songs as sg, i (`${sg.artist}|${sg.title}|${i}`)}
					{@const open = () =>
						askRelease({ what: 'song', name: sg.title, artist: sg.artist, cover: sg.cover, find: { title: sg.title, artist: sg.artist, ...(sg.isrc ? { isrc: sg.isrc } : {}) } })}
					<ResultCard
						poster={sg.cover}
						square
						compact
						name={sg.title}
						detail={sg.artist}
						stat={minutes(sg.seconds)}
						onopen={() => pickIf(addingArtist === null && !!profile, open)}
						busy={addingArtist !== null || !profile}
						chosen={pending?.kind === 'music' && pending.release?.what === 'song' && pending.release.name === sg.title && pending.release.artist === sg.artist}
						label={tx.add_the_song_by(sg.title, sg.artist)}
					/>
				{/each}
			</div>
		{/if}
	{/snippet}
	{#snippet albumGroup()}
		{#if records.length}
			<h2 class="group">{tx.albums}</h2>
			<div class="results">
				{#each records as rc, i (`${rc.artist}|${rc.title}|${i}`)}
					{@const open = () =>
						askRelease({ what: 'album', name: rc.title, artist: rc.artist, cover: rc.cover, find: { title: rc.title, artist: rc.artist } })}
					<ResultCard
						poster={rc.cover}
						square
						name={rc.title}
						detail={rc.artist}
						stat={[KIND_WORD[rc.kind === 'compile' ? 'compilation' : rc.kind] ?? tx.kw_album, rc.tracks ? tx.n_tracks(rc.tracks) : ''].filter(Boolean).join(' · ').replace(/^./, (c) => c.toUpperCase())}
						onopen={() => pickIf(addingArtist === null && !!profile, open)}
						busy={addingArtist !== null || !profile}
						chosen={pending?.kind === 'music' && pending.release?.what === 'album' && pending.release.name === rc.title && pending.release.artist === rc.artist}
						label={tx.add_the_album_by(rc.title, rc.artist)}
					/>
				{/each}
			</div>
		{/if}
	{/snippet}
	{#snippet artistGroup()}
		{#if artists?.length}
			<h2 class="group">{tx.artists}</h2>
			<div class="results">
				{#each artists as a (a.mbid)}
					{@const open = () => (a.in_library ? goto(`/title/${a.in_library}`) : ask({ kind: 'music', a }))}
					{@const ready = !!a.in_library || (addingArtist === null && !!profile)}
					<!-- the whole card opens it (its page when it's here); its MusicBrainz page is a
					     link beside the name, as TMDB's is on movies and shows -->
					<div
						role="button"
						tabindex="0"
						class="card result pick"
						class:busy={!a.in_library && (addingArtist !== null || !profile)}
						class:chosen={pending?.kind === 'music' && !pending.release && pending.a.mbid === a.mbid}
						aria-label={a.in_library ? tx.card_open_title(a.name, status(a.in_library).label.replace('✓ ', '')) : tx.card_add(a.name)}
						onclick={() => pickIf(ready, open)}
						onkeydown={(e: KeyboardEvent) => pickKey(e, ready, open)}
					>
						{#if a.picture}
							<img class="avatar" src={a.picture} alt="" loading="lazy" />
						{:else}
							<div class="avatar" aria-hidden="true">{a.name.slice(0, 1)}</div>
						{/if}
						<div class="body">
							<div class="spread">
								<span class="a-title">
									<strong>{a.name}</strong>
									<a class="away small" href="https://musicbrainz.org/artist/{a.mbid}" target="_blank" rel="noreferrer" title={tx.on_musicbrainz(a.name)} onclick={(e) => e.stopPropagation()} onkeydown={(e) => e.stopPropagation()}>{tx.musicbrainz}</a>
								</span>
								{#if a.in_library}{@const st = status(a.in_library)}<span class="owned small {st.tone}">{st.label}</span>{/if}
							</div>
							<div class="muted small">
								{[a.type, a.country, a.begin_year ? tx.since_year(a.begin_year) : null]
									.filter(Boolean)
									.join(' · ')}
							</div>
							{#if a.disambiguation}<p class="muted small overview">{a.disambiguation}</p>{/if}
						</div>
					</div>
				{/each}
			</div>
		{/if}
	{/snippet}

	{#if artists !== null}
		{#if !artists.length && !songs.length && !records.length}
			<p class="empty">{tx.nothing_found_for(searched)}</p>
			{#if !fromIndexers && !finding}
				<p class="find"><button type="button" onclick={() => findIndexers(searched)}>{tx.search_the_indexers_for(searched)}</button></p>
			{/if}
		{:else}
			{#if musicProblem}<p class="muted small">{tx.search_again_to_try_again(musicProblem)}</p>{/if}
			<!-- the group that answers the search best first: "Blur" the band, "Song 2" the song -->
			{#if musicFirst === 'artists'}
				{@render artistGroup()}{@render albumGroup()}{@render songGroup()}
			{:else if musicFirst === 'albums'}
				{@render albumGroup()}{@render songGroup()}{@render artistGroup()}
			{:else}
				{@render songGroup()}{@render albumGroup()}{@render artistGroup()}
			{/if}
		{/if}
	{/if}

	{#if results === null && artists === null}
		<!-- before a search: what's popular, what's downloaded most; a card opens the same dialog -->
		<Trending
			{kind}
			plural={info.plural}
			statusOf={(id) => status(id)}
			serverApp={server.app}
			inServer={(id) => inServer(kind, id)}
			onpick={pickTitle}
			onsearch={(text) => {
				q = text;
				run(text, kind);
			}}
			ondownload={(p) => (otherPick = p)}
		/>
	{/if}

	{#if results !== null}
		{#if results.length === 0}
			<p class="empty">{tx.no_found_for(info.plural, searched)}</p>
			{#if !fromIndexers && !finding}
				<p class="find"><button type="button" onclick={() => findIndexers(searched)}>{tx.search_the_indexers_for(searched)}</button></p>
			{/if}
		{:else}
			<div class="results">
				{#each results as r (r.tmdb_id)}
					{@const mine = owned.get(`${r.kind}:${r.tmdb_id}`)}
					{@const open = () => ask({ kind: kind as 'movie' | 'series', r })}
					<ResultCard
						poster={local(r)?.poster_url || r.poster_url}
						name={local(r)?.name || r.name}
						year={r.year}
						rating={r.rating}
						original={r.original_name}
						status={mine ? status(mine) : inServer(r.kind, r.tmdb_id) ? { label: tx.in_app(server.app), tone: 'inplex' } : null}
						overview={local(r)?.overview || r.overview}
						link={[localUrl(`https://www.themoviedb.org/${r.kind === 'movie' ? 'movie' : 'tv'}/${r.tmdb_id}`), 'TMDB']}
						href={mine ? `/title/${mine}` : null}
						onopen={() => pickIf(adding === null && !!profile, open)}
						busy={!mine && (adding !== null || !profile)}
						chosen={pending !== null && pending.kind !== 'music' && pending.r.tmdb_id === r.tmdb_id}
						label={mine ? tx.card_open_title(local(r)?.name || r.name, status(mine).label.replace('✓ ', '')) : tx.add_name_year(local(r)?.name || r.name, r.year)}
					/>
				{/each}
			</div>
			{#if !fromIndexers && !finding}
				<p class="find small muted">{tx.not_what_youre_looking_for} <button type="button" class="link small" onclick={() => findIndexers(searched)}>{tx.search_the_indexers}</button></p>
			{/if}
		{/if}
	{/if}
	{#if artists !== null && !fromIndexers && !finding}
		<p class="find small muted">{tx.not_what_youre_looking_for} <button type="button" class="link small" onclick={() => findIndexers(searched)}>{tx.search_the_indexers}</button></p>
	{/if}
	{#if finding || fromIndexers || findError}
		<section class="found" aria-labelledby="found-title">
			<h2 class="group" id="found-title">{tx.from_your_indexers}</h2>
			{#if finding}
				<p class="muted small">{tx.searching_the_indexers}</p>
			{:else if findError}
				<p class="notice error small">{findError}</p>
			{:else if fromIndexers}
				{#if fromIndexers.failures.length}
					<p class="muted small">{tx.indexers_didnt_answer(fromIndexers.failures.map((f) => f.indexer).join(', '))}</p>
				{/if}
				{#if !fromIndexers.items.length}
					<p class="empty">{tx.nothing_on_your_indexers_for(searched)}</p>
				{:else}
					<div class="results">
						{#each fromIndexers.items as i (i.key)}
							{@const titled = !!(i.summary || i.artist)}
							{@const mine = i.title_id}
							{@const name = (i.summary && local(i.summary)?.name) || i.name}
							<ResultCard
								poster={(i.summary && local(i.summary)?.poster_url) || i.poster_url}
								{name}
								year={i.year}
								rating={i.summary?.rating}
								detail={i.album ? i.album.name : i.detail}
								status={mine ? status(mine) : titled ? null : { label: tx.not_identified_download_only, tone: 'other' }}
								stat={people(i)}
								overview={(i.summary && local(i.summary)?.overview) || i.summary?.overview || ''}
								href={mine ? `/title/${mine}` : null}
								onopen={() =>
									titled
										? pickIf(adding === null && !!profile, () => pickTitle({ ...i, episode: /^S\d+E\d+$/.test(i.detail ?? '') ? i.detail : null }))
										: (otherPick = { name: i.name, load: async () => ({ folder: fromIndexers?.folder ?? null, releases: i.offered }) })}
								action={i.kind === 'movie' || i.kind === 'series'
									? { label: titled ? tx.not_this : i.guesses?.[0] ? tx.maybe_title(i.guesses[0].name, i.guesses[0].year) : tx.choose_the_title, run: () => (choosing = { kind: i.kind as 'movie' | 'series', key: i.key, name: titled ? i.search : i.name, search: i.search, matched: titled, guesses: titled ? [] : i.guesses }) }
									: null}
								label={mine ? tx.card_open_title(name, status(mine).label.replace('✓ ', '')) : titled ? tx.card_add(name) : tx.card_download(i.name)}
							/>
						{/each}
					</div>
				{/if}
			{/if}
		</section>
	{/if}
	<OtherDownload pick={otherPick} onclose={() => (otherPick = null)} />
	<ChooseTitle pick={choosing} onclose={() => (choosing = null)} onchosen={() => findIndexers(searched)} />
	<dialog bind:this={dialog} onclose={closed} oncancel={cancelKey} aria-labelledby="add-title">
		{#if pending}
			{@const isMusic = pending.kind === 'music'}
			{@const rel = pending.kind === 'music' ? pending.release : undefined}
			{@const name = rel ? rel.name : pending.kind === 'music' ? pending.a.name : `${local(pending.r)?.name || pending.r.name}${pending.r.year ? ` (${pending.r.year})` : ''}`}
			{@const sub = rel ? (rel.what === 'album' || rel.pick?.album_kind === 'single' ? inLang(musicAbout?.album) : null) : isMusic ? inLang(musicAbout?.artist) : null}
			{@const overview = pending.kind !== 'music' ? local(pending.r)?.overview || pending.r.overview || '' : ''}
			{@const artistAbout = rel ? inLang(musicAbout?.artist) : null}
			<form method="dialog" class="stack" onsubmit={confirmAdd}>
				<!-- what it is, and each description under the line it describes: the song's or
				     album's (or the title's) under "Add …", the artist's under "… by them" -->
				<div class="head">
					{#if pending.kind !== 'music'}
						<span class="head-cover"><Cover src={local(pending.r)?.poster_url || pending.r.poster_url} name={local(pending.r)?.name || pending.r.name} width="56px" radius="6px" eager /></span>
					{:else if rel}
						<span class="head-cover"><Cover src={rel.cover ?? rel.pick?.cover ?? null} name={rel.name} width="64px" ratio="1" radius="6px" eager /></span>
					{:else if (pending.a as Partial<S['ArtistFound']>).picture || musicAbout?.photo}
						<!-- the artist: Deezer's photo from the search, else Wikimedia Commons' -->
						<span class="head-cover"><Cover src={(pending.a as Partial<S['ArtistFound']>).picture || musicAbout?.photo} name={pending.a.name} width="64px" ratio="1" radius="6px" eager /></span>
					{/if}
					<div class="head-text">
						<h2 id="add-title">{tx.add(name)}</h2>
						{#if sub}<Blurb text={sub.text} url={sub.url} small />{:else if overview}<Blurb text={overview} small />{/if}
						<p class="muted small">
							{#if rel}
								{tx.by(rel.what === 'song' ? tx.what_song : (KIND_WORD[rel.pick?.album_kind ?? 'album'] ?? tx.kw_album).replace(/^./, (c) => c.toUpperCase()), rel.pick?.artist ?? rel.artist, rel.what === 'album' && rel.pick?.year ? tx.year_dot(rel.pick.year) : '')}
							{:else}
								{tx.nothing_is_added_or_downloaded_until(kindOf(pending.kind).label)}
							{/if}
						</p>
						{#if artistAbout}<Blurb text={artistAbout.text} url={artistAbout.url} lines={2} small />{/if}
						<!-- to be sure it's the right one before anything downloads -->
						{#if rel}
							{#if rel.pick}
								<a class="small verify" href="https://musicbrainz.org/release-group/{rel.pick.album_mbid}" target="_blank" rel="noreferrer">{tx.check_it_on_musicbrainz}</a>
								{#if rel.pick.have === 'album' || rel.pick.have === 'song'}
									<span class="have-badge small">{tx.in_your_library}</span>
								{:else if rel.pick.have === 'wanted'}
									<span class="have-badge small">{tx.on_its_way}</span>
								{/if}
							{/if}
						{:else if pending.kind === 'music'}
							<a class="small verify" href="https://musicbrainz.org/artist/{pending.a.mbid}" target="_blank" rel="noreferrer">{tx.check_it_on_musicbrainz}</a>
						{:else}
							<a class="small verify" href={localUrl(`https://www.themoviedb.org/${pending.kind === 'movie' ? 'movie' : 'tv'}/${pending.r.tmdb_id}`)} target="_blank" rel="noreferrer">{tx.check_it_on_tmdb}</a>
							<!-- what's there already: a badge (it's added without searching) -->
							{#if inServer(pending.kind, pending.r.tmdb_id)}
								<span class="have-badge small">{tx.in_2(server.app)}</span>
							{:else if onDisk}
								<span class="have-badge small" title={onDisk.name}>{tx.in_your_library_folder_file(onDisk.files, onDisk.files === 1 ? '' : 's')}</span>
							{/if}
						{/if}
					</div>
				</div>
				<!-- a song or an album: what downloads (only that) -->
				{#if rel}
					{#if rel.problem}
						<!-- (MusicBrainz busy, say: asked again when wanted) -->
						{#if rel.missing}
							<!-- not on MusicBrainz: what the indexers have for it instead -->
							<p class="notice error small">{rel.problem} <button type="button" class="link small" onclick={() => { const q = `${rel.artist} ${rel.name}`; dialog?.close(); findIndexers(q); }}>{tx.search_the_indexers}</button></p>
						{:else}
							<!-- busy: Add still adds it (in the background), or ask again now -->
							<p class="notice warn small">{rel.problem} {tx.add_anyway_later} <button type="button" class="link small" onclick={() => rel && askRelease({ what: rel.what, name: rel.name, artist: rel.artist, cover: rel.cover, find: rel.find })}>{tx.try_again}</button></p>
						{/if}
					{:else if !rel.pick}
						<p class="muted small">{tx.finding_it_on_musicbrainz}</p>
					{:else if rel.what === 'song'}
						<p class="small about">
							{tx.from_the(KIND_WORD[rel.pick.album_kind] ?? tx.kw_release)} <strong>{rel.pick.album}</strong>{tx.only_this_song_is_downloaded(rel.pick.year ? ` (${rel.pick.year})` : '', rel.pick.album_kind === 'single' ? '' : tx.not_rest_of_album)}
						</p>
						<!-- a song from an album: that album's description here, not under the song -->
						{#if rel.pick.album_kind !== 'single' && inLang(musicAbout?.album)}
							{@const al = inLang(musicAbout?.album)}
							{#if al}<Blurb text={al.text} url={al.url} lines={2} small />{/if}
						{/if}
					{:else}
						<p class="small about">{tx.only_this_is_downloaded_not_the(KIND_WORD[rel.pick.album_kind] ?? 'album', rel.pick.artist)}</p>
					{/if}
				{/if}
				{#if detail}<ReleaseDates {detail} />{/if}
				{#if shots.length}
					<div class="shots">
						{#each shots as url, i (url)}
							<button type="button" class="shot" onclick={() => (viewing = i)} aria-label={tx.show_scene_of_larger(i + 1, shots.length)}>
								<img src={url} alt="" loading="lazy" />
							</button>
						{/each}
					</div>
				{/if}
				{#if cast.length}
					<div class="cast-row">
						<span class="small muted">{tx.cast}</span>
						<CastList {cast} />
					</div>
				{/if}

				<details class="change">
				<summary>
					{profiles.find((x) => x.id === profile)?.name ?? ''}
					{#if pending.kind === 'series'}· {monitorMode === 'episode' && pending.episode ? tx.just_episode(pending.episode) : (MODES.find(([v]) => v === monitorMode)?.[1] ?? monitorMode)}{:else if pending.kind !== 'music'}· {AVAIL.find(([v]) => v === availability)?.[1] ?? availability}{/if}
					{#if pending.kind === 'series' && monitorMode === 'episode'}
						<span class="muted small">{tx.from_the_card}</span>
					{:else}
						<span class="muted small">{tx.from_2} <a href="/settings/rules">{tx.download_rules}</a>{tx.change_for_this_title}</span>
					{/if}
				</summary>
				<label class="field">
					{tx.quality}
					<select bind:value={profile} required>
						{#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
					</select>
				</label>

				{#if pending.kind === 'series'}
					<label class="field">
						{tx.download}
						<select bind:value={monitorMode}>
							<!-- from a Most downloaded card that names an episode: just it (offered there only) -->
							{#if pending.episode}<option value="episode">{tx.just_episode(pending.episode)}</option>{/if}
							{#each MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
				{:else if pending.kind === 'music' && !rel}
					<label class="field">
						{tx.download}
						<select bind:value={artistMode}>
							{#each ARTIST_MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
					<fieldset class="kinds">
						<legend class="small">{tx.which_kinds}</legend>
						{#each KINDS as [v, l] (v)}
							<label class="inline check small"><input type="checkbox" value={v} bind:group={albumKinds} /> {l}</label>
						{/each}
					</fieldset>
				{:else if pending.kind !== 'music'}
					<label class="field">
						{tx.start_searching}
						<select bind:value={availability}>
							{#each AVAIL as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
				{/if}
				</details>

				<label class="field">
					{tx.library_folder}
					<input bind:value={folder} list="folder-choices" spellcheck="false" autocomplete="off" />
					<datalist id="folder-choices">
						{#each foldersFor(pending.kind) as d (d.id)}<option value={d.path}>{d.name}</option>{/each}
					</datalist>
					<span class="muted small">
						{#if !folder.trim() || folder.trim() === defaultFolder(pending.kind)?.path}
							{tx.the_folder_from_settings_it_follows(defaultFolder(pending.kind)?.name ?? '')}
						{:else if foldersFor(pending.kind).some((d) => d.path === folder.trim())}
							{tx.one_of_your_library_folders}
						{:else}
							{tx.a_new_folder_it_s_created}
						{/if}
					</span>
				</label>
				<FolderTest path={folder.trim() || (defaultFolder(pending.kind)?.path ?? '')} />

				{#if own && own.suggested !== null}
					<fieldset class="own">
						<legend>{kindOf(pending.kind).folder}</legend>
						{#if own.own}
							{@const it = own.own}
							<div class="notice warn stack">
								<span><strong>{it.name}</strong> {tx.looks_like_the_own_folder_not(kindOf(pending.kind).possessive, found(pending.kind, it))}</span>
								<button type="button" onclick={() => (folder = it.library_folder)}>{tx.use_as_the_library_folder(it.library_folder)}</button>
							</div>
						{/if}
						{#each own.choices as ch (ch.name)}
							<label class="check">
								<input type="radio" name="own" value="use:{ch.name}" bind:group={ownPick} />
								<span>{tx.use_existing} <strong>{ch.name}</strong> <span class="muted small">{tx.found(found(pending.kind, ch))}</span></span>
							</label>
						{/each}
						<label class="check">
							<input type="radio" name="own" value="new" bind:group={ownPick} />
							<span>{own.choices.length ? tx.new_folder_colon : ''}<strong>{own.suggested}</strong> <span class="muted small">{tx.created_when_the_first_file_arrives}</span></span>
						</label>
						<label class="check">
							<input type="radio" name="own" value="other" bind:group={ownPick} />
							<span class="grow-row">{tx.other}
								<input class="grow" bind:value={ownOther} onfocus={() => (ownPick = 'other')} placeholder={tx.a_folder_name_in_there} spellcheck="false" aria-label={tx.other_folder_name} /></span>
						</label>
						<span class="muted small">{tx.new_files_go_into_this_folder}</span>
					</fieldset>
				{/if}

				{#if rel || !(pending.kind !== 'movie' && (isMusic ? artistMode : monitorMode) === 'none')}
					<label class="inline check">
						<input type="checkbox" bind:checked={searchNow} /> {tx.search_for_it_right_away}
					</label>
				{/if}
				<p class="muted small hint">
					{#if pending.kind === 'series' && monitorMode === 'episode'}
						{tx.only_this_episode_is_downloaded}
					{:else if pending.kind === 'series' && monitorMode === 'future'}
						{tx.episodes_that_have_already_aired_aren}
					{:else if rel}
						{tx.you_can_change_this_later_on(rel.pick?.artist ?? rel.artist)}
					{:else if pending.kind === 'music' && artistMode === 'future'}
						{tx.albums_already_out_aren_t_downloaded}
					{:else if pending.kind === 'movie'}
						{tx.any_quality_also_accepts_releases_that}
					{:else}
						{tx.you_can_change_this_later_on_2}
					{/if}
				</p>

				{#if error}<p class="notice error">{error.message}</p>{/if}
				<div class="row end">
					<button type="button" onclick={close}>{adding !== null || addingArtist !== null ? tx.close : tx.cancel}</button>
					<button
						class="primary"
						disabled={adding !== null || addingArtist !== null || !profile || (isMusic && !rel && albumKinds.length === 0) || (!!rel && !!rel.missing)}
					>
						{#if adding !== null || addingArtist !== null}
							{tx.adding_ellipsis}
						{:else}
							{tx.add_4}
						{/if}
					</button>
				</div>
			</form>
		{/if}
	</dialog>
	<dialog class="viewer" bind:this={viewer} onclose={() => (viewing = null)} onkeydown={viewerKey} aria-label={tx.scene}>
		{#if viewing !== null && shots[viewing]}
			<!-- a click anywhere but the picture or the arrows closes it (keys: Esc, ← →) -->
			<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
			<div class="stage" onclick={(e) => { if (e.target === e.currentTarget) viewer?.close(); }}>
				{#if shots.length > 1}
					<button type="button" class="nav prev" onclick={() => step(-1)} aria-label={tx.previous_scene}>‹</button>
				{/if}
				<img src={shots[viewing]} alt={tx.scene_of(viewing + 1, shots.length)} />
				{#if shots.length > 1}
					<button type="button" class="nav next" onclick={() => step(1)} aria-label={tx.next_scene}>›</button>
				{/if}
			</div>
		{/if}
	</dialog>
	{/if}
</main>

<style>
	.cast-row {
		display: grid;
		gap: 0.3rem;
		min-width: 0;
	}
	.shots {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 0.4rem;
	}
	.shot {
		padding: 0;
		border: 0;
		background: none;
		cursor: zoom-in;
		border-radius: 6px;
		overflow: hidden;
		display: block;
	}
	.shot:hover img,
	.shot:focus-visible img {
		filter: brightness(1.12);
	}
	.shots img {
		display: block;
		width: 100%;
		aspect-ratio: 16 / 9;
		object-fit: cover;
		border-radius: 6px;
		background: var(--surface-2, rgb(128 128 128 / 0.15));
	}
	@media (max-width: 560px) {
		.shots {
			grid-template-columns: repeat(2, 1fr);
		}
	}
	/* The scene viewer: the whole screen, the picture as large as fits, greyed around it */
	dialog.viewer {
		width: 100vw;
		height: 100dvh;
		max-width: none;
		max-height: none;
		margin: 0;
		padding: 0;
		border: 0;
		border-radius: 0;
		background: transparent;
		overflow: hidden;
	}
	dialog.viewer::backdrop {
		background: rgb(0 0 0 / 0.78);
	}
	.stage {
		width: 100%;
		height: 100%;
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.75rem;
		padding: 1.5rem;
		box-sizing: border-box;
	}
	.stage img {
		/* its own size: not the search results' poster size (the img rule below: 72px, 2:3) */
		width: auto;
		height: auto;
		aspect-ratio: auto;
		flex: 0 1 auto;
		background: none;
		max-width: min(100%, 1280px);
		max-height: 100%;
		min-width: 0;
		object-fit: contain;
		border-radius: 8px;
		box-shadow: 0 10px 40px rgb(0 0 0 / 0.5);
	}
	.nav {
		flex: none;
		width: 2.75rem;
		height: 2.75rem;
		border-radius: 50%;
		border: 0;
		background: rgb(255 255 255 / 0.16);
		color: #fff;
		font-size: 1.9rem;
		line-height: 1;
		cursor: pointer;
	}
	.nav:hover,
	.nav:focus-visible {
		background: rgb(255 255 255 / 0.3);
	}
	@media (max-width: 560px) {
		.stage {
			padding: 0.75rem;
			gap: 0.35rem;
		}
		.nav {
			width: 2.25rem;
			height: 2.25rem;
			font-size: 1.5rem;
		}
	}
	/* the cover beside what it is and what it's about; phones: beside its name only, the
	   rest under both (a column beside the cover is too narrow there to read) */
	.head {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		column-gap: 1rem;
		align-items: start;
	}
	.head-cover {
		grid-column: 1;
		grid-row: 1 / span 8;
	}
	.head-text {
		display: contents;
	}
	.head-text > :global(*) {
		grid-column: 2;
		margin-bottom: 0.3rem;
	}
	/* no picture (an artist with no photo): the words take the whole width */
	.head:not(:has(.head-cover)) {
		column-gap: 0;
	}
	.head:not(:has(.head-cover)) .head-text > :global(*) {
		grid-column: 1 / -1;
	}
	@media (max-width: 480px) {
		.head-cover {
			grid-row: 1;
		}
		.head-text > :global(:not(h2)) {
			grid-column: 1 / -1;
		}
		.head h2 {
			align-self: center;
		}
	}
	.head h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
	}
	.head p {
		margin: 0;
	}
	.field {
		display: grid;
		gap: 0.3rem;
	}
	.end {
		justify-content: flex-end;
	}
	.grow {
		flex: 1;
		min-width: 12rem;
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.check {
		cursor: pointer;
	}
	.hint {
		margin: 0;
	}
	.own {
		display: grid;
		grid-template-columns: minmax(0, 1fr); /* (the Other box shrinks to fit a phone) */
		gap: 0.4rem;
		border: 0;
		padding: 0;
		margin: 0;
		min-width: 0; /* a fieldset is as wide as its content otherwise */
	}
	.own .notice button {
		white-space: normal;
		overflow-wrap: anywhere;
		text-align: left;
	}
	.own legend {
		padding: 0;
		margin-bottom: 0.3rem;
	}
	.own strong {
		overflow-wrap: anywhere;
	}
	.grow-row .grow {
		min-width: 0;
	}
	.grow-row {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex: 1;
		min-width: 0;
	}
	.results {
		display: grid;
		gap: 0.75rem;
		margin-top: 1rem;
	}
	.result {
		display: flex;
		gap: 1rem;
		padding: 0.75rem;
		height: 100%;
		box-sizing: border-box;
	}
	.inplex {
		margin-left: 0.4rem;
		color: var(--accent);
		white-space: nowrap;
	}
	.about {
		margin: 0;
		line-height: 1.5;
	}
	.verify {
		display: inline-block;
		margin-top: 0.2rem;
	}
	.star {
		margin-left: 0.5rem;
		font-weight: 400;
		color: var(--muted);
		white-space: nowrap;
	}
	.a-title {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.2rem 0.5rem;
		min-width: 0;
	}
	.a-title .away {
		color: var(--accent);
		text-decoration: none;
	}
	.a-title .away:hover,
	.a-title .away:focus-visible {
		text-decoration: underline;
	}
	/* Each result is the way in: the whole box opens the Add dialog (or, in the library,
	   its page). Highlighted in the theme's own accent. */
	.pick {
		color: inherit;
		text-decoration: none;
		cursor: pointer;
		transition:
			border-color 0.12s,
			background-color 0.12s,
			box-shadow 0.12s;
	}
	.pick:hover,
	.pick:focus-visible {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 9%, var(--surface));
		box-shadow: 0 0 0 1px var(--accent);
	}
	.pick:focus-visible {
		outline: none;
	}
	.pick.busy {
		cursor: progress;
	}
	.pick.busy:hover {
		border-color: var(--border);
		background: var(--surface);
		box-shadow: var(--shadow);
	}
	/* the one being added stays highlighted behind its Add dialog (until it closes) */
	.pick.chosen,
	.pick.chosen:hover {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 9%, var(--surface));
		box-shadow: 0 0 0 1px var(--accent);
	}
	.owned {
		flex: none;
		padding: 0.15rem 0.55rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--muted);
		white-space: nowrap;
	}
	/* as the Library poster's chip: in the library, missing, downloading */
	.owned.acquired {
		color: var(--ok);
		border-color: currentColor;
	}
	.owned.missing {
		color: var(--warn);
		border-color: currentColor;
	}
	.owned.downloading,
	.owned.upcoming {
		color: var(--accent);
		border-color: currentColor;
	}
	/* (screenshots: see .shots and .stage) */
	img {
		width: 72px;
		aspect-ratio: 2 / 3;
		object-fit: cover;
		border-radius: 6px;
		background: var(--surface-2);
		flex: none;
	}
	.body {
		flex: 1;
		min-width: 0;
	}
	h2.group {
		margin: 1.4rem 0 -0.4rem;
		font-size: 0.95rem;
		color: var(--muted);
	}
	.avatar {
		width: 56px;
		height: 56px;
		border-radius: 50%;
		object-fit: cover;
		background: var(--surface-2);
		display: grid;
		place-items: center;
		font-size: 1.4rem;
		font-weight: 600;
		flex: none;
	}
	.kinds {
		border: none;
		padding: 0;
		margin: 0;
		gap: 0.75rem;
	}
	.kinds legend {
		margin-right: 0.5rem;
	}
	.overview {
		margin: 0.35rem 0 0;
		display: -webkit-box;
		-webkit-line-clamp: 3;
		line-clamp: 3;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	.change summary {
		cursor: pointer;
		margin-bottom: 0.5rem;
	}
	.change[open] {
		display: grid;
		gap: 0.75rem;
	}
	.have-badge {
		display: inline-block;
		margin-top: 0.4rem;
		justify-self: start;
		width: fit-content;
		padding: 0.1rem 0.55rem;
		border-radius: 999px;
		border: 1px solid currentColor;
		color: var(--accent);
	}
</style>
