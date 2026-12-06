<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { goto } from '$app/navigation';
	import { ApiError, get, post, type S } from './api.ts';
	import Cover from './Cover.svelte';
	import Blurb from './Blurb.svelte';
	import Trending from './Trending.svelte';
	import ResultCard from './ResultCard.svelte';
	import { addInBackground } from './addInBackground.ts';
	import OtherDownload, { type OtherPick } from './OtherDownload.svelte';
	import ChooseTitle, { type ChoosePick } from './ChooseTitle.svelte';
	import { statusOf } from './PosterCard.svelte';
	import { loadTitles } from './libraryIndex.ts';
	import Slides, { type Slide } from './Slides.svelte';

	// Adding a title of a plugin's media kind (a comic series): the kind's own search, the
	// same clickable results and an Add dialog asking which of its items to want.
	let { kind }: { kind: S['MediaKindOut'] } = $props();

	type Hit = S['HitOut'];
	let q = $state('');
	let hits = $state<Hit[] | null>(null);
	let searched = $state('');
	let busy = $state(false);
	let error = $state('');
	let pending = $state<Hit | null>(null);
	// each added title's state, for its card (In library, Missing, Downloading, Not monitored)
	let titles = $state(new Map<string, S['TitleOut']>());
	$effect(() => {
		loadTitles().then((t) => (titles = t)).catch(() => {});
	});
	const status = (id: string) => {
		const t = titles.get(id);
		return t ? statusOf(t) : { label: tx.chip_in_library, tone: 'acquired' };
	};
	let monitor = $state<'all' | 'future' | 'none'>('all');
	let adding = $state(false);
	let dialog = $state<HTMLDialogElement | null>(null);
	let seq = 0;
	const item = $derived(kind.levels[kind.levels.length - 1] ?? 'item');

	$effect(() => {
		void kind.id;
		findSeq++;
		found = null;
		hits = null;
		searched = '';
		error = '';
	});
	$effect(() => {
		if (pending && dialog && !dialog.open) dialog.showModal();
	});
	// the box emptied: back to Trending (a search still on its way is dropped)
	$effect(() => {
		if (q.trim()) return;
		seq++;
		hits = null;
		searched = '';
		busy = false;
	});

	async function search(e?: SubmitEvent) {
		e?.preventDefault();
		const text = q.trim();
		if (!text) return;
		const mine = ++seq;
		busy = true;
		error = '';
		findSeq++;
		found = null;
		finding = false;
		findError = '';
		try {
			const got = await get<Hit[]>(`/plugins/kinds/${kind.id}/search`, { q: text });
			if (mine !== seq) return;
			hits = got;
			searched = text;
		} catch (err) {
			if (mine === seq) error = err instanceof ApiError ? err.message : String(err);
		} finally {
			if (mine === seq) busy = false;
		}
	}

	// Not found, or not the one: the indexers searched for the words, as for every kind
	let found = $state<S['FoundOut'] | null>(null);
	let finding = $state(false);
	let findError = $state('');
	let otherPick = $state<OtherPick | null>(null);
	let choosing = $state<ChoosePick | null>(null); // "Not this?" on an indexer result
	let findSeq = 0;
	async function findIndexers(text: string) {
		const mine = ++findSeq;
		finding = true;
		findError = '';
		found = null;
		try {
			const r = await get<S['FoundOut']>('/releases/find', { q: text, kind: kind.id });
			if (mine === findSeq) found = r;
		} catch (err) {
			if (mine === findSeq) findError = err instanceof ApiError ? err.message : String(err);
		} finally {
			if (mine === findSeq) finding = false;
		}
	}
	const people = (i: S['FoundItem']) =>
		[i.downloading ? tx.n_downloading(i.downloading) : i.sharing ? tx.n_sharing(i.sharing) : '', [...new Set(i.qualities.map((t) => t.split('-').pop()))].slice(0, 2).join(' · ')]
			.filter(Boolean)
			.join(' · ');

	async function add(e: SubmitEvent) {
		e.preventDefault();
		if (!pending) return;
		adding = true;
		error = '';
		try {
			const name = `${pending.name}${pending.year ? ` (${pending.year})` : ''}`;
			const done = await addInBackground(`/plugins/kinds/${kind.id}/titles`, { ref: pending.ref, monitor }, name, () => !!dialog?.open);
			if ('failed' in done) {
				error = done.failed || tx.couldnt_add(name);
				return;
			}
			if ('titleId' in done) {
				dialog?.close();
				goto(`/title/${done.titleId}`);
			}
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			adding = false;
		}
	}

	// Its pictures large, as slides: its cover, then its other covers (a comic's newest
	// issues', a book's editions'), asked for once its dialog is open; never waited for
	let viewing = $state<number | null>(null);
	let more = $state<S['SlideOut'][]>([]);
	$effect(() => {
		const p = pending;
		more = [];
		viewing = null;
		if (!p) return;
		get<S['SlideOut'][]>(`/plugins/kinds/${kind.id}/pictures`, { ref: p.ref })
			.then((got) => pending === p && (more = got))
			.catch(() => {});
	});
	const slides = $derived.by((): Slide[] => {
		if (!pending) return [];
		const out: Slide[] = [];
		for (const [url, alt] of [[pending.poster_url, pending.name], ...more.map((m) => [m.url, [pending?.name, m.label].filter(Boolean).join(' ')])]) {
			if (url && !out.some((o) => o.url === url)) out.push({ url, alt: alt ?? '' });
		}
		return out.slice(0, 20);
	});

	function closed() {
		pending = null;
		setTimeout(() => {
			const el = document.activeElement;
			if (el instanceof HTMLElement && el.classList.contains('pick')) el.blur();
		}, 0);
	}
