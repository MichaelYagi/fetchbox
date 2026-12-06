<script lang="ts" module>
	import type { S } from './api.ts';
	// A card Fetchbox matched to the wrong title, or couldn't match: which title it is
	export type ChoosePick = {
		kind: string; // movie, series, music, a plugin's kind
		key: string; // the card's (its releases' name)
		name: string; // as the releases write it
		search: string; // what to search for first
		matched: boolean; // it shows a title now ("None of these" undoes that)
		guesses?: S['TitleSummary'][]; // not identified: what it may be, closest first (movies, TV)
		// a plugin kind's card: the other plugin kinds it may be (a manga volume filed as a
		// book): searched there, a title chosen moves the card to that kind
		others?: { id: string; name: string }[];
		kindName?: string; // its own kind's name (beside `others`)
	};
	// a title to choose, whatever its kind: what's shown, and what choosing it sends
	type Option = { id: string; name: string; sub: string; cover: string | null; send: Record<string, unknown> };
</script>

<script lang="ts">
	// "Not this? Choose the title": search, pick the title it is (or none). Fetchbox keeps
	// the choice for releases with that name; matching again doesn't change it. Each kind
	// searches its own source: TMDB for movies and TV, albums for music, a plugin's kind
	// its plugin's search.
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, post } from './api.ts';
	import Cover from './Cover.svelte';

	let { pick, onclose, onchosen }: { pick: ChoosePick | null; onclose: () => void; onchosen: () => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let q = $state('');
	let results = $state<Option[] | null>(null);
	let busy = $state(false);
	let error = $state('');
	let where = $state(''); // the kind searched: its own, or another it may be
	const square = $derived(where === 'music');
	const elsewhere = $derived(pick?.others?.find((o) => o.id === where) ?? null);

	const ofSummary = (r: S['TitleSummary']): Option => ({
		id: `tmdb:${r.tmdb_id}`,
		name: r.name,
		sub: [r.year, r.original_name && r.original_name !== r.name ? r.original_name : ''].filter(Boolean).join(' · '),
		cover: r.poster_url ?? null,
		send: { tmdb_id: r.tmdb_id }
	});
	const guesses = $derived((pick?.guesses ?? []).map(ofSummary));

	$effect(() => {
		const p = pick;
		if (!p) return;
		q = p.search;
		where = p.kind;
		results = null;
		error = '';
		if (dialog && !dialog.open) dialog.showModal();
		if (!p.guesses?.length) void find(); // (its guesses first: search when asked)
	});

	async function search(kind: string, text: string): Promise<Option[]> {
		if (kind === 'movie' || kind === 'series') {
			return (await get<S['TitleSummary'][]>('/discovery/search', { q: text, kind })).map(ofSummary);
		}
		if (kind === 'music') {
			const f = await get<S['MusicFound']>('/music/find', { q: text });
			return f.albums.map((a, n) => ({
				id: `album:${n}:${a.title}|${a.artist}`,
				name: a.title,
				sub: [a.artist, a.kind].filter(Boolean).join(' · '),
				cover: a.cover ?? null,
				send: { album: { title: a.title, artist: a.artist } }
			}));
		}
		const hits = await get<S['HitOut'][]>(`/plugins/kinds/${kind}/search`, { q: text });
		return hits.map((h) => ({
			id: `hit:${h.ref}`,
			name: h.name,
			sub: [h.year, h.byline, ...(h.facts ?? [])].filter(Boolean).join(' · '),
			cover: h.poster_url ?? null,
			send: { hit: { ref: h.ref, name: h.name, year: h.year, overview: h.overview, poster_url: h.poster_url, byline: h.byline ?? '', facts: h.facts ?? [] } }
		}));
	}

	async function find(e?: SubmitEvent) {
		e?.preventDefault();
		const p = pick;
		if (!p || !q.trim()) return;
		busy = true;
		error = '';
		try {
			const r = await search(where, q.trim());
			if (pick === p) results = r;
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}

	async function choose(o: Option | null) {
		const p = pick;
		if (!p) return;
		busy = true;
		error = '';
		try {
			const move = o && where !== p.kind ? { to_kind: where } : {};
			await post('/trending/match', { kind: p.kind, key: p.key, ...(o?.send ?? {}), ...move });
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
			{#if pick.others?.length}
				<label class="where small">
					{tx.choose_search_in}
					<select bind:value={where} onchange={() => { results = null; void find(); }} disabled={busy}>
						<option value={pick.kind}>{pick.kindName ?? pick.kind}</option>
						{#each pick.others as o (o.id)}<option value={o.id}>{o.name}</option>{/each}
					</select>
				</label>
				{#if elsewhere}<p class="small muted">{tx.choose_moves(elsewhere.name)}</p>{/if}
			{/if}
			<form class="row search" onsubmit={find}>
				<input type="search" bind:value={q} aria-label={tx.search} />
				<button disabled={busy || !q.trim()}>{tx.search}</button>
			</form>
			{#if error}<p class="notice error small">{error}</p>{/if}
			{#if guesses.length}
				<div class="stack tight">
					<p class="small muted">{tx.possible_matches}</p>
					<ul class="choices">
						{#each guesses as r, n (r.id)}
							<li>{@render choice(r, n === 0)}</li>
						{/each}
					</ul>
				</div>
			{/if}
			{#if results === null && guesses.length}
				<!-- (searched when asked) -->
			{:else if results === null}
				<p class="muted small">{tx.loading}</p>
			{:else if !results.length}
				<p class="muted small">{tx.nothing_found_for(q)}</p>
			{:else}
				<ul class="choices">
					{#each results.slice(0, 8) as r (r.id)}
						<li>{@render choice(r, false)}</li>
					{/each}
				</ul>
			{/if}
			<div class="row end">
				{#if pick.matched || guesses.length}
					<!-- not it: shows no title, and its guess isn't offered again -->
					<button type="button" onclick={() => choose(null)} disabled={busy}>{tx.none_of_these}</button>
				{/if}
				<button type="button" onclick={() => dialog?.close()} disabled={busy}>{tx.cancel}</button>
			</div>
		</div>
	{/if}
</dialog>

{#snippet choice(r: Option, likely: boolean)}
	<button type="button" class="choice" onclick={() => choose(r)} disabled={busy}>
		<Cover src={r.cover} name={r.name} width="40px" ratio={square ? '1' : undefined} radius="4px" />
		<span class="what">
			<strong>{r.name}</strong>
			<span class="small muted">
				{#if likely}<span class="likely">{tx.likely}</span>{/if}
				{r.sub}
			</span>
		</span>
	</button>
{/snippet}

<style>
	h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
		overflow-wrap: anywhere;
	}
	p {
		margin: 0;
	}
	.where {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.where select {
		min-width: 0;
		max-width: 100%;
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
		align-items: flex-start; /* the cover at the top, as in every list */
		width: 100%;
		text-align: left;
		padding: 0.4rem 0.5rem;
	}
	.what {
		display: grid;
		gap: 0.1rem;
		flex: 1;
		min-width: 0;
	}
	.what strong {
		overflow-wrap: anywhere;
	}
	.end {
		justify-content: flex-end;
		flex-wrap: wrap;
	}
	.tight {
		gap: 0.35rem;
	}
	.likely {
		display: inline-block;
		margin-right: 0.35rem;
		color: var(--accent);
		border: 1px solid currentColor;
		border-radius: 999px;
		padding: 0.05rem 0.5rem;
	}
</style>
