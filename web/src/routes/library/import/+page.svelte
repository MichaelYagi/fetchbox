<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { page } from '$app/state';
	import Path from '#lib/Path.svelte';
	import Cover from '#lib/Cover.svelte';
	import { ownProfiles, defaultProfileId, kindOf } from '#lib/kinds.ts';
	import { ApiError, bytes, get, post, type S } from '#lib/api.ts';

	// Import what's already in a library folder: scan (changes nothing), review, import.
	type Match = {
		tmdb_id?: number;
		name?: string;
		year: number | null;
		poster_url?: string | null;
		// music
		artist?: string;
		album?: string;
		artist_mbid?: string;
		album_mbid?: string;
	};
	type Item = {
		folder: string;
		files: { path: string; size: number }[];
		match: Match | null;
		confidence: 'exact' | 'high' | 'low' | 'none';
		status: 'new' | 'in_library' | 'imported';
		size: number;
		quality?: string;
		error?: string;
	};
	type Scan = { destination_id: string; kind: 'movie' | 'series' | 'music'; path: string; items: Item[] };

	const destId = $derived(page.url.searchParams.get('dest') ?? '');
	let dest = $state<S['DestinationOut'] | null>(null);
	let profiles = $state<S['ProfileOut'][]>([]);
	let profile = $state('');
	let monitored = $state(true);
	let monitorMode = $state('all');
	let scan = $state<Scan | null>(null);
	let chosen = $state<Record<string, boolean>>({});
	let job = $state<{ progress: number | null; status: string } | null>(null);
	let result = $state<{ added: { name: string; title_id: string; new: boolean; files: number }[]; skipped: { folder: string; reason: string }[]; files: number } | null>(null);
	let show = $state<'all' | 'check' | 'ready' | 'done'>('all');
	let fixing = $state<string | null>(null);
	let query = $state('');
	let found = $state<S['TitleSummary'][]>([]);
	let error = $state('');

	const tv = $derived(dest?.media_kind === 'series');
	const isMusic = $derived(dest?.media_kind === 'music');
	const noun = $derived(tv ? tx.noun_shows : isMusic ? tx.noun_albums : tx.noun_movies);
	const matchName = (m: Match) => (m.album ? `${m.artist} – ${m.album}` : (m.name ?? ''));
	const matchImage = (m: Match | null) =>
		m?.album_mbid ? `https://coverartarchive.org/release-group/${m.album_mbid}/front-250` : (m?.poster_url ?? null);
	const MODES: [string, string][] = $derived([
		['all', tx.import_mode_all],
		['future', tx.import_mode_future],
		['missing', tx.import_mode_missing],
		['none', tx.import_mode_none]
	]);

	let folders = $state<S['DestinationOut'][]>([]);
	$effect(() => {
		get<S['DestinationOut'][]>('/destinations').then((d) => {
			folders = d;
			dest = destId ? (d.find((x) => x.id === destId) ?? null) : null;
		});
	});
	const FOLDER_KIND: Record<string, string> = $derived({ movie: tx.movies, series: tx.tv_shows, music: tx.tab_music });
	$effect(() => {
		if (!dest) return;
		const { profileMedia: media } = kindOf(dest.media_kind);
		const key = dest.media_kind;
		// best first; starting on Settings > Download rules' default for this type
		Promise.all([
			get<S['ProfileOut'][]>('/quality-profiles', { media }),
			get<S['ConfigOut']>('/system/config').catch(() => null)
		]).then(([p, c]) => {
			profiles = ownProfiles(key, p); // the type's own
			const rules = (c?.config as Record<string, unknown> | undefined)?.rules as object | undefined;
			profile = defaultProfileId(key, p, rules);
		});
	});

	async function waitFor(id: string): Promise<Record<string, unknown>> {
		for (;;) {
			const j = await get<S['JobOut']>(`/jobs/${id}`);
			job = { progress: j.progress, status: j.status };
			if (j.status === 'succeeded') return j.result ?? {};
			if (j.status === 'failed' || j.status === 'cancelled') throw new Error(j.error ?? 'the job failed');
			await new Promise((r) => setTimeout(r, 600));
		}
	}

	async function runScan() {
		error = '';
		result = null;
		scan = null;
		try {
			const j = await post<S['JobOut']>('/library/scan', { destination_id: destId });
			scan = (await waitFor(j.id)) as unknown as Scan;
			chosen = Object.fromEntries(
				scan.items.map((i) => [i.folder, i.status !== 'imported' && !!i.match && (i.confidence === 'exact' || i.confidence === 'high')])
			);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			job = null;
		}
	}

	const picked = $derived(scan ? scan.items.filter((i) => chosen[i.folder] && i.match && i.status !== 'imported') : []);
	const counts = $derived({
		all: scan?.items.length ?? 0,
		check: scan?.items.filter((i) => i.status !== 'imported' && (i.confidence === 'low' || i.confidence === 'none')).length ?? 0,
		ready: scan?.items.filter((i) => i.status !== 'imported' && (i.confidence === 'exact' || i.confidence === 'high')).length ?? 0,
		done: scan?.items.filter((i) => i.status === 'imported').length ?? 0
	});
	const shown = $derived(
		(scan?.items ?? []).filter((i) =>
			show === 'all' ? true
			: show === 'done' ? i.status === 'imported'
			: show === 'check' ? i.status !== 'imported' && (i.confidence === 'low' || i.confidence === 'none')
			: i.status !== 'imported' && (i.confidence === 'exact' || i.confidence === 'high')
		)
	);

	async function runImport() {
		if (!scan || picked.length === 0) return;
		error = '';
		try {
			const j = await post<S['JobOut']>('/library/import', {
				destination_id: destId,
				items: picked.map((i) => ({
					folder: i.folder,
					files: i.files.map((f) => f.path),
					...(isMusic
						? { artist_mbid: i.match!.artist_mbid, album_mbid: i.match!.album_mbid }
						: { tmdb_id: i.match!.tmdb_id }),
					profile_id: profile,
					monitored,
					monitor_mode: monitorMode
				}))
			});
			result = (await waitFor(j.id)) as unknown as typeof result;
			scan = null;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			job = null;
		}
	}

	async function search(e: SubmitEvent) {
		e.preventDefault();
		if (!query.trim()) return;
		found = await get<S['TitleSummary'][]>('/discovery/search', { q: query.trim(), kind: dest!.media_kind });
	}
	function pick(item: Item, m: S['TitleSummary']) {
		item.match = { tmdb_id: m.tmdb_id, name: m.name, year: m.year ?? null, poster_url: m.poster_url ?? null } as Match;
		item.confidence = 'exact'; // chosen by the user
		chosen[item.folder] = true;
		fixing = null;
		found = [];
	}
	function startFix(item: Item) {
		fixing = item.folder;
		query = item.match?.name ?? item.folder.replace(/\.[a-z0-9]+$/i, '');
		found = [];
	}

	const CONF: Record<string, [string, string]> = $derived({
		exact: ['ok', tx.conf_sure],
		high: ['ok', tx.conf_good],
		low: ['warn', tx.conf_check],
		none: ['warn', tx.conf_none]
	});