</script>

<form class="card stack" onsubmit={search}>
	<div class="row">
		<input class="grow" bind:value={q} placeholder={tx.search_by_name(kind.name)} aria-label={tx.search} />
		<button class="primary" disabled={!q.trim()}>{busy ? tx.searching_ellipsis : tx.search}</button>
	</div>
	{#if error && !pending}<p class="notice error small">{error}</p>{/if}
</form>

{#if hits === null}
	<!-- before a search: what's downloaded most of this kind (its plugin's indexer
	     categories); a card opens the same dialog -->
	<Trending
		kind={kind.id}
		plural={tx.kind_titles(kind.name.toLowerCase())}
		statusOf={(id) => status(id)}
		onpick={(i) => {
			if (i.hit) pending = i.hit;
		}}
		ondownload={(p) => (otherPick = p)}
		onsearch={(text) => {
			q = text;
			search();
		}}
	/>
{/if}

{#if hits !== null}
	{#if hits.length === 0}
		<p class="empty">{tx.nothing_found_for(searched)}</p>
		{#if !found && !finding}
			<p class="find"><button type="button" onclick={() => findIndexers(searched)}>{tx.search_the_indexers_for(searched)}</button></p>
		{/if}
	{:else}
		<!-- the same cards as every kind's: its cover, name and year, who made it and facts,
		     what it's about -->
		<div class="results">
			{#each hits as h (h.ref)}
				<ResultCard
					poster={h.poster_url}
					name={h.name}
					year={h.year}
					detail={[h.byline, ...(h.facts ?? [])].filter(Boolean).join(' · ') || null}
					status={h.title_id ? status(h.title_id) : null}
					overview={h.overview}
					href={h.title_id ? `/title/${h.title_id}` : null}
					chosen={pending?.ref === h.ref}
					onopen={() => (pending = h)}
					label={h.title_id ? tx.card_open_title(h.name, status(h.title_id).label.replace('✓ ', '')) : tx.add(h.name)}
				/>
			{/each}
		</div>
		{#if !found && !finding}
			<p class="find small muted">{tx.not_what_youre_looking_for} <button type="button" class="link small" onclick={() => findIndexers(searched)}>{tx.search_the_indexers}</button></p>
		{/if}
	{/if}
{/if}

<!-- what the indexers have for it, as every kind's: one Fetchbox recognises is added as
     usual, one it doesn't can be downloaded as it is -->
{#if finding || found || findError}
	<section class="found" aria-labelledby="plugin-found-title">
		<h2 class="group" id="plugin-found-title">{tx.from_your_indexers}</h2>
		{#if finding}
			<p class="muted small">{tx.searching_the_indexers}</p>
		{:else if findError}
			<p class="notice error small">{findError}</p>
		{:else if found}
			{#if found.failures.length}
				<p class="muted small">{tx.indexers_didnt_answer(found.failures.map((f) => f.indexer).join(', '))}</p>
			{/if}
			{#if !found.items.length}
				<p class="empty">{tx.nothing_on_your_indexers_for(searched)}</p>
			{:else}
				<div class="results">
					{#each found.items as i (i.key)}
						{@const h = i.hit}
						{@const mine = i.title_id ?? h?.title_id}
						<ResultCard
							poster={h?.poster_url ?? i.poster_url}
							name={h?.name ?? i.name}
							year={h?.year ?? i.year}
							detail={i.detail}
							status={mine ? status(mine) : h ? null : { label: tx.not_identified_download_only, tone: 'other' }}
							stat={people(i)}
							overview={h?.overview ?? ''}
							href={mine ? `/title/${mine}` : null}
							onopen={() => (h ? (pending = { ...h, byline: h.byline ?? '', facts: h.facts ?? [] }) : (otherPick = { name: i.name, load: async () => ({ folder: found?.folder ?? null, releases: i.offered }) }))}
							action={{ label: h ? tx.not_this : tx.choose_the_title, run: () => (choosing = { kind: kind.id, key: i.key, name: h ? i.search : i.name, search: i.search, matched: !!h }) }}
							label={mine ? tx.card_open_title(h?.name ?? i.name, status(mine).label.replace('✓ ', '')) : h ? tx.add(h.name) : tx.card_download(i.name)}
						/>
					{/each}
				</div>
			{/if}
		{/if}
	</section>
{/if}
<OtherDownload pick={otherPick} onclose={() => (otherPick = null)} />
<ChooseTitle pick={choosing} onclose={() => (choosing = null)} onchosen={() => findIndexers(searched)} />

<dialog bind:this={dialog} onclose={closed} oncancel={(e) => { e.preventDefault(); dialog?.close(); }} aria-labelledby="plugin-add-title">
	{#if pending}
		<form class="stack" onsubmit={add}>
			<!-- its cover beside what it is, its description under its name (as every kind's) -->
			<div class="head">
				<button type="button" class="head-cover enlarge" onclick={() => (viewing = 0)} disabled={!slides.length} aria-label={tx.show_picture_larger}><Cover src={pending.poster_url} name={pending.name} width="56px" radius="6px" eager /></button>
				<div class="head-text">
					<h2 id="plugin-add-title">{tx.add_2(pending.name, pending.year ? ` (${pending.year})` : '')}</h2>
					{#if pending.byline || pending.facts?.length}<p class="small">{[pending.byline, ...(pending.facts ?? [])].filter(Boolean).join(' · ')}</p>{/if}
					{#if pending.overview}<Blurb text={pending.overview} small />{/if}
					<p class="muted small">{tx.nothing_is_added_or_downloaded_until(kind.name)}</p>
				</div>
			</div>
			<label class="field">
				{tx.download}
				<select bind:value={monitor}>
					<option value="all">{tx.every(item)}</option>
					<option value="future">{tx.only_new_s(item)}</option>
					<option value="none">{tx.nothing_yet_choose_later}</option>
				</select>
			</label>
			{#if error}<p class="notice error small">{error}</p>{/if}
			<div class="row end">
				<button type="button" onclick={() => dialog?.close()}>{adding ? tx.close : tx.cancel}</button>
				<button class="primary" disabled={adding}>{adding ? tx.adding_ellipsis : tx.add_plain}</button>
			</div>
		</form>
	{/if}
</dialog>

<Slides {slides} bind:at={viewing} />

<style>
	.enlarge {
		padding: 0;
		border: 0;
		background: none;
		cursor: zoom-in;
		border-radius: 6px;
		align-self: start;
	}
	.enlarge:disabled {
		cursor: default;
		opacity: 1;
	}
	/* the cover beside what it is and what it's about; phones: beside its name only */
	.head {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		column-gap: 1rem;
		align-items: start;
	}
	.head-cover {
		grid-column: 1;
		grid-row: 1 / span 4;
	}
	.head-text {
		display: contents;
	}
	.head-text > :global(*) {
		grid-column: 2;
		margin: 0 0 0.3rem;
	}
	.head h2 {
		font-size: 1.15rem;
	}
	@media (max-width: 480px) {
		.head-cover {
			grid-row: 1;
		}
		.head-text > :global(:not(h2)) {
			grid-column: 1 / -1;
		}
		.head h2 {
			align-self: center;
		}
	}
	.results {
		display: grid;
		gap: 0.75rem;
		margin-top: 1rem;
	}
	.find {
		margin: 1rem 0 0;
	}
	h2.group {
		margin: 1.4rem 0 -0.4rem;
		font-size: 0.95rem;
		color: var(--muted);
	}
	.field {
		display: grid;
		gap: 0.3rem;
	}
	.end {
		justify-content: flex-end;
	}
</style>
