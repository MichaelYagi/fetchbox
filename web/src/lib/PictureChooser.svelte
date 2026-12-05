<script lang="ts">
	// "Change picture": the title's picture, chosen from its sources' others (TMDB's posters;
	// an artist's photos and album covers) or from an image link; Automatic: its sources' own.
	// Kept when its details are refreshed.
	import { untrack } from 'svelte';
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, put } from './api.ts';
	import type { S } from './api.ts';
	import Cover from './Cover.svelte';

	let {
		title,
		onclose,
		onchanged
	}: { title: { id: string; name: string; kind: string } | null; onclose: () => void; onchanged: (t: S['TitleOut']) => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let pics = $state<S['PicturesOut'] | null>(null);
	let link = $state('');
	let busy = $state(false);
	let error = $state('');
	const square = $derived(title?.kind === 'music');

	// opened for a title (not again when the page's copy of it reloads, or once chosen)
	const forId = $derived(title?.id ?? null);
	$effect(() => {
		const id = forId;
		if (!id) return;
		const t = untrack(() => title);
		if (!t) return;
		pics = null;
		link = '';
		error = '';
		if (dialog && !dialog.open) {
			dialog.showModal();
			dialog.focus(); // (not the link box: a phone's keyboard would cover the pictures)
		}
		get<S['PicturesOut']>(`/titles/${id}/pictures`)
			.then((p) => {
				if (forId === id) pics = p;
			})
			.catch((err) => {
				if (forId === id) error = err instanceof ApiError ? err.message : String(err);
			});
	});

	async function choose(url: string | null) {
		const t = title;
		if (!t) return;
		busy = true;
		error = '';
		try {
			onchanged(await put<S['TitleOut']>(`/titles/${t.id}/picture`, { url }));
			dialog?.close();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}

	function useLink(e: SubmitEvent) {
		e.preventDefault();
		if (link.trim()) void choose(link.trim());
	}
</script>

<!-- Esc closes it from anywhere, its link box too (where Chrome would only clear the box) -->
<dialog
	bind:this={dialog}
	onclose={onclose}
	onkeydown={(e) => {
		if (e.key === 'Escape') {
			e.preventDefault();
			dialog?.close();
		}
	}}
	aria-labelledby="picture-title"
	tabindex="-1"
>
	{#if title}
		<div class="stack">
			<div>
				<h2 id="picture-title">{tx.picture_for(title.name)}</h2>
				<p class="muted small">{tx.picture_hint}</p>
			</div>
			{#if error}<p class="notice error small">{error}</p>{/if}
			{#if !pics && !error}
				<p class="muted small">{tx.loading}</p>
			{:else if pics}
				<ul class="pics" class:square>
					<!-- its sources' own picture first: what Automatic shows -->
					<li>
						<button type="button" class="pic" class:current={!pics.chosen} onclick={() => choose(null)} disabled={busy} aria-pressed={!pics.chosen}>
							<span class="art"><Cover src={pics.automatic} name={title.name} fill radius="0" /></span>
							<span class="label small">{tx.picture_automatic}</span>
						</button>
					</li>
					{#each pics.options.filter((o) => o.url !== pics?.automatic) as o (o.url)}
						{@const on = pics.chosen && o.url === pics.current}
						<li>
							<button type="button" class="pic" class:current={on} onclick={() => choose(o.url)} disabled={busy} aria-pressed={on} title={o.label}>
								<span class="art"><Cover src={o.url} name={o.label} fill radius="0" /></span>
								<span class="label small">{o.label}</span>
							</button>
						</li>
					{/each}
					{#if pics.chosen && pics.current && !pics.options.some((o) => o.url === pics?.current)}
						<!-- one from a link: shown as chosen -->
						<li>
							<button type="button" class="pic current" disabled aria-pressed="true">
								<span class="art"><Cover src={pics.current} name={title.name} fill radius="0" /></span>
								<span class="label small">{tx.picture_current}</span>
							</button>
						</li>
					{/if}
				</ul>
				{#if !pics.options.some((o) => o.url !== pics?.automatic)}<p class="muted small">{tx.picture_none}</p>{/if}
			{/if}
			<form class="stack tight" onsubmit={useLink}>
				<label class="small muted" for="picture-link">{tx.picture_link}</label>
				<div class="row link">
					<input id="picture-link" type="url" inputmode="url" placeholder="https://…" bind:value={link} />
					<button disabled={busy || !/^https?:\/\/\S+$/.test(link.trim())}>{tx.picture_use}</button>
				</div>
			</form>
			<div class="row end">
				<button type="button" onclick={() => dialog?.close()} disabled={busy}>{tx.cancel}</button>
			</div>
		</div>
	{/if}
</dialog>

<style>
	dialog:focus {
		outline: none;
	}
	h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
		overflow-wrap: anywhere;
	}
	p {
		margin: 0;
	}
	.pics {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
		gap: 0.6rem;
		max-height: min(52dvh, 30rem);
		overflow-y: auto;
		padding: 3px; /* (the chosen one's outline isn't cut off) */
	}
	.pic {
		display: grid;
		gap: 0.3rem;
		width: 100%;
		padding: 0;
		border: 0;
		background: none;
		color: var(--text);
		text-align: left;
	}
	.pic:hover:not(:disabled) {
		background: none;
	}
	.art {
		position: relative;
		display: block;
		aspect-ratio: 2 / 3;
		border-radius: 6px;
		overflow: hidden;
		background: var(--surface-2);
		border: 1px solid var(--border);
	}
	.square .art {
		aspect-ratio: 1;
	}
	.pic:hover:not(:disabled) .art,
	.pic:focus-visible .art {
		outline: 2px solid var(--muted);
		outline-offset: 2px;
	}
	.pic.current .art {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.label {
		color: var(--muted);
		overflow: hidden;
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow-wrap: anywhere;
	}
	.pic.current .label {
		color: var(--accent);
		font-weight: 600;
	}
	.link input {
		flex: 1;
		min-width: 0;
	}
	.tight {
		gap: 0.35rem;
	}
	.end {
		justify-content: flex-end;
	}
</style>