</script>

<main>
	<p><a href="/settings/library">{tx.library_settings}</a></p>
	<h1>{tx.import_existing(destId ? noun : tx.noun_files)}</h1>
	{#if !destId}
		<!-- opened without a folder: choose one -->
		<p class="muted">{tx.which_library_folder_its_files_are}</p>
		<div class="card stack">
			{#each folders.filter((f) => f.media_kind in FOLDER_KIND).sort((a, b) => Object.keys(FOLDER_KIND).indexOf(a.media_kind) - Object.keys(FOLDER_KIND).indexOf(b.media_kind)) as f (f.id)}
				<a class="row" href="?dest={f.id}"><strong>{FOLDER_KIND[f.media_kind]}</strong> <Path path={f.path} /></a>
			{:else}
				<p class="muted">{tx.no_library_folders_yet_add_one} <a href="/settings/library">{tx.library_settings_2}</a>.</p>
			{/each}
		</div>
	{:else if dest}
		<p class="muted">{tx.from} <Path path={dest.path} /></p>
		<p class="muted small">
			{tx.scanning_only_reads_the_folder_nothing(isMusic ? tx.scan_music_how : tx.scan_folder_each(tv ? tx.kind_show : tx.kind_movie))}
		</p>
	{/if}
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if result}
		<div class="card stack">
			<h2>{tx.done}</h2>
			<p>
				{tx.added_file_recorded(result.added.filter((a) => a.new).length, noun, result.files, result.files === 1 ? '' : 's')}
				{#if result.added.some((a) => !a.new)}{tx.were_already_in_fetchbox(result.added.filter((a) => !a.new).length)}{/if}
			</p>
			{#if result.skipped.length}
				<p class="notice warn">{tx.skipped(result.skipped.map((s) => `${s.folder} (${s.reason})`).join('; '))}</p>
			{/if}
			<p class="muted small">
				{tx.fetchbox_searches_for_what_s_missing}
			</p>
			<div class="row">
				<a class="button primary" href="/">{tx.go_to_the_library}</a>
				<button onclick={runScan}>{tx.scan_again}</button>
			</div>
		</div>
	{:else if !scan}
		<button class="primary" hidden={!destId} onclick={runScan} disabled={!!job || !dest}>
			{job ? tx.scanning_pct(job.progress != null ? Math.round(job.progress * 100) + '%' : '') : tx.scan_this_folder}
		</button>
	{:else}
		<div class="row tabs" role="tablist">
			{#each [['all', tx.all], ['ready', tx.filter_ready], ['check', tx.filter_needs_look], ['done', tx.filter_already_imported]] as [k, l] (k)}
				<button role="tab" aria-selected={show === k} class:on={show === k} onclick={() => (show = k as typeof show)}>
					{l} <span class="muted small">{counts[k as keyof typeof counts]}</span>
				</button>
			{/each}
		</div>
		{#if scan.items.length === 0}
			<p class="empty">{tx.no_found_in_this_folder(noun)}</p>
		{/if}
		<div class="list">
			{#each shown as item (item.folder)}
				<div class="card item" class:off={!chosen[item.folder] || item.status === 'imported'}>
					<input
						type="checkbox"
						aria-label={tx.import_2(item.folder)}
						bind:checked={chosen[item.folder]}
						disabled={item.status === 'imported' || !item.match}
					/>
					<Cover src={matchImage(item.match)} name={item.match?.name ?? item.folder} width="46px" radius="4px" />
					<div class="body">
						<div class="folder" title={item.folder}>{item.folder}</div>
						<div class="muted small">
							{tx.file(item.files.length, item.files.length === 1 ? '' : 's', bytes(item.size), item.quality ? ` · ${item.quality}` : '')}
						</div>
						<div class="row match">
							{#if item.match}
								<span>→ <strong>{matchName(item.match)}</strong> {item.match.year ?? ''}</span>
							{:else}
								<span class="muted">{tx.not_found_on(isMusic ? 'MusicBrainz' : tx.the_movie_show_sources)}</span>
							{/if}
							<span class="badge {CONF[item.confidence][0]}">{CONF[item.confidence][1]}</span>
							{#if item.status === 'in_library'}<span class="badge">{tx.already_in_fetchbox_files_are_added}</span>{/if}
							{#if item.status === 'imported'}<span class="badge ok">{tx.already_imported}</span>{/if}
							{#if item.status !== 'imported' && !isMusic}<button class="small" onclick={() => startFix(item)}>{tx.change_2}</button>{/if}
						</div>
						{#if fixing === item.folder}
							<form class="row" onsubmit={search}>
								<input class="grow" bind:value={query} aria-label={tx.search_for_the_title} />
								<button>{tx.search}</button>
								<button type="button" onclick={() => (fixing = null)}>{tx.cancel}</button>
							</form>
							{#each found as m (m.tmdb_id)}
								<button class="pick" onclick={() => pick(item, m)}>
									<Cover src={m.poster_url} name={m.name} width="46px" radius="4px" />
									<span><strong>{m.name}</strong> {m.year ?? ''}<br /><span class="muted small">{m.overview.slice(0, 140)}</span></span>
								</button>
							{/each}
						{/if}
					</div>
				</div>
			{/each}
		</div>

		<div class="card footer">
			<label class="inline">
				{tx.quality}
				<select bind:value={profile}>
					{#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
				</select>
			</label>
			{#if tv}
				<label class="inline">
					{tx.download}
					<select bind:value={monitorMode}>
						{#each MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}
					</select>
				</label>
			{:else if !isMusic}
				<label class="inline"><input type="checkbox" bind:checked={monitored} /> {tx.look_for_upgrades}</label>
			{/if}
			<button class="primary" onclick={runImport} disabled={picked.length === 0 || !!job || !profile}>
				{job ? tx.importing_pct(job.progress != null ? Math.round(job.progress * 100) + '%' : '') : tx.import_n_noun(picked.length, noun)}
			</button>
		</div>
	{/if}
</main>

<style>
	.tabs {
		gap: 0.35rem;
		margin-bottom: 0.75rem;
		flex-wrap: wrap;
	}
	.list {
		display: grid;
		gap: 0.5rem;
		margin-bottom: 5rem;
	}
	.item {
		display: flex;
		gap: 0.75rem;
		align-items: flex-start;
		padding: 0.6rem 0.75rem;
		min-width: 0;
	}
	.item.off {
		opacity: 0.65;
	}
	.item > input {
		margin-top: 0.4rem;
	}
	.body {
		flex: 1;
		min-width: 0;
		display: grid;
		gap: 0.25rem;
	}
	.folder {
		font-weight: 600;
		overflow-wrap: anywhere;
	}
	.match {
		gap: 0.5rem;
		flex-wrap: wrap;
		align-items: center;
	}
	.grow {
		flex: 1;
		min-width: 10rem;
	}
	.pick {
		display: flex;
		gap: 0.6rem;
		text-align: left;
		white-space: normal;
		align-items: flex-start;
	}
	.footer {
		position: sticky;
		bottom: 0.75rem;
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		align-items: center;
		box-shadow: 0 4px 18px rgb(0 0 0 / 0.12);
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}
</style>
