<script lang="ts">
	// Discover: a requester's Add page. The same search, Trending and cards; "Request"
	// instead of "Add", and the same choices (quality, which episodes or albums, when to
	// start searching), plus how long to keep it and a note for the admin.
	import { ApiError, get, post, type S } from '#lib/api.ts';
	import Cover from '#lib/Cover.svelte';
	import ResultCard from '#lib/ResultCard.svelte';
	import Trending from '#lib/Trending.svelte';
	import { session } from '#lib/session.svelte.ts';

	type Kind = 'movie' | 'series' | 'music';
	const KINDS: [Kind, string, string][] = [
		['movie', 'Movies', 'movies'],
		['series', 'TV', 'shows'],
		['music', 'Music', 'artists']
	];
	const MODES: [string, string][] = [
		['all', 'All episodes'],
		['future', 'Only new episodes'],
		['first_season', 'First season'],
		['latest_season', 'Latest season']
	];
	const AVAIL: [string, string][] = [
		['released', 'Once released (digital or disc)'],
		['in_cinemas', 'Once in cinemas'],
		['announced', 'Right away']
	];
	const ARTIST_MODES: [string, string][] = [
		['all', 'All their albums'],
		['future', 'Only new albums'],
		['latest', 'The latest album, and new ones']
	];

	let opts = $state<S['DiscoverOptions'] | null>(null);
	let kind = $state<Kind>('movie');
	let q = $state('');
	let results = $state<S['TitleSummary'][] | null>(null);
	let artists = $state<S['ArtistHit'][] | null>(null);
	let busy = $state(false);
	let error = $state('');
	let toast = $state('');
	// what's here already (by "movie:438631"), what the media server has, what I've asked for
	let facts = $state(new Map<string, S['LibraryFact']>());
	let byId = $state(new Map<string, S['LibraryFact']>());
	let server = $state<{ app: string; ids: Set<number> }>({ app: '', ids: new Set() });
	let mine = $state<S['RequestOut'][]>([]);

	$effect(() => {
		get<S['DiscoverOptions']>('/requests/options').then((o) => {
			opts = o;
			if (!o.kinds.includes(kind)) kind = (o.kinds[0] as Kind) ?? 'movie';
		});
		loadMine();
	});
	function loadMine() {
		get<S['RequestOut'][]>('/requests/mine')
			.then((r) => (mine = r))
			.catch(() => {});
	}
	$effect(() => {
		const k = kind;
		get<S['LibraryFact'][]>('/requests/library', { kind: k }).then((all) => {
			if (k !== kind) return;
			facts = new Map(all.map((f) => [k === 'music' ? `music:${f.mbid}` : `${k}:${f.tmdb_id}`, f]));
			byId = new Map(all.map((f) => [f.title_id, f]));
		});
		if (k === 'music') server = { app: server.app, ids: new Set() };
		else
			get<S['ServerHasOut']>('/requests/have', { kind: k })
				.then((h) => k === kind && (server = { app: h.app, ids: new Set(h.tmdb_ids) }))
				.catch(() => {});
	});

	const open = (r: S['RequestOut']) => ['pending', 'approved'].includes(r.state);
	const asked = (k: string, id: number | string | null | undefined) =>
		mine.find((r) => open(r) && r.kind === k && (k === 'music' ? r.mbid === id : r.tmdb_id === id));
	// what a card says, in the words used everywhere (In library, Downloading, In Plex…)
	function cardState(k: Kind, id: number | string | null | undefined): { label: string; tone: string } | null {
		const r = asked(k, id);
		if (r?.state === 'pending') return { label: 'Requested', tone: 'upcoming' };
		const f = facts.get(`${k}:${id}`);
		if (f) return f.state;
		if (k !== 'music' && typeof id === 'number' && server.ids.has(id)) return { label: `In ${server.app}`, tone: 'inplex' };
		return null;
	}
	const here = (s: { tone: string } | null) => !!s && (s.tone === 'acquired' || s.tone === 'inplex');

	// ---- searching (as Add) -------------------------------------------------------------
	let seq = 0;
	let timer: ReturnType<typeof setTimeout> | undefined;
	async function run(query: string, k: Kind) {
		const n = ++seq;
		busy = true;
		error = '';
		try {
			if (k === 'music') {
				const a = await get<S['ArtistHit'][]>('/requests/music-search', { q: query });
				if (n === seq) artists = a;
			} else {
				const r = await get<S['TitleSummary'][]>('/discovery/search', { q: query, kind: k });
				if (n === seq) results = r;
			}
		} catch (e) {
			if (n === seq) error = e instanceof ApiError ? e.message : String(e);
		} finally {
			if (n === seq) busy = false;
		}
	}
	$effect(() => {
		const query = q.trim();
		const k = kind;
		clearTimeout(timer);
		if (!query) {
			seq++;
			results = artists = null;
			busy = false;
			return;
		}
		if (k === 'music' || query.length < 2) return;
		timer = setTimeout(() => run(query, k), 250);
		return () => clearTimeout(timer);
	});
	function submit(e: SubmitEvent) {
		e.preventDefault();
		if (q.trim()) run(q.trim(), kind);
	}

	// ---- requesting -------------------------------------------------------------------------
	type Pending = { kind: Kind; tmdb_id?: number; mbid?: string; name: string; year?: number | null; poster?: string | null; overview?: string; link?: string };
	let pending = $state<Pending | null>(null);
	let dialog = $state<HTMLDialogElement | null>(null);
	let profile = $state('');
	let mode = $state('all');
	let avail = $state('released');
	let artistMode = $state('all');
	let keep = $state<'watched' | 'days' | 'forever'>('watched');
	let days = $state(30);
	let note = $state('');
	let sending = $state(false);
	let dialogError = $state('');
	const profilesFor = (k: Kind) => (opts?.profiles ?? []).filter((p) => (k === 'music' ? p.media === 'music' : p.media !== 'music'));
	const keepValue = $derived(keep === 'days' ? `days:${days}` : keep);

	function ask(p: Pending) {
		const st = cardState(p.kind, p.kind === 'music' ? p.mbid : p.tmdb_id);
		if (here(st)) {
			toast = `${p.name} is already ${st!.tone === 'inplex' ? `in ${server.app}` : 'in the library'}: enjoy!`;
			return;
		}
		const r = asked(p.kind, p.kind === 'music' ? p.mbid : p.tmdb_id);
		if (r) {
			toast = `You've already requested ${p.name}: see My requests`;
			return;
		}
		profile = opts?.default_profiles[p.kind] ?? profilesFor(p.kind)[0]?.id ?? '';
		mode = opts?.series_mode && MODES.some((m) => m[0] === opts!.series_mode) ? opts.series_mode : 'all';
		avail = opts?.minimum_availability ?? 'released';
		artistMode = 'all';
		keep = 'watched';
		days = opts?.keep_days[0] ?? 30;
		note = '';
		dialogError = '';
		pending = p;
	}
	$effect(() => {
		if (pending && dialog && !dialog.open) dialog.showModal();
	});
	function close() {
		dialog?.close();
		pending = null;
	}
	async function send(e: SubmitEvent) {
		e.preventDefault();
		if (!pending) return;
		const p = pending;
		sending = true;
		dialogError = '';
		try {
			const r = await post<S['RequestOut']>('/requests', {
				kind: p.kind,
				tmdb_id: p.tmdb_id ?? null,
				mbid: p.mbid ?? null,
				name: p.name,
				year: p.year ?? null,
				poster_url: p.poster ?? null,
				overview: p.overview ?? null,
				options: {
					profile_id: profile || null,
					...(p.kind === 'series' ? { monitor_mode: mode } : p.kind === 'movie' ? { minimum_availability: avail } : { artist_mode: artistMode })
				},
				note: note.trim() || null,
				keep,
				keep_days: keep === 'days' ? days : null
			});
			close();
			toast =
				r.state === 'approved'
					? `${p.name} is on its way: you'll hear when it's ready`
					: `Requested ${p.name}: you'll hear when it's approved`;
			loadMine();
		} catch (err) {
			dialogError = err instanceof ApiError ? err.message : String(err);
		} finally {
			sending = false;
		}
	}
	$effect(() => {
		if (!toast) return;
		const t = setTimeout(() => (toast = ''), 6000);
		return () => clearTimeout(t);
	});
	const noun = $derived(KINDS.find((k) => k[0] === kind)?.[2] ?? 'titles');
	const tmdbLink = (k: string, id: number) => `https://www.themoviedb.org/${k === 'movie' ? 'movie' : 'tv'}/${id}`;
