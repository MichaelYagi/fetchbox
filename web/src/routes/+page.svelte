<script lang="ts">
	import { titleName } from '#lib/i18n/titles.svelte.ts';
	import { localKind } from '#lib/i18n/serverText.ts';
	import { i18n, tx  } from '#lib/i18n/index.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import PosterCard, { stageOf } from '#lib/PosterCard.svelte';
	import { ApiError, get, type Download, type S, type Title } from '#lib/api.ts';

	let titles = $state<Title[] | null>(null);
	let downloads = $state<Download[]>([]);
	let coming = $state<S['CalendarEntry'][]>([]);
	let error = $state('');
	let filter = $state('');
	let show = $state<'all' | 'missing' | 'acquired' | 'active' | 'upcoming' | 'unmonitored' | 'requested' | 'leaving'>('all');
	// A tab per media kind in the library, with how many: Movies, TV, Music, and a plugin's
	// (Comics). The one chosen is in the address (?kind=), so going back keeps it.
	let pluginKinds = $state<S['MediaKindOut'][]>([]);
	$effect(() => {
		get<S['MediaKindOut'][]>('/plugins/kinds').then((k) => (pluginKinds = k.map(localKind))).catch(() => {});
	});
	const tab = $derived(page.url.searchParams.get('kind') ?? '');
	function choose(kind: string) {
		goto(kind ? `?kind=${encodeURIComponent(kind)}` : '/', { replaceState: true });
	}
	const tabs = $derived.by(() => {
		const all = [['movie', tx.tab_movies], ['series', tx.tab_tv], ['music', tx.tab_music], ...pluginKinds.map((k) => [k.id, k.plural])];
		const count = (k: string) => (titles ?? []).filter((t) => t.kind === k).length;
		const present = all.filter(([k]) => count(k) > 0 || k === tab).map(([k, label]) => [k, label, count(k)] as const);
		return present.length ? [['', tx.all, titles?.length ?? 0] as const, ...present] : [];
	});

	// Sort and poster size: remembered on this device
	type Sort = 'added' | 'name' | 'year' | 'left';
	type Size = 's' | 'm' | 'l';
	const stored = (k: string, fallback: string) => {
		try {
			return localStorage.getItem(k) ?? fallback;
		} catch {
			return fallback;
		}
	};
	let sort = $state<Sort>(stored('fb-library-sort', 'added') as Sort);
	let size = $state<Size>(stored('fb-library-size', 'm') as Size);
	$effect(() => {
		try {
			localStorage.setItem('fb-library-sort', sort);
			localStorage.setItem('fb-library-size', size);
		} catch {
			// no storage: it just isn't remembered
		}
	});

	async function load() {
		try {
			const [p, d] = await Promise.all([
				get<S['TitlePage']>('/titles', { limit: 500 }),
				get<Download[]>('/downloads').catch(() => [] as Download[])
			]);
			titles = p.items;
			downloads = d.filter((x) => x.status === 'queued' || x.status === 'downloading');
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	async function loadComing() {
		const day = (d: Date) => d.toISOString().slice(0, 10);
		const start = new Date();
		const end = new Date(Date.now() + 7 * 86_400_000);
		coming = await get<S['CalendarEntry'][]>('/calendar', { start: day(start), end: day(end) }).catch(() => []);
	}
	// What friends and family asked for (approved): whose, and how long it's kept. A title is
	// kept until the last of its requests ends (or for good).
	type Asked = { who: string[]; until: number | null; forever: boolean; watched: boolean };
	let asked = $state(new Map<string, Asked>());
	async function loadAsked() {
		const rows = await get<S['RequestOut'][]>('/requests', { state: 'approved' }).catch(() => [] as S['RequestOut'][]);
		const out = new Map<string, Asked>();
		for (const r of rows) {
			if (!r.title_id || r.owned_before) continue;
			const a = out.get(r.title_id) ?? { who: [], until: null, forever: false, watched: false };
			if (!a.who.includes(r.user)) a.who.push(r.user);
			if (r.keep === 'forever') a.forever = true;
			else if (r.expires_at) a.until = Math.max(a.until ?? 0, Date.parse(r.expires_at));
			else if (r.keep === 'watched') a.watched = true;
			out.set(r.title_id, a);
		}
		asked = out;
	}
	const SOON = 3 * 86_400_000;
	const leaving = (t: Title) => {
		const a = asked.get(t.id);
		return !!a && !a.forever && !a.watched && a.until !== null && a.until - Date.now() < SOON;
	};
	function askedLine(t: Title): string {
		const a = asked.get(t.id);
		if (!a) return '';
		const who = a.who.length > 2 ? `${a.who[0]} +${a.who.length - 1}` : a.who.join(', ');
		if (a.forever) return tx.who_kept(who);
		if (a.until !== null && !a.watched) {
			const d = Math.round((a.until - Date.now()) / 86_400_000);
			return d <= 0 ? tx.who_leaving_today(who) : tx.who_days_left(who, d);
		}
		return tx.who_until_watched(who);
	}
	$effect(() => {
		load();
		loadComing();
		loadAsked();
		const a = setInterval(loadAsked, 60_000);
		return () => clearInterval(a);
	});
	$effect(() => {
		const t = setInterval(load, 10_000);
		return () => clearInterval(t);
	});

	// a title's download progress, while one is running or queued
	const progress = $derived.by(() => {
		const out = new Map<string, number>();
		for (const d of downloads) if (d.title_id) out.set(d.title_id, Math.max(out.get(d.title_id) ?? 0, d.progress));
		return out;
	});
	const stage = (t: Title) => stageOf(t, progress.has(t.id));

	const inTab = (t: Title) => !tab || t.kind === tab;
	// soonest to leave first; then until watched; kept and not requested last
	const timeLeft = (t: Title) => {
		const a = asked.get(t.id);
		if (!a || a.forever) return Number.MAX_SAFE_INTEGER;
		return a.until !== null && !a.watched ? a.until : Number.MAX_SAFE_INTEGER - 1;
	};
	const leavingSoon = $derived((titles ?? []).filter((t) => inTab(t) && leaving(t)).sort((a, b) => timeLeft(a) - timeLeft(b)));
	const byName = (a: Title, b: Title) => (a.sort_name || a.name).localeCompare(b.sort_name || b.name);
	const shown = $derived(
		(titles ?? [])
			.filter((t) => {
				const s = stage(t);
				if (filter && !`${t.name} ${titleName(t)} ${t.year ?? ''}`.toLowerCase().includes(filter.toLowerCase())) return false;
				if (!inTab(t)) return false;
				if (show === 'missing') return s === 'missing';
				if (show === 'acquired') return s === 'acquired';
				if (show === 'active') return s === 'downloading';
				if (show === 'upcoming') return s === 'upcoming';
				if (show === 'unmonitored') return s === 'unmonitored';
				if (show === 'requested') return asked.has(t.id);
				if (show === 'leaving') return leaving(t);
				return true;
			})
			.sort((a, b) =>
				sort === 'left'
					? timeLeft(a) - timeLeft(b) || byName(a, b)
					: sort === 'name'
						? byName(a, b)
						: sort === 'year'
							? (b.year ?? 0) - (a.year ?? 0) || byName(a, b)
							: b.added_at.localeCompare(a.added_at)
			)
	);

	// Shelves above the grid (when nothing is filtered): what's new, what's coming down,
	// and what's coming out this week
	const shelves = $derived(!filter && show === 'all');
	const byId = $derived(new Map((titles ?? []).map((t) => [t.id, t])));
	const recent = $derived(
		[...(titles ?? [])]
			.filter((t) => inTab(t) && Date.now() - Date.parse(t.added_at) < 30 * 86_400_000)
			.sort((a, b) => b.added_at.localeCompare(a.added_at))
			.slice(0, 14)
	);
	const active = $derived([...progress.keys()].map((id) => byId.get(id)).filter((t): t is Title => !!t && inTab(t)));
	const upcoming = $derived.by(() => {
		const seen = new Set<string>();
		const out: { t: Title; when: string }[] = [];
		for (const e of [...coming].sort((a, b) => a.date.localeCompare(b.date))) {
			const t = byId.get(e.title_id);
			if (!t || !inTab(t) || seen.has(t.id) || !e.monitored) continue;
			seen.add(t.id);
			const day = new Date(e.date + 'T12:00:00').toLocaleDateString(i18n.locale, { weekday: 'short' });
			const what = e.season != null && e.episode != null ? `S${String(e.season).padStart(2, '0')}E${String(e.episode).padStart(2, '0')}` : e.album ?? e.release ?? '';
			out.push({ t, when: [day, what].filter(Boolean).join(' · ') });
		}
		return out;
	});
	const KIND: Record<string, string> = $derived({ movie: tx.kind_label_movie, series: tx.tab_tv, music: tx.tab_music, ...Object.fromEntries(pluginKinds.map((k) => [k.id, k.name])) });
	const sub = (t: Title) => [KIND[t.kind] ?? t.kind, t.year].filter(Boolean).join(' · ');
</script>

<main>
	<div class="spread">
		<h1>{tx.library}</h1>
		<div class="row tools">
			<input placeholder={tx.filter} bind:value={filter} aria-label={tx.filter_titles} />
			<select bind:value={show} aria-label={tx.show}>
				<option value="all">{tx.any_status}</option>
				<option value="acquired">{tx.in_library}</option>
				<option value="active">{tx.downloading}</option>
				<option value="missing">{tx.missing}</option>
				<option value="upcoming">{tx.not_out_yet_2}</option>
				<option value="unmonitored">{tx.not_monitored}</option>
				{#if asked.size}
					<option value="requested">{tx.requested}</option>
					<option value="leaving">{tx.leaving_soon}</option>
				{/if}
			</select>
			<a class="button primary" href="/add">{tx.add_4}</a>
		</div>
	</div>

	{#if tabs.length}
		<div class="tabs" role="tablist">
			{#each tabs as [k, label, n] (k)}
				<button role="tab" aria-selected={tab === k} class:active={tab === k} onclick={() => choose(k)}>{label} <span class="n">{n}</span></button>
			{/each}
		</div>
	{/if}

	{#if error}
		<p class="notice error">{error}</p>
	{:else if titles === null}
		<p class="muted">{tx.loading}</p>
	{:else if titles.length === 0}
		<div class="empty card">
			<p>{tx.nothing_here_yet}</p>
			<p><a class="button primary" href="/add">{tx.add_your_first_title}</a></p>
			<p class="muted small">
				{tx.already_have_movies_shows_or_music} <a href="/settings/library">{tx.import_them}</a> {tx.from_your_library_folders_or} <a href="/library/migrate">{tx.move_from_radarr_sonarr_or_lidarr_2}</a>.
			</p>
		</div>
	{:else}
		{#if shelves}
			{#if leavingSoon.length}
				<!-- what friends and family asked for, about to be removed (Keep it on its page) -->
				<section class="shelf">
					<h2>{tx.leaving_soon}</h2>
					<div class="row-scroll">
						{#each leavingSoon as t (t.id)}<div class="slot"><PosterCard title={t} caption={askedLine(t)} subtitle={sub(t)} /></div>{/each}
					</div>
				</section>
			{/if}
			{#if active.length}
				<section class="shelf">
					<h2>{tx.downloading_now}</h2>
					<div class="row-scroll">
						{#each active as t (t.id)}<div class="slot"><PosterCard title={t} progress={progress.get(t.id) ?? 0} caption="{Math.round((progress.get(t.id) ?? 0) * 100)}%" subtitle={sub(t)} /></div>{/each}
					</div>
				</section>
			{/if}
			{#if upcoming.length}
				<section class="shelf">
					<h2>{tx.coming_up_this_week}</h2>
					<div class="row-scroll">
						{#each upcoming as u (u.t.id)}<div class="slot"><PosterCard title={u.t} caption={u.when} subtitle={sub(u.t)} /></div>{/each}
					</div>
				</section>
			{/if}
			{#if recent.length}
				<section class="shelf">
					<h2>{tx.recently_added}</h2>
					<div class="row-scroll">
						{#each recent as t (t.id)}<div class="slot"><PosterCard title={t} progress={progress.get(t.id) ?? null} subtitle={sub(t)} /></div>{/each}
					</div>
				</section>
			{/if}
		{/if}

		<div class="spread grid-head">
			<h2>{tab ? (tabs.find(([k]) => k === tab)?.[1] ?? tx.all) : tx.all_titles} <span class="muted small">{shown.length}</span></h2>
			<div class="row">
				<select bind:value={sort} aria-label={tx.sort}>
					<option value="added">{tx.recently_added}</option>
					<option value="name">{tx.name}</option>
					<option value="year">{tx.year}</option>
					{#if asked.size}<option value="left">{tx.time_left_requests}</option>{/if}
				</select>
				<div class="sizes" role="group" aria-label={tx.poster_size}>
					{#each [['s', tx.size_small], ['m', tx.size_medium], ['l', tx.size_large]] as [v, l] (v)}
						<button class:active={size === v} aria-pressed={size === v} title={tx.posters(l)} onclick={() => (size = v as Size)}>{v.toUpperCase()}</button>
					{/each}
				</div>
			</div>
		</div>
		{#if shown.length === 0}
			<p class="empty">{tx.no_titles_match}</p>
		{:else}
			<div class="grid size-{size}">
				{#each shown as t (t.id)}<PosterCard title={t} progress={progress.get(t.id) ?? null} caption={progress.has(t.id) ? '' : askedLine(t)} subtitle={sub(t)} />{/each}
			</div>
		{/if}
	{/if}
</main>

<style>
	.sizes button.active {
		background: var(--accent);
		color: var(--accent-text);
		border-color: var(--accent);
	}
	.tabs .n {
		opacity: 0.65;
		font-size: 0.85em;
		margin-left: 0.15rem;
	}
	.shelf {
		margin: 0.5rem 0 1.25rem;
	}
	.shelf h2,
	.grid-head h2 {
		font-size: 1.05rem;
		margin: 0 0 0.6rem;
	}
	.row-scroll {
		display: flex;
		gap: 0.9rem;
		overflow-x: auto;
		/* room inside the row for a hovered poster's outline (a scrolling row clips
		   what's past its edges), taken back outside so the posters stay lined up */
		padding: 5px 5px 0.6rem;
		margin: -5px -5px 0;
		scroll-padding-inline: 5px;
		scroll-snap-type: x proximity;
	}
	/* a slim scrollbar in the theme's colours: Chrome, Edge and Safari style it below
	   (no arrow buttons); Firefox, which can't, gets the standard properties */
	@supports not selector(::-webkit-scrollbar) {
		.row-scroll {
			scrollbar-width: thin;
			scrollbar-color: var(--border) transparent;
		}
		.row-scroll:hover {
			scrollbar-color: var(--muted) transparent;
		}
	}
	.row-scroll::-webkit-scrollbar-button {
		display: none;
	}
	.row-scroll::-webkit-scrollbar {
		height: 6px;
	}
	.row-scroll::-webkit-scrollbar-track {
		background: transparent;
	}
	.row-scroll::-webkit-scrollbar-thumb {
		background: var(--border);
		border-radius: 3px;
	}
	.row-scroll::-webkit-scrollbar-thumb:hover {
		background: var(--muted);
	}
	.slot {
		flex: 0 0 130px;
		scroll-snap-align: start;
		min-width: 0;
	}
	.grid-head {
		margin-top: 0.5rem;
	}
	.grid {
		display: grid;
		gap: 1.1rem 1rem;
		margin-top: 0.4rem;
	}
	.grid.size-s {
		grid-template-columns: repeat(auto-fill, minmax(110px, 1fr));
	}
	.grid.size-m {
		grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
	}
	.grid.size-l {
		grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
	}
	.sizes {
		display: flex;
	}
	.sizes button {
		border-radius: 0;
		padding: 0.3rem 0.55rem;
		margin-left: -1px;
	}
	.sizes button:first-child {
		border-radius: var(--radius) 0 0 var(--radius);
	}
	.sizes button:last-child {
		border-radius: 0 var(--radius) var(--radius) 0;
	}
	/* the filter, status and Add stay on one line, phones too */
	.tools {
		flex-wrap: nowrap;
	}
	.tools input {
		min-width: 0;
		flex: 1 1 8rem;
	}
	.tools select {
		min-width: 0;
		flex: 0 1 auto;
	}
	@media (max-width: 640px) {
		.tools {
			width: 100%;
		}
		.grid.size-l {
			grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
		}
	}
</style>
