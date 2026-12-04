<script lang="ts" module>
	import { tx } from '#lib/i18n/index.svelte.ts';
	import type { Title } from './api.ts';

	export type Stage = 'acquired' | 'missing' | 'downloading' | 'unmonitored' | 'upcoming';

	const today = () => new Date().toISOString().slice(0, 10);

	/** Where a title stands, for its poster's chip (and every card about it). */
	export function stageOf(t: Title, downloading: boolean): Stage {
		if (downloading) return 'downloading';
		const c = counts(t);
		if (c) {
			// nothing ticked: In library when files are there anyway (as a movie), else not monitored
			if (c.monitored === 0) return c.acquired > 0 ? 'acquired' : 'unmonitored';
			if (c.missing > 0) return 'missing'; // (missing counts only what's out)
			// nothing missing: complete, or nothing out yet (monitored, none here, none out)
			return c.acquired === 0 ? 'upcoming' : 'acquired';
		}
		const w = t.wanted[0];
		if (!w) return 'missing';
		if (!w.monitored && w.state !== 'acquired') return 'unmonitored';
		if (['grabbed', 'downloading', 'importing'].includes(w.state)) return 'downloading';
		if (w.state === 'acquired') return 'acquired';
		// a movie before it's out (by when you said to start searching: cinemas, digital, disc)
		return t.available_from && t.available_from > today() ? 'upcoming' : 'missing';
	}

	/** A show's, artist's or plugin title's counts (a movie has none). */
	export function counts(t: Title): { acquired: number; monitored: number; missing: number; total: number; noun: string } | null {
		if (t.kind === 'series' && t.episodes) return { ...t.episodes, total: t.episodes.episodes, noun: tx.noun_episodes };
		if (t.kind === 'music' && t.albums) return { ...t.albums, total: t.albums.albums, noun: tx.noun_albums };
		if (t.items) return { ...t.items, total: t.items.items, noun: tx.noun_items };
		return null;
	}

	/** What a card says about a title already added (search results, Trending): as its
	 *  poster's chip and its page say, not just "added". */
	export function statusOf(t: Title): { label: string; tone: Stage } {
		const stage = stageOf(t, false);
		const c = counts(t);
		const label =
			stage === 'acquired'
				? tx.chip_in_library
				: stage === 'downloading'
					? tx.chip_downloading
					: stage === 'unmonitored'
						? tx.chip_not_monitored
						: stage === 'upcoming'
							? tx.chip_not_out_yet
							: c && c.acquired > 0
							? tx.chip_missing_some(c.noun)
							: tx.chip_missing;
		return { label, tone: stage };
	}
	// (the generated poster lives in Cover.svelte; re-exported for older imports)
	export { generated } from './Cover.svelte';
</script>

<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	import { titleName, titlePoster } from '#lib/i18n/titles.svelte.ts';
	import Cover from './Cover.svelte';

	let {
		title,
		progress = null,
		caption = '',
		subtitle = ''
	}: { title: Title; progress?: number | null; caption?: string; subtitle?: string } = $props();

	const stage = $derived(stageOf(title, progress != null));
	const c = $derived(counts(title));
	const away = $derived<[string, string] | null>(
		(title.kind === 'movie' || title.kind === 'series') && title.tmdb_id
			? [localUrl(`https://www.themoviedb.org/${title.kind === 'movie' ? 'movie' : 'tv'}/${title.tmdb_id}`), 'TMDB']
			: title.kind === 'music' && title.mbid
				? [`https://musicbrainz.org/artist/${title.mbid}`, 'MusicBrainz']
				: null
	);
	// as search results and Trending say it (Missing episodes when some are there)
	const chipLabel = $derived(statusOf(title).label.replace('✓ ', ''));
	const ring = $derived(progress == null ? 0 : Math.max(0.02, Math.min(progress, 1)));
</script>

