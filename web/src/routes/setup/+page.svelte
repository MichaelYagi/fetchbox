<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { goto } from '$app/navigation';
	import MediaServersCard from '#lib/MediaServersCard.svelte';
	import { ApiError, get, patch, post, type S } from '#lib/api.ts';

	// First-run setup: one step at a time, every step optional (Skip), the whole thing too
	// (Skip setup). Each step uses the same endpoints as Settings, so what's done here is
	// what Settings shows. Run it again any time from Settings > General.
	type Status = S['SetupStatus'];
	const STEPS = $derived([tx.step_welcome, tx.step_library_folders, tx.step_movies_tv, tx.step_indexer, tx.step_downloads, tx.step_media_server, tx.step_done]);
	let step = $state(0);
	let status = $state<Status | null>(null);
	let destinations = $state<S['DestinationOut'][]>([]);
	let skipped = $state<Set<number>>(new Set());
	let saved = $state<Set<number>>(new Set()); // steps done here (folders saved, the engine chosen)
	let busy = $state(false);
	let error = $state('');
	let note = $state('');

	async function load() {
		try {
			[status, destinations] = await Promise.all([get<Status>('/system/setup'), get<S['DestinationOut'][]>('/destinations')]);
			if (!Object.keys(paths).length) paths = Object.fromEntries(status.folders.map((f) => [f.id, f.path]));
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});

	// whether a step has something set up (a ✓ beside it)
	const done = (i: number): boolean => {
		const s = status;
		if (!s) return false;
		return [false, saved.has(1), true, s.indexers > 0, saved.has(4) || s.download_clients > 0, s.media_servers > 0, false][i] ?? false;
	};
	const go = (i: number) => ((step = i), (error = ''), (note = ''));
	const skip = () => ((skipped = new Set([...skipped, step])), go(step + 1));

	async function finish() {
		try {
			await patch('/system/config', { setup: { dismissed: true } });
		} catch {
			// not essential: it just may open again
		}
	}
	async function leave() {
		await finish();
		await goto('/');
	}

	async function run(what: () => Promise<void>) {
		busy = true;
		error = note = '';
		try {
			await what();
			await load();
		} catch (e) {
			error = e instanceof ApiError ? [e.message, ...e.fields.map((f) => f.message)].join(' · ') : String(e);
		} finally {
			busy = false;
		}
	}

	// 1. library folders
	let paths = $state<Record<string, string>>({});
	const KIND: Record<string, string> = $derived({ movie: tx.movies, series: tx.tv_shows, music: tx.tab_music });
	const ORDER = ['movie', 'series', 'music'];
	const saveFolders = () =>
		run(async () => {
			for (const f of status?.folders ?? []) {
				const p = (paths[f.id] ?? '').trim();
				if (p && p !== f.path) await patch(`/destinations/${f.id}`, { path: p }, f.etag);
			}
			saved = new Set([...saved, 1]);
			go(step + 1);
		});

	// 2. TMDB
	let tmdbKey = $state('');
	const saveTmdb = () =>
		run(async () => {
			await patch('/system/config', { tmdb: { api_key: tmdbKey.trim() } });
			note = tx.tmdb_key_saved;
		});

	// 3. indexer (Prowlarr)
	let prowlarr = $state({ url: '', api_key: '' });
	const addIndexer = () =>
		run(async () => {
			const ix = await post<S['IndexerOut']>('/indexers', {
				kind: 'prowlarr',
				name: 'Prowlarr',
				settings: { url: prowlarr.url.trim(), api_key: prowlarr.api_key.trim() || null }
			});
			const t = await post<S['TestResult']>(`/indexers/${ix.id}/test`);
			note = t.ok ? tx.prowlarr_added(t.message) : '';
			if (!t.ok) throw new Error(tx.added_test_failed(t.message));
		});

	// 4. downloads: the built-in engine, or a client of your own
	let own = $state(false);
	// The built-in engine through a VPN only (optional): the connection to keep torrents on
	let interfaces = $state<S['NetworkInterface'][]>([]);
	let vpn = $state('');
	$effect(() => {
		if (step === 4 && !interfaces.length)
			get<S['NetworkInterface'][]>('/system/network-interfaces')
				.then((x) => ((interfaces = x), (vpn = x.find((n) => n.vpn && n.address)?.name ?? '')))
				.catch(() => {});
	});
	const useBuiltin = () =>
		run(async () => {
			if (vpn) {
				const b = (await get<S['ClientOut'][]>('/download-clients')).find((c) => c.kind === 'builtin');
				if (b) await patch(`/download-clients/${b.id}`, { settings: { interface: vpn, kill_switch: true } });
			}
			saved = new Set([...saved, 4]);
			go(step + 1);
		});
	let client = $state({ kind: 'qbittorrent', url: '', username: '', password: '', api_key: '' });
	const CLIENT_NAMES: Record<string, string> = {
		qbittorrent: 'qBittorrent', transmission: 'Transmission', deluge: 'Deluge', sabnzbd: 'SABnzbd', nzbget: 'NZBGet'
	};
	const addClient = () =>
		run(async () => {
			const settings: Record<string, string> = { url: client.url.trim() };
			if (client.kind === 'sabnzbd') settings.api_key = client.api_key.trim();
			else {
				if (client.username && client.kind !== 'deluge') settings.username = client.username;
				if (client.password) settings.password = client.password;
			}
			const name = CLIENT_NAMES[client.kind] ?? client.kind;
			const c = await post<S['ClientOut']>('/download-clients', { kind: client.kind, name, settings });
			const t = await post<S['TestResult']>(`/download-clients/${c.id}/test`);
			note = t.ok ? `${name} added: ${t.message}` : '';
			if (!t.ok) throw new Error(tx.added_test_failed(t.message));
		});
