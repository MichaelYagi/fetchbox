<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	import { srv, localKind } from '#lib/i18n/serverText.ts';
	import { i18n, tx  } from '#lib/i18n/index.svelte.ts';
	import { ask, askText } from '#lib/dialogs.svelte.ts';
	import { titleName, titlePoster } from '#lib/i18n/titles.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Badge from '#lib/Badge.svelte';
	import Path from '#lib/Path.svelte';
	import { ownProfiles } from '#lib/kinds.ts';
	import ReleasesTable from '#lib/ReleasesTable.svelte';
	import Cover from '#lib/Cover.svelte';
	import PictureChooser from '#lib/PictureChooser.svelte';
	import Blurb from '#lib/Blurb.svelte';
	import { addInBackground, follow, forAWhile } from '#lib/addInBackground.ts';
	import CastList from '#lib/CastList.svelte';
	import Section from '#lib/Section.svelte';
	import PluginBits, { pluginActions, runAction, type Act } from '#lib/PluginBits.svelte';
	import { ago, ApiError, bytes, del, duration, get, patch, post, put, type S, type Title } from '#lib/api.ts';

	const id = $derived(page.params.id ?? '');
	let title = $state<Title | null>(null);
	// how each file was placed in the library
	const LINK: Record<string, string> = $derived({ existing: tx.link_adopted, hardlink: tx.link_hardlinked, hardlink_or_copy: tx.link_hardlinked, hardlink_only: tx.link_hardlinked, copy: tx.link_copied, move: tx.link_moved, symlink: tx.link_symlinked });
	// its words in the reader's language (none in English, or until the server has them)
	let local = $state<S['TitleTextOut'] | null>(null);
	// fetched when the title or the language changes, not each time the title reloads
	// (every few seconds): only its id and kind are followed
	const textFor = $derived(title && title.kind !== 'music' ? `${title.id}:${i18n.lang}` : '');
	$effect(() => {
		const key = textFor;
		const [id, lang] = key.split(':');
		local = null;
		if (!key || lang === 'en') return;
		get<S['TitleTextOut']>(`/titles/${id}/text`, { language: lang })
			.then((t) => textFor === key && (local = t))
			.catch(() => {});
	});
	const epName = (season: number, e: { number: number; name?: string | null }) =>
		local?.episodes[`${season}:${e.number}`] ?? e.name;
	// What friends and family asked for of it: whose, how long it's kept; the admin's say
	let asks = $state<S['RequestOut'][]>([]);
	async function loadAsks() {
		const i = id;
		const got = await get<S['RequestOut'][]>('/requests', { title_id: i, state: 'approved' }).catch(() => [] as S['RequestOut'][]);
		if (i === id) asks = got;
	}
	$effect(() => {
		void id;
		loadAsks();
	});
	async function keepAsk(r: S['RequestOut'], action: 'forever' | 'extend' | 'shorten' | 'remove') {
		let days: number | null = null;
		if (action === 'extend' || action === 'shorten') {
			const got = await askText(action === 'extend' ? tx.keep_how_many_more : tx.remove_how_many_sooner, { ok: action === 'extend' ? tx.extend_word : tx.shorten_word });
			days = Number(got);
			if (got === null || !(days > 0)) return;
		}
		if (action === 'remove' && !(await ask(tx.remove_request_confirm(r.name), tx.remove, true))) return;
		try {
			await post(`/requests/${r.id}/keep`, { action, days });
			if (action === 'remove') await goto('/');
			else await loadAsks();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	function keptText(r: S['RequestOut']): string {
		if (r.keep === 'forever') return tx.kept_for_good_lower;
		if (r.expires_at) {
			const d = Math.round((Date.parse(r.expires_at) - Date.now()) / 86_400_000);
			return d <= 0 ? tx.leaving_today_lower : tx.days_left_until(d, r.expires_at.slice(0, 10));
		}
		if (!r.available_at) return r.keep === 'days' ? tx.kept_days_once_here(r.keep_days) : tx.kept_until_watched_once_here;
		return tx.kept_until_watched_lower;
	}
	// The header's text, measured: the poster beside it is as tall (see .poster)
	let infoHeight = $state(0);
	let files = $state<S['FileOut'][]>([]);
	// where its files go (or went): its library folder and its own folder in there
	let folder = $state<S['TitleFolderOut'] | null>(null);
	let history = $state<S['HistoryOut'][]>([]);
	let profiles = $state<S['ProfileOut'][]>([]);
	let destinations = $state<S['DestinationOut'][]>([]);
	let releases = $state<S['InteractiveOut'] | null>(null);
	let releasesFor = $state('');
	let seasons = $state<S['SeasonOut'][]>([]);
	let open = $state<Record<number, boolean>>({});
	let albums = $state<S['AlbumOut'][]>([]);
	let openAlbum = $state<Record<string, boolean>>({});
	// Pictures from TMDB, when it has them: a scene behind the header, a frame per episode.
	// Fetched once per title (not with the 5-second refresh); nothing waits for them.
	let backdrop = $state<string | null>(null);
	// From TMDB too: tagline, rating, certification, cast, trailer, season posters
	let extra = $state<{ tagline?: string | null; rating?: number | null; certification?: string | null; cast: S['CastMember'][]; trailer_url?: string | null; credits?: S['Credit'][] }>({ cast: [] });
	let seasonPosters = $state<Record<number, string>>({});
	let stills = $state<Record<string, string>>({});
	let picturesFor = '';
	$effect(() => {
		const t = title;
		if (!t || !t.tmdb_id || (t.kind !== 'movie' && t.kind !== 'series')) return;
		const lang = i18n.lang;
		const key = `${t.kind}:${t.tmdb_id}:${lang}`;
		if (key === picturesFor) return;
		picturesFor = key;
		backdrop = null;
		stills = {};
		extra = { cast: [] };
		seasonPosters = {};
		const path = t.kind === 'movie' ? `/discovery/movies/${t.tmdb_id}` : `/discovery/series/${t.tmdb_id}`;
		get<S['MovieDetail'] | S['SeriesDetail']>(path, lang === 'en' ? undefined : { language: lang })
			.then((d) => {
				if (picturesFor !== key) return;
				backdrop = d.backdrop_urls?.[0] ?? null;
				extra = { tagline: d.tagline, rating: d.rating, certification: d.certification, cast: d.cast ?? [], trailer_url: d.trailer_url, credits: d.credits ?? [] };
				const sp: Record<number, string> = {};
				for (const season of 'seasons' in d ? d.seasons : []) if (season.poster_url) sp[season.number] = season.poster_url;
				seasonPosters = sp;
				const got: Record<string, string> = {};
				for (const season of 'seasons' in d ? d.seasons : [])
					for (const ep of season.episodes ?? []) if (ep.still_url) got[`${ep.season}:${ep.number}`] = ep.still_url;
				stills = got;
			})
			.catch(() => {});
	});
	// Open in Plex (Jellyfin, Emby): only when a media server has it (asked once per title)
	let watchAt = $state<S['MediaLinkOut'] | null>(null);
	const serverApp = $derived(watchAt?.app || 'Plex'); // Plex, Jellyfin or Emby
	let linkFor = '';
	$effect(() => {
		const t = title;
		if (!t || !['movie', 'series', 'music'].includes(t.kind)) return;
		// only once there's something of it to watch (asked again when that changes)
		const have = t.wanted[0]?.state === 'acquired' || (t.episodes?.acquired ?? 0) > 0 || (t.albums?.acquired ?? 0) > 0;
		const key = `${t.id}:${have}`;
		if (linkFor === key) return;
		linkFor = key;
		if (!have) {
			watchAt = null;
			return;
		}
		watchAt = null;
		const q: Record<string, string | number> = { kind: t.kind, name: t.name };
		if (t.year) q.year = t.year;
		if (t.tmdb_id) q.tmdb_id = t.tmdb_id;
		if (t.imdb_id) q.imdb_id = t.imdb_id;
		if (t.tvdb_id) q.tvdb_id = t.tvdb_id;
		if (t.mbid) q.mbid = t.mbid;
		get<S['MediaLinkOut'] | null>('/media-servers/link', q)
			.then((l) => linkFor === key && (watchAt = l))
			.catch(() => {});
	});
	// The backdrop runs the page's full width: the width it shows, measured (100vw would
	// include a vertical scrollbar, as on Windows, and the page would scroll sideways)
	$effect(() => {
		const root = document.documentElement;
		const measure = () => root.style.setProperty('--page-width', `${root.clientWidth}px`);
		measure();
		const watch = new ResizeObserver(measure);
		watch.observe(root);
		return () => {
			watch.disconnect();
			root.style.removeProperty('--page-width');
		};
	});
	// where the poster goes: Plex when you have it there, else TMDB
	const posterHref = $derived(
		watchAt?.url ??
			(title?.tmdb_id && (title.kind === 'movie' || title.kind === 'series')
				? localUrl(`https://www.themoviedb.org/${title.kind === 'series' ? 'tv' : 'movie'}/${title.tmdb_id}`)
				: null)
	);
	// an episode you have, where Plex has it: its page there
	const plexEp = (season: number, e: S['EpisodeOut']) =>
		e.wanted.state === 'acquired' ? watchAt?.episodes?.[`${season}:${e.number}`] : undefined;
	// The ⋯ menu: closes once something in it is chosen
	let menuOpen = $state(false);
	let picking = $state(false); // Change picture
	// an artist: what Wikipedia says, in the reader's language where it has an article
	const about = $derived(title?.kind === 'music' ? (title.about?.[i18n.lang] ?? title.about?.en ?? null) : null);
	// …opening leftwards when there's no room for it on the right (a phone)
	$effect(() => {
		if (!menuOpen) return;
		requestAnimationFrame(() => {
			const menu = document.querySelector<HTMLElement>('details.more[open] > .menu');
			if (!menu) return;
			menu.classList.remove('flip');
			const room = document.documentElement.clientWidth;
			if (menu.getBoundingClientRect().right > room - 4) menu.classList.add('flip');
		});
	});
	// …and when you click anywhere else, or press Escape
	$effect(() => {
		if (!menuOpen) return;
		const outside = (e: PointerEvent) => {
			if (!(e.target instanceof Element) || !e.target.closest('details.more')) menuOpen = false;
		};
		const escape = (e: KeyboardEvent) => {
			if (e.key === 'Escape') menuOpen = false;
		};
		document.addEventListener('pointerdown', outside);
		document.addEventListener('keydown', escape);
		return () => {
			document.removeEventListener('pointerdown', outside);
			document.removeEventListener('keydown', escape);
		};
	});
	const pick = (fn: () => unknown) => () => {
		menuOpen = false;
		fn();
	};
	let editions = $state<Record<string, S['EditionOut'][]>>({});
	let showKinds = $state<Record<string, boolean>>({});
	let error = $state('');
	let message = $state('');
	$effect(() => {
		if (!message) return;
		const t = setTimeout(() => (message = ''), 8000);
		return () => clearTimeout(t);
	});
	let busy = $state('');
	// Plugins' actions for one episode (none when no plugin offers any)
	let itemActions = $state<Act[]>([]);
	$effect(() => {
		pluginActions().then((a) => (itemActions = a.filter((x) => x.on === 'item')));
	});
	// only the ones for this kind of title (Subtitles: movies and shows, not comics)
	const forHere = (a: Act) => !a.kinds || (!!title && a.kinds.includes(title.kind));
	const itemActionsHere = $derived(itemActions.filter(forHere));
	// a season's (a group's): beside its Choose a release
	let groupActions = $state<Act[]>([]);
	$effect(() => {
		pluginActions().then((a) => (groupActions = a.filter((x) => x.on === 'group')));
	});
	const groupActionsHere = $derived(groupActions.filter(forHere));
	// the last column grows to hold them, rather than pushing the table past the screen
	// (each button: its label at the small size, plus its padding and the gap)
	const actWidth = $derived(
		itemActionsHere.length ? `${5.5 + itemActionsHere.reduce((w, a) => w + a.label.length * 0.5 + 1.75, 0)}rem` : null
	);
	// A plugin's button on a row: its result in a notice at the bottom of the screen, seen
	// wherever on the page it was pressed
	let toast = $state('');
	let toastTimer: ReturnType<typeof setTimeout> | undefined;
	async function runItem(a: Act, item: string) {
		clearTimeout(toastTimer);
		toast = tx.action_working(srv(a.label));
		try {
			toast = await runAction(a, item);
			await load(); // its files and history, as the plugin left them
		} catch (e) {
			toast = e instanceof ApiError ? e.message : String(e);
		}
		toastTimer = setTimeout(() => (toast = ''), 10000);
	}
	// Change: another folder for it (full path), moving what's there or not
	let editingFolder = $state(false);
	// The poster's height follows the header's text, but not the folder form: opening it
	// (Change) would otherwise make the poster grow
	let posterHeight = $state(0);
	$effect(() => {
		if (!editingFolder) posterHeight = infoHeight;
	});
	let newFolder = $state('');
	let moveFiles = $state(true);

	async function saveFolder(e: SubmitEvent) {
		e.preventDefault();
		busy = 'folder';
		error = '';
		try {
			const r = await put<S['FolderChangeOut']>(`/titles/${id}/folder`, { path: newFolder.trim(), move: moveFiles });
			editingFolder = false;
			message = r.failed.length
				? tx.folder_changed_some_failed(r.moved, r.failed.length, r.failed[0].error)
				: r.moved
					? tx.folder_changed_moved(r.moved)
					: tx.folder_changed_new;
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = '';
		}
	}

	const series = $derived(title?.kind === 'series');
	const music = $derived(title?.kind === 'music');
	// A plugin media kind's title (a comic series): its items, as the plugin listed them
	const pluginTitle = $derived(!!title && !['movie', 'series', 'music'].includes(title.kind));
	let pluginItems = $state<S['PluginItemOut'][]>([]);
	let itemWord = $state('item'); // the kind's word for them: "issue"
	$effect(() => {
		if (pluginTitle && title)
			get<S['MediaKindOut'][]>('/plugins/kinds')
				.then((ks) => (itemWord = ks.map(localKind).find((k) => k.id === title?.kind)?.levels.at(-1) ?? 'item'))
				.catch(() => {});
	});
	$effect(() => {
		if (pluginTitle && title) get<S['PluginItemOut'][]>(`/plugins/titles/${title.id}/items`).then((x) => (pluginItems = x)).catch(() => {});
	});
	// read again in the background (its source asked there), followed while it's quick
	const refreshPlugin = () => act('refresh', async () => {
		const done = await addInBackground(`/plugins/titles/${id}/refresh`, {}, title?.name ?? '', forAWhile());
		if ('failed' in done) throw new ApiError(0, done.failed);
		pluginItems = await get<S['PluginItemOut'][]>(`/plugins/titles/${id}/items`);
	});
	// Movies and TV: read again from TMDB in the background (its details, its episodes and
	// their descriptions), followed while it's quick; the page shows it when it's done
	const refreshTitle = () => act('refresh', async () => {
		const done = await addInBackground(`/titles/${id}/refresh`, {}, title?.name ?? '', forAWhile());
		if ('failed' in done) throw new ApiError(0, done.failed);
		await load();
	});
	// Which of the kind's qualities this title takes, and when it's good enough
	let pq = $state<S['TitleQualities'] | null>(null);
	$effect(() => {
		if (pluginTitle && title) get<S['TitleQualities']>(`/plugins/titles/${title.id}/qualities`).then((q) => (pq = q)).catch(() => {});
	});
	const savePq = () => act('qualities', async () => {
		if (pq) pq = await put<S['TitleQualities']>(`/plugins/titles/${id}/qualities`, { qualities: pq.qualities, cutoff: pq.cutoff });
		message = tx.saved_plain;
	});
	const togglePq = (q: string, on: boolean) => {
		if (!pq) return;
		const set = on ? [...pq.qualities, q] : pq.qualities.filter((x) => x !== q);
		const qualities = pq.available.filter((x) => set.includes(x));
		pq = { ...pq, qualities, cutoff: qualities.includes(pq.cutoff) ? pq.cutoff : (qualities[0] ?? pq.cutoff) };
	};
	// Search all missing, or the items given: what happened, said beside the button
	let searchNote = $state('');
	const plural = (n: number, w: string) => tx.counted(n, w);
	const searchPlugin = (itemIds: string[] | null = null) =>
		act('search', async () => {
			searchNote = '';
			const r = await post<S['PluginSearchOut']>(`/plugins/titles/${id}/search`, itemIds ? { item_ids: itemIds } : {});
			searchNote = !r.searched
				? tx.nothing_to_search_item(itemWord)
				: r.grabbed
					? tx.searched_grabbed(plural(r.searched, itemWord), r.grabbed)
					: r.results
						? tx.searched_none_fitting(plural(r.searched, itemWord), r.results, itemWord)
						: tx.searched_nothing(plural(r.searched, itemWord));
			pluginItems = await get<S['PluginItemOut'][]>(`/plugins/titles/${id}/items`);
		});
	const monitorAll = (on: boolean) =>
		act('monitor', async () => {
			await put(`/plugins/titles/${id}/monitored`, { monitored: on });
			pluginItems = await get<S['PluginItemOut'][]>(`/plugins/titles/${id}/items`);
		});
	const monitorItem = (i: S['PluginItemOut'], on: boolean) =>
		act('monitor', async () => {
			await patch(`/wanted/${i.id}`, { monitored: on });
			pluginItems = await get<S['PluginItemOut'][]>(`/plugins/titles/${id}/items`);
		});
	const wanted = $derived(series || music ? null : (title?.wanted[0] ?? null));

	async function load() {
		try {
			const [t, f, h] = await Promise.all([
				get<Title>(`/titles/${id}`),
				get<S['FileOut'][]>(`/titles/${id}/files`),
				get<S['HistoryPage']>(`/titles/${id}/history`, { limit: 50 })
			]);
			title = t;
			files = f;
			history = h.items;
			get<S['TitleFolderOut']>(`/titles/${id}/folder`)
				.then((x) => (folder = x))
				.catch(() => (folder = null)); // no library folder for its kind yet
			if (t.kind === 'music') albums = await get<S['AlbumOut'][]>(`/titles/${id}/albums`);
			if (t.kind === 'series') {
				seasons = await get<S['SeasonOut'][]>(`/titles/${id}/episodes`);
				if (Object.keys(open).length === 0) {
					// open the newest season with something to do, else the newest
					const regular = seasons.filter((x) => x.number > 0);
					const todo = [...regular].reverse().find((x) => x.episodes.some((e) => e.wanted.state !== 'acquired' && e.wanted.monitored));
					const pick = todo ?? regular[regular.length - 1];
					if (pick) open = { [pick.number]: true };
				}
			}
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}

	$effect(() => {
		void id;
		load();
		get<S['ProfileOut'][]>('/quality-profiles').then((p) => (profiles = p));
		get<S['DestinationOut'][]>('/destinations').then((d) => (destinations = d));
		const t = setInterval(load, 5000);
		return () => clearInterval(t);
	});

	async function act(name: string, fn: () => Promise<unknown>, done?: string) {
		busy = name;
		error = '';
		message = '';
		try {
			await fn();
			if (done) message = done;
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	const searchNow = () =>
		act('search', () => post(`/titles/${id}/search`), tx.searching_every_indexer_grab);
	const interactive = () =>
		act('interactive', async () => {
			releasesFor = '';
			releases = await get<S['InteractiveOut']>('/releases', { wanted_item_id: wanted!.id });
		});
	const reveal = () => setTimeout(() => document.getElementById('releases')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
	const pad = (n: number) => String(n).padStart(2, '0');
	const seasonName = (n: number) => (n === 0 ? tx.specials : tx.season_n(n));
	const chooseSeason = (n: number) =>
		act('interactive', async () => {
			releases = null;
			releasesFor = tx.season_packs_first(seasonName(n));
			releases = await get<S['InteractiveOut']>('/releases', { title_id: id, season: n });
			reveal();
		});
	const chooseEpisode = (sn: number, e: S['EpisodeOut']) =>
		act('interactive', async () => {
			releases = null;
			releasesFor = `S${pad(sn)}E${pad(e.number)}${e.name ? ` · ${e.name}` : ''}`;
			releases = await get<S['InteractiveOut']>('/releases', { wanted_item_id: e.wanted.id });
			reveal();
		});
	const grab = (r: S['ReleaseOut']) =>
		act('grab', async () => {
			const item = releases?.wanted_item_id;
			await post('/grabs', {
				release_id: r.release_id,
				...(item ? { wanted_item_ids: [item] } : {}),
				allow_rejected: !r.accepted
			});
			releases = null;
		}, tx.grabbed_title(r.candidate.title));
	const searchSeason = (n: number) =>
		act('search', () => post(`/titles/${id}/seasons/${n}/search`), tx.searching_season(seasonName(n)));
	const ticked = (x: S['SeasonOut']) => x.episodes.filter((e) => e.wanted.monitored).length;
	const monitorSeason = (n: number, on: boolean) =>
		act('monitor', () => patch(`/titles/${id}/seasons/${n}`, { monitored: on }));
	const monitorEpisode = (w: S['WantedOut'], on: boolean) =>
		act('monitor', () => patch(`/wanted/${w.id}`, { monitored: on }, w.etag));
	const setMode = (mode: string) =>
		act('mode', () => patch(`/titles/${id}`, { monitor_mode: mode }, title!.etag));
	const setAvailability = (v: string) =>
		act('availability', () => patch(`/titles/${id}`, { minimum_availability: v }, title!.etag));
	// anything monitored that isn't released yet (movie, episode, album, item): one wording
	const notOut = (date?: string | null) => (date ? tx.not_out_yet_date(date) : tx.not_out_yet_plain);
	const todayIso = () => new Date().toISOString().slice(0, 10);
	const aired = (e: S['EpisodeOut']) => !!e.air_date && e.air_date <= new Date().toISOString().slice(0, 10);
	// Missing only when wanted (ticked), out and not here; unticked and not here: not wanted
	function epState(e: S['EpisodeOut']): string {
		if (e.wanted.state === 'missing' && !e.wanted.monitored) return tx.not_monitored_cap;
		if (e.wanted.state === 'missing' && !aired(e)) return notOut(e.air_date);
		return '';
	}
	function seasonCount(x: S['SeasonOut']): string {
		const got = x.episodes.filter((e) => e.wanted.state === 'acquired').length;
		return x.episodes.length ? tx.n_of_m_in_library(got, x.episodes.length) : tx.no_episodes_yet;
	}
	// ---- music ----
	const ARTIST_MODES: [string, string][] = $derived([
		['all', tx.artist_all_albums],
		['future', tx.artist_new_albums],
		['latest', tx.artist_latest_album],
		['none', tx.nothing]
	]);
	const KIND_NAMES: [string, string][] = $derived([
		['album', tx.albums_album],
		['ep', tx.albums_ep],
		['single', tx.albums_single],
		['live', tx.albums_live],
		['compilation', tx.albums_compilation],
		['other', tx.remixes_more]
	]);
	// Yours first: what you have or want, when that's some of their music (an artist added
	// for one album or song, of 1,270): then everything else, by kind
	const mine = (a: S['AlbumOut']) => a.wanted.monitored || a.wanted.state !== 'missing';
	const yours = $derived(albums.filter(mine));
	const splitYours = $derived(yours.length > 0 && yours.length < albums.length && yours.length <= 24);
	const albumKinds = $derived([
		...(splitYours ? [{ kind: 'yours', label: tx.yours, items: yours }] : []),
		...KIND_NAMES.map(([k, l]) => ({
			kind: k,
			label: l,
			items: albums.filter((a) => a.kind === k && !(splitYours && mine(a)))
		})).filter((g) => g.items.length)
	]);
	// a kind is shown open when one of its albums is wanted
	const kindOpen = (k: string, items: S['AlbumOut'][]) => showKinds[k] ?? items.some((a) => a.wanted.monitored);
	const released = (a: S['AlbumOut']) => !!a.release_date && a.release_date <= new Date().toISOString().slice(0, 10);
	const fmtLen = (ms: number | null) => (ms ? `${Math.floor(ms / 60000)}:${String(Math.round((ms % 60000) / 1000)).padStart(2, '0')}` : '');
	const albumLen = (a: S['AlbumOut']) => fmtLen(a.tracks.reduce((n, t) => n + (t.length_ms ?? 0), 0));
	const monitorAlbum = (a: S['AlbumOut'], on: boolean) =>
		act('monitor', () => patch(`/wanted/${a.wanted.id}`, { monitored: on }, a.wanted.etag));
	// an album wanted for some songs only: all of it from now on
	const wantWhole = (a: S['AlbumOut']) =>
		act('whole', () => post('/music/want', { artist_mbid: title?.mbid ?? '', album_mbid: a.mbid, search: true }), tx.all_of_wanted(a.name));
	const searchAlbum = (a: S['AlbumOut']) =>
		act('search', () => post(`/wanted/${a.wanted.id}/search`), tx.searching_for_best(a.name));
	const chooseAlbum = (a: S['AlbumOut']) =>
		act('interactive', async () => {
			releases = null;
			releasesFor = a.name;
			releases = await get<S['InteractiveOut']>('/releases', { wanted_item_id: a.wanted.id });
			reveal();
		});
	async function toggleAlbum(a: S['AlbumOut']) {
		openAlbum = { ...openAlbum, [a.id]: !openAlbum[a.id] };
		if (openAlbum[a.id] && !editions[a.id] && a.editions) {
			try {
				editions = { ...editions, [a.id]: await get<S['EditionOut'][]>(`/albums/${a.id}/editions`) };
			} catch {
				/* the track list still shows */
			}
		}
	}
	const chooseEdition = (a: S['AlbumOut'], mbid: string) =>
		// its track list fetched in the background (MusicBrainz), followed while it's quick
		act('edition', async () => {
			const r = await put<{ job_id: string }>(`/albums/${a.id}/edition?background=true`, { edition_mbid: mbid });
			const done = await follow(r.job_id, forAWhile());
			if ('failed' in done) throw new ApiError(0, done.failed);
		}, tx.edition_changed);
	const editionLabel = (e: S['EditionOut']) =>
		[e.date?.slice(0, 4), e.country, e.formats.join('+'), tx.n_tracks_plain(e.tracks), fmtLen(e.length_ms)].filter(Boolean).join(' · ');

	const MODES: [string, string][] = $derived([
		['all', tx.import_mode_all],
		['future', tx.import_mode_future],
		['missing', tx.import_mode_missing],
		['first_season', tx.first_season],
		['latest_season', tx.latest_season_opt],
		['none', tx.nothing]
	]);
	const AVAIL: [string, string][] = $derived([
		['released', tx.when_released],
		['in_cinemas', tx.when_in_cinemas],
		['announced', tx.right_away]
	]);
	const monitor = (on: boolean) =>
		act('monitor', () => patch(`/wanted/${wanted!.id}`, { monitored: on }, wanted!.etag));
	const setProfile = (pid: string) =>
		act('profile', () => patch(`/titles/${id}`, { profile_id: pid }, title!.etag));

	// File sizes for this title: its profile's (Normal), larger for this title only, or any
	// size. Shown in real sizes for this title; tucked in the ⋯ menu unless it's been
	// changed, or releases were turned down for their size.
	let showSizes = $state(false);
	const sizeShown = $derived(
		!!title &&
			(showSizes ||
				title.size_allowance != null ||
				!!title.any_size ||
				!!(title.refused?.reasons as Record<string, number> | undefined)?.size_too_large ||
				!!(title.refused?.reasons as Record<string, number> | undefined)?.size_too_small)
	);
	// the profile's largest size for its "good enough" quality, in this title's terms (MB)
	const sizeBase = $derived.by(() => {
		if (!title || pluginTitle) return null;
		const p = profiles.find((x) => x.id === title!.profile_id);
		const q = p?.ladder.find((t) => t.name === p.cutoff)?.qualities[0];
		if (!p || !q) return null;
		const lim = (p.sizes as Record<string, S['SizeLimit']> | undefined)?.[q] ?? (p.default_sizes as Record<string, S['SizeLimit']> | undefined)?.[q];
		if (!lim || lim.max == null) return null;
		const minutes = title.kind === 'music' ? 45 : (title.runtime ?? (title.kind === 'series' ? 45 : 120));
		return { mb: lim.max * minutes, per: title.kind === 'series' ? tx.per_episode : title.kind === 'music' ? tx.per_album : '' };
	});
	const sizeText = (mb: number) => (mb >= 1024 ? `${mb / 1024 < 10 ? +(mb / 1024).toFixed(1) : Math.round(mb / 1024)} GB` : `${Math.round(mb)} MB`);
	const upTo = (k: number) => (sizeBase ? tx.up_to_size(sizeText(sizeBase.mb * k), sizeBase.per) : tx.times_usual(k));
	const SIZE_STEPS: [number, string][] = $derived([[1.5, tx.size_larger], [2, tx.size_much_larger]]);
	const sizeValue = $derived(title?.any_size ? 'any' : title?.size_allowance != null ? String(title.size_allowance) : '');
	// another multiple already set (or the one a refused release needs): shown as its own size
	const sizeExtra = $derived(
		[title?.size_allowance, title?.refused?.allowance_needed as number | null | undefined]
			.filter((n): n is number => n != null && !SIZE_STEPS.some(([k]) => k === n))
			.filter((n, i, all) => all.indexOf(n) === i)
	);
	const sizeBody = (v: string) => (v === 'any' ? { any_size: true, size_allowance: null } : v === '' ? { any_size: false, size_allowance: null } : { any_size: false, size_allowance: Number(v) });
	const setSizes = (v: string) => ((showSizes = true), act('sizes', () => patch(`/titles/${id}`, sizeBody(v), title!.etag)));
	// from the found-but-not-taken note: allow it for this title, then search again
	const allowAndSearch = (v: string) =>
		act('sizes', async () => {
			await patch(`/titles/${id}`, sizeBody(v), title!.etag);
			if (pluginTitle) await post(`/plugins/titles/${id}/search`, {});
			else await post(`/titles/${id}/search`);
		}, tx.saved_searching_again);
	const stillMissing = $derived(
		!!title &&
			(title.kind === 'movie'
				? wanted?.state === 'missing'
				: title.kind === 'series'
					? !!title.episodes?.missing
					: title.kind === 'music'
						? !!title.albums?.missing
						: pluginItems.some((i) => i.state === 'missing'))
	);
	const REASONS: Record<string, string> = $derived({ size_too_large: tx.reason_too_large, size_too_small: tx.reason_too_small, quality_not_allowed: tx.reason_quality, rule: tx.reason_rule });
	const gbOf = (b: number | null | undefined) => (b ? `${(b / 1024 ** 3).toFixed(1)} GB` : '');
	const unlock = () =>
		act('unlock', () => post(`/wanted/${wanted!.id}/unlock`), tx.unlocked_upgrade);
	// A bad copy, gone: to the library folder's recycle folder (emptied after the days in
	// Settings), dropped from Plex; nothing is downloaded instead (Redownload does that)
	const deleteFile = async (f: S['FileOut']) => {
		const name = f.relative_path.split('/').pop();
		const ok = await ask(
			tx.delete_file_confirm(name),
			tx.delete,
			true
		);
		if (ok) act('delete', () => del(`/files/${f.id}`), tx.deleted);
	};
	const redownload = async () => {
		if (!(await ask(tx.redownload_confirm, tx.download_again, true))) return;
		act('redownload', () => post(`/wanted/${wanted!.id}/redownload`), tx.searching_new_copy);
	};
	// Files already in its folder that Fetchbox didn't know (from before it): counted as in
	// the library, where they are
	const rescan = () =>
		act('rescan', async () => {
			const r = await post<S['RescanOut']>(`/titles/${id}/rescan`);
			const parts = [r.adopted ? tx.rescan_found(r.adopted, r.by_plex) : tx.rescan_nothing];
			if (r.unplaced.length) parts.push(tx.rescan_unplaced(r.unplaced.length, r.unplaced.map((p) => p.split('/').pop()).join(', ')));
			message = parts.join(' ');
		});
	const remove = async () => {
		if (!(await ask(tx.remove_title_confirm(title!.name), tx.remove, true))) return;
		act('delete', async () => {
			await del(`/titles/${id}`, undefined, title!.etag);
			await goto('/');
		});
	};

	// "en.srt" -> "English" (a subtitle's language, from its two-letter code); null otherwise
	function sidecarLanguage(suffix: string): string | null {
		const code = suffix.split('.')[0];
		if (!/^[a-z]{2}(-[a-z]{2})?$/i.test(code)) return null;
		try {
			return new Intl.DisplayNames([i18n.lang], { type: 'language' }).of(code) ?? null;
		} catch {
			return null;
		}
	}
	function fullPath(f: S['FileOut'], rel: string = f.relative_path): string {
		const dest = destinations.find((d) => d.id === f.destination_id);
		if (!dest) return rel;
		const sep = dest.path.includes('\\') && !dest.path.includes('/') ? '\\' : '/';
		return dest.path.replace(/[\\/]+$/, '') + sep + rel;
	}

	// The strip under the title: what's in the library, at a glance
	const strip = $derived.by(() => {
		if (!title) return [] as [string, string][];
		const out: [string, string][] = [];
		const total = files.reduce((n, f) => n + f.size, 0);
		const c = title.episodes ?? title.albums ?? title.items ?? null;
		if (c) {
			// files there count, ticked or not; "x of all its episodes" (as the poster's bar)
			if (!c.acquired) return out;
			const all = title.episodes?.episodes ?? title.albums?.albums ?? title.items?.items ?? c.acquired;
			const noun = title.episodes ? tx.noun_episodes : title.albums ? tx.noun_albums : tx.noun_items;
			out.push(['check', c.missing ? tx.n_of_all_noun(c.acquired, all, noun) : tx.tone_in_library]);
		} else if (title.wanted[0]?.state === 'acquired') out.push(['check', tx.tone_in_library]);
		else return out;
		const f = files[0];
		if (f && files.length === 1) {
			out.push(['film', String(f.quality.name)]);
			const m = (f.mediainfo ?? {}) as Record<string, any>;
			if (total) out.push(['disk', bytes(total)]);
			if (m.hdr?.length) out.push(['sun', m.hdr.join(' ')]);
			const audio = (m.audio_codecs ?? []) as string[];
			if (audio.some((a) => /atmos/i.test(a))) out.push(['sound', 'Atmos']);
			else if (audio.length) out.push(['sound', [audio[0], m.audio_channels].filter(Boolean).join(' ')]);
		} else if (total) out.push(['disk', bytes(total)]);
		return out;
	});
	// History: an icon and a colour per kind of event
	const MARK: Record<string, [string, string]> = {
		grabbed: ['↓', 'accent'],
		imported: ['✓', 'ok'],
		upgraded: ['↑', 'ok'],
		failed: ['✕', 'error'],
		deleted: ['−', 'warn'],
		unlocked: ['◌', 'muted'],
		sidecar_added: ['+', 'accent'],
		sidecar_removed: ['−', 'muted'],
		plugin_action: ['◆', 'accent']
	};

	const EVENTS: Record<string, string> = $derived({
		grabbed: tx.ev_grabbed,
		imported: tx.ev_imported,
		upgraded: tx.ev_upgraded,
		failed: tx.ev_failed,
		deleted: tx.ev_deleted,
		unlocked: tx.ev_unlocked,
		sidecar_added: tx.ev_added,
		sidecar_removed: tx.ev_removed,
		plugin_action: tx.ev_plugin
	});
	// One row per event; a grab or import of several episodes at once shows once, counted.
	const grouped = $derived.by(() => {
		const out: { h: S['HistoryOut']; n: number }[] = [];
		for (const h of history) {
			const last = out[out.length - 1];
			const d = h.data as Record<string, unknown>;
			const ld = last?.h.data as Record<string, unknown> | undefined;
			if (last && last.h.type === h.type && ld?.release_title === d.release_title && ld?.path === d.path && ld?.reason === d.reason) last.n++;
			else out.push({ h, n: 1 });
		}
		return out;
	});
	// what a closed section has in it, in a line
	function filesLine(): string {
		if (!files.length) return tx.no_file_yet_plain;
		const size = bytes(files.reduce((n, f) => n + (f.size ?? 0), 0));
		const subs = files.reduce((n, f) => n + (f.sidecars?.length ?? 0), 0);
		const what = files.length === 1 ? `${files[0].quality.name} · ${size}` : tx.n_files_size(files.length, size);
		return subs ? tx.n_beside(what, subs, files.length === 1) : what;
	}
	function historyLine(): string {
		const h = grouped[0]?.h;
		if (!h) return tx.nothing_yet_plain;
		return tx.history_line(EVENTS[h.type] ?? h.type, ago(h.created_at), grouped.length);
	}
	function describe(h: S['HistoryOut']): string {
		const d = h.data as Record<string, unknown>;
		if (h.type === 'plugin_action') return `${d.plugin}: ${d.label}: ${d.message}`;
		if (h.type === 'sidecar_added' || h.type === 'sidecar_removed')
			return `${d.path} · ${d.plugin === 'fetchbox' ? tx.from_the_release : tx.by_plugin(d.plugin)}`;
		return [d.release_title, d.quality, d.reason ? srv(String(d.reason)) : d.reason, d.path].filter(Boolean).join(' · ');
	}
</script>

{#snippet sizes()}
	{#if sizeShown}
		<label class="inline">
			{tx.file_sizes}
			<select value={sizeValue} onchange={(e) => setSizes(e.currentTarget.value)} disabled={!!busy} title={tx.this_title_only_settings_download_rules}>
				<option value="">{tx.normal(upTo(1))}</option>
				{#each SIZE_STEPS as [k, name] (k)}<option value={String(k)}>{name}: {upTo(k)}</option>{/each}
				{#each sizeExtra as k (k)}<option value={String(k)}>{upTo(k).replace(/^up/, 'Up')}</option>{/each}
				<option value="any">{tx.any_size}</option>
			</select>
		</label>
	{/if}
{/snippet}

{#snippet refusedNote()}
	{#if title?.refused && stillMissing}
		{@const r = title.refused as { what: string; found: number; reasons: Record<string, number>; best: { title: string; size: number | null; seeders: number | null; reason: string }; allowance_needed: number | null }}
		<div class="refused">
			<p>
				<strong>{tx.found_took_none(r.what)}</strong>
				{#each Object.entries(r.reasons) as [code, n], i (code)}{i ? ' · ' : ''}{n} {REASONS[code] ?? code}{/each}{tx.best([gbOf(r.best.size), r.best.seeders != null ? `${r.best.seeders} seeders` : ''].filter(Boolean).join(', '))}
				<span class="muted">({r.best.title})</span>
			</p>
			<div class="row">
				{#if r.reasons.size_too_large && r.allowance_needed}
					<button class="small primary" onclick={() => allowAndSearch(String(r.allowance_needed))} disabled={!!busy}>{tx.allow_files_for_this_title(upTo(r.allowance_needed))}</button>
				{/if}
				{#if r.reasons.size_too_large || r.reasons.size_too_small}
					<button class="small" onclick={() => allowAndSearch('any')} disabled={!!busy}>{tx.any_size_for_this_title}</button>
				{/if}
				{#if title.kind === 'movie'}<button class="small" onclick={() => (interactive(), reveal())} disabled={!!busy}>{tx.choose_a_release}</button>{/if}
			</div>
		</div>
	{/if}
{/snippet}

{#snippet plex()}
	<a class="button primary" href={watchAt?.url} target="_blank" rel="noreferrer" title={tx.open_it_in(watchAt?.server)}>{tx.open_in(watchAt?.app || 'Plex')}</a>
{/snippet}
{#snippet trailer()}
	{#if extra.trailer_url}<a class="button" href={localUrl(extra.trailer_url)} target="_blank" rel="noreferrer">{tx.trailer}</a>{/if}
{/snippet}

<main>
	<!-- the page couldn't load: say so here (once it has, notices float: see the end) -->
	{#if error && title === null}<p class="notice error">{error}</p>{/if}

	{#if title === null}
		{#if !error}<p class="muted">{tx.loading}</p>{/if}
	{:else}
		<div class="head hero" class:backdrop={!!backdrop} style:--backdrop={backdrop ? `url("${backdrop}")` : null}>
			<!-- the poster opens it in Plex when you have it, else on TMDB; every title has
			     one: its name on its colour until the picture loads (or when there's none) -->
			{#if posterHref}
				{@const where = watchAt ? 'Plex' : 'TMDB'}
				<a class="poster-link" href={posterHref} target="_blank" rel="noreferrer" title={tx.in_4(title.name, where)}>
					<span class="poster" class:square={title.kind === 'music'} style:--info-height={posterHeight ? `${posterHeight}px` : null}><Cover src={local?.poster_url ?? titlePoster(title)} name={title.name} alt={tx.in_4(title.name, where)} fill eager /></span>
				</a>
			{:else}
				<span class="poster" class:square={title.kind === 'music'} style:--info-height={posterHeight ? `${posterHeight}px` : null}><Cover src={local?.poster_url ?? titlePoster(title)} name={title.name} fill eager /></span>
			{/if}
			<div class="stack info" bind:clientHeight={infoHeight}>
				<div>
					<h1>{local?.name ?? titleName(title)} <span class="muted year">{title.year ?? ''}</span></h1>
					<!-- who made it and facts about it (a series' creators and publisher, a book's
					     author and subjects), as its kind says -->
					{#if title.byline || title.facts?.length}<p class="byline">{#if title.byline}<strong>{title.byline}</strong>{/if}{#if title.facts?.length}<span class="muted">{(title.byline ? ' · ' : '') + title.facts.join(' · ')}</span>{/if}</p>{/if}
					{#if local?.tagline ?? extra.tagline}<p class="tagline">{local?.tagline ?? extra.tagline}</p>{/if}
					<!-- certification, rating, runtime, TMDB: spaced apart, no dots between -->
					<div class="row muted small facts">
						{#if extra.certification}<span><span class="cert">{extra.certification}</span></span>{/if}
						{#if extra.rating}<span class="rating" title={tx.viewers_rating}>★ {extra.rating.toFixed(1)}</span>{/if}
						{#if title.runtime}<span>{tx.min(title.runtime)}</span>{/if}
						{#if title.tmdb_id}
							<span><a href={localUrl(`https://www.themoviedb.org/${series ? 'tv' : 'movie'}/${title.tmdb_id}`)} target="_blank" rel="noreferrer">{tx.tmdb}</a></span>
						{/if}
					</div>
					{#if title.genres.length}
						<div class="pills">{#each local?.genres.length ? local.genres : title.genres as g (g)}<span class="pill">{g}</span>{/each}</div>
					{/if}
					<!-- where it came from, without a TMDB key (their licences ask for credit) -->
					{#if extra.credits?.length}
						<div class="muted small credits">
							{tx.info_from} {#each extra.credits as cr, i (cr.url)}{i ? ' · ' : ''}<a href={localUrl(cr.url)} target="_blank" rel="noreferrer" title={cr.what}>{cr.name}</a>{/each}
						</div>
					{/if}
				</div>
				{#if strip.length}
					<div class="strip" aria-label={tx.in_library}>
						{#each strip as [icon, text], i (i)}
							<span class="strip-item" class:ok={icon === 'check'}>
								<svg viewBox="0 0 16 16" aria-hidden="true">
									{#if icon === 'check'}<path d="M3 8.5l3 3 7-7" />
									{:else if icon === 'film'}<rect x="2" y="3" width="12" height="10" rx="1.5" /><path d="M5 3v10M11 3v10M2 8h3M11 8h3" />
									{:else if icon === 'disk'}<ellipse cx="8" cy="4" rx="5.5" ry="2" /><path d="M2.5 4v8c0 1.1 2.5 2 5.5 2s5.5-.9 5.5-2V4M2.5 8c0 1.1 2.5 2 5.5 2s5.5-.9 5.5-2" />
									{:else if icon === 'sun'}<circle cx="8" cy="8" r="3" /><path d="M8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6L13 13M3 13l1.4-1.4M11.6 4.4L13 3" />
									{:else}<path d="M2 6h3l4-3v10l-4-3H2zM11.5 5.5a3.5 3.5 0 010 5M13.5 3.5a6.5 6.5 0 010 9" />{/if}
								</svg>
								{text}
							</span>
						{/each}
					</div>
				{/if}
				<!-- what it's about, under its name: an artist's from Wikipedia (its licence asks
				     for the link); every kind's alike, its first lines and More -->
				{#if about}<Blurb text={about.text} url={about.url} lines={4} />
				{:else if local?.overview ?? title.overview}<Blurb text={local?.overview ?? title.overview} lines={4} />{/if}
				{#if folder}
					<!-- the title's folder, as this system sees it; Change moves it -->
					<div class="small where">
						<div class="where-head muted">
							<span>{tx.folder}{#if title.kind === 'music' && folder.path === folder.library_folder_path} {tx.one_folder_per_album}{/if}</span>
							{#if !(title.kind === 'music' && folder.path === folder.library_folder_path) && !editingFolder}
								<button class="change" onclick={() => ((newFolder = folder!.path), (moveFiles = true), (editingFolder = true))}>{tx.change_2}</button>
							{/if}
						</div>
						<div><Path path={folder.path} /></div>
					</div>
					{#if editingFolder}
						<form class="card stack small" onsubmit={saveFolder}>
							<label class="stack">
								<span>{tx.full_path(series ? tx.show_folder : music ? tx.artist_folder : pluginTitle ? tx.folder_word : tx.movie_folder)}</span>
								<input bind:value={newFolder} required spellcheck="false" aria-label={tx.new_folder} />
							</label>
							<label>
								<input type="checkbox" bind:checked={moveFiles} /> {tx.move_what_s_in} <Path path={folder.path} /> {tx.there}
							</label>
							<span class="muted">
								{tx.new_files_go_there_whatever_the(moveFiles
									? tx.move_everything
									: tx.files_stay)}
							</span>
							<div class="row">
								<button class="primary" disabled={busy === 'folder' || !newFolder.trim()}>{busy === 'folder' ? tx.moving_ellipsis : tx.save}</button>
								<button type="button" onclick={() => (editingFolder = false)}>{tx.cancel}</button>
							</div>
						</form>
					{/if}
				{/if}
				{#if wanted}
					<div class="row">
						{#if wanted.state === 'missing' && wanted.monitored && title.available_from && title.available_from > todayIso()}
							<span class="muted small">{notOut(title.available_from)}</span>
						{:else}<Badge state={wanted.state} monitored={wanted.monitored} />{/if}
						{#if wanted.lock}<span class="badge" title={tx.automatic_search_leaves_it_alone}>{tx.locked}</span>{/if}
						{#if wanted.state === 'acquired'}
							<span class="badge {wanted.cutoff_met ? 'ok' : 'warn'}">
								{wanted.cutoff_met ? tx.quality_target_met : tx.below_quality_target}
							</span>
						{/if}
						<span class="muted small">
							{wanted.last_search_at ? tx.searched_ago(ago(wanted.last_search_at)) : tx.never_searched}{wanted.next_search_at && new Date(wanted.next_search_at).getUTCFullYear() >= 9999 ? tx.held_by_server : wanted.next_search_at && wanted.state !== 'acquired' ? tx.next_ago(ago(wanted.next_search_at)) : ''}
						</span>
					</div>
					<div class="row">
						<label class="inline">
							{tx.quality}
							<select value={title.profile_id} onchange={(e) => setProfile(e.currentTarget.value)} disabled={!!busy}>
								{#each ownProfiles(title?.kind ?? '', profiles) as p (p.id)}<option value={p.id} selected={p.id === title.profile_id}>{p.name}</option>{/each}
							</select>
						</label>
						{@render sizes()}
						<label class="inline">
							<input type="checkbox" checked={wanted.monitored} onchange={(e) => monitor(e.currentTarget.checked)} disabled={!!busy} />
							{tx.monitored}
						</label>
					</div>
					{@render refusedNote()}
					{@const watching = wanted.state === 'acquired' && !!watchAt}
					<div class="row actions">
						{#if watching}{@render plex()}{:else}<button class="primary" onclick={searchNow} disabled={!!busy}>{tx.search_now}</button>{/if}
						{@render trailer()}
						<details class="more" bind:open={menuOpen}>
							<summary class="button" aria-label={tx.more_actions} title={tx.more_actions}>⋯</summary>
							<!-- only while open: a closed one still widens the page in Safari -->
							{#if menuOpen}
							<div class="menu" role="menu">
								{#if watching}<button role="menuitem" onclick={pick(searchNow)} disabled={!!busy}>{tx.search_now}</button>{/if}
								<button role="menuitem" onclick={pick(interactive)} disabled={!!busy}>{busy === 'interactive' ? tx.searching_ellipsis : tx.choose_a_release}</button>
								{#if wanted.state === 'acquired'}
									{#if wanted.lock}<button role="menuitem" onclick={pick(unlock)} disabled={!!busy}>{tx.unlock}</button>{/if}
									<button role="menuitem" onclick={pick(redownload)} disabled={!!busy}>{tx.redownload}</button>
								{/if}
								<button role="menuitem" onclick={pick(rescan)} disabled={!!busy} title={tx.count_files_already_in_its_folder}>{tx.rescan_folder}</button>
								<button role="menuitem" onclick={pick(refreshTitle)} disabled={!!busy} title={tx.read_again_from_tmdb}>{tx.refresh}</button>
								{#if !sizeShown}<button role="menuitem" onclick={pick(() => (showSizes = true))}>{tx.file_sizes_for_this_title}</button>{/if}
								<button role="menuitem" onclick={pick(() => (picking = true))}>{tx.change_picture}</button>
								<button role="menuitem" class="danger" onclick={pick(remove)} disabled={!!busy}>{tx.remove}</button>
							</div>
							{/if}
						</details>
					</div>
					<div class="row small muted">
						<label class="inline">
							{tx.start_searching}
							<select value={title.minimum_availability} onchange={(e) => setAvailability(e.currentTarget.value)} disabled={!!busy}>
								{#each AVAIL as [v, l] (v)}<option value={v} selected={v === title.minimum_availability}>{l}</option>{/each}
							</select>
						</label>
						{#if title.available_from && wanted.state !== 'acquired'}
							<span>{tx.automatic_search_waits_until(title.available_from)}</span>
						{/if}
					</div>
					{#if title.theatrical_date || title.digital_date || title.physical_date}
						<div class="row small muted dots">
							{#if title.theatrical_date}<span>{tx.cinemas(title.theatrical_date)}</span>{/if}
							{#if title.digital_date}<span>{tx.digital(title.digital_date)}</span>{/if}
							{#if title.physical_date}<span>{tx.disc(title.physical_date)}</span>{/if}
						</div>
					{/if}
				{:else if music}
					{#if title.albums}
						<div class="row small">
							<span class="badge ok">{tx.downloaded(title.albums.acquired)}</span>
							{#if title.albums.missing}<span class="badge warn">{tx.missing_2(title.albums.missing)}</span>{/if}
							<span class="muted">{tx.of_albums_monitored(title.albums.monitored, title.albums.albums)}</span>
						</div>
					{/if}
					<div class="row">
						<label class="inline">
							{tx.quality}
							<select value={title.profile_id} onchange={(e) => setProfile(e.currentTarget.value)} disabled={!!busy}>
								{#each ownProfiles('music', profiles) as p (p.id)}<option value={p.id} selected={p.id === title.profile_id}>{p.name}</option>{/each}
							</select>
						</label>
						{@render sizes()}
						<label class="inline">
							{tx.download}
							<select value={title.monitor_mode} onchange={(e) => setMode(e.currentTarget.value)} disabled={!!busy}>
								{#each ARTIST_MODES as [v, l] (v)}<option value={v} selected={v === title.monitor_mode}>{l}</option>{/each}
							</select>
						</label>
					</div>
					{@render refusedNote()}
					{@const watching = !!watchAt && !!title.albums && title.albums.acquired > 0 && !title.albums.missing}
					<div class="row actions">
						{#if watching}{@render plex()}{:else}<button class="primary" onclick={searchNow} disabled={!!busy} title={tx.every_monitored_released_album_still_to}>{tx.search_all_missing}</button>{/if}
						<details class="more" bind:open={menuOpen}>
							<summary class="button" aria-label={tx.more_actions} title={tx.more_actions}>⋯</summary>
							<!-- only while open: a closed one still widens the page in Safari -->
							{#if menuOpen}
							<div class="menu" role="menu">
								{#if watching}<button role="menuitem" onclick={pick(searchNow)} disabled={!!busy}>{tx.search_all_missing}</button>{:else if watchAt}<a role="menuitem" href={watchAt.url} target="_blank" rel="noreferrer">{tx.open_in_2(watchAt.app || 'Plex')}</a>{/if}
								{#if title.mbid}<a role="menuitem" href="https://musicbrainz.org/artist/{title.mbid}" target="_blank" rel="noreferrer">{tx.musicbrainz}</a>{/if}
								{#if !sizeShown}<button role="menuitem" onclick={pick(() => (showSizes = true))}>{tx.file_sizes_for_this_title}</button>{/if}
								<button role="menuitem" onclick={pick(() => (picking = true))}>{tx.change_picture}</button>
								<button role="menuitem" class="danger" onclick={pick(remove)} disabled={!!busy}>{tx.remove}</button>
							</div>
							{/if}
						</details>
					</div>
				{:else if series}
					{#if title.episodes}
						<div class="row small">
							<span class="badge ok">{tx.downloaded(title.episodes.acquired)}</span>
							{#if title.episodes.missing}<span class="badge warn">{tx.missing_2(title.episodes.missing)}</span>{/if}
							<span class="muted">{tx.of_episodes_monitored(title.episodes.monitored, title.episodes.episodes)}</span>
						</div>
					{/if}
					<div class="row">
						<label class="inline">
							{tx.quality}
							<select value={title.profile_id} onchange={(e) => setProfile(e.currentTarget.value)} disabled={!!busy}>
								{#each ownProfiles(title?.kind ?? '', profiles) as p (p.id)}<option value={p.id} selected={p.id === title.profile_id}>{p.name}</option>{/each}
							</select>
						</label>
						<label class="inline">
							{tx.download}
							<select value={title.monitor_mode} onchange={(e) => setMode(e.currentTarget.value)} disabled={!!busy}>
								{#each MODES as [v, l] (v)}<option value={v} selected={v === title.monitor_mode}>{l}</option>{/each}
							</select>
						</label>
						{@render sizes()}
					</div>
					{@render refusedNote()}
					{@const watching = !!watchAt && !!title.episodes && title.episodes.acquired > 0 && !title.episodes.missing}
					<div class="row actions">
						{#if watching}{@render plex()}{:else}<button class="primary" onclick={searchNow} disabled={!!busy} title={tx.every_season_with_aired_episodes_still}>{tx.search_all_missing}</button>{/if}
						{@render trailer()}
						<details class="more" bind:open={menuOpen}>
							<summary class="button" aria-label={tx.more_actions} title={tx.more_actions}>⋯</summary>
							<!-- only while open: a closed one still widens the page in Safari -->
							{#if menuOpen}
							<div class="menu" role="menu">
								{#if watching}<button role="menuitem" onclick={pick(searchNow)} disabled={!!busy}>{tx.search_all_missing}</button>{:else if watchAt}<a role="menuitem" href={watchAt.url} target="_blank" rel="noreferrer">{tx.open_in_2(watchAt.app || 'Plex')}</a>{/if}
								<button role="menuitem" onclick={pick(rescan)} disabled={!!busy} title={tx.count_files_already_in_its_folder}>{tx.rescan_folder}</button>
								<button role="menuitem" onclick={pick(refreshTitle)} disabled={!!busy} title={tx.read_again_from_tmdb}>{tx.refresh}</button>
								{#if !sizeShown}<button role="menuitem" onclick={pick(() => (showSizes = true))}>{tx.file_sizes_for_this_title}</button>{/if}
								<button role="menuitem" onclick={pick(() => (picking = true))}>{tx.change_picture}</button>
								<button role="menuitem" class="danger" onclick={pick(remove)} disabled={!!busy}>{tx.remove}</button>
							</div>
							{/if}
						</details>
					</div>
				{:else if pluginTitle}
					{#if pluginItems.length}
						<div class="row small">
							<span class="badge ok">{tx.downloaded(pluginItems.filter((i) => i.state === 'acquired').length)}</span>
							<span class="muted">{tx.of_monitored(pluginItems.filter((i) => i.monitored).length, pluginItems.length)}</span>
						</div>
					{/if}
					{#if pq}
						<div class="row small">
							<span class="muted">{tx.quality_2}</span>
							{#each pq.available as q (q)}
								<label class="inline"><input type="checkbox" checked={pq.qualities.includes(q)} onchange={(e) => togglePq(q, e.currentTarget.checked)} disabled={!!busy || (pq.qualities.length === 1 && pq.qualities.includes(q))} /> {q}</label>
							{/each}
							<label class="inline">{tx.good_enough_at_4}
								<select bind:value={pq.cutoff} disabled={!!busy}>{#each pq.qualities as q (q)}<option value={q}>{q}</option>{/each}</select>
							</label>
							<button class="small" onclick={savePq} disabled={!!busy}>{tx.save}</button>
						</div>
					{/if}
					<div class="row small">{@render sizes()}</div>
					{@render refusedNote()}
					<div class="row actions">
						<button class="primary" onclick={() => searchPlugin()} disabled={!!busy} title={tx.every_monitored_released_item_still_to}>{busy === 'search' ? tx.searching_ellipsis : tx.search_all_missing}</button>
						<details class="more" bind:open={menuOpen}>
							<summary class="button" aria-label={tx.more_actions} title={tx.more_actions}>⋯</summary>
							<!-- only while open: a closed one still widens the page in Safari -->
							{#if menuOpen}
							<div class="menu" role="menu">
								<button role="menuitem" onclick={pick(refreshPlugin)} disabled={!!busy} title={tx.ask_the_plugin_again_for_its}>{tx.refresh}</button>
								{#if !sizeShown}<button role="menuitem" onclick={pick(() => (showSizes = true))}>{tx.file_sizes_for_this_title}</button>{/if}
								<button role="menuitem" onclick={pick(() => (picking = true))}>{tx.change_picture}</button>
								<button role="menuitem" class="danger" onclick={pick(remove)} disabled={!!busy}>{tx.remove}</button>
							</div>
							{/if}
						</details>
					</div>
					{#if busy === 'search'}<p class="muted small">{tx.searching_your_indexers_for_each_this(itemWord)}</p>{:else if searchNote}<p class="small">{searchNote}</p>{/if}
				{/if}
			</div>
		</div>

		{#if asks.length}
			<!-- friends and family asked for it: it's kept as long as they asked (the longest wins) -->
			<h2>{tx.requested}</h2>
			<ul class="asks">
				{#each asks as r (r.id)}
					<li class="card">
						<div>
							<strong>{r.user}</strong>
							<span class="muted small">{tx.asked(ago(r.created_at), r.source === 'watchlist' ? ' (Plex watchlist)' : '', keptText(r))}</span>
							{#if r.keep_asked}<span class="small warn-text">{tx.asks_to_keep_it}</span>{/if}
							{#if r.note}<div class="small muted">“{r.note}”</div>{/if}
						</div>
						<div class="row">
							{#if r.keep !== 'forever'}<button class="small" onclick={() => keepAsk(r, 'forever')}>{tx.keep_for_good}</button>{/if}
							{#if r.expires_at}
								<button class="small" onclick={() => keepAsk(r, 'extend')}>{tx.extend}</button>
								<button class="small" onclick={() => keepAsk(r, 'shorten')}>{tx.shorten}</button>
							{/if}
							<button class="small danger" onclick={() => keepAsk(r, 'remove')}>{tx.remove_now}</button>
						</div>
					</li>
				{/each}
			</ul>
		{/if}

		{#if extra.cast.length}
			<h2>{tx.cast}</h2>
			<CastList cast={extra.cast} />
		{/if}

		{#if music}
			{#each albumKinds as g (g.kind)}
				<h2>
					<button class="link" onclick={() => (showKinds = { ...showKinds, [g.kind]: !kindOpen(g.kind, g.items) })} aria-expanded={kindOpen(g.kind, g.items)}>
						{kindOpen(g.kind, g.items) ? '▾' : '▸'} {g.label} <span class="muted small">{g.items.length}</span>
					</button>
				</h2>
				{#if kindOpen(g.kind, g.items)}
					<!-- a list: each album with its details and what Wikipedia says; one opens in place -->
					<ul class="album-list">
						{#each g.items as a (a.id)}
							{@const ab = a.about?.[i18n.lang] ?? a.about?.en ?? null}
							{@const isOpen = !!openAlbum[a.id]}
							<li class="album-row" class:unmonitored={!a.wanted.monitored} class:selected={isOpen}>
								<div class="album-line">
									<button class="album-main" onclick={() => toggleAlbum(a)} aria-expanded={isOpen}>
										<!-- the name on its colour first; the cover fades in over it (see Cover) -->
										<span class="art"><Cover src={a.cover_url} name={a.name} fill radius="0" /></span>
										<span class="a-text">
											<span class="a-name">{a.name}</span>
											<span class="small muted">
												<!-- some songs wanted, not all of it: that, beside its year -->
												{a.release_date?.slice(0, 4) ?? tx.no_date}{#if a.songs && a.wanted.monitored} · <span title={tx.only(a.songs.join(', '), a.release_date?.slice(0, 4) ?? '')}>{a.songs.length === 1 ? '1 song' : `${a.songs.length} songs`}</span>{/if}{a.tracks.length ? tx.tracks_len(a.tracks.length, albumLen(a)) : ''}
											</span>
											{#if ab && !isOpen}<span class="a-about small">{ab.text}</span>{/if}
										</span>
									</button>
									<span class="a-state small">
										{#if a.wanted.state === 'missing' && !a.wanted.monitored}<span class="muted">{tx.not_monitored}</span>{:else if a.wanted.state === 'missing' && !released(a)}<span class="muted">{notOut(a.release_date)}</span>{:else}<Badge state={a.wanted.state} />{/if}
										<input type="checkbox" title={tx.monitored} aria-label={tx.monitored_2(a.name)} checked={a.wanted.monitored} onchange={(e) => monitorAlbum(a, e.currentTarget.checked)} disabled={!!busy} />
									</span>
								</div>
								{#if isOpen}
									<div class="album-open">
										{#if ab}<Blurb text={ab.text} url={ab.url} lines={6} small />{/if}
										{#if a.songs && a.wanted.monitored}
											<div class="small">
												{tx.only_the_rest_isn_t_downloaded(a.songs.join(', '))}
												<button class="link small" onclick={() => wantWhole(a)} disabled={!!busy}>{tx.get_the_whole(a.kind === 'single' ? 'single' : 'album')}</button>
											</div>
										{/if}
										<div class="row">
											<button class="small" onclick={() => searchAlbum(a)} disabled={!!busy || !released(a)}>{tx.search}</button>
											<button class="small" onclick={() => chooseAlbum(a)} disabled={!!busy || !released(a)}>{tx.choose_a_release}</button>
											{#if editions[a.id]?.length}
												<label class="inline small edition">
													{tx.edition}
													<select value={a.edition_mbid ?? ''} onchange={(e) => chooseEdition(a, e.currentTarget.value)} disabled={!!busy}>
														{#each editions[a.id] as e (e.mbid)}<option value={e.mbid} selected={e.mbid === a.edition_mbid}>{editionLabel(e)}</option>{/each}
													</select>
												</label>
											{/if}
										</div>
										{#if a.tracks.length}
											<table class="tracks">
												<tbody>
													{#each a.tracks as t (t.id)}
														<tr class:other={!!a.songs && a.wanted.monitored && !a.songs.some((x) => x.toLowerCase() === t.name.toLowerCase())}>
															<td class="num muted">{a.tracks.some((x) => x.disc > 1) ? `${t.disc}-` : ''}{t.number}</td>
															<td>{t.name}</td>
															<td class="muted small">{fmtLen(t.length_ms)}</td>
														</tr>
													{/each}
												</tbody>
											</table>
										{:else}
											<p class="muted small">{tx.the_track_list_is_fetched_from}</p>
										{/if}
									</div>
								{/if}
							</li>
						{/each}
					</ul>
				{/if}
			{/each}
		{/if}

		{#snippet itemState(i: (typeof pluginItems)[number])}{#if i.state === 'missing' && i.monitored && (!i.released || i.released > todayIso())}<span class="muted small">{notOut(i.released)}</span>{:else}<Badge state={i.state} monitored={i.monitored} />{/if}{#if i.quality}<span class="muted small"> {i.quality}</span>{/if}{/snippet}
		{#if pluginTitle && pluginItems.length}
			<h2>{pluginItems.length} {itemWord}{pluginItems.length === 1 ? '' : 's'}</h2>
			<div class="table-wrap">
				<table class="episodes">
					<colgroup style:--act-width={actWidth}>
						<col class="c-num" /><col class="c-name" /><col class="c-date" /><col class="c-state" /><col class="c-mon" /><col class="c-act" /><col class="c-rest" />
					</colgroup>
					<thead>
						<!-- every item at once, lined up with theirs: wanted, and Search for all missing -->
						<tr class="season-head">
							<td colspan="4"><strong>{tx.all_s(itemWord)}</strong> <span class="muted small">{tx.of_monitored(pluginItems.filter((i) => i.monitored).length, pluginItems.length)}</span></td>
							<td>
								<input type="checkbox" title={tx.every_monitored_or_none(itemWord)} aria-label={tx.all_s_monitored(itemWord)} checked={pluginItems.every((i) => i.monitored)} indeterminate={pluginItems.some((i) => i.monitored) && !pluginItems.every((i) => i.monitored)} onchange={(e) => monitorAll(e.currentTarget.checked)} disabled={!!busy} />
							</td>
							<td class="act"><button class="small" onclick={() => searchPlugin()} disabled={!!busy} title={tx.every_monitored_released_still_to_get(itemWord)}>{tx.search}</button></td>
							<td class="rest"></td>
						</tr>
					</thead>
					<tbody>
						{#each pluginItems as i (i.id)}
							<tr class:unmonitored={!i.monitored}>
								<td class="num muted">{i.number ?? ''}</td>
								<!-- (phones: the state under the name, as an episode's; its own column goes) -->
								<td>
									<!-- its cover and what it's about, when its kind says (an issue's) -->
									{#if i.poster_url || i.overview}
										<div class="item-line">
											{#if i.poster_url}<span class="item-art"><Cover src={i.poster_url} name={i.name ?? `#${i.number ?? ''}`} fill radius="3px" /></span>{/if}
											<span class="a-text">
												<span>{i.name ?? `#${i.number ?? ''}`}</span>
												{#if i.overview}<span class="item-about"><Blurb text={i.overview} lines={2} small /></span>{/if}
												<span class="phone-state">{@render itemState(i)}</span>
											</span>
										</div>
									{:else}{i.name ?? `#${i.number ?? ''}`}<span class="phone-state">{@render itemState(i)}</span>{/if}
								</td>
								<td class="muted small date">{i.released ?? ''}</td>
								<td class="state">{@render itemState(i)}</td>
								<td><input type="checkbox" title={tx.monitored} aria-label={tx.monitored} checked={i.monitored} onchange={(ev) => monitorItem(i, ev.currentTarget.checked)} disabled={!!busy} /></td>
								<td class="act">
									<button class="small" onclick={() => searchPlugin([i.id])} disabled={!!busy} title={tx.search_for_this_and_grab_the(itemWord)}>{tx.search}</button>
									{#each itemActionsHere as a (`${a.plugin}/${a.addon}/${a.method}`)}{#if !a.needs_file || i.state === 'acquired'}<button class="small plugin-act" onclick={() => runItem(a, i.id)}>{srv(a.label)}</button>{/if}{/each}
								</td>
								<td class="rest"></td>
							</tr>
							<!-- phones: what it's about on its own line under it, the full width -->
							{#if i.overview}<tr class="phone-about" class:unmonitored={!i.monitored}><td colspan="7"><Blurb text={i.overview} lines={3} small /></td></tr>{/if}
						{/each}
					</tbody>
				</table>
			</div>
		{/if}

		{#if series}
			<h2>{tx.seasons}</h2>
			{#each [...seasons].sort((a, b) => (a.number === 0 ? 1 : b.number === 0 ? -1 : b.number - a.number)) as x (x.number)}
				<div class="card season">
					<!-- the season's line shares the episodes' columns: its checkbox above theirs, its Search above theirs -->
					<div class="table-wrap">
						<table class="episodes">
							<colgroup style:--act-width={actWidth}>
								<col class="c-num" /><col class="c-name" /><col class="c-date" /><col class="c-state" /><col class="c-mon" /><col class="c-act" /><col class="c-rest" />
							</colgroup>
							<thead>
								<tr class="season-head">
									<td colspan="4">
										<div class="season-name">
											<!-- every season's line alike: a placeholder where TMDB has no poster (yet);
											     the poster opens the season in Plex when Plex has it -->
											{#if seasonPosters[x.number]}
												{@const plexSeason = watchAt?.seasons?.[String(x.number)]}
												{#if plexSeason}
													<a class="season-poster-link" href={plexSeason} target="_blank" rel="noreferrer" title={tx.in_4(seasonName(x.number), serverApp)}><span class="season-poster"><Cover src={seasonPosters[x.number]} name={seasonName(x.number)} alt={tx.in_4(seasonName(x.number), serverApp)} fill radius="4px" /></span></a>
												{:else}<span class="season-poster"><Cover src={seasonPosters[x.number]} name={seasonName(x.number)} fill radius="4px" /></span>{/if}
											{:else if Object.keys(seasonPosters).length}<span class="season-poster"><Cover name={seasonName(x.number)} fill radius="4px" /></span>{/if}
											<button class="link season-btn" onclick={() => (open = { ...open, [x.number]: !open[x.number] })} aria-expanded={!!open[x.number]}>
												<span class="season-label">
													<span>{open[x.number] ? '▾' : '▸'} <strong>{seasonName(x.number)}</strong></span>
													<span class="muted small">{seasonCount(x)}</span>
													{#if x.monitored && x.episodes.length && ticked(x) < x.episodes.length}
														<!-- the season's own setting, said, not hidden in the checkbox -->
														<span class="muted small new-eps">{tx.new_episodes_in_this_season_will}</span>
													{/if}
													{#if x.episodes.length}
														{@const got = x.episodes.filter((e) => e.wanted.state === 'acquired').length}
														<span class="season-bar" aria-hidden="true"><span style:width="{(100 * got) / x.episodes.length}%"></span></span>
													{/if}
												</span>
											</button>
											<button class="small" onclick={() => chooseSeason(x.number)} disabled={!!busy}><span class="long">{tx.choose_a_release}</span><span class="short">{tx.choose_2}</span></button>
											{#each groupActionsHere as a (`${a.plugin}/${a.addon}/${a.method}`)}
												{#if !a.needs_file || x.episodes.some((e) => e.wanted.state === 'acquired')}
													<button class="small" onclick={() => runItem(a, `${title!.id}:${x.number}`)} disabled={!!busy}>{srv(a.label)}</button>
												{/if}
											{/each}
										</div>
									</td>
									<!-- the whole season's tick box and Search, over its episodes' own: shown with
									     them (collapsed, there's nothing for them to line up with) -->
									<td>
										{#if open[x.number]}
										<!-- what its episodes are: all ticked, none, or some (–); clicking ticks or
										     unticks them all (a season with none listed yet: its own setting) -->
										<input
											type="checkbox"
											title={x.episodes.length ? tx.want_every_episode : tx.want_season_listed}
											aria-label={tx.whole_season_monitored}
											checked={x.episodes.length ? ticked(x) === x.episodes.length : x.monitored}
											indeterminate={ticked(x) > 0 && ticked(x) < x.episodes.length}
											onchange={(e) => monitorSeason(x.number, e.currentTarget.checked)}
											disabled={!!busy}
										/>
										{/if}
									</td>
									<td class="act">{#if open[x.number]}<button class="small" onclick={() => searchSeason(x.number)} disabled={!!busy} title={tx.search_for_the_season_s_missing}>{tx.search}</button>{/if}</td>
									<td class="rest"></td>
								</tr>
							</thead>
							{#if open[x.number]}
								<tbody>
									{#each x.episodes as e (e.id)}
										<tr class:unmonitored={!e.wanted.monitored} class="ep {e.wanted.state === 'acquired' ? 'got' : !aired(e) ? 'upcoming' : e.wanted.monitored && e.wanted.state === 'missing' ? 'wanting' : ''}">
											<td class="num muted">{e.number}</td>
											<td>
												<span class="ep-name">
													{#if stills[`${x.number}:${e.number}`]}
														{#if plexEp(x.number, e)}<a class="still-link" href={plexEp(x.number, e)} target="_blank" rel="noreferrer" title={tx.watch_in(serverApp)}><img class="still" src={stills[`${x.number}:${e.number}`]} alt={tx.watch_in(serverApp)} loading="lazy" /></a>
														{:else}<img class="still" src={stills[`${x.number}:${e.number}`]} alt="" loading="lazy" />{/if}
													{/if}
													<span class="ep-text">{#if plexEp(x.number, e)}<a class="ep-link" href={plexEp(x.number, e)} target="_blank" rel="noreferrer" title={tx.watch_in(serverApp)}>{epName(x.number, e) ?? tx.episode_n(e.number)}</a>{:else}{epName(x.number, e) ?? tx.episode_n(e.number)}{/if}
														<!-- what happens in it: its first lines, More for the rest -->
														{#if e.overview}<span class="item-about"><Blurb text={e.overview} lines={2} small /></span>{/if}
														<span class="phone-state">{#if epState(e)}<span class="muted small">{epState(e)}</span>{:else}<Badge state={e.wanted.state} />{/if}</span>
													</span>
												</span>
											</td>
											<td class="muted small date">{e.air_date ?? ''}</td>
											<td class="state">
												{#if epState(e)}<span class="muted small">{epState(e)}</span>{:else}<Badge state={e.wanted.state} />{/if}
											</td>
											<td>
												<input type="checkbox" title={tx.monitored} aria-label={tx.monitored} checked={e.wanted.monitored} onchange={(ev) => monitorEpisode(e.wanted, ev.currentTarget.checked)} disabled={!!busy} />
											</td>
											<td class="act">
												<button class="small" onclick={() => chooseEpisode(x.number, e)} disabled={!!busy || !aired(e)} title={tx.search_and_choose_a_release}>{tx.search}</button>
												{#each itemActionsHere as a (`${a.plugin}/${a.addon}/${a.method}`)}{#if !a.needs_file || e.wanted.state === 'acquired'}<button class="small plugin-act" onclick={() => runItem(a, e.wanted.id)}>{srv(a.label)}</button>{/if}{/each}
											</td>
											<td class="rest"></td>
										</tr>
										<!-- phones: what happens in it on its own line under it, the full width -->
										{#if e.overview}<tr class:unmonitored={!e.wanted.monitored} class="phone-about ep {e.wanted.state === 'acquired' ? 'got' : !aired(e) ? 'upcoming' : e.wanted.monitored && e.wanted.state === 'missing' ? 'wanting' : ''}"><td colspan="7"><Blurb text={e.overview} lines={3} small /></td></tr>{/if}
									{/each}
								</tbody>
							{/if}
						</table>
					</div>
				</div>
			{/each}
		{/if}

		{#if busy === 'interactive'}<p class="muted">{tx.searching_every_indexer}</p>{/if}
		{#if releases}
			<div class="spread" id="releases">
				<h2>{tx.releases} {#if releasesFor}<span class="muted small">{tx.for(releasesFor)}</span>{/if}</h2>
				<button class="link" onclick={() => (releases = null)}>{tx.close}</button>
			</div>
			<ReleasesTable result={releases} busy={!!busy} onGrab={grab} />
		{/if}

		<PluginBits onchanged={load} titleId={title.id} kind={title.kind} itemId={title.kind === 'movie' ? (title.wanted[0]?.id ?? null) : null} hasFile={files.length > 0} />

		<Section id="files" title={tx.files} summary={filesLine()}>
		{#if files.length === 0}
			<p class="muted">{tx.no_file_yet}</p>
		{:else}
			{#each files as f (f.id)}
				<div class="card stack file">
					<div><Path path={fullPath(f)} /></div>
					<div class="row small muted dots">
						<span class="badge">{f.quality.name}</span>
						<span>{bytes(f.size)}</span>
						{#if f.mediainfo}
							{@const m = f.mediainfo as Record<string, any>}
							<span>{m.width}×{m.height} {m.video_codec ?? ''}</span>
							{#if m.hdr?.length}<span>{m.hdr.join(' ')}</span>{/if}
							{#if m.audio_codecs?.length}<span>{m.audio_codecs.join(', ')} {m.audio_channels ?? ''}</span>{/if}
							{#if m.duration_seconds}<span>{duration(m.duration_seconds)}</span>{/if}
						{/if}
						{#if f.link_mode}<span>{LINK[f.link_mode] ?? f.link_mode}</span>{/if}
						<span>{tx.imported(ago(f.imported_at))}</span>
						<button class="small danger delete" onclick={() => deleteFile(f)} disabled={!!busy}>{tx.delete}</button>
					</div>
					<!-- what plugins put beside it: subtitles, say; moved, renamed and deleted with it -->
					{#each f.sidecars ?? [] as sc (sc.suffix)}
						{@const lang = sidecarLanguage(sc.suffix)}
						<div class="sidecar small" title={fullPath(f, sc.relative_path)}>
							<span class="badge">{sc.suffix.split('.').pop()?.toUpperCase()}</span>
							<code>{sc.relative_path.split('/').pop()}</code>
							<span class="muted">{[lang, tx.by_plugin(sc.plugin), ago(sc.created_at)].filter(Boolean).join(' · ')}</span>
						</div>
					{/each}
				</div>
			{/each}
		{/if}
		</Section>

		<Section id="history" title={tx.history} summary={historyLine()}>
		{#if history.length === 0}
			<p class="muted">{tx.nothing_yet}</p>
		{:else}
			<ol class="timeline">
				{#each grouped as { h, n } (h.id)}
					{@const [icon, tone] = MARK[h.type] ?? ['•', 'muted']}
					<li>
						<span class="mark {tone}" aria-hidden="true">{icon}</span>
						<div class="event">
							<div class="spread">
								<span><strong>{EVENTS[h.type] ?? h.type}</strong>{#if n > 1}<span class="muted small count">{tx.episodes_2(n)}</span>{/if}</span>
								<span class="muted small when" title={new Date(h.created_at).toLocaleString(i18n.locale)}>{ago(h.created_at)}</span>
							</div>
							{#if describe(h)}<div class="small what">{describe(h)}</div>{/if}
						</div>
					</li>
				{/each}
			</ol>
		{/if}
		</Section>
	{/if}
	<PictureChooser
		title={picking && title ? title : null}
		onclose={() => (picking = false)}
		onchanged={(t) => {
			title = t;
			if (local) local = { ...local, poster_url: null }; // (the one chosen, in every language)
		}}
	/>
</main>

<!-- Notices float at the bottom, over the page, without moving it: what an action did
     (gone after a few seconds), an error (until closed), a plugin's answer -->
<div class="toasts">
	{#if error && title !== null}
		<p class="notice error" role="alert">{error}<button class="dismiss" onclick={() => (error = '')} aria-label={tx.dismiss}>×</button></p>
	{/if}
	{#if message}
		<p class="notice" role="status">{message}<button class="dismiss" onclick={() => (message = '')} aria-label={tx.dismiss}>×</button></p>
	{/if}
	{#if toast}<p class="notice" role="status">{toast}</p>{/if}
</div>

<style>
	.nowrap {
		white-space: nowrap;
	}
	tr.other td {
		opacity: 0.5;
	}
	.sidecar {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.4rem;
		padding-left: 1rem;
	}
	.toasts {
		position: fixed;
		left: 50%;
		bottom: 1rem;
		transform: translateX(-50%);
		z-index: 20;
		width: max-content;
		max-width: min(36rem, calc(100vw - 2rem));
		display: grid;
		gap: 0.5rem;
		pointer-events: none;
	}
	.toasts > .notice {
		margin: 0;
		display: flex;
		align-items: flex-start;
		gap: 0.75rem;
		box-shadow: 0 4px 16px rgb(0 0 0 / 0.35);
		pointer-events: auto;
		animation: toast-in 0.2s ease;
	}
	@keyframes toast-in {
		from {
			opacity: 0;
			transform: translateY(0.5rem);
		}
	}
	.dismiss {
		margin-left: auto;
		border: 0;
		background: none;
		padding: 0 0.15rem;
		font-size: 1.15rem;
		line-height: 1;
		color: inherit;
		opacity: 0.7;
		cursor: pointer;
	}
	.dismiss:hover:not(:disabled) {
		opacity: 1;
		background: none;
	}
	.file .delete {
		margin-left: auto;
	}
	.head {
		display: flex;
		gap: 1.5rem;
		align-items: flex-start;
	}
	/* A scene from the title behind the whole header, evenly toned down so the text on it
	   stays readable in every theme; the poster sits on top of it */
	/* The hero: the scene runs the page's full width, taller, and fades into the page */
	.head.backdrop {
		/* the page's full width (edge to edge, never past it: Safari on phones would let the
		   page pan sideways), from right under the top bar */
		padding: 3.5rem max(1.25rem, calc((var(--page-width, 100%) - 100%) / 2)) 1.5rem;
		margin: calc(-1 * var(--main-top, 1.5rem)) calc((100% - var(--page-width, 100%)) / 2) 0;
		min-height: 22rem;
		/* the text stays readable on any picture (an all-white one in a dark theme, an
		   all-black one in the light): the theme's own colour, strong behind the text on the
		   left, fading out to the right where the picture shows; and down into the page */
		background-image:
			linear-gradient(
				to bottom,
				transparent 0%,
				color-mix(in srgb, var(--bg) 25%, transparent) 65%,
				var(--bg) 100%
			),
			linear-gradient(
				to right,
				color-mix(in srgb, var(--bg) 84%, transparent) 0%,
				/* where the text is, measured from the left of the page's 1200px column (so the
				   same on any screen width): shaded, the picture soft behind it; then clear */
				color-mix(in srgb, var(--bg) 80%, transparent) calc(max(0px, (100% - 1200px) / 2) + 960px),
				color-mix(in srgb, var(--bg) 35%, transparent) calc(max(0px, (100% - 1200px) / 2) + 1120px),
				transparent calc(max(0px, (100% - 1200px) / 2) + 1320px)
			),
			var(--backdrop);
		background-size: cover;
		background-position: center 20%;
	}
	.hero h1 {
		font-size: clamp(1.75rem, 3.2vw, 2.6rem);
		line-height: 1.1;
		letter-spacing: -0.01em;
	}
	.hero h1 .year {
		font-weight: 400;
	}
	.tagline {
		margin: 0.2rem 0 0.4rem;
		font-style: italic;
		font-size: 1.05rem;
		color: var(--muted);
	}
	.cert {
		border: 1px solid currentColor;
		border-radius: 3px;
		padding: 0 0.3rem;
		font-weight: 600;
		font-size: 0.8em;
	}
	.rating {
		color: var(--warn);
		font-weight: 600;
	}
	.facts {
		column-gap: 0.75rem;
	}
	.credits {
		margin-top: 0.4rem;
	}
	.pills {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		margin-top: 0.5rem;
	}
	.pill {
		font-size: 0.8rem;
		padding: 0.15rem 0.6rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		background: color-mix(in srgb, var(--surface) 75%, transparent);
	}
	.strip {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem 1rem;
		padding: 0.5rem 0.75rem;
		border-radius: var(--radius);
		background: color-mix(in srgb, var(--surface) 94%, transparent);
		border: 1px solid var(--border);
		font-size: 0.9rem;
		width: fit-content;
		max-width: 100%;
	}
	.strip-item {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
	}
	.strip-item.ok {
		color: var(--ok);
		font-weight: 600;
	}
	.strip svg {
		width: 1rem;
		height: 1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.5;
		stroke-linecap: round;
		stroke-linejoin: round;
		opacity: 0.85;
	}
	/* one main button, the rest in ⋯ */
	.actions {
		align-items: center;
	}
	.more {
		position: relative;
	}
	.more summary {
		list-style: none;
		cursor: pointer;
		font-weight: 700;
		letter-spacing: 0.05em;
	}
	.more summary::-webkit-details-marker {
		display: none;
	}
	.menu {
		position: absolute;
		z-index: 15;
		top: calc(100% + 0.3rem);
		left: 0;
		min-width: 12rem;
		max-width: 20rem;
		display: grid;
		padding: 0.3rem;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: var(--shadow, 0 6px 20px rgb(0 0 0 / 0.3));
	}
	.refused {
		margin: 0.6rem 0;
		padding: 0.6rem 0.8rem;
		border-radius: var(--radius);
		background: var(--warn-bg, var(--surface-2));
		overflow-wrap: anywhere;
	}
	.refused p {
		margin: 0 0 0.5rem;
	}
	.menu:global(.flip) {
		left: auto;
		right: 0;
	}
	.menu > button,
	.menu > a {
		text-align: left;
		border: 0;
		background: none;
		padding: 0.45rem 0.6rem;
		border-radius: calc(var(--radius) - 2px);
		color: var(--text);
		font: inherit;
		cursor: pointer;
	}
	.menu > button:hover:not(:disabled),
	.menu > a:hover {
		background: var(--surface-2);
		text-decoration: none;
	}
	.menu > button.danger {
		color: var(--error);
	}
	/* the link takes no room of its own: the poster sizes as before */
	.poster-link {
		display: contents;
	}
	.poster-link:hover .poster,
	.poster-link:focus-visible .poster {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	/* seasons */
	/* the poster beside the season's name, centred on it (button.link lines things up by
	   their text, which left the poster sitting high) */
	.season-poster-link {
		display: flex;
		flex: none;
		border-radius: 4px;
	}
	.season-poster-link:hover .season-poster,
	.season-poster-link:focus-visible .season-poster,
	.still-link:hover .still,
	.still-link:focus-visible .still {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.still-link {
		display: flex;
		flex: none;
		position: relative;
	}
	/* a play mark on an episode Plex has */
	.still-link::after {
		content: '▶';
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		color: #fff;
		font-size: 1.1rem;
		text-shadow: 0 1px 4px rgb(0 0 0 / 0.7);
		opacity: 0;
		transition: opacity 0.15s ease;
	}
	.still-link:hover::after,
	.still-link:focus-visible::after {
		opacity: 1;
	}
	.ep-link {
		color: inherit;
	}
	.ep-link:hover {
		color: var(--accent);
	}
	button.link.season-btn {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		text-align: left;
	}
	.season-poster {
		position: relative;
		display: block;
		width: 46px;
		aspect-ratio: 2 / 3;
		border-radius: 4px;
		overflow: hidden;
		flex: none;
		background: var(--surface-2);
	}
	.season-label {
		display: grid;
		gap: 0.2rem;
		min-width: 10rem; /* as wide as the bar: every season's buttons line up */
	}
	.season-bar {
		display: block;
		width: 10rem;
		max-width: 100%;
		height: 4px;
		border-radius: 2px;
		background: var(--surface-2);
		overflow: hidden;
	}
	.season-bar span {
		display: block;
		height: 100%;
		background: var(--ok);
	}
	tr.ep td:first-child {
		border-left: 3px solid transparent;
	}
	tr.ep.got td:first-child {
		border-left-color: var(--ok);
	}
	tr.ep.wanting td:first-child {
		border-left-color: var(--warn);
	}
	tr.ep.upcoming td {
		font-style: italic;
	}
	tr.ep.upcoming .still {
		opacity: 0.5;
	}
	/* albums: a list, each with its cover, details and what Wikipedia says; one opens in
	   place (its description in full, actions, edition and tracks) */
	.album-list {
		list-style: none;
		margin: 0 0 0.75rem;
		padding: 0;
		display: grid;
		gap: 0.4rem;
	}
	.album-row {
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface);
		min-width: 0;
	}
	.album-row.selected {
		border-color: var(--accent);
	}
	.album-row.unmonitored .art,
	.album-row.unmonitored .a-name {
		opacity: 0.6;
	}
	.album-line {
		display: flex;
		align-items: flex-start; /* the cover at the top, as in every other list */
		gap: 0.5rem;
		padding: 0.45rem 0.6rem 0.45rem 0.45rem;
	}
	.album-main {
		display: flex;
		align-items: flex-start;
		gap: 0.75rem;
		flex: 1;
		min-width: 0;
		padding: 0;
		border: 0;
		background: none;
		color: var(--text);
		text-align: left;
		white-space: normal;
	}
	.album-main:hover:not(:disabled),
	.album-main:active {
		background: none;
	}
	.album-main:hover .a-name,
	.album-main:focus-visible .a-name {
		color: var(--accent);
	}
	.album-main .art {
		position: relative;
		display: block;
		flex: none;
		width: 56px;
		height: 56px;
		border-radius: 4px;
		overflow: hidden;
		background-color: var(--surface-2);
		border: 1px solid var(--border);
	}
	.a-text {
		display: grid;
		gap: 0.1rem;
		min-width: 0;
	}
	.a-name {
		font-weight: 600;
		overflow-wrap: anywhere;
	}
	/* its description's first two lines */
	.a-about {
		color: var(--muted);
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	.a-state {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		flex: none;
	}
	/* phones: an item's name and cover only (its words would be a word a line there) */
	.phone-about {
		display: none;
	}
	/* phones: an item's words on their own line under it (beside its name they'd be a word
	   a line), the row above it without its line */
	@media (max-width: 480px) {
		.item-about {
			display: none;
		}
		.phone-about {
			display: table-row;
		}
		.phone-about td {
			padding-top: 0;
			color: var(--muted);
		}
		tr:has(+ .phone-about) > td {
			border-bottom: none;
		}
	}
	/* a plugin kind's item: its cover at the top, beside its name and what it's about */
	.item-line {
		display: flex;
		align-items: flex-start;
		gap: 0.6rem;
		min-width: 0;
	}
	.item-art {
		position: relative;
		display: block;
		flex: none;
		width: 40px;
		aspect-ratio: 2 / 3;
		border-radius: 3px;
		overflow: hidden;
		background-color: var(--surface-2);
	}
	.album-open {
		display: grid;
		grid-template-columns: minmax(0, 1fr); /* (a long edition or track never widens it) */
		gap: 0.6rem;
		padding: 0 0.75rem 0.75rem;
		min-width: 0;
	}
	/* phones: the state goes under the name, so the name keeps the width */
	@media (max-width: 480px) {
		.album-line {
			flex-wrap: wrap;
		}
		.album-main {
			flex-basis: 100%;
		}
		.a-state {
			margin-left: calc(56px + 0.75rem);
		}
	}
	/* history: a timeline */
	.timeline {
		list-style: none;
		margin: 0;
		padding: 0;
		position: relative;
	}
	/* the line joins one event to the next (none after the last) */
	.timeline li:not(:last-child)::before {
		content: '';
		position: absolute;
		left: calc(0.875rem - 1px);
		top: 2.1rem;
		bottom: -0.35rem;
		width: 2px;
		background: var(--border);
	}
	.timeline li {
		position: relative;
		display: flex;
		gap: 0.8rem;
		padding: 0.35rem 0;
	}
	.mark {
		position: relative;
		flex: none;
		width: 1.75rem;
		height: 1.75rem;
		border-radius: 50%;
		display: grid;
		place-items: center;
		font-size: 0.85rem;
		font-weight: 800;
		background: var(--surface);
		border: 2px solid currentColor;
	}
	.mark.ok {
		color: var(--ok);
	}
	.mark.accent {
		color: var(--accent);
	}
	.mark.error {
		color: var(--error);
	}
	.mark.warn {
		color: var(--warn);
	}
	.mark.muted {
		color: var(--muted);
	}
	.event {
		flex: 1;
		min-width: 0;
		padding: 0.15rem 0 0.35rem;
	}
	.event .what {
		overflow-wrap: anywhere;
		color: var(--muted);
	}
	.phone-state {
		display: none;
	}
	.ep-name {
		display: flex;
		align-items: flex-start; /* the still at the top, as every list's picture */
		gap: 0.6rem;
	}
	.ep-text {
		display: grid;
		gap: 0.15rem;
		min-width: 0;
	}
	.item-about {
		color: var(--muted);
	}
	.still {
		width: 136px;
		aspect-ratio: 16 / 9;
		object-fit: cover;
		border-radius: 4px;
		flex: none;
		background: var(--surface-2);
	}
	@media (max-width: 560px) {
		.still {
			width: 84px;
		}
	}
	/* Beside the text and as tall as it, as wide as that makes a 2:3 poster: the whole
	   poster, never cropped; between 270px and 540px tall */
	.poster {
		position: relative;
		display: block;
		overflow: hidden;
		flex: none;
		height: clamp(270px, var(--info-height, 270px), 540px);
		width: auto;
		aspect-ratio: 2 / 3;
		border-radius: var(--radius);
		background: var(--surface-2);
	}
	/* An artist's picture is an album cover: square, and capped lower so it isn't huge */
	.poster.square {
		aspect-ratio: 1;
		height: clamp(200px, var(--info-height, 200px), 360px);
	}
	.info {
		flex: 1;
		min-width: 18rem;
		align-content: start;
	}
	/* Phones: the poster above the title, the full width (whole, never cropped) */
	@media (max-width: 760px) {
		.head {
			flex-direction: column;
			gap: 1rem;
		}
		/* phones: the text runs the full width, under the poster: shaded evenly */
		.head.backdrop {
			padding-top: 1.25rem;
			min-height: 0;
			background-image:
				linear-gradient(
					to bottom,
					color-mix(in srgb, var(--bg) 35%, transparent) 0%,
					color-mix(in srgb, var(--bg) 85%, transparent) 45%,
					var(--bg) 100%
				),
				var(--backdrop);
		}
		.poster,
		.poster.square {
			height: auto;
			width: 100%;
		}
		.info {
			min-width: 0;
			align-self: stretch;
		}
	}
	.where {
		display: grid;
		gap: 0.2rem;
	}
	.where-head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.6rem;
	}
	button.change {
		background: none;
		border: 0;
		padding: 0;
		font: inherit;
		color: var(--accent);
		cursor: pointer;
	}
	button.change:hover {
		text-decoration: underline;
	}
	h1 {
		margin: 0 0 0.25rem;
	}
	.byline {
		margin: 0 0 0.5rem;
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		max-width: 100%; /* phones: the select shrinks instead of running off the edge */
	}
	.inline > select {
		min-width: 0;
	}
	.edition {
		margin: 0;
	}
	.tracks {
		width: 100%;
		margin-top: 0.4rem;
	}
	.tracks td.num {
		width: 3rem;
		text-align: right;
		padding-right: 0.75rem;
	}
	h2 .link {
		font: inherit;
	}
	.season {
		padding: 0.5rem 0.75rem;
		margin-bottom: 0.5rem;
	}
	.season-name {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem 1rem;
	}
	/* the poster sits as close to the name as it did inside the button */
	.season-name > .season-poster,
	.season-name > .season-poster-link {
		margin-right: -0.25rem;
	}
	.season-head td {
		padding-top: 0.15rem;
		padding-bottom: 0.15rem;
	}
	button.link {
		background: none;
		border: none;
		padding: 0.25rem 0;
		cursor: pointer;
		color: inherit;
		display: flex;
		gap: 0.5rem;
		align-items: baseline;
	}
	.episodes {
		table-layout: fixed;
		width: 100%;
	}
	/* the box the columns must fit in (cqw, for the name's width below) */
	:global(.table-wrap):has(> .episodes) {
		container-type: inline-size;
	}
	/* The columns, for the season's line and its episodes alike */
	.episodes .c-num {
		width: 3.5rem;
	}
	/* the name as wide as it needs, up to a point; the spare room after the buttons */
	/* (never so wide that the columns overflow the season's box: then it gives way) */
	.episodes .c-name {
		width: max(
			8rem,
			min(26rem, 40vw, calc(100cqw - 3.75rem - 7rem - 10rem - 2.5rem - var(--act-width, 5.5rem)))
		);
	}
	.episodes td.rest {
		padding: 0;
	}
	.episodes .c-date {
		width: 7rem;
	}
	.episodes .c-state {
		width: 10rem;
	}
	.episodes .c-mon {
		width: 2.5rem;
	}
	.episodes .c-act {
		width: var(--act-width, 5.5rem); /* wider when plugins add buttons to each row */
	}
	.episodes td.act {
		white-space: nowrap; /* its buttons side by side, never stacked; Search above Search */
	}
	.episodes td.act button + button {
		margin-left: 0.35rem;
	}
	/* No line under the last row: a collapsed season's own line, or its last episode */
	.episodes thead:last-child tr td,
	.episodes tbody tr:last-child td {
		border-bottom: none;
	}
	.episodes td {
		vertical-align: middle;
	}
	.episodes .short {
		display: none;
	}
	/* Phones: no date column, a narrower number, "Choose": the names get the room */
	@media (max-width: 640px) {
		/* phones: each row's own Search only; a plugin's row buttons need the room the name
		   has (the season's and the title's plugin buttons are still there) */
		.episodes .c-act {
			width: 5.5rem;
		}
		.episodes .plugin-act {
			display: none;
		}
		.episodes .c-name {
			width: auto; /* phones: the name takes the room, none left over */
		}
		.episodes .c-rest {
			width: 0;
		}
		.episodes .c-num {
			width: 2rem;
		}
		.episodes .c-date {
			width: 0;
		}
		.episodes td.date {
			padding: 0;
			overflow: hidden;
			font-size: 0;
		}
		/* the state goes under the name, the still goes: the name gets the row */
		.episodes .c-state {
			width: 0;
		}
		.episodes td.state {
			padding: 0;
			overflow: hidden;
			font-size: 0;
		}
		/* (the badge is its own component: :global, or the page's scoped style misses it and
		   Safari shows it twice) */
		.episodes td.state > :global(*) {
			display: none;
		}
		.phone-state {
			display: block !important;
			margin-top: 0.2rem;
		}
		.still {
			display: none;
		}
		.episodes .c-num {
			width: 1.75rem;
		}
		.episodes .long {
			display: none;
		}
		.episodes .short {
			display: inline;
		}
	}
	.episodes td {
		padding: 0.3rem 0.5rem;
	}
	.num {
		width: 2.5rem;
		text-align: right;
	}
	.date {
		white-space: nowrap;
	}
	tr.unmonitored td {
		opacity: 0.55;
	}
	.count {
		margin-left: 0.4rem;
	}
	.when {
		white-space: nowrap;
	}
	.file {
		gap: 0.4rem;
		margin-bottom: 0.5rem;
	}
	.asks {
		list-style: none;
		margin: 0 0 1rem;
		padding: 0;
		display: grid;
		gap: 0.5rem;
	}
	.asks li {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		align-items: center;
		gap: 0.5rem 1rem;
		padding: 0.65rem 0.8rem;
	}
	.asks li > div:first-child {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.warn-text {
		color: var(--warn);
	}
</style>
