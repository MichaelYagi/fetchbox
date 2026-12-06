<script lang="ts" module>
	import { get as getOnce, type S as T } from './api.ts';
	// the media types Most downloaded reads (a plugin's kind without indexer categories
	// isn't one): asked once per page load, and again for a kind it didn't have (a plugin
	// installed or turned on since)
	let kindsOnce: Promise<T['TrendingKind'][]> | null = null;
	function downloadKinds(kind?: string): Promise<T['TrendingKind'][]> {
		const ask = () => getOnce<T['TrendingKind'][]>('/trending/kinds').catch(() => []);
		kindsOnce ??= ask();
		if (!kind) return kindsOnce;
		return kindsOnce.then((ks) => {
			if (ks.some((x) => x.id === kind)) return ks;
			kindsOnce = ask();
			return kindsOnce;
		});
	}
</script>

<script lang="ts">
	import { titleName, titlePoster } from '#lib/i18n/titles.svelte.ts';
	import { loadFound, local } from '#lib/i18n/found.svelte.ts';
	import { localUrl } from '#lib/i18n/links.ts';
	import { i18n, tx } from '#lib/i18n/index.svelte.ts';
	// Trending on the Add page, for one media type, as two lists:
	// - Popular: what the world is watching or listening to (TMDB's trending, else Trakt's;
	//   ListenBrainz's most-listened albums). Movies, shows and music.
	// - Most downloaded: what other people are downloading, from your indexers' newest
	//   releases (read every hour). Every type, plugins' too when they have categories.
	// A card opens Add's usual dialog (onpick); one Fetchbox couldn't match searches for
	// its name (onsearch); one already in the library opens its page; its corner links to
	// the title on TMDB or MusicBrainz. Nothing is added from here by itself.
	import { ago, ApiError, get, post, type S } from './api.ts';
	import ResultCard from './ResultCard.svelte';
	import type { OtherPick } from './OtherDownload.svelte';
	import ChooseTitle, { type ChoosePick } from './ChooseTitle.svelte';

	export type Pick = {
		summary?: S['TitleSummary'] | null;
		artist?: S['TrendingArtist'] | null;
		album?: S['TrendingAlbum'] | null; // music: the album (or single) itself is what's added
		hit?: S['TrendingHit'] | null;
		episode?: string | null; // the busiest episode ("S03E10"): Add can download just it
	};
	type Card = {
		key: string;
		name: string;
		year?: number | null;
		detail?: string | null;
		line: string;
		overview?: string;
		tags: string[];
		poster?: string | null;
		titleId?: string | null;
		pick: Pick | null;
		search: string;
		link: [string, string] | null;
		rating?: number | null;
		tmdb?: number | null;
		unidentified?: boolean; // tried, no title found: downloaded as it is
		choose?: ChoosePick | null; // "Not this? Choose the title" (Most downloaded's movies and shows)
	};
	let {
		kind,
		plural = 'titles',
		onpick,
		onsearch,
		ondownload,
		serverApp = '',
		inServer = () => false,
		statusOf = () => null,
		requesting = false
	}: {
		kind: string;
		plural?: string;
		onpick: (item: Pick) => void;
		onsearch: (text: string) => void;
		// one Fetchbox couldn't identify: download one of its releases as it is
		ondownload?: (p: OtherPick) => void;
		serverApp?: string; // Plex, Jellyfin, Emby: what has them
		inServer?: (tmdbId: number) => boolean; // a movie or show it has: "In Plex"
		// one already added: what it is now (In library, Missing, Downloading, Not monitored)
		statusOf?: (titleId: string) => { label: string; tone: string } | null;
		// Discover (a requester): cards ask (onpick), even one already added (it may still
		// be on its way); no title pages, no "Read now"
		requesting?: boolean;
	} = $props();

	const SHOWN = 12;
	const LIST_KEY = 'fetchbox-trending-list';
	let list = $state<'popular' | 'downloads' | 'anime'>(savedList());
	let windowName = $state<'day' | 'week'>('week');
	let pop = $state<S['PopularOut'] | null>(null);
	let popManga = $state<S['PopularOut'] | null>(null); // comics' Manga list: its own list's manga too
	let data = $state<S['TrendingOut'] | null>(null);
	let error = $state('');
	let more = $state(false);
	let reading = $state(false);
	let choosing = $state<ChoosePick | null>(null);
	let readsDownloads = $state<boolean | null>(null);
	let kindInfo = $state<S['TrendingKind'] | null>(null); // a plugin kind's own list, if any
	let allKinds = $state<S['TrendingKind'][]>([]);
	$effect(() => {
		const k = kind;
		downloadKinds(k).then((ks) => {
			if (k !== kind) return;
			allKinds = ks;
			kindInfo = ks.find((x) => x.id === k) ?? null;
			readsDownloads = !!kindInfo;
		});
	});
	const core = $derived(['movie', 'series', 'music'].includes(kind));
	// movies, TV, music: Popular; a plugin's kind: its own list, when it has one, by its name
	const hasPopular = $derived(core || !!kindInfo?.popular);
	const popularName = $derived(core ? tx.popular : kindInfo?.popular || tx.popular);
	const popularWindows = $derived(kind !== 'music' && (core || kindInfo?.popular_windows !== false));
	// TV's anime: its own list (Most downloaded, then, without it)
	// (comics': manga)
	const hasAnime = $derived((kind === 'series' || kind === 'comics') && !!readsDownloads);
	// the list shown: the one chosen, when this type has it
	const showing = $derived<'popular' | 'downloads' | null>(
		hasPopular && (list === 'popular' || !readsDownloads) ? 'popular' : readsDownloads ? 'downloads' : null
	);
	const animeOnly = $derived(showing === 'downloads' && hasAnime && list === 'anime');

	function savedList(): 'popular' | 'downloads' | 'anime' {
		try {
			const l = localStorage.getItem(LIST_KEY);
			return l === 'downloads' || l === 'anime' ? l : 'popular';
		} catch {
			return 'popular';
		}
	}
	function choose(l: 'popular' | 'downloads' | 'anime') {
		list = l;
		try {
			localStorage.setItem(LIST_KEY, l);
		} catch {
			/* storage blocked: this page only */
		}
	}

	async function load() {
		const k = kind;
		const which = showing;
		try {
			if (which === 'popular') {
				// (comics: manga is the Manga list's)
				const got = await get<S['PopularOut']>('/trending/popular', { kind: k, window: windowName, ...(k === 'comics' ? { anime: 'exclude' } : {}) });
				if (k === kind && which === showing) pop = got;
			} else if (which === 'downloads') {
				const only = animeOnly;
				const got = await get<S['TrendingOut']>('/trending', {
					kind: k,
					window: windowName,
					limit: 40,
					...(hasAnime ? { anime: only ? 'only' : 'exclude' } : {})
				});
				if (k === kind && which === showing && only === animeOnly) data = got;
				if (only && k === 'comics' && hasPopular) {
					const manga = await get<S['PopularOut']>('/trending/popular', { kind: k, window: windowName, anime: 'only' });
					if (k === kind && animeOnly) popManga = manga;
				}
			}
			error = '';
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		void kind, windowName, showing, animeOnly;
		pop = null;
		popManga = null;
		data = null;
		more = false;
		if (showing) load();
	});
	// the first read (or one asked for) takes a minute: look again until it's done
	$effect(() => {
		if (showing !== 'downloads' || !data?.reading) return;
		const t = setInterval(load, 5000);
		return () => clearInterval(t);
	});

	async function readNow() {
		reading = true;
		try {
			await post('/trending/read', {});
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			reading = false;
		}
	}

	const count = (n: number) => (n >= 10000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
	function people(i: S['TrendingItem']): string {
		const parts = [];
		if (i.downloading) parts.push(`${count(i.downloading)} downloading`);
		if (i.sharing) parts.push(`${count(i.sharing)} sharing`);
		if (i.grabs) parts.push(`${count(i.grabs)} grabs`);
		return parts[0] ?? tx.n_new_releases(i.releases);
	}
	// its page elsewhere, to read about it first: TMDB (which links on to IMDb), MusicBrainz
	function away(summary?: S['TitleSummary'] | null, album?: S['TrendingAlbum'] | null): [string, string] | null {
		if (summary) return [localUrl(`https://www.themoviedb.org/${summary.kind === 'movie' ? 'movie' : 'tv'}/${summary.tmdb_id}`), 'TMDB'];
		if (album?.mbid) return [`https://musicbrainz.org/release-group/${album.mbid}`, 'MusicBrainz'];
		return null;
	}
	// what's shown: in the reader's language where known (a library title's, else TMDB's)
	const shownName = (c: Card) => local(c.pick?.summary)?.name || (c.titleId ? titleName({ id: c.titleId, name: c.name }) : c.name);
	const shownPoster = (c: Card) => local(c.pick?.summary)?.poster_url || (c.titleId ? titlePoster({ id: c.titleId, poster_url: c.poster }) : c.poster);
	$effect(() => {
		if (cards && i18n.lang !== 'en') void loadFound(cards.map((c) => c.pick?.summary));
	});
	function popCards(p: S['PopularOut']): Card[] {
		return p.items.map((i, n) => ({
				key: `${n}`,
				name: i.name,
				year: i.year,
				detail: i.hit ? [i.hit.byline, ...(i.hit.facts ?? [])].filter(Boolean).join(' · ') || null : i.detail,
				line: i.stat ?? '',
				overview: i.summary?.overview ?? i.hit?.overview ?? '',
				tags: [],
				poster: i.poster_url,
				titleId: i.album?.mbid ? null : i.title_id, // (an album: its dialog says if it is here)
				pick: i.summary || i.artist || i.hit ? { summary: i.summary, artist: i.artist, album: i.album, hit: i.hit } : null,
				search: i.name,
				link: away(i.summary, i.album),
				rating: i.summary?.rating,
				tmdb: i.summary?.tmdb_id
			}));
	}
	// the Manga list: its own list's manga too, under its name
	const mangaCards = $derived(popManga ? popCards(popManga) : []);
	const cards = $derived.by((): Card[] | null => {
		if (showing === 'popular') return pop ? popCards(pop) : null;
		if (!data) return null;
		return data.items.map((i) => ({
			key: i.key,
			name: i.name,
			year: i.year,
			detail: i.detail,
			line: people(i),
			overview: i.summary?.overview ?? i.hit?.overview ?? '',
			tags: i.qualities,
			poster: i.poster_url,
			titleId: i.album?.mbid ? null : i.title_id,
			pick:
				i.summary || i.artist || i.hit
					? { summary: i.summary, artist: i.artist, album: i.album, hit: i.hit, episode: /^S\d+E\d+$/.test(i.detail ?? '') ? i.detail : null }
					: null,
			search: i.search,
			link: away(i.summary, i.album),
			rating: i.summary?.rating,
			tmdb: i.summary?.tmdb_id,
			unidentified: i.unidentified,
			// "Not this?" (or "Choose the title"), for every kind
			choose:
				!requesting && (i.summary || i.artist || i.hit || i.unidentified)
					? { kind: i.kind, key: i.key, name: i.unidentified ? i.name : i.search, search: i.search, matched: !!(i.summary || i.artist || i.hit), guesses: i.guesses, ...otherKinds(i.kind) }
					: null
		}));
	});
	// a plugin kind's card may be another plugin kind's (a manga volume filed as a book)
	const CORE = ['movie', 'series', 'music'];
	function otherKinds(k: string) {
		if (CORE.includes(k)) return {};
		const others = allKinds.filter((x) => x.id !== k && !CORE.includes(x.id)).map((x) => ({ id: x.id, name: x.name }));
		return others.length ? { others, kindName: allKinds.find((x) => x.id === k)?.name ?? k } : {};
	}
	const shown = $derived((cards ?? []).slice(0, more ? 40 : SHOWN));
	const square = $derived(kind === 'music');
	// "WEBDL-2160p", "Bluray-1080p" → "2160p · 1080p" (what tells them apart at a glance)
	const short = (tags: string[]) => [...new Set(tags.map((t) => t.split('-').pop() ?? t))].slice(0, 2).join(' · ');
	// unidentified: "Maybe Tony (2025)?" when there's a guess, else "Choose the title"
	function actionLabel(c: Card): string {
		const g = c.choose?.guesses?.[0];
		if (c.unidentified && g) return tx.maybe_title(g.name, g.year);
		return c.unidentified ? tx.choose_the_title : tx.not_this;
	}
	function open(c: Card) {
		if (c.pick) onpick(c.pick);
		else if (c.unidentified && ondownload) {
			const k = kind;
			const w = windowName;
			ondownload({ name: c.name, load: () => get<S['OfferedList']>('/trending/releases', { kind: k, key: c.key, window: w }) });
		} else onsearch(c.search);
	}
	const key = (e: KeyboardEvent, c: Card) => {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			open(c);
		}
	};
