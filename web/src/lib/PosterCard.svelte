<script lang="ts" module>
	import type { Title } from './api.ts';

	export type Stage = 'acquired' | 'missing' | 'downloading' | 'unmonitored';

	/** Where a title stands, for its poster's chip. */
	export function stageOf(t: Title, downloading: boolean): Stage {
		if (downloading) return 'downloading';
		const c = counts(t);
		if (c) return c.monitored === 0 ? 'unmonitored' : c.missing > 0 ? 'missing' : 'acquired';
		const w = t.wanted[0];
		if (!w) return 'missing';
		if (!w.monitored && w.state !== 'acquired') return 'unmonitored';
		if (['grabbed', 'downloading', 'importing'].includes(w.state)) return 'downloading';
		return w.state === 'acquired' ? 'acquired' : 'missing';
	}

	/** A show's, artist's or plugin title's counts (a movie has none). */
	export function counts(t: Title): { acquired: number; monitored: number; missing: number; total: number; noun: string } | null {
		if (t.kind === 'series' && t.episodes) return { ...t.episodes, total: t.episodes.episodes, noun: 'episodes' };
		if (t.kind === 'music' && t.albums) return { ...t.albums, total: t.albums.albums, noun: 'albums' };
		if (t.items) return { ...t.items, total: t.items.items, noun: 'items' };
		return null;
	}

	// TMDB posters come in sizes: a tiny one blurs in while the real one loads
	const tiny = (url: string) => (url.includes('image.tmdb.org/t/p/') ? url.replace(/\/t\/p\/[a-z0-9]+\//, '/t/p/w92/') : null);

	// A title with no poster gets one: its name on a gradient of its own (stable per name)
	function hue(name: string): number {
		let h = 0;
		for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360;
		return h;
	}
	export const generated = (name: string) => {
		const h = hue(name);
		return `linear-gradient(160deg, hsl(${h} 45% 38%), hsl(${(h + 50) % 360} 50% 20%))`;
	};
	export { tiny };
</script>

<script lang="ts">
	let {
		title,
		progress = null,
		caption = '',
		subtitle = ''
	}: { title: Title; progress?: number | null; caption?: string; subtitle?: string } = $props();

	const stage = $derived(stageOf(title, progress != null));
	const c = $derived(counts(title));
	let loaded = $state(false);
	const CHIP: Record<Stage, string> = { acquired: 'In your library', missing: 'Missing', downloading: 'Downloading', unmonitored: 'Not monitored' };
	const ring = $derived(progress == null ? 0 : Math.max(0.02, Math.min(progress, 1)));
</script>

<a class="card-poster" href="/title/{title.id}" title={title.name}>
	<div class="art" style:background-image={title.poster_url ? (tiny(title.poster_url) ? `url(${tiny(title.poster_url)})` : 'none') : generated(title.name)}>
		{#if title.poster_url}
			<img src={title.poster_url} alt="" loading="lazy" class:loaded onload={() => (loaded = true)} />
		{:else}
			<span class="gen-name">{title.name}</span>
		{/if}
		<span class="chip {stage}" title={CHIP[stage]} aria-label={CHIP[stage]}>
			{#if stage === 'downloading'}
				<svg viewBox="0 0 20 20" aria-hidden="true">
					<circle cx="10" cy="10" r="7.5" class="track" />
					<circle cx="10" cy="10" r="7.5" class="fill" style:stroke-dasharray="{ring * 47.1} 47.1" />
				</svg>
			{:else if stage === 'acquired'}✓{:else if stage === 'missing'}!{:else}–{/if}
		</span>
		{#if c && c.total > 0}
			<span class="bar" title="{c.acquired} of {c.total} {c.noun} in your library" aria-label="{c.acquired} of {c.total} {c.noun} in your library">
				<span style:width="{Math.min(100, (100 * c.acquired) / c.total)}%"></span>
			</span>
		{/if}
		{#if caption}<span class="caption">{caption}</span>{/if}
	</div>
	<div class="meta">
		<div class="name">{title.name}</div>
		<div class="muted small sub">
			{subtitle}{#if c && c.total > 0}<span class="count">{c.acquired}/{c.total}</span>{/if}
		</div>
	</div>
</a>

<style>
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
	/* the tiny poster, blurred, until the real one has loaded */
	.art::before {
		content: '';
		position: absolute;
		inset: 0;
		background: inherit;
		filter: blur(12px);
		transform: scale(1.1);
	}
	img {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		opacity: 0;
		transition: opacity 0.3s ease;
	}
	img.loaded {
		opacity: 1;
	}
	.gen-name {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		padding: 0.75rem;
		text-align: center;
		font-weight: 700;
		color: #fff;
		text-shadow: 0 1px 3px rgb(0 0 0 / 0.5);
		line-height: 1.25;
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
</style>
