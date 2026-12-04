<script lang="ts" module>
	// A card Fetchbox matched to the wrong title, or couldn't match: which title it is
	export type ChoosePick = {
		kind: 'movie' | 'series';
		key: string; // the card's (its releases' name)
		name: string; // as the releases write it
		search: string; // what to search for first
		matched: boolean; // it shows a title now ("None of these" undoes that)
	};
</script>

<script lang="ts">
	// "Not this? Choose the title": search, pick the title it is (or none). Fetchbox keeps
	// the choice for releases with that name; matching again doesn't change it.
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, post, type S } from './api.ts';
	import Cover from './Cover.svelte';

	let { pick, onclose, onchosen }: { pick: ChoosePick | null; onclose: () => void; onchosen: () => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let q = $state('');
	let results = $state<S['TitleSummary'][] | null>(null);
	let busy = $state(false);
	let error = $state('');

	$effect(() => {
		const p = pick;
		if (!p) return;
		q = p.search;
		results = null;
		error = '';
		if (dialog && !dialog.open) dialog.showModal();
		void find();
	});

	async function find(e?: SubmitEvent) {
		e?.preventDefault();
		const p = pick;
		if (!p || !q.trim()) return;
		busy = true;
		error = '';
		try {
			const r = await get<S['TitleSummary'][]>('/discovery/search', { q: q.trim(), kind: p.kind });
			if (pick === p) results = r;
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}

	async function choose(tmdb: number | null) {
		const p = pick;
		if (!p) return;
		busy = true;
		error = '';
		try {
			await post('/trending/match', { kind: p.kind, key: p.key, tmdb_id: tmdb });
			onchosen();
			dialog?.close();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}
</script>

<!-- Esc closes it from anywhere, its search box too (where Chrome would only clear the box) -->
<dialog
	bind:this={dialog}
	onclose={onclose}
	onkeydown={(e) => {
		if (e.key === 'Escape') {
			e.preventDefault();
			dialog?.close();
		}
	}}
	aria-labelledby="choose-title"
>
	{#if pick}
		<div class="stack">
			<div>
				<h2 id="choose-title">{tx.which_title_is(pick.name)}</h2>
				<p class="muted small">{tx.choose_remembered}</p>
			</div>
			<form class="row search" onsubmit={find}>
				<input type="search" bind:value={q} aria-label={tx.search} />
				<button disabled={busy || !q.trim()}>{tx.search}</button>
			</form>
			{#if error}<p class="notice error small">{error}</p>{/if}
			{#if results === null}
				<p class="muted small">{tx.loading}</p>
			{:else if !results.length}
				<p class="muted small">{tx.nothing_found_for(q)}</p>
			{:else}
				<ul class="choices">
					{#each results.slice(0, 8) as r (r.tmdb_id)}
						<li>
							<button type="button" class="choice" onclick={() => choose(r.tmdb_id)} disabled={busy}>
								<Cover src={r.poster_url} name={r.name} width="40px" radius="4px" />
								<span class="what">
									<strong>{r.name}</strong>
									<span class="small muted">{[r.year, r.original_name && r.original_name !== r.name ? r.original_name : ''].filter(Boolean).join(' · ')}</span>
								</span>
							</button>
						</li>
					{/each}
				</ul>
			{/if}
			<div class="row end">
				{#if pick.matched}
					<button type="button" onclick={() => choose(null)} disabled={busy}>{tx.none_of_these}</button>
				{/if}
				<button type="button" onclick={() => dialog?.close()} disabled={busy}>{tx.cancel}</button>
			</div>
		</div>
	{/if}
</dialog>

<style>
	h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
		overflow-wrap: anywhere;
	}
	p {
		margin: 0;
	}
	.search input {
		flex: 1;
		min-width: 0;
	}
	.choices {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.35rem;
	}
	.choice {
		display: flex;
		gap: 0.65rem;
		align-items: center;
		width: 100%;
		text-align: left;
		padding: 0.4rem 0.5rem;
	}
	.what {
		display: grid;
		gap: 0.1rem;
		min-width: 0;
	}
	.what strong {
		overflow-wrap: anywhere;
	}
	.end {
		justify-content: flex-end;
		flex-wrap: wrap;
	}
</style>
