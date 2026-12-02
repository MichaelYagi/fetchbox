<script lang="ts" module>
	import { get as getOnce, type S as T } from './api.ts';
	// the media types Most downloaded reads (a plugin's kind without indexer categories
	// isn't one): asked once per page load
	let kindsOnce: Promise<string[]> | null = null;
	function downloadKinds(): Promise<string[]> {
		kindsOnce ??= getOnce<T['TrendingKind'][]>('/trending/kinds')
			.then((k) => k.map((x) => x.id))
			.catch(() => []);
		return kindsOnce;
	}
</script>

<script lang="ts">
	// Trending on the Add page, for one media type, as two lists:
	// - Popular: what the world is watching or listening to (TMDB's trending, else Trakt's;
	//   ListenBrainz's most-listened albums). Movies, shows and music.
	// - Most downloaded: what other people are downloading, from your indexers' newest
	//   releases (read every hour). Every type, plugins' too when they have categories.
	// A card opens Add's usual dialog (onpick); one Fetchbox couldn't match searches for
	// its name (onsearch); one already in the library opens its page; its corner links to
	// the title on TMDB or MusicBrainz. Nothing is added from here by itself.
	import { ago, ApiError, get, post, type S } from './api.ts';
	import Cover from './Cover.svelte';

	export type Pick = { summary?: S['TitleSummary'] | null; artist?: S['TrendingArtist'] | null; hit?: S['TrendingHit'] | null };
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
	};
	let {
		kind,
		plural = 'titles',
		onpick,
		onsearch,
		serverApp = '',
		inServer = () => false,
		statusOf = () => null
	}: {
		kind: string;
		plural?: string;
		onpick: (item: Pick) => void;
		onsearch: (text: string) => void;
		serverApp?: string; // Plex, Jellyfin, Emby: what has them
		inServer?: (tmdbId: number) => boolean; // a movie or show it has: "In Plex"
		// one already added: what it is now (In library, Missing, Downloading, Not monitored)
		statusOf?: (titleId: string) => { label: string; tone: string } | null;
	} = $props();

	const SHOWN = 12;
	const LIST_KEY = 'fetchbox-trending-list';
	let list = $state<'popular' | 'downloads'>(savedList());
	let windowName = $state<'day' | 'week'>('week');
	let pop = $state<S['PopularOut'] | null>(null);
	let data = $state<S['TrendingOut'] | null>(null);
	let error = $state('');
	let more = $state(false);
	let reading = $state(false);
	let readsDownloads = $state<boolean | null>(null);
	$effect(() => {
		const k = kind;
		downloadKinds().then((ks) => {
			if (k === kind) readsDownloads = ks.includes(k);
		});
	});
	const hasPopular = $derived(['movie', 'series', 'music'].includes(kind));
	// the list shown: the one chosen, when this type has it
	const showing = $derived<'popular' | 'downloads' | null>(
		hasPopular && (list === 'popular' || !readsDownloads) ? 'popular' : readsDownloads ? 'downloads' : null
	);

	function savedList(): 'popular' | 'downloads' {
		try {
			return localStorage.getItem(LIST_KEY) === 'downloads' ? 'downloads' : 'popular';
		} catch {
			return 'popular';
		}
	}
	function choose(l: 'popular' | 'downloads') {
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
				const got = await get<S['PopularOut']>('/trending/popular', { kind: k, window: windowName });
				if (k === kind && which === showing) pop = got;
			} else if (which === 'downloads') {
				const got = await get<S['TrendingOut']>('/trending', { kind: k, window: windowName, limit: 40 });
				if (k === kind && which === showing) data = got;
			}
			error = '';
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		void kind, windowName, showing;
		pop = null;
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
		return parts[0] ?? `${i.releases} new release${i.releases === 1 ? '' : 's'}`;
	}
	// its page elsewhere, to read about it first: TMDB (which links on to IMDb), MusicBrainz
	function away(summary?: S['TitleSummary'] | null, album?: S['TrendingAlbum'] | null): [string, string] | null {
		if (summary) return [`https://www.themoviedb.org/${summary.kind === 'movie' ? 'movie' : 'tv'}/${summary.tmdb_id}`, 'TMDB'];
		if (album?.mbid) return [`https://musicbrainz.org/release-group/${album.mbid}`, 'MusicBrainz'];
		return null;
	}
	const cards = $derived.by((): Card[] | null => {
		if (showing === 'popular') {
			if (!pop) return null;
			return pop.items.map((i, n) => ({
				key: `${n}`,
				name: i.name,
				year: i.year,
				detail: i.detail,
				line: i.stat ?? '',
				overview: i.summary?.overview ?? '',
				tags: [],
				poster: i.poster_url,
				titleId: i.title_id,
				pick: i.summary || i.artist ? { summary: i.summary, artist: i.artist } : null,
				search: i.name,
				link: away(i.summary, i.album),
				rating: i.summary?.rating,
				tmdb: i.summary?.tmdb_id
			}));
		}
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
			titleId: i.title_id,
			pick: i.summary || i.artist || i.hit ? { summary: i.summary, artist: i.artist, hit: i.hit } : null,
			search: i.search,
			link: away(i.summary, i.album),
			rating: i.summary?.rating,
				tmdb: i.summary?.tmdb_id
		}));
	});
	const shown = $derived((cards ?? []).slice(0, more ? 40 : SHOWN));
	const square = $derived(kind === 'music');
	// "WEBDL-2160p", "Bluray-1080p" → "2160p · 1080p" (what tells them apart at a glance)
	const short = (tags: string[]) => [...new Set(tags.map((t) => t.split('-').pop() ?? t))].slice(0, 2).join(' · ');
	function open(c: Card) {
		if (c.pick) onpick(c.pick);
		else onsearch(c.search);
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
			<h2 id="trending-{kind}">Trending</h2>
			<div class="controls">
				{#if hasPopular && readsDownloads}
					<div class="seg" role="radiogroup" aria-label="Which list">
						<button class:on={showing === 'popular'} role="radio" aria-checked={showing === 'popular'} onclick={() => choose('popular')}>Popular</button>
						<button class:on={showing === 'downloads'} role="radio" aria-checked={showing === 'downloads'} onclick={() => choose('downloads')}>Most downloaded</button>
					</div>
				{/if}
				{#if !(showing === 'popular' && kind === 'music')}
					<div class="seg" role="radiogroup" aria-label="Over">
						<button class:on={windowName === 'day'} role="radio" aria-checked={windowName === 'day'} onclick={() => (windowName = 'day')}>Today</button>
						<button class:on={windowName === 'week'} role="radio" aria-checked={windowName === 'week'} onclick={() => (windowName = 'week')}>This week</button>
					</div>
				{/if}
			</div>
		</div>
		<p class="muted small note">
			{#if showing === 'popular'}
				{#if pop?.source === 'TMDB'}Trending on TMDB {windowName === 'day' ? 'today' : 'this week'}.
				{:else if pop?.source === 'Trakt'}What Trakt's users are {windowName === 'day' ? 'watching right now' : 'watching most this week'}.
				{:else if pop?.source === 'ListenBrainz'}The albums ListenBrainz's users listened to most this week.
				{:else}What the world is watching or listening to.{/if}
			{:else}
				What other people are downloading most, from your indexers' newest releases{data?.updated_at ? ` · read ${ago(data.updated_at)}` : ''}.
				{#if data && !data.reading}<button class="link small" onclick={readNow} disabled={reading}>{reading ? 'Reading…' : 'Read now'}</button>{/if}
			{/if}
		</p>

		{#if error}
			<p class="notice error small">{error}</p>
		{:else if cards === null}
			<ol class="grid" aria-hidden="true">
				{#each Array(6) as _, n (n)}<li class="ghost" class:square></li>{/each}
			</ol>
		{:else if !cards.length}
			<p class="empty muted small">
				{#if showing === 'popular'}{pop?.note || 'Nothing to show right now.'}
				{:else if data?.reading}Reading your indexers' newest releases: the first time takes a minute or two…
				{:else}No {plural} in your indexers' newest releases {windowName === 'day' ? 'today' : 'this week'}. <a href="/settings/indexers">Indexers</a>{/if}
			</p>
		{:else}
			<ol class="grid">
				{#each shown as c, n (c.key)}
					<li class="tile">
						<svelte:element
							this={c.titleId ? 'a' : 'div'}
							href={c.titleId ? `/title/${c.titleId}` : undefined}
							role={c.titleId ? undefined : 'button'}
							tabindex="0"
							class="pick"
							aria-label={c.titleId ? `${c.name}: ${(statusOf(c.titleId)?.label ?? 'in your library').replace('✓ ', '')}` : c.pick ? `Add ${c.name}` : `Search for ${c.name}`}
							onclick={c.titleId ? undefined : () => open(c)}
							onkeydown={c.titleId ? undefined : (e: KeyboardEvent) => key(e, c)}
						>
							<span class="art">
								<Cover src={c.poster} name={c.name} ratio={square ? '1' : '2 / 3'} radius="8px" />
								<span class="rank" aria-hidden="true">{n + 1}</span>
								{#if c.titleId}{@const st = statusOf(c.titleId) ?? { label: '✓ In library', tone: 'acquired' }}<span class="have {st.tone}">{st.label}</span>{:else if c.tmdb && inServer(c.tmdb)}<span class="have inserver">In {serverApp}</span>{/if}
							</span>
							<!-- music: the album first, its artist under it; else the title, its year and episode -->
							<span class="t">{square && c.detail ? c.detail : c.name}</span>
							<span class="sub muted">
								{(square && c.detail ? [c.name, c.year] : [c.year, c.rating ? `★ ${c.rating.toFixed(1)}` : null, c.detail]).filter(Boolean).join(' · ')}{#if !c.pick && !c.titleId}{c.year || c.detail ? ' · ' : ''}search{/if}
							</span>
							{#if c.line || c.tags.length}
								<span class="stat">{[c.line, short(c.tags)].filter(Boolean).join(' · ')}</span>
							{/if}
							<!-- what it's about, to tell it from others of that name (full text on hover) -->
							{#if c.overview}<span class="about muted">{c.overview}</span>{/if}
						</svelte:element>
						{#if c.link}
							<a class="away" href={c.link[0]} target="_blank" rel="noreferrer" title="{c.name} on {c.link[1]}" aria-label="{c.name} on {c.link[1]}">↗</a>
						{/if}
					</li>
				{/each}
			</ol>
			{#if cards.length > SHOWN}
				<button class="all" onclick={() => (more = !more)}>{more ? 'Show fewer' : `Show all ${Math.min(40, cards.length)}`}</button>
			{/if}
		{/if}
	</section>
{/if}

<style>
	.trending {
		margin-top: 1.75rem;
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
	.grid {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(9.5rem, 1fr));
		gap: 1.1rem 0.9rem;
	}
	.tile {
		position: relative;
		min-width: 0;
	}
	.pick {
		display: grid;
		gap: 0.2rem;
		color: inherit;
		text-decoration: none;
		cursor: pointer;
		border-radius: 10px;
		outline-offset: 3px;
	}
	.art {
		position: relative;
		display: block;
		border-radius: 8px;
		box-shadow: var(--shadow, 0 2px 10px rgb(0 0 0 / 0.25));
	}
	/* as the Library's posters: outlined in the accent, not moved */
	.pick:hover .art,
	.pick:focus-visible .art {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.pick:focus-visible {
		outline: none;
	}
	.rank {
		position: absolute;
		top: 6px;
		left: 6px;
		min-width: 1.6rem;
		padding: 0.05rem 0.4rem;
		border-radius: 6px;
		background: rgb(0 0 0 / 0.72);
		color: #fff;
		font-size: 0.8rem;
		font-weight: 700;
		text-align: center;
		font-variant-numeric: tabular-nums;
	}
	.have {
		position: absolute;
		left: 6px;
		bottom: 6px;
		padding: 0.1rem 0.45rem;
		border-radius: 6px;
		background: var(--ok-bg);
		color: var(--ok);
		font-size: 0.72rem;
		font-weight: 600;
	}
	.have.missing {
		background: var(--warn-bg);
		color: var(--warn);
	}
	.have.upcoming,
	.have.downloading {
		background: var(--info-bg, var(--surface-2));
		color: var(--accent);
	}
	.have.unmonitored {
		background: var(--surface-2);
		color: var(--muted);
	}
	.have.inserver {
		background: var(--info-bg, var(--surface-2));
		color: var(--accent);
	}
	.away {
		position: absolute;
		top: 6px;
		right: 6px;
		width: 1.7rem;
		height: 1.7rem;
		display: grid;
		place-items: center;
		border-radius: 6px;
		background: rgb(0 0 0 / 0.6);
		color: #fff;
		font-size: 0.85rem;
		text-decoration: none;
		opacity: 0.85;
	}
	.away:hover,
	.away:focus-visible {
		opacity: 1;
		background: var(--accent);
		color: var(--accent-text);
	}
	.t {
		margin-top: 0.35rem;
		font-weight: 600;
		font-size: 0.9rem;
		line-height: 1.25;
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow: hidden;
		overflow-wrap: anywhere;
	}
	.sub,
	.stat {
		font-size: 0.78rem;
		line-height: 1.3;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.stat {
		color: var(--text);
	}
	.ghost {
		aspect-ratio: 2 / 3;
		border-radius: 8px;
		background: var(--surface-2);
		animation: pulse 1.2s ease-in-out infinite alternate;
	}
	.ghost.square {
		aspect-ratio: 1;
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
	/* phones: three across */
	@media (max-width: 520px) {
		.grid {
			grid-template-columns: repeat(3, minmax(0, 1fr));
			gap: 0.9rem 0.6rem;
		}
		.rank {
			font-size: 0.72rem;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.ghost {
			animation: none;
		}
	}
	.about {
		margin-top: 0.15rem;
		font-size: 0.75rem;
		line-height: 1.35;
		display: -webkit-box;
		-webkit-line-clamp: 3;
		line-clamp: 3;
		-webkit-box-orient: vertical;
		overflow: hidden;
		overflow-wrap: anywhere;
	}
</style>