</script>

{#if showing}
	<section class="trending" aria-labelledby="trending-{kind}">
		<div class="head">
			<h2 id="trending-{kind}">{tx.trending}</h2>
			<div class="controls">
				{#if hasPopular && readsDownloads}
					<div class="seg" role="radiogroup" aria-label={tx.which_list}>
						<button class:on={showing === 'popular'} role="radio" aria-checked={showing === 'popular'} onclick={() => choose('popular')}>{popularName}</button>
						<button class:on={showing === 'downloads' && !animeOnly} role="radio" aria-checked={showing === 'downloads' && !animeOnly} onclick={() => choose('downloads')}>{tx.most_downloaded}</button>
						{#if hasAnime}<button class:on={animeOnly} role="radio" aria-checked={animeOnly} onclick={() => choose('anime')}>{kind === 'comics' ? tx.manga : tx.anime}</button>{/if}
					</div>
				{/if}
				{#if !(showing === 'popular' && !popularWindows)}
					<div class="seg" role="radiogroup" aria-label={tx.over}>
						<button class:on={windowName === 'day'} role="radio" aria-checked={windowName === 'day'} onclick={() => (windowName = 'day')}>{tx.today}</button>
						<button class:on={windowName === 'week'} role="radio" aria-checked={windowName === 'week'} onclick={() => (windowName = 'week')}>{tx.this_week}</button>
					</div>
				{/if}
			</div>
		</div>
		<p class="muted small note">
			{#if showing === 'popular'}
				{#if pop?.source === 'TMDB'}{tx.trending_on_tmdb(windowName === 'day' ? tx.window_today : tx.window_this_week)}
				{:else if pop?.source === 'Trakt'}{tx.what_trakt_s_users_are(windowName === 'day' ? tx.trakt_watching_now : tx.trakt_watching_week)}
				{:else if pop?.source === 'ListenBrainz'}{tx.the_albums_listenbrainz_s_users_listened}
				{:else if !core && pop?.source}{tx.list_on_source(popularName, pop.source, popularWindows ? (windowName === 'day' ? tx.window_today : tx.window_this_week) : '')}
				{:else}{tx.what_the_world_is_watching_or}{/if}
			{:else}
				{tx.what_other_people_are_downloading_most(data?.updated_at ? tx.read_ago(ago(data.updated_at)) : '')}
				{#if data && !data.reading && !requesting}<button class="link small" onclick={readNow} disabled={reading}>{reading ? tx.reading_ellipsis : tx.read_now}</button>{/if}
			{/if}
		</p>

		{#if error}
			<p class="notice error small">{error}</p>
		{:else if cards === null}
			<ol class="results" aria-hidden="true">
				{#each Array(4) as _, n (n)}<li class="ghost"></li>{/each}
			</ol>
		{:else if !cards.length}
			<p class="empty muted small">
				{#if showing === 'popular'}{pop?.note || tx.nothing_to_show_now}
				{:else if data?.reading}{tx.reading_your_indexers_newest_releases_the}
				{:else}{tx.no_in_your_indexers_newest_releases(plural, windowName === 'day' ? tx.window_today : tx.window_this_week)} <a href="/settings/indexers">{tx.indexers}</a>{/if}
			</p>
		{:else}
			{@render results(shown)}
			{#if cards.length > SHOWN}
				<button class="all" onclick={() => (more = !more)}>{more ? tx.show_fewer : tx.show_all_n(Math.min(40, cards.length))}</button>
			{/if}
		{/if}
		{#if animeOnly && mangaCards.length}
			<h3 class="also">{popularName}</h3>
			{@render results(mangaCards)}
		{/if}
	</section>
	<ChooseTitle pick={choosing} onclose={() => (choosing = null)} onchosen={load} />
{/if}

{#snippet results(list: Card[])}
		<!-- as Add's search results (the same card), with Trending's rank and figures -->
		<ol class="results">
			{#each list as c, n (c.key)}
				<li>
					<ResultCard
						poster={shownPoster(c)}
						name={square && c.detail ? c.detail : shownName(c)}
						year={c.year}
						rating={c.rating}
						detail={square && c.detail ? shownName(c) : c.detail}
						status={c.titleId
							? (statusOf(c.titleId) ?? { label: tx.chip_in_library, tone: 'acquired' })
							: c.tmdb && inServer(c.tmdb)
								? { label: tx.in_app(serverApp), tone: 'inplex' }
								: c.unidentified
									? { label: tx.not_identified_download_only, tone: 'other' }
									: null}
						stat={[c.line, short(c.tags)].filter(Boolean).join(' · ')}
						overview={local(c.pick?.summary)?.overview || c.overview || (!c.pick && !c.titleId && !c.unidentified ? tx.not_matched_click_to_search : '')}
						link={c.link}
						rank={n + 1}
						{square}
						href={c.titleId && !requesting ? `/title/${c.titleId}` : null}
						onopen={() => open(c)}
						action={c.choose ? { label: actionLabel(c), run: () => (choosing = c.choose ?? null) } : null}
						label={c.titleId ? tx.card_open_title(shownName(c), (statusOf(c.titleId)?.label ?? tx.in_your_library_lower).replace('✓ ', '')) : c.pick ? (requesting ? tx.card_request : tx.card_add)(square && c.detail ? tx.album_by(c.detail, c.name) : shownName(c)) : c.unidentified ? tx.card_download(c.name) : tx.search_for(c.name)}
					/>
				</li>
			{/each}
		</ol>
{/snippet}

<style>
	.trending {
		margin-top: 1.75rem;
	}
	h3.also {
		margin: 1.5rem 0 0;
		font-size: 0.95rem;
		color: var(--muted);
	}
	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.6rem 1rem;
	}
	.head h2 {
		margin: 0;
	}
	.controls {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	/* a segmented control: one pill, the chosen part filled */
	.seg {
		display: inline-flex;
		padding: 3px;
		gap: 2px;
		border: 1px solid var(--border);
		border-radius: 999px;
		background: var(--surface);
	}
	.seg button {
		border: 0;
		border-radius: 999px;
		background: transparent;
		padding: 0.25rem 0.8rem;
		font-size: 0.82rem;
		color: var(--muted);
		white-space: nowrap;
	}
	.seg button:hover {
		color: var(--text);
	}
	.seg button.on {
		background: var(--accent);
		color: var(--accent-text);
	}
	.note {
		margin: 0.4rem 0 0.9rem;
	}
	.empty {
		padding: 1.5rem 0;
	}
	.results {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.75rem;
	}
	.ghost {
		height: 7.5rem;
		border-radius: var(--radius);
		background: var(--surface-2);
		animation: pulse 1.2s ease-in-out infinite alternate;
	}
	@keyframes pulse {
		to {
			opacity: 0.45;
		}
	}
	.all {
		display: block;
		width: 100%;
		margin-top: 1.1rem;
	}
	@media (prefers-reduced-motion: reduce) {
		.ghost {
			animation: none;
		}
	}
</style>
