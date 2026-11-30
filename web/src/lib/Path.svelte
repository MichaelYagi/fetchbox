<script lang="ts">
	// A path as the system Fetchbox runs on sees it (under WSL, the Linux path): only that.
	let { path }: { path: string | null | undefined } = $props();
	// long paths wrap after a folder's slash rather than mid-name (still mid-name if a
	// single name is too long for the line)
	const parts = $derived(path ? path.split(/(?<=[/\\])/) : []);
</script>

{#if path}<code>{#each parts as part, i (i)}{part}<wbr />{/each}</code>{/if}

<style>
	code {
		overflow-wrap: anywhere;
	}
</style>