</script>

<main class="setup">
	<div class="spread">
		<h1>{tx.set_up_fetchbox}</h1>
		{#if step < STEPS.length - 1}<button class="link" onclick={leave}>{tx.skip_setup}</button>{/if}
	</div>
	<ol class="steps" aria-label={tx.steps}>
		{#each STEPS as name, i (name)}
			<li class:current={i === step} class:past={i < step}>
				<button class="link" onclick={() => go(i)}>
					<span class="mark">{done(i) && i > 0 && i < STEPS.length - 1 ? '✓' : i + 1}</span>
					{name}
				</button>
			</li>
		{/each}
	</ol>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if note}<p class="notice">{note}</p>{/if}

	<div class="card stack">
		{#if step === 0}
			<h2>{tx.welcome}</h2>
			<p>
				{tx.fetchbox_finds_the_movies_shows_and}
			</p>
			<p class="muted">{tx.every_step_is_optional_skip_any}</p>
			<div class="row">
				<button class="primary" onclick={() => go(1)}>{tx.start}</button>
				<button onclick={leave}>{tx.skip_setup}</button>
			</div>
		{:else if step === 1}
			<h2>{tx.library_folders}</h2>
			<p class="muted">{tx.where_each_kind_goes_point_them}</p>
			{#each [...(status?.folders ?? [])].sort((a, b) => ORDER.indexOf(a.media_kind) - ORDER.indexOf(b.media_kind)) as f (f.id)}
				<label class="field">
					<span>{KIND[f.media_kind] ?? f.name}</span>
					<input bind:value={paths[f.id]} spellcheck="false" aria-label={tx.folder_2(KIND[f.media_kind] ?? f.name)} />
				</label>
			{/each}
			<div class="row">
				<button class="primary" onclick={saveFolders} disabled={busy}>{tx.save_and_continue}</button>
				<button onclick={skip}>{tx.skip}</button>
			</div>
		{:else if step === 2}
			<h2>{tx.movies_and_tv_information}</h2>
			<p class="muted">
				<strong>{tx.nothing_to_do_here_unless_you}</strong> {tx.without_a_key_shows_come_from} <strong>{tx.optional_3}</strong> {tx.a_free_tmdb_key_gives_the}
				<a href={localUrl('https://www.themoviedb.org/settings/api')} target="_blank" rel="noreferrer">{tx.themoviedb_org_settings_api}</a> {tx.and_paste_the_api_key_v3}
			</p>
			{#if status?.tmdb}<p class="ok small">{tx.a_tmdb_key_is_set}</p>{/if}
			<label class="field"><span>{tx.tmdb_api_key_optional}</span><input bind:value={tmdbKey} autocomplete="off" spellcheck="false" /></label>
			<div class="row">
				<button class="primary" onclick={saveTmdb} disabled={busy || !tmdbKey.trim()}>{tx.save}</button>
				<button onclick={() => go(step + 1)}>{status?.tmdb ? tx.continue_word : tx.continue_without_key}</button>
			</div>
		{:else if step === 3}
			<h2>{tx.indexer}</h2>
			<p class="muted">
				<strong>{tx.recommended}</strong> {tx.fetchbox_searches_indexers_for_releases_with} <a href="https://prowlarr.com" target="_blank" rel="noreferrer">{tx.prowlarr}</a>
				{tx.it_uses_every_indexer_prowlarr_has}
			</p>
			{#if status?.indexers}<p class="ok small">{tx.indexer_set_up(status.indexers, status.indexers === 1 ? '' : 's')}</p>{/if}
			<label class="field"><span>{tx.prowlarr_address}</span><input bind:value={prowlarr.url} placeholder={tx.http_192_168_1_10_9696} spellcheck="false" /></label>
			<label class="field"
				><span>{tx.prowlarr_api_key} <span class="muted small">{tx.prowlarr_settings_general_security}</span></span><input
					bind:value={prowlarr.api_key}
					autocomplete="off"
					spellcheck="false"
				/></label
			>
			<div class="row">
				<button class="primary" onclick={addIndexer} disabled={busy || !prowlarr.url.trim()}>{busy ? tx.testing_ellipsis : tx.add_and_test}</button>
				<button onclick={() => go(step + 1)}>{status?.indexers ? tx.continue_word : tx.skip}</button>
			</div>
		{:else if step === 4}
			<h2>{tx.downloads}</h2>
			<p class="muted">{tx.fetchbox_has_its_own_torrent_engine}</p>
			<label class="check"><input type="checkbox" bind:checked={own} /> {tx.add_a_client_of_my_own}</label>
			{#if own}
				{#if status?.download_clients}<p class="ok small">{tx.client_set_up(status.download_clients, status.download_clients === 1 ? '' : 's')}</p>{/if}
				<label class="field"
					><span>{tx.client}</span>
					<select bind:value={client.kind}>
						<optgroup label={tx.torrents}>
							<option value="qbittorrent">{tx.qbittorrent}</option><option value="transmission">{tx.transmission}</option><option value="deluge">{tx.deluge}</option>
						</optgroup>
						<optgroup label={tx.usenet}>
							<option value="sabnzbd">{tx.sabnzbd}</option><option value="nzbget">{tx.nzbget}</option>
						</optgroup>
					</select></label
				>
				<label class="field"><span>{tx.address}</span><input bind:value={client.url} placeholder={`http://192.168.1.10:${client.kind === 'nzbget' ? 6789 : 8080}`} spellcheck="false" /></label>
				{#if client.kind === 'sabnzbd'}
					<label class="field"><span>{tx.api_key}</span><input type="password" bind:value={client.api_key} autocomplete="off" placeholder={tx.config_general_security} /></label>
				{:else}
					{#if client.kind !== 'deluge'}<label class="field"><span>{tx.username}</span><input bind:value={client.username} autocomplete="off" /></label>{/if}
					<label class="field"><span>{tx.password}</span><input type="password" bind:value={client.password} autocomplete="off" /></label>
				{/if}
				{#if client.kind === 'sabnzbd' || client.kind === 'nzbget'}
					<p class="muted small">{tx.usenet_releases_go_to_it_torrents(CLIENT_NAMES[client.kind])}</p>
				{/if}
				<div class="row">
					<button class="primary" onclick={addClient} disabled={busy || !client.url.trim()}>{busy ? tx.testing_ellipsis : tx.add_and_test}</button>
					<button onclick={() => go(step + 1)}>{tx.continue}</button>
				</div>
			{:else}
				<label class="field"
					><span>{tx.only_download_through_my_vpn_optional}</span>
					<select bind:value={vpn}>
						<option value="">{tx.no_any_connection}</option>
						{#each interfaces as n (n.name)}<option value={n.name}>{n.name}{n.vpn ? tx.vpn_suffix : ''} — {n.address ?? tx.iface_down}</option>{/each}
					</select></label
				>
				{#if vpn}<p class="muted small">{tx.torrents_use_only_if_it_disconnects(vpn)}</p>{/if}
				<div class="row"><button class="primary" onclick={useBuiltin} disabled={busy}>{tx.use_the_built_in_engine}</button></div>
			{/if}
		{:else if step === 5}
			<h2>{tx.media_server}</h2>
			<p class="muted">{tx.plex_jellyfin_or_emby_fetchbox_asks}</p>
			<MediaServersCard {destinations} />
			<div class="row">
				<button class="primary" onclick={() => (load(), go(step + 1))}>{tx.continue}</button>
				<button onclick={skip}>{tx.skip}</button>
			</div>
		{:else}
			<h2>{tx.done}</h2>
			<ul class="summary">
				<li>{tx.movies_and_tv_information_2(status?.tmdb ? tx.tmdb_parens : tx.tvmaze_wikidata_parens)}</li>
				<li>{tx.indexer_2(status?.indexers ? '✓' : '·', status?.indexers ? '' : tx.skipped_public_domain)}</li>
				<li>{tx.downloads_2(status?.download_clients ? 'your client' : 'the built-in engine')}</li>
				<li>{tx.media_server_2(status?.media_servers ? '✓' : '·', status?.media_servers ? '' : '(skipped)')}</li>
			</ul>
			<p class="muted small">{tx.all_of_it_is_in_settings}</p>
			<div class="row">
				<button class="primary" onclick={async () => (await finish(), goto('/add'))}>{tx.add_your_first_title}</button>
				<button onclick={leave}>{tx.go_to_the_library}</button>
			</div>
		{/if}
	</div>
</main>

<style>
	.setup {
		max-width: 46rem;
	}
	.setup .card {
		gap: 0.85rem;
	}
	.setup .card h2,
	.setup .card p {
		margin: 0;
	}
	.steps {
		list-style: none;
		padding: 0;
		margin: 0.5rem 0 1rem;
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 1rem;
	}
	.steps li {
		color: var(--muted);
	}
	.steps li.current {
		color: var(--text);
		font-weight: 600;
	}
	.steps .mark {
		display: inline-grid;
		place-items: center;
		width: 1.4rem;
		height: 1.4rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		font-size: 0.8rem;
		margin-right: 0.2rem;
	}
	.steps li.current .mark {
		border-color: var(--accent);
		color: var(--accent);
	}
	.field {
		display: grid;
		gap: 0.3rem;
	}
	.summary {
		list-style: none;
		padding: 0;
		display: grid;
		gap: 0.35rem;
	}
	button.link {
		background: none;
		border: 0;
		padding: 0;
		color: inherit;
		font: inherit;
		cursor: pointer;
	}
</style>
