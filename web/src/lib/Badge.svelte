<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { STATE_LABELS } from './api.ts';

	// ``monitored``: whether it's wanted (ticked). Missing means wanted and not here; not
	// ticked and not here is "Not wanted" (every kind of media alike)
	let { state, monitored }: { state: string; monitored?: boolean } = $props();
	const tone: Record<string, string> = {
		acquired: 'ok',
		downloading: 'info',
		grabbed: 'info',
		importing: 'info',
		searching: 'info',
		missing: 'warn'
	};
	const unwanted = $derived(state === 'missing' && monitored === false);
</script>

{#if unwanted}<span class="muted small not-wanted">{tx.not_monitored}</span>{:else}<span class="badge {tone[state] ?? ''}">{STATE_LABELS[state] ?? state}</span>{/if}