<!-- the poster opens the title; its corner, the title on TMDB or MusicBrainz (to be sure
     it's the right one): a link beside the poster's, not inside it -->
<div class="poster-box">
<a class="card-poster" href="/title/{title.id}" title={titleName(title)}>
	<!-- the title on its colour first; the poster fades in over it (see Cover) -->
	<div class="art">
		<Cover src={titlePoster(title)} name={titleName(title)} fill radius="0" />
		<span class="chip {stage}" title={chipLabel} aria-label={chipLabel}>
			{#if stage === 'downloading'}
				<svg viewBox="0 0 20 20" aria-hidden="true">
					<circle cx="10" cy="10" r="7.5" class="track" />
					<circle cx="10" cy="10" r="7.5" class="fill" style:stroke-dasharray="{ring * 47.1} 47.1" />
				</svg>
			{:else if stage === 'acquired'}✓{:else if stage === 'missing'}!{:else if stage === 'upcoming'}…{:else}–{/if}
		</span>
		{#if c && c.total > 0}
			<span class="bar" title={tx.of_in_your_library(c.acquired, c.total, c.noun)} aria-label={tx.of_in_your_library(c.acquired, c.total, c.noun)}>
				<span style:width="{Math.min(100, (100 * c.acquired) / c.total)}%"></span>
			</span>
		{/if}
		{#if caption}<span class="caption">{caption}</span>{/if}
	</div>
	<div class="meta">
		<div class="name">{titleName(title)}</div>
		<div class="muted small sub">
			<span>{subtitle}{#if title.rating}{subtitle ? ' · ' : ''}<span class="star" title={tx.viewers_rating}>★ {title.rating.toFixed(1)}</span>{/if}</span>{#if c && c.total > 0}<span class="count">{c.acquired}/{c.total}</span>{/if}
		</div>
	</div>
</a>
	{#if away}
		<a class="away" href={away[0]} target="_blank" rel="noreferrer" title={tx.on(title.name, away[1])} aria-label={tx.on(title.name, away[1])}>↗</a>
	{/if}
</div>

<style>
	.poster-box {
		position: relative;
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	.poster-box > .card-poster {
		flex: 1;
	}
	.away {
		position: absolute;
		top: 0.4rem;
		left: 0.4rem;
		z-index: 2;
		width: 1.6rem;
		height: 1.6rem;
		display: grid;
		place-items: center;
		border-radius: 6px;
		background: rgb(0 0 0 / 0.6);
		color: #fff;
		font-size: 0.8rem;
		text-decoration: none;
		opacity: 0.85;
	}
	.away:hover,
	.away:focus-visible {
		opacity: 1;
		background: var(--accent);
		color: var(--accent-text);
		text-decoration: none;
	}
	.card-poster {
		display: flex;
		flex-direction: column;
		color: var(--text);
		text-decoration: none;
		min-width: 0;
		border-radius: var(--radius);
		transition: transform 0.15s ease, box-shadow 0.15s ease;
	}
	.card-poster:hover {
		text-decoration: none;
	}
	.card-poster:hover .art,
	.card-poster:focus-visible .art {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.art {
		position: relative;
		aspect-ratio: 2 / 3;
		border-radius: var(--radius);
		overflow: hidden;
		background-color: var(--surface-2, var(--surface));
		background-size: cover;
		background-position: center;
		border: 1px solid var(--border);
	}
	.chip {
		position: absolute;
		top: 0.4rem;
		right: 0.4rem;
		width: 1.55rem;
		height: 1.55rem;
		border-radius: 50%;
		display: grid;
		place-items: center;
		font-size: 0.8rem;
		font-weight: 800;
		background: color-mix(in srgb, var(--surface) 85%, transparent);
		border: 1px solid var(--border);
		backdrop-filter: blur(4px);
	}
	.chip.acquired {
		color: var(--ok);
	}
	.chip.missing {
		color: var(--warn);
	}
	.chip.unmonitored {
		color: var(--muted);
	}
	.chip.upcoming {
		color: var(--accent);
	}
	.chip svg {
		width: 1.2rem;
		height: 1.2rem;
		transform: rotate(-90deg);
	}
	.chip .track {
		fill: none;
		stroke: var(--border);
		stroke-width: 2.5;
	}
	.chip .fill {
		fill: none;
		stroke: var(--accent);
		stroke-width: 2.5;
		stroke-linecap: round;
		transition: stroke-dasharray 0.4s ease;
	}
	.bar {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 0;
		height: 4px;
		background: color-mix(in srgb, var(--surface) 70%, transparent);
	}
	.bar span {
		display: block;
		height: 100%;
		background: var(--ok);
	}
	.caption {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 0;
		padding: 1.2rem 0.45rem 0.35rem;
		font-size: 0.75rem;
		font-weight: 600;
		color: #fff;
		background: linear-gradient(transparent, rgb(0 0 0 / 0.75));
	}
	.meta {
		padding: 0.4rem 0.1rem 0;
		display: grid;
		gap: 0.1rem;
	}
	.name {
		font-weight: 600;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.sub {
		display: flex;
		justify-content: space-between;
		gap: 0.4rem;
	}
	.count {
		font-variant-numeric: tabular-nums;
	}
	.star {
		white-space: nowrap;
	}
</style>
