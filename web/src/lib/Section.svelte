<script lang="ts">
	// A title page section that opens and closes: closed at first (the page stays short),
	// its heading and a line of what's in it showing; open or closed as you left it last
	// time (this browser remembers, per section, for every title).
	import type { Snippet } from 'svelte';

	let { id, title, summary = '', children }: { id: string; title: string; summary?: string; children: Snippet } = $props();

	const KEY = 'fetchbox-open-sections';
	function saved(): string[] {
		try {
			const v = JSON.parse(localStorage.getItem(KEY) ?? '[]');
			return Array.isArray(v) ? v : [];
		} catch {
			return [];
		}
	}
	let open = $state(false);
	$effect.pre(() => {
		open = saved().includes(id);
	});
	function toggled(e: Event) {
		open = (e.currentTarget as HTMLDetailsElement).open;
		try {
			const rest = saved().filter((x) => x !== id);
			localStorage.setItem(KEY, JSON.stringify(open ? [...rest, id] : rest));
		} catch {
			/* storage blocked: this page only */
		}
	}
</script>

<details class="section" {open} ontoggle={toggled} id="section-{id}">
	<summary>
		<h2><span class="chev" aria-hidden="true">▸</span>{title}</h2>
		{#if summary}<span class="muted small">{summary}</span>{/if}
	</summary>
	<div class="body">{@render children()}</div>
</details>

<style>
	.section {
		margin-top: 1.5rem;
		border-top: 1px solid var(--border);
	}
	summary {
		display: flex;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 0.3rem 0.75rem;
		padding: 0.75rem 0 0.25rem;
		cursor: pointer;
		list-style: none;
	}
	summary::-webkit-details-marker {
		display: none;
	}
	summary h2 {
		margin: 0;
		display: inline-flex;
		align-items: baseline;
		gap: 0.45rem;
	}
	.chev {
		display: inline-block;
		width: 0.8em;
		font-size: 0.8em;
		color: var(--muted);
		transition: transform 0.15s;
	}
	.section[open] .chev {
		transform: rotate(90deg);
	}
	summary:hover h2,
	summary:focus-visible h2 {
		color: var(--accent);
	}
	.body {
		padding-top: 0.5rem;
	}
	@media (prefers-reduced-motion: reduce) {
		.chev {
			transition: none;
		}
	}
</style>
