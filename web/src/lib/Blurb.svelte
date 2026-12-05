<script lang="ts">
	// A description: its first few lines, More for the rest (only when there is more), and
	// where it's from when that needs saying (Wikipedia's licence asks for the link).
	// Never a box of its own that scrolls.
	import { tx } from '#lib/i18n/index.svelte.ts';

	let { text, url = null, lines = 3, small = false }: { text: string; url?: string | null; lines?: number; small?: boolean } = $props();

	let el = $state<HTMLParagraphElement | null>(null);
	let open = $state(false);
	let more = $state(false); // cut off: More is offered
	$effect(() => {
		void text;
		void lines;
		const p = el;
		if (!p || open) return;
		const measure = () => (more = p.scrollHeight > p.clientHeight + 1);
		measure();
		const ro = new ResizeObserver(measure);
		ro.observe(p);
		return () => ro.disconnect();
	});
</script>

<div class="blurb" class:small>
	<p bind:this={el} class:clamped={!open} style:--lines={lines}>{text}</p>
	{#if more || open || url}
		<span class="links small">
			{#if more || open}<button type="button" class="more small" onclick={() => (open = !open)} aria-expanded={open}>{open ? tx.read_less : tx.read_more}</button>{/if}
			{#if url}<a href={url} target="_blank" rel="noreferrer">{tx.from_wikipedia}</a>{/if}
		</span>
	{/if}
</div>

<style>
	.blurb {
		display: grid;
		gap: 0.15rem;
		min-width: 0;
		max-width: 60ch;
	}
	p {
		margin: 0;
		line-height: 1.5;
		overflow-wrap: anywhere;
	}
	.small p {
		font-size: 0.85rem;
	}
	.clamped {
		display: -webkit-box;
		-webkit-line-clamp: var(--lines);
		line-clamp: var(--lines);
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	/* More / Less: a word, not a box */
	.more {
		background: none;
		border: 0;
		padding: 0;
		color: var(--muted);
		font: inherit;
		cursor: pointer;
	}
	.more:hover:not(:disabled) {
		background: none;
		color: var(--text);
		text-decoration: underline;
	}
	.links {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.25rem 1rem;
	}
</style>
