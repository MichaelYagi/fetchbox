<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	// One title as a card: Add's search results and Trending alike. Its poster (with its
	// rank, on Trending), its name, year and rating, its status, a line of figures, what it's
	// about, and its page elsewhere (TMDB, MusicBrainz) in its footer. The whole card opens:
	// the title's page when it's in the library (href), else Add's dialog (onopen).
	import { goto } from '$app/navigation';
	import Cover from './Cover.svelte';

	let {
		poster = null,
		name,
		year = null,
		rating = null,
		original = null,
		detail = null,
		status = null,
		stat = '',
		overview = '',
		link = null,
		rank = null,
		square = false,
		compact = false,
		href = null,
		onopen = () => {},
		busy = false,
		chosen = false,
		action = null,
		label
	}: {
		poster?: string | null;
		name: string;
		year?: number | null;
		rating?: number | null;
		original?: string | null; // its own-language title, when it differs
		detail?: string | null; // an episode, an album's artist
		status?: { label: string; tone: string } | null; // In library, Missing, In Plex…
		stat?: string; // 1.3k downloading · 2160p, 45k listens
		overview?: string;
		link?: [string, string] | null; // [address, site]
		rank?: number | null;
		square?: boolean; // album covers
		compact?: boolean; // a song: a smaller row
		href?: string | null;
		onopen?: () => void;
		busy?: boolean;
		chosen?: boolean;
		label: string; // what a screen reader says it does
		action?: { label: string; run: () => void } | null; // a small second thing to do ("Not this?")
	} = $props();

	function open() {
		if (busy) return;
		if (href) goto(href);
		else onopen();
	}
	function key(e: KeyboardEvent) {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			open();
		}
	}
</script>

<div class="card result" class:busy class:chosen class:compact role="button" tabindex="0" aria-label={label} onclick={open} onkeydown={key}>
	<div class="art" class:square>
		<Cover src={poster} name={name} width="100%" ratio={square ? '1' : '2 / 3'} radius="6px" />
		{#if rank}<span class="rank" aria-hidden="true">{rank}</span>{/if}
	</div>
	<div class="body">
		<div class="top">
			<!-- its name, year, rating and its page elsewhere, on one line (wrapping as it must) -->
			<div class="title">
				<strong class="name">{name}</strong>
				{#if year}<span class="year">{year}</span>{/if}
				{#if rating}<span class="star" title={tx.viewers_rating}>★ {rating.toFixed(1)}</span>{/if}
				{#if link}
					<!-- to read about it first (not the card's own click) -->
					<a class="away" href={link[0]} target="_blank" rel="noreferrer" title={tx.on(name, link[1])} onclick={(e) => e.stopPropagation()} onkeydown={(e) => e.stopPropagation()}>{link[1]}</a>
				{/if}
				{#if action}
					<button type="button" class="away fix" onclick={(e) => { e.stopPropagation(); action.run(); }} onkeydown={(e) => e.stopPropagation()}>{action.label}</button>
				{/if}
			</div>
			{#if status}<span class="status small {status.tone}">{status.label}</span>{/if}
		</div>
		{#if original && original !== name}<div class="sub">{original}</div>{/if}
		{#if detail}<div class="sub">{detail}</div>{/if}
		{#if stat}<div class="stat">{stat}</div>{/if}
		{#if overview}<p class="overview">{overview}</p>{/if}
	</div>
</div>

<style>
	.result {
		display: flex;
		gap: 0.9rem;
		align-items: flex-start;
		padding: 0.75rem;
		cursor: pointer;
		color: inherit;
		transition:
			border-color 0.12s,
			background-color 0.12s,
			box-shadow 0.12s;
	}
	.result:hover,
	.result:focus-visible,
	.result.chosen {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 9%, var(--surface));
		box-shadow: 0 0 0 1px var(--accent);
	}
	.result:focus-visible {
		outline: none;
	}
	.result.busy {
		cursor: progress;
	}
	.art {
		position: relative;
		flex: none;
		width: 76px;
	}
	.art.square {
		width: 84px;
	}
	.compact {
		padding: 0.5rem 0.75rem;
		align-items: flex-start; /* the cover at the top, as in every list */
	}
	.compact .art.square {
		width: 52px;
	}
	.rank {
		position: absolute;
		top: 4px;
		left: 4px;
		min-width: 1.4rem;
		padding: 0.05rem 0.35rem;
		border-radius: 6px;
		background: rgb(0 0 0 / 0.72);
		color: #fff;
		font-size: 0.75rem;
		font-weight: 700;
		text-align: center;
		font-variant-numeric: tabular-nums;
	}
	.body {
		flex: 1;
		min-width: 0;
		display: grid;
		gap: 0.2rem;
	}
	.top {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 0.6rem;
		min-width: 0;
	}
	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.2rem 0.5rem;
		min-width: 0;
	}
	.away {
		font-size: 0.85rem;
	}
	.name {
		font-size: 1rem;
		overflow-wrap: anywhere;
	}
	.year {
		color: var(--muted);
	}
	.star {
		font-size: 0.8rem;
		padding: 0 0.4rem;
		border-radius: 999px;
		background: var(--surface-2);
		color: var(--text);
		white-space: nowrap;
	}
	.sub {
		color: var(--muted);
		font-size: 0.85rem;
		overflow-wrap: anywhere;
	}
	.stat {
		font-size: 0.85rem;
		color: var(--text);
	}
	.overview {
		margin: 0.15rem 0 0;
		color: var(--muted);
		font-size: 0.85rem;
		line-height: 1.45;
		display: -webkit-box;
		-webkit-line-clamp: 3;
		line-clamp: 3;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	.away {
		color: var(--accent);
		text-decoration: none;
	}
	.away:hover,
	.away:focus-visible {
		text-decoration: underline;
	}
	button.away {
		background: none;
		border: 0;
		padding: 0;
		font-family: inherit;
		font-size: 0.85rem;
		color: var(--accent);
		cursor: pointer;
	}
	/* status, in the Library chip's colours */
	.status {
		flex: none;
		padding: 0.15rem 0.55rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--muted);
		white-space: nowrap;
	}
	.status.acquired {
		color: var(--ok);
		border-color: currentColor;
	}
	.status.missing {
		color: var(--warn);
		border-color: currentColor;
	}
	.status.downloading,
	.status.upcoming,
	.status.inplex {
		color: var(--accent);
		border-color: currentColor;
	}
	/* not identified, download only: a longer label, which wraps on a narrow phone */
	.status.other {
		white-space: normal;
		flex: 0 1 auto;
		min-width: 0;
	}
	/* phones: a smaller poster, the text a little tighter; the status under the name when
	   both don't fit */
	@media (max-width: 520px) {
		.result {
			gap: 0.7rem;
			padding: 0.65rem;
		}
		.art {
			width: 60px;
		}
		.art.square {
			width: 66px;
		}
		.top {
			flex-wrap: wrap;
			gap: 0.3rem 0.5rem;
		}
		.name {
			font-size: 0.95rem;
		}
		.overview {
			font-size: 0.82rem;
		}
	}
</style>