</script>

<main>
	<h1>Discover</h1>
	<p class="muted intro">
		Hi {session.me?.name}. Find something to watch or listen to and request it{opts?.auto_approve ? '' : ': the admin approves it'}; you'll hear here when it's ready{opts?.server_app ? ` in ${opts.server_app}` : ''}.
	</p>

	<div class="kinds" role="tablist" aria-label="What to look for">
		{#each KINDS.filter((k) => !opts || opts.kinds.includes(k[0])) as [k, label] (k)}
			<button role="tab" aria-selected={kind === k} class:on={kind === k} onclick={() => ((kind = k), (results = artists = null))}>{label}</button>
		{/each}
	</div>

	<form class="search" onsubmit={submit} role="search">
		<input type="search" bind:value={q} placeholder={kind === 'music' ? 'Search for an artist…' : `Search for ${noun}…`} aria-label="Search" />
		<button class="primary" disabled={busy || !q.trim()}>{busy ? 'Searching…' : 'Search'}</button>
	</form>
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if results && kind !== 'music'}
		<div class="results">
			{#if results.length === 0}<p class="muted">Nothing found for “{q}”.</p>{/if}
			{#each results as r (r.tmdb_id)}
				{@const st = cardState(kind, r.tmdb_id)}
				<ResultCard
					poster={r.poster_url}
					name={r.name}
					year={r.year}
					rating={r.rating}
					original={r.original_name}
					status={st}
					overview={r.overview}
					link={[tmdbLink(r.kind, r.tmdb_id), 'TMDB']}
					onopen={() => ask({ kind, tmdb_id: r.tmdb_id, name: r.name, year: r.year, poster: r.poster_url, overview: r.overview, link: tmdbLink(r.kind, r.tmdb_id) })}
					label={here(st) ? `${r.name}: ${st!.label.replace('✓ ', '')}` : `Request ${r.name}`}
				/>
			{/each}
		</div>
	{:else if artists && kind === 'music'}
		<div class="results">
			{#if artists.length === 0}<p class="muted">Nothing found for “{q}”.</p>{/if}
			{#each artists as a (a.mbid)}
				{@const st = cardState('music', a.mbid)}
				<ResultCard
					name={a.name}
					square
					status={st}
					detail={[a.type, a.country, a.begin_year, a.disambiguation].filter(Boolean).join(' · ')}
					link={[`https://musicbrainz.org/artist/${a.mbid}`, 'MusicBrainz']}
					onopen={() => ask({ kind: 'music', mbid: a.mbid, name: a.name, year: a.begin_year, link: `https://musicbrainz.org/artist/${a.mbid}` })}
					label={`Request ${a.name}`}
				/>
			{/each}
		</div>
	{:else if !q.trim()}
		<Trending
			{kind}
			plural={noun}
			requesting
			statusOf={(id) => {
				const f = byId.get(id);
				const r = f && asked(kind, kind === 'music' ? f.mbid : f.tmdb_id);
				return r?.state === 'pending' ? { label: 'Requested', tone: 'upcoming' } : (f?.state ?? null);
			}}
			serverApp={server.app}
			inServer={(id) => server.ids.has(id)}
			onpick={(i) => {
				if (i.artist) ask({ kind: 'music', mbid: i.artist.mbid, name: i.artist.name });
				else if (i.summary)
					ask({ kind, tmdb_id: i.summary.tmdb_id, name: i.summary.name, year: i.summary.year, poster: i.summary.poster_url, overview: i.summary.overview });
			}}
			onsearch={(text) => {
				q = text;
				run(text, kind);
			}}
		/>
	{/if}
</main>

{#if toast}<div class="toast" role="status">{toast}</div>{/if}

<dialog bind:this={dialog} onclose={() => (pending = null)} aria-label="Request">
	{#if pending}
		<form class="stack" onsubmit={send}>
			<div class="head">
				<Cover src={pending.poster} name={pending.name} width="84px" radius="6px" ratio={pending.kind === 'music' ? '1' : '2 / 3'} />
				<div class="what">
					<h2>Request {pending.name}{pending.year ? ` (${pending.year})` : ''}</h2>
					{#if pending.overview}<p class="small muted about">{pending.overview}</p>{/if}
					{#if pending.link}<a class="small" href={pending.link} target="_blank" rel="noreferrer">{pending.kind === 'music' ? 'MusicBrainz' : 'TMDB'}</a>{/if}
				</div>
			</div>
			{#if profilesFor(pending.kind).length > 1}
				<label>Quality
					<select bind:value={profile}>
						{#each profilesFor(pending.kind) as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
					</select>
				</label>
			{/if}
			{#if pending.kind === 'series'}
				<label>Episodes
					<select bind:value={mode}>{#each MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}</select>
				</label>
			{:else if pending.kind === 'movie'}
				<label>Start searching
					<select bind:value={avail}>{#each AVAIL as [v, l] (v)}<option value={v}>{l}</option>{/each}</select>
				</label>
			{:else}
				<label>Albums
					<select bind:value={artistMode}>{#each ARTIST_MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}</select>
				</label>
			{/if}
			<label>Keep it
				<select value={keepValue} onchange={(e) => {
					const v = e.currentTarget.value;
					if (v.startsWith('days:')) ((keep = 'days'), (days = Number(v.slice(5))));
					else keep = v as 'watched' | 'forever';
				}}>
					<option value="watched">Until I've watched it</option>
					{#each opts?.keep_days ?? [30, 90] as d (d)}<option value="days:{d}">For {d} days</option>{/each}
					{#if opts?.keep_forever}<option value="forever">Keep it for good</option>{/if}
				</select>
			</label>
			<p class="small muted hint">
				{keep === 'watched'
					? 'Removed a week after you finish it (or after 90 days if you never do). You can ask to keep it longer.'
					: keep === 'days'
						? `Removed ${days} days after it's ready. You can ask to keep it longer.`
						: 'Kept for good.'}
			</p>
			<label>Note for the admin <span class="muted">(optional)</span>
				<input bind:value={note} maxlength="1000" placeholder="For movie night on Friday" />
			</label>
			{#if dialogError}<p class="notice error">{dialogError}</p>{/if}
			<div class="row end">
				<button type="button" onclick={close}>Cancel</button>
				<button class="primary" disabled={sending}>{sending ? 'Requesting…' : 'Request'}</button>
			</div>
		</form>
	{/if}
</dialog>

<style>
	.intro {
		margin-top: -0.25rem;
	}
	.kinds {
		display: inline-flex;
		gap: 0.25rem;
		padding: 0.2rem;
		border: 1px solid var(--border);
		border-radius: 999px;
		margin: 0.5rem 0 1rem;
	}
	.kinds button {
		border: 0;
		border-radius: 999px;
		background: transparent;
		padding: 0.35rem 0.9rem;
	}
	.kinds button.on {
		background: var(--accent);
		color: var(--accent-text);
	}
	.search {
		display: flex;
		gap: 0.5rem;
	}
	.search input {
		flex: 1;
		min-width: 0;
	}
	.results {
		display: grid;
		gap: 0.75rem;
		margin-top: 1rem;
	}
	.head {
		display: flex;
		gap: 0.9rem;
		align-items: flex-start;
	}
	.what {
		min-width: 0;
		display: grid;
		gap: 0.3rem;
	}
	h2 {
		margin: 0;
		font-size: 1.1rem;
		overflow-wrap: anywhere;
	}
	.about {
		margin: 0;
		max-height: 7.5em;
		overflow-y: auto;
	}
	.hint {
		margin: -0.4rem 0 0;
	}
	.end {
		justify-content: flex-end;
	}
	.toast {
		position: fixed;
		left: 50%;
		bottom: 1.25rem;
		transform: translateX(-50%);
		max-width: calc(100% - 2rem);
		padding: 0.7rem 1rem;
		border-radius: var(--radius);
		background: var(--surface-2);
		border: 1px solid var(--border);
		box-shadow: var(--shadow, 0 6px 20px rgb(0 0 0 / 0.35));
		z-index: 40;
	}
</style>
