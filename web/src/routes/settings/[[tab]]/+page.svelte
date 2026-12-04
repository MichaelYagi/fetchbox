<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	import { srv } from '#lib/i18n/serverText.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	const CLIENT_KINDS: Record<string, string> = $derived({ builtin: tx.ck_builtin, direct: tx.ck_direct, qbittorrent: 'qBittorrent', transmission: 'Transmission', deluge: 'Deluge', sabnzbd: 'SABnzbd', nzbget: 'NZBGet' });
	const CHECKS: Record<string, string> = $derived({ database: tx.chk_database, indexers: tx.chk_indexers, library_files: tx.chk_library_files, metadata: tx.chk_metadata, plugins: tx.chk_plugins, secrets_key: tx.chk_secrets_key, storage: tx.chk_storage, torrent_engine: tx.chk_torrent_engine, download_clients: tx.chk_download_clients, media_servers: tx.chk_media_servers, disk_space: tx.chk_disk_space });
	import { ApiError, del, get, patch, post, type S } from '#lib/api.ts';
	import BackupsCard from '#lib/BackupsCard.svelte';
	import ConfigTransferCard from '#lib/ConfigTransferCard.svelte';
	import ResetDataCard from '#lib/ResetDataCard.svelte';
	import PluginsCard from '#lib/PluginsCard.svelte';
	import LibraryCard from '#lib/LibraryCard.svelte';
	import LibraryCheckCard from '#lib/LibraryCheckCard.svelte';
	import MediaServersCard from '#lib/MediaServersCard.svelte';
	import MusicFolderCard from '#lib/MusicFolderCard.svelte';
	import SubtitlesCard from '#lib/SubtitlesCard.svelte';
	import NetworkCard from '#lib/NetworkCard.svelte';
	import NotificationsCard from '#lib/NotificationsCard.svelte';
	import PlexWatchlistCard from '#lib/PlexWatchlistCard.svelte';
	import UsersCard from '#lib/UsersCard.svelte';
	import KeysCard from '#lib/KeysCard.svelte';
	import DownloadRules from '#lib/DownloadRules.svelte';
	import Path from '#lib/Path.svelte';
	import { session } from '#lib/session.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';

	// Tabs, one per group of settings, each at its own address (/settings/library). Every
	// tab stays loaded, only hidden, so an unsaved edit survives switching tabs.
	const TABS = [
		['general', 'General'],
		['sources', 'Sources'],
		['library', 'Library'],
		['rules', 'Download rules'],
		['connections', 'Connections'],
		['users', 'Users'],
		['network', 'Network'],
		['plugins', 'Plugins'],
		['data', 'Data']
	] as const;
	type Tab = (typeof TABS)[number][0];
	const TAB_LABEL: Record<Tab, string> = $derived({
		general: tx.tab_general,
		sources: tx.tab_sources,
		library: tx.tab_library,
		rules: tx.tab_rules,
		connections: tx.tab_connections,
		users: tx.tab_users,
		network: tx.tab_network,
		plugins: tx.tab_plugins,
		data: tx.tab_data
	});
	const SECTION_TAB: Record<string, Tab> = {
		computer: 'general',
		health: 'general',
		'api-keys': 'general',
		tmdb: 'sources',
		indexers: 'sources',
		'download-clients': 'sources',
		library: 'library',
		'media-servers': 'connections',
		notifications: 'connections',
		users: 'users',
		network: 'network',
		plugins: 'plugins',
		backups: 'data',
		'move-settings': 'data',
		'delete-all-data': 'data'
	};
	const isTab = (t: string | undefined): t is Tab => TABS.some(([k]) => k === t);
	const tab = $derived<Tab>(isTab(page.params.tab) ? page.params.tab : 'general');
	// Older links (/settings#tmdb) and unknown tabs: to the tab that has it.
	$effect(() => {
		const t = page.params.tab;
		const h = page.url.hash.slice(1);
		if (!t && h && SECTION_TAB[h]) goto(`/settings/${SECTION_TAB[h]}#${h}`, { replaceState: true });
		else if (t && !isTab(t)) goto('/settings', { replaceState: true });
	});
	type Cfg = {
		tmdb: { api_key: string | null; language: string };
		updates?: { check: boolean };
		tvdb?: { api_key: string | null; pin: string | null };
		search: Record<string, unknown>;
	};
	let config = $state<{ config: Cfg; overridden: string[] } | null>(null);
	let indexers = $state<S['IndexerOut'][]>([]);
	let definitions = $state<S['DefinitionOut'][]>([]);
	let clients = $state<S['ClientOut'][]>([]);
	let destinations = $state<S['DestinationOut'][]>([]);
	let namingOptions = $state<S['NamingOptionsOut'] | null>(null);
	let health = $state<S['HealthReport'] | null>(null);
	let tests = $state<Record<string, S['TestResult']>>({});
	let error = $state('');
	let saved = $state('');
	let busy = $state('');

	let tmdbKey = $state('');
	let tvdbKey = $state('');
	let update = $state<S['UpdateOut'] | null>(null);
	let tvdbPin = $state('');
	let newIndexer = $state({ kind: 'prowlarr', name: '', url: '', api_key: '', definition: '' });
	let newClient = $state({ kind: 'qbittorrent', name: '', url: '', username: '', password: '', api_key: '' });
	// Inline editing: one row at a time. Secrets left blank keep what is stored.
	let editing = $state<string | null>(null);
	let draft = $state({
		name: '',
		url: '',
		api_key: '',
		username: '',
		password: '',
		priority: 25,
		local: '',
		remote: '',
		folder: '',
		iface: '',
		kill: true,
		seed: false
	});
	let interfaces = $state<S['NetworkInterface'][]>([]);
	// The built-in engine's own settings (Edit on "Built-in engine"), and the fewest seeders
	// a torrent may have (a search setting, for every torrent client)
	type Engine = {
		port: number | null; listen: string; standard: boolean; down: number | null; up: number | null; conns: number;
		dht: boolean; lsd: boolean; upnp: boolean; enc: string; ratio: number | null; minutes: number | null;
		action: string; minSeeders: number;
	};
	let engine = $state<Engine | null>(null);
	let engineWas = ''; // what was loaded: only changes are sent (a settings change restarts the engine)
	const STANDARD_LISTEN = /^0\.0\.0\.0:(\d+),\[::\]:\1$/;
	const kib = (bytes: unknown) => (typeof bytes === 'number' && bytes > 0 ? Math.round(bytes / 1024) : null);
	const num = (v: unknown) => (typeof v === 'number' && !Number.isNaN(v) ? v : null);
	function engineSettings(e: Engine): Record<string, unknown> {
		return {
			listen_interfaces: e.standard ? `0.0.0.0:${e.port},[::]:${e.port}` : e.listen.trim(),
			download_limit: num(e.down) ? num(e.down)! * 1024 : null,
			upload_limit: num(e.up) ? num(e.up)! * 1024 : null,
			connections_limit: e.conns,
			dht: e.dht,
			lsd: e.lsd,
			upnp: e.upnp,
			encryption: e.enc
		};
	}
	// The VPN guard's list, made obvious: the connected VPN(s), the rest, what's not connected
	const vpnsNow = $derived(interfaces.filter((n) => n.connected_vpn));
	const otherNow = $derived(interfaces.filter((n) => !n.connected_vpn && n.address));
	const notConnected = $derived(interfaces.filter((n) => !n.address));
	let autoPicked = $state(''); // picked for you: the one connected VPN (not saved until Save)
	let resets = $state(0); // a reset makes a backup: show it

	function editIndexer(i: S['IndexerOut']) {
		const st = i.settings as Record<string, unknown>;
		draft = {
			name: i.name,
			url: (st.url as string) ?? '',
			api_key: '',
			username: '',
			password: '',
			priority: i.priority,
			local: '',
			remote: '',
			folder: '',
			iface: '',
			kill: true,
			seed: false
		};
		editing = i.id;
	}

	function editClient(c: S['ClientOut']) {
		const st = c.settings as Record<string, unknown>;
		const map = (c.policy.path_mappings ?? [])[0];
		draft = {
			name: c.name,
			url: (st.url as string) ?? '',
			api_key: '',
			username: (st.username as string) ?? '',
			password: '',
			priority: c.priority,
			local: map?.local ?? '',
			remote: map?.client ?? '',
			folder: c.policy.save_path ?? '',
			iface: (st.interface as string) ?? '',
			kill: (st.kill_switch as boolean) ?? true,
			seed: c.policy.seed ?? false
		};
		editing = c.id;
		autoPicked = '';
		engine = null;
		if (c.kind === 'builtin') {
			const listen = (st.listen_interfaces as string) ?? '0.0.0.0:6881,[::]:6881';
			const m = listen.match(STANDARD_LISTEN);
			engine = {
				port: m ? Number(m[1]) : null,
				listen,
				standard: !!m,
				down: kib(st.download_limit),
				up: kib(st.upload_limit),
				conns: (st.connections_limit as number) ?? 200,
				dht: (st.dht as boolean) ?? true,
				lsd: (st.lsd as boolean) ?? true,
				upnp: (st.upnp as boolean) ?? true,
				enc: (st.encryption as string) ?? 'enabled',
				ratio: c.policy.seed_ratio ?? null,
				minutes: c.policy.seed_minutes ?? null,
				action: c.policy.seed_action ?? 'remove',
				minSeeders: Number(config?.config.search.min_seeders ?? 1)
			};
			engineWas = JSON.stringify(engineSettings(engine));
		}
		if (c.kind === 'builtin')
			get<S['NetworkInterface'][]>('/system/network-interfaces').then((x) => {
				interfaces = x;
				// none chosen yet and exactly one VPN connected: that's the one (Save to use it)
				const vpns = x.filter((n) => n.connected_vpn);
				if (!st.interface && !draft.iface && vpns.length === 1) {
					draft.iface = vpns[0].name;
					autoPicked = vpns[0].name;
				}
			});
	}

	// Torrent clients in the order they're tried; the first enabled, running one is used.
	const torrentClients = $derived(clients.filter((c) => c.kind !== 'direct'));
	const directClients = $derived(clients.filter((c) => c.kind === 'direct'));
	const isUsenet = (c: S['ClientOut']) => c.kind === 'sabnzbd' || c.kind === 'nzbget';
	// The VPN guard's IP check: asked only on Check (it uses an outside service, ipify)
	let ipChecks = $state<Record<string, S['IpCheckOut']>>({});
	async function checkIp(c: S['ClientOut']) {
		busy = `ip-${c.id}`;
		error = '';
		try {
			ipChecks = { ...ipChecks, [c.id]: await post<S['IpCheckOut']>(`/download-clients/${c.id}/ip-check`) };
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}
	const inUse = $derived(torrentClients.find((c) => !isUsenet(c) && c.enabled && c.running)?.id);
	const usenetInUse = $derived(torrentClients.find((c) => isUsenet(c) && c.enabled && c.running)?.id);

	function move(c: S['ClientOut'], by: -1 | 1) {
		const order = [...torrentClients];
		const at = order.findIndex((x) => x.id === c.id);
		const to = at + by;
		if (to < 0 || to >= order.length) return;
		[order[at], order[to]] = [order[to], order[at]];
		// Store the visible order as priorities 1, 2, 3... (only those that change).
		act(`move-${c.id}`, async () => {
			for (const [n, x] of order.entries()) {
				if (x.priority !== n + 1) {
					await patch(`/download-clients/${x.id}`, { priority: n + 1 }, x.etag);
				}
			}
		});
	}

	// The list's order is the indexers' priority (best first): ties between equally good
	// releases go to the higher one.
	function moveIndexer(i: S['IndexerOut'], by: -1 | 1) {
		const ids = indexers.map((x) => x.id);
		const at = ids.indexOf(i.id);
		const to = at + by;
		if (to < 0 || to >= ids.length) return;
		[ids[at], ids[to]] = [ids[to], ids[at]];
		act(`move-${i.id}`, () => post('/indexers/reorder', { ids }));
	}

	function saveIndexer(e: SubmitEvent, i: S['IndexerOut']) {
		e.preventDefault();
		const settings: Record<string, unknown> = {};
		if (FEEDS.includes(i.kind)) settings.url = draft.url;
		if (draft.api_key.trim()) settings.api_key = draft.api_key.trim();
		const body: Record<string, unknown> = { name: draft.name };
		if (Object.keys(settings).length) body.settings = settings;
		act(`save-${i.id}`, () => patch(`/indexers/${i.id}`, body, i.etag), `${draft.name} saved.`).then(
			() => {
				if (!error) editing = null;
			}
		);
	}

	function saveClient(e: SubmitEvent, c: S['ClientOut']) {
		e.preventDefault();
		// The built-in clients have nothing to connect to: only their priority is edited
		// (sending settings would restart the torrent engine for nothing).
		const builtIn = c.kind === 'builtin' || c.kind === 'direct';
		const settings: Record<string, unknown> = { url: draft.url };
		if (c.kind !== 'deluge') settings.username = draft.username || null;
		if (draft.password) settings.password = draft.password;
		const mappings =
			draft.local.trim() && draft.remote.trim()
				? [{ local: draft.local.trim(), client: draft.remote.trim() }]
				: [];
		const folder = draft.folder.trim() || null; // empty: back to the default
		const st = c.settings as Record<string, unknown>;
		// Only touch the engine's settings when they change: that restarts it.
		const bindChanged =
			c.kind === 'builtin' && ((st.interface ?? '') !== draft.iface || (st.kill_switch ?? true) !== draft.kill);
		const seed = c.kind === 'direct' ? {} : { seed: draft.seed };
		const eng = c.kind === 'builtin' ? engine : null;
		const engineNow = eng ? engineSettings(eng) : null;
		const engineChanged = !!engineNow && JSON.stringify(engineNow) !== engineWas;
		const engineSeed = eng
			? { seed_ratio: num(eng.ratio), seed_minutes: num(eng.minutes), seed_action: eng.action }
			: {};
		const body = builtIn
			? {
					...(bindChanged || engineChanged
						? {
								settings: {
									...(engineChanged ? engineNow : {}),
									...(bindChanged ? { interface: draft.iface || null, kill_switch: draft.kill } : {})
								}
							}
						: {}),
					...(c.kind === 'builtin' ? { policy: { ...seed, ...engineSeed } } : {})
				}
			: { settings, policy: { path_mappings: mappings, save_path: folder, ...seed } };
		const seeders = eng && eng.minSeeders !== Number(config?.config.search.min_seeders ?? 1) ? eng.minSeeders : null;
		act(`save-${c.id}`, async () => {
			await patch(`/download-clients/${c.id}`, body, c.etag);
			if (seeders !== null) await patch('/system/config', { search: { min_seeders: seeders } });
		}, `${c.name} saved.`).then(
			() => {
				if (!error) editing = null;
			}
		);
	}

	async function load() {
		try {
			[config, indexers, definitions, clients, destinations, health] = await Promise.all([
				get<{ config: Cfg; overridden: string[] }>('/system/config'),
				get<S['IndexerOut'][]>('/indexers'),
				get<S['DefinitionOut'][]>('/indexer-definitions'),
				get<S['ClientOut'][]>('/download-clients'),
				get<S['DestinationOut'][]>('/destinations'),
				get<S['HealthReport']>('/system/health')
			]);
			session.health = health; // keep the header's badge in step
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
		get<S['NamingOptionsOut']>('/library/naming-options').then((o) => (namingOptions = o));
		get<S['UpdateOut']>('/system/updates').then((u) => (update = u)).catch(() => {});
	});

	async function act(key: string, fn: () => Promise<unknown>, done = '') {
		busy = key;
		error = '';
		saved = '';
		try {
			await fn();
			saved = done;
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	// The keys' fields: a saved key shows as the server's mask (sent back as is, it keeps the
	// key); type over it to replace it, clear it and Save to remove it.
	const MASK = '********';
	const shown = (v: unknown) => (v ? MASK : '');
	const keysNow = () => ({
		tmdb: shown(config?.config.tmdb.api_key),
		tvdb: shown(config?.config.tvdb?.api_key),
		pin: shown(config?.config.tvdb?.pin)
	});
	function showKeys() {
		const k = keysNow();
		tmdbKey = k.tmdb;
		tvdbKey = k.tvdb;
		tvdbPin = k.pin;
	}
	let keysShown = false; // filled in once the settings load; after that, on each key Save
	$effect(() => {
		if (config && !keysShown) {
			keysShown = true;
			showKeys();
		}
	});
	const saveTmdb = (e: SubmitEvent) => {
		e.preventDefault();
		const key = tmdbKey.trim() || null;
		act('tmdb', () => patch('/system/config', { tmdb: { api_key: key } }), key ? tx.tmdb_key_saved : tx.tmdb_key_removed).then(
			showKeys
		);
	};

	// Install (the desktop app): the tray downloads it, restarts Fetchbox; the page reloads
	// once the new version answers.
	let installing = $state<string | null>(null);
	let installNote = $state('');
	async function installUpdate() {
		if (!update) return;
		const from = update.current;
		installNote = '';
		try {
			installing = (await post<S['InstallOut']>('/system/updates/install')).version;
		} catch (e) {
			installNote = e instanceof ApiError ? e.message : String(e);
			return;
		}
		const started = Date.now();
		const tick = async () => {
			try {
				if ((await get<S['StatusInfo']>('/system/status')).version !== from) {
					location.reload();
					return;
				}
			} catch {
				// restarting: not answering for a moment
			}
			if (Date.now() - started > 5 * 60_000) {
				installing = null;
				installNote = tx.update_taking_long;
				return;
			}
			setTimeout(tick, 3000);
		};
		setTimeout(tick, 5000);
	}

	const checkNow = () =>
		act('check-updates', async () => {
			update = await get<S['UpdateOut']>('/system/updates', { fresh: true });
		});

	const setUpdates = (on: boolean) =>
		act('updates', async () => {
			await patch('/system/config', { updates: { check: on } });
			update = await get<S['UpdateOut']>('/system/updates', { fresh: true });
		});

	const saveTvdb = (e: SubmitEvent) => {
		e.preventDefault();
		const key = tvdbKey.trim() || null;
		// no key: no PIN either
		const tvdb = { api_key: key, pin: key ? tvdbPin.trim() || null : null };
		act('tvdb', () => patch('/system/config', { tvdb }), key ? tx.tvdb_key_saved : tx.tvdb_key_removed).then(showKeys);
	};

	const test = (kind: 'indexers' | 'download-clients', id: string) =>
		act(`test-${id}`, async () => {
			tests[id] = await post<S['TestResult']>(`/${kind}/${id}/test`);
		});

	// Indexers given as an address and an API key
	const FEEDS = ['prowlarr', 'torznab', 'newznab'];
	const FEED_NAMES: Record<string, string> = { prowlarr: 'Prowlarr', torznab: 'Torznab', newznab: 'Newznab' };

	function addIndexer(e: SubmitEvent) {
		e.preventDefault();
		const n = newIndexer;
		const body =
			FEEDS.includes(n.kind)
				? {
						kind: n.kind,
						name: n.name || FEED_NAMES[n.kind],
						settings: { url: n.url, api_key: n.api_key || null }
					}
				: {
						kind: 'definition',
						name: n.name || definitions.find((d) => d.slug === n.definition)?.name,
						settings: { definition: n.definition, ...(n.api_key ? { api_key: n.api_key } : {}) }
					};
		act('add-indexer', () => post('/indexers', body), tx.indexer_added).then(() => {
			if (!error) newIndexer = { kind: 'prowlarr', name: '', url: '', api_key: '', definition: '' };
		});
	}

	function addClient(e: SubmitEvent) {
		e.preventDefault();
		const n = newClient;
		const settings: Record<string, string> = { url: n.url };
		if (n.kind === 'sabnzbd') settings.api_key = n.api_key;
		else {
			if (n.username) settings.username = n.username;
			if (n.password) settings.password = n.password;
		}
		act('add-client', () => post('/download-clients', { kind: n.kind, name: n.name, settings }), tx.client_added).then(
			() => {
				if (!error) newClient = { kind: 'qbittorrent', name: '', url: '', username: '', password: '', api_key: '' };
			}
		);
	}

	// A dot on a tab with something to fix (from Health: each problem says where).
	const tabOf = (url: string | null | undefined): Tab | null => {
		const m = url?.match(/^\/settings\/([a-z-]+)/);
		return m && isTab(m[1]) ? m[1] : null;
	};
	const attention = $derived(
		new Set((health?.checks ?? []).filter((c) => c.status !== 'ok').map((c) => tabOf(c.fix_url) ?? 'general'))
	);

	const tone = (s: string) => (s === 'ok' || s === 'online' ? 'ok' : s === 'warning' || s === 'low_space' || s === 'degraded' ? 'warn' : 'error');
	const defn = $derived(definitions.find((d) => d.slug === newIndexer.definition));
	const needsKey = $derived(defn?.settings.some((s) => s.name === 'api_key') ?? false);
</script>

<main>
	<h1>{tx.settings_2}</h1>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if saved}<p class="notice">{saved}</p>{/if}

	<div class="layout">
	<nav class="tabs" aria-label={tx.settings_2}>
		{#each TABS as [k] (k)}{@const label = TAB_LABEL[k]}
			<a href="/settings/{k}" class:active={tab === k} aria-current={tab === k ? 'page' : undefined}
				>{label}{#if attention.has(k)}<span class="dot" title={tx.something_here_needs_attention}></span>{/if}</a
			>
		{/each}
	</nav>
	<div class="panes">
	<div hidden={tab !== 'general'}>
	<p class="muted small setup-again">{tx.new_here_or_starting_over} <a href="/setup">{tx.run_the_setup}</a>{tx.library_folders_an_indexer_downloads_and}</p>
	{#if session.host}
		<section id="computer">
			<h2>{tx.this_computer}</h2>
			<div class="card">
				<table class="about">
					<tbody>
						<tr>
							<td class="w muted">{tx.running_on}</td>
							<td>
								<strong>{session.host.name}</strong>
								{session.host.wsl_distro
									? tx.linux_wsl_windows(session.host.wsl_distro)
									: tx.dot_os(session.host.os)}
								<div class="muted small">
									{tx.every_folder_in_these_settings_is}
								</div>
							</td>
						</tr>
						<tr><td class="w muted">{tx.fetchbox_data}</td><td><Path path={session.host.data_dir} /></td></tr>
						<tr>
							<td class="w muted">{tx.version}</td>
							<td>
								{update?.current ?? ''}
								{#if update?.update_available}
									<a class="badge warn" href={update.url} target="_blank" rel="noreferrer">{tx.update_available(update.latest)}</a>
									{#if update.can_install}
										<button class="small primary" onclick={installUpdate} disabled={!!installing}>
											{installing ? tx.installing_restarts(installing) : tx.install_version(update.latest)}
										</button>
									{/if}
								{:else if update?.checked}
									<span class="muted small">{tx.up_to_date}</span>
								{:else if update?.error}
									<span class="muted small">· {update.error}</span>
								{/if}
								{#if (config?.config.updates?.check ?? true) && !installing}
									<button class="small" onclick={checkNow} disabled={busy === 'check-updates'}>
										{busy === 'check-updates' ? tx.checking_ellipsis : tx.check_now}
									</button>
								{/if}
								{#if installNote}<div class="small">{installNote}</div>{/if}
								<label class="muted small inline-check"
									><input type="checkbox" checked={config?.config.updates?.check ?? true}
										onchange={(e) => setUpdates(e.currentTarget.checked)} /> {tx.check_for_updates_asks_github}</label
								>
							</td>
						</tr>
						<tr>
							<td class="w muted">{tx.problems}</td>
							<td>
								<a class="button small" href="/api/v1/system/diagnostics" download>{tx.download_diagnostics}</a>
								<div class="muted small">{tx.a_zip_for_bug_reports_versions}</div>
							</td>
						</tr>
					</tbody>
				</table>
			</div>
		</section>
	{/if}

	<section id="health">
		<h2>{tx.health}</h2>
		{#if health}
			<div class="card">
				<table class="health">
					<tbody>
						{#each health.checks as c (c.name)}
							<tr>
								<td class="w"><span class="badge {tone(c.status)}">{c.status}</span></td>
								<td class="w"><strong>{CHECKS[c.name] ?? c.name.replace(/_/g, ' ').replace(/^./, (m) => m.toUpperCase())}</strong></td>
								<td class="small">{srv(c.message)}</td>
								<td class="w">{#if c.status !== 'ok' && c.fix_url}<a href={c.fix_url}>{tx.fix}</a>{/if}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>

	<section id="api-keys">
		<h2>{tx.api_keys}</h2>
		{#if tab === 'general'}<KeysCard />{/if}
	</section>
	</div>

	<div hidden={tab !== 'sources'}>
	<section id="tmdb">
		<h2>{tx.api_keys}</h2>
		<!-- the optional keys, TMDB's and TVDB's alike; without one, what's used instead -->
		{#if config && !config.config.tmdb.api_key}
			<!-- without a key it already works: say where it all comes from (with one, the TMDB card says so) -->
			<p class="small intro">
				<span class="ok-text">✓</span> <strong>{tx.using_tvmaze_and_wikidata_no_key}</strong>
				{tx.shows_come_from} <a href="https://www.tvmaze.com" target="_blank" rel="noreferrer">{tx.tvmaze}</a>{tx.movies_from}
				<a href={localUrl('https://www.wikidata.org')} target="_blank" rel="noreferrer">{tx.wikidata}</a> {tx.and_wikipedia_music_from_deezer_and}
			</p>
		{/if}
		<form class="card stack" onsubmit={saveTmdb}>
			<p class="muted small">
				<strong>{tx.posters_for_every_movie_optional}</strong> {tx.a_free_key_from_tmdb_the} <a href={localUrl('https://www.themoviedb.org/settings/api')} target="_blank" rel="noreferrer">{tx.themoviedb_org_settings_api}</a>
				{tx.the_api_key_or_the_longer}
			</p>
			{#if config?.overridden.includes('tmdb.api_key')}
				<p class="notice warn">{tx.the_key_is_set_by_the}</p>
			{:else}
				<div class="row key-row">
					<label class="field grow">
						<span>{tx.tmdb_api_key}</span>
						<input type="password" bind:value={tmdbKey} autocomplete="off" />
					</label>
					<button class="primary" disabled={tmdbKey.trim() === keysNow().tmdb || busy === 'tmdb'}>{tx.save}</button>
				</div>
			{/if}
		</form>
		<form class="card stack tvdb" style:margin-top="0.75rem" onsubmit={saveTvdb}>
			<p class="muted small">
				<strong>{tx.anime_optional}</strong> {tx.releases_numbered_by_absolute_episode_show}
				<a href="https://thetvdb.com/api-information" target="_blank" rel="noreferrer">{tx.thetvdb_com_api_information}</a>
				{tx.a_personal_key_also_needs_your}
			</p>
			<div class="row key-row">
				<label class="field grow">
					<span>{tx.tvdb_api_key}</span>
					<input type="password" bind:value={tvdbKey} autocomplete="off" />
				</label>
				<label class="field pin">
					<span>{tx.pin} <span class="muted">{tx.if_needed}</span></span>
					<input type="password" bind:value={tvdbPin} autocomplete="off" />
				</label>
				<button class="primary" disabled={(tvdbKey.trim() === keysNow().tvdb && tvdbPin.trim() === keysNow().pin) || busy === 'tvdb'}>{tx.save}</button>
			</div>
		</form>
	</section>

	<section id="indexers">
		<h2>{tx.indexers}</h2>
		<!-- none yet: just the form below (Health says what's missing) -->
		{#if indexers.length}
			<div class="card table-wrap">
				<table>
					<thead><tr><th>{tx.name}</th><th>{tx.kind}</th><th>{tx.status}</th><th></th></tr></thead>
					<tbody>
						{#each indexers as i, n (i.id)}
							<tr>
								<td>
									<div class="row">
										<div class="order">
											<button class="tiny" title={tx.move_up_2} aria-label={tx.move_up(i.name)} onclick={() => moveIndexer(i, -1)} disabled={!!busy || n === 0}>▲</button>
											<button class="tiny" title={tx.move_down_2} aria-label={tx.move_down(i.name)} onclick={() => moveIndexer(i, 1)} disabled={!!busy || n === indexers.length - 1}>▼</button>
										</div>
										<strong>{i.name}</strong>
									</div>
								</td>
								<td class="muted">{i.kind === 'definition' ? (i.settings.definition as string) : i.kind}</td>
								<td class="small">
									{#if !i.enabled}<span class="badge">{tx.disabled}</span>
									{:else if i.disabled_until}<span class="badge warn" title={i.last_error ?? ''}>{tx.backing_off}</span>
									{:else}<span class="badge ok">{tx.enabled}</span>{/if}
									{#if tests[i.id]}<div class={tests[i.id].ok ? 'okt' : 'errt'}>{srv(tests[i.id].message)}</div>{/if}
								</td>
								<td><div class="row end">
									<button class="small" onclick={() => (editing === i.id ? (editing = null) : editIndexer(i))} disabled={!!busy}>
										{editing === i.id ? tx.cancel : tx.edit}
									</button>
									<button class="small" onclick={() => test('indexers', i.id)} disabled={!!busy}>{tx.test}</button>
									<button class="small" onclick={() => act(i.id, () => patch(`/indexers/${i.id}`, { enabled: !i.enabled }, i.etag))} disabled={!!busy}>
										{i.enabled ? tx.disable : tx.enable}
									</button>
									{#if !i.permanent}<button class="small danger" onclick={async () => (await ask(tx.remove_name_confirm(i.name), tx.remove, true)) && act(i.id, () => del(`/indexers/${i.id}`, undefined, i.etag))} disabled={!!busy}>{tx.remove}</button>{/if}
								</div></td>
							</tr>
							{#if editing === i.id}
								<tr class="editrow">
									<td colspan="4">
										<form class="row" onsubmit={(e) => saveIndexer(e, i)}>
											<label>{tx.name} <input bind:value={draft.name} required /></label>
											{#if FEEDS.includes(i.kind)}
												<label class="grow">{tx.url} <input bind:value={draft.url} required placeholder={tx.http_localhost_9696_3} /></label>
											{/if}
											<label>{tx.api_key} <input type="password" bind:value={draft.api_key} placeholder={tx.unchanged} autocomplete="off" /></label>
											<button class="primary" disabled={!!busy}>{tx.save}</button>
										</form>
										<p class="muted small hint">{tx.leave_the_api_key_empty_to}</p>
									</td>
								</tr>
							{/if}
						{/each}
					</tbody>
				</table>
			</div>
			<p class="muted small hint">
				{tx.every_enabled_indexer_is_searched_when}
			</p>
		{/if}
		<form class="card stack add" onsubmit={addIndexer}>
			<strong>{tx.add_an_indexer}</strong>
			<!-- labelled fields on a grid: the kind and the address across, name and key side by side -->
			<div class="add-grid">
				<label class="field across">
					<span>{tx.kind}</span>
					<select bind:value={newIndexer.kind}>
						<option value="prowlarr">{tx.prowlarr_all_its_indexers}</option>
						<option value="torznab">{tx.torznab_feed_jackett_one_prowlarr_indexer}</option>
						<option value="newznab">{tx.newznab_a_usenet_indexer}</option>
						<option value="definition">{tx.built_in_definition}</option>
					</select>
				</label>
				{#if newIndexer.kind === 'definition'}
					<label class="field across">
						<span>{tx.definition}</span>
						<select bind:value={newIndexer.definition} required>
							<option value="" disabled>{tx.choose}</option>
							{#each definitions as d (d.slug)}<option value={d.slug}>{d.name}</option>{/each}
						</select>
					</label>
				{/if}
				<label class="field">
					<span>{tx.name}</span>
					<input placeholder={tx.e_g_prowlarr} bind:value={newIndexer.name} />
				</label>
				{#if FEEDS.includes(newIndexer.kind) || needsKey}
					<label class="field">
						<span>{tx.api_key}</span>
						<input type="password" bind:value={newIndexer.api_key} autocomplete="off" />
					</label>
				{/if}
				{#if newIndexer.kind === 'prowlarr'}
					<label class="field across">
						<span>{tx.address}</span>
						<input placeholder={tx.e_g_http_192_168_1} bind:value={newIndexer.url} required />
					</label>
				{:else if newIndexer.kind === 'torznab'}
					<label class="field across">
						<span>{tx.torznab_url}</span>
						<input bind:value={newIndexer.url} required />
					</label>
				{:else if newIndexer.kind === 'newznab'}
					<label class="field across">
						<span>{tx.address}</span>
						<input placeholder={tx.e_g_https_api_nzbgeek_info} bind:value={newIndexer.url} required />
					</label>
				{/if}
			</div>
			{#if newIndexer.kind === 'prowlarr'}
				<p class="muted small">
					{tx.the_address_you_open_prowlarr_at}
				</p>
			{:else if newIndexer.kind === 'newznab'}
				<p class="muted small">
					{tx.a_usenet_indexer_s_address_and}
				</p>
			{/if}
			{#if defn}<p class="muted small">{defn.description}</p>{/if}
			<div class="row add-end">
				<button class="primary" disabled={busy === 'add-indexer'}>{tx.add_indexer}</button>
			</div>
		</form>
	</section>

	<section id="download-clients">
		<h2>{tx.download_clients}</h2>
		<div class="card table-wrap">
			<table>
				<thead><tr><th>{tx.name}</th><th>{tx.kind}</th><th>{tx.status}</th><th></th></tr></thead>
				<tbody>
					{#each torrentClients as c, n (c.id)}
						<tr>
							<td>
								<div class="row">
									<div class="order">
										<button class="tiny" title={tx.move_up_2} aria-label={tx.move_up(c.name)} onclick={() => move(c, -1)} disabled={!!busy || n === 0}>▲</button>
										<button class="tiny" title={tx.move_down_2} aria-label={tx.move_down(c.name)} onclick={() => move(c, 1)} disabled={!!busy || n === torrentClients.length - 1}>▼</button>
									</div>
									<strong>{srv(c.name)}</strong>
									{#if c.id === inUse}<span class="badge info">{tx.used_for_torrents}</span>{/if}
									{#if c.id === usenetInUse}<span class="badge info">{tx.used_for_usenet}</span>{/if}
								</div>
								<div class="muted small where">
									{#if c.kind === 'builtin'}{tx.saves_into_each_library_folder}{:else if c.saves_to}{tx.saves_to} <Path path={c.saves_to} />{:else}{tx.saves_to_s_own_download_folder(c.name)}{/if}
									· {isUsenet(c) ? tx.removed_once_filed : c.policy.seed ? tx.keeps_seeding : tx.stops_when_downloaded}
								</div>
								{#if c.guard}
									<div class="small guard">
										{#if c.guard.paused}
											<span class="badge warn">{tx.paused}</span> <span class="warn-text">{c.guard.paused}</span>
										{:else if c.guard.interface}
											{#if c.guard.following}
												{tx.only_through_your_vpn} <strong>{c.guard.following}</strong> <span class="muted">{tx.it_reconnected_under_a_new_name(c.guard.interface)}</span>{c.guard.kill_switch ? tx.kill_switch_on : tx.kill_switch_off}
											{:else}
												{tx.only_through} <strong>{c.guard.interface}</strong>{c.guard.address ? '' : tx.iface_down_parens}{c.guard.kill_switch ? tx.kill_switch_on : tx.kill_switch_off}
											{/if}
											<button class="link small" onclick={() => checkIp(c)} disabled={busy === `ip-${c.id}`}>{busy === `ip-${c.id}` ? tx.checking_ellipsis : tx.check}</button>
										{:else}
											<span class="muted">{tx.any_connection_no_vpn_set_edit}</span>
										{/if}
										{#if ipChecks[c.id]}
											{@const k = ipChecks[c.id]}
											<div class={k.protected ? 'okt' : 'errt'}>
												{#if k.protected}{tx.peers_see_not_your_usual_the(k.through_vpn, k.usual)}{:else if !k.through_vpn}{tx.couldn_t_reach_the_internet_through(k.interface)}{:else}{tx.peers_see_your_usual_address_the(k.usual)}{/if}
											</div>
										{/if}
									</div>
								{/if}
							</td>
							<td class="muted">{CLIENT_KINDS[c.kind] ?? c.kind}</td>
							<td class="small">
								<span class="badge {c.enabled ? (c.running ? 'ok' : 'warn') : ''}">{c.enabled ? (c.running ? tx.running : tx.not_running) : tx.disabled}</span>
								{#if tests[c.id]}<div class={tests[c.id].ok ? 'okt' : 'errt'}>{srv(tests[c.id].message)}</div>{/if}
							</td>
							<td><div class="row end">
								<button class="small" onclick={() => (editing === c.id ? (editing = null) : editClient(c))} disabled={!!busy}>
									{editing === c.id ? tx.cancel : tx.edit}
								</button>
								<button class="small" onclick={() => test('download-clients', c.id)} disabled={!!busy}>{tx.test}</button>
								<button class="small" onclick={() => act(c.id, () => patch(`/download-clients/${c.id}`, { enabled: !c.enabled }, c.etag))} disabled={!!busy}>
									{c.enabled ? tx.disable : tx.enable}
								</button>
								{#if c.kind !== 'builtin' && c.kind !== 'direct'}
									<button class="small danger" onclick={async () => (await ask(tx.remove_name_confirm(c.name), tx.remove, true)) && act(c.id, () => del(`/download-clients/${c.id}`, undefined, c.etag))} disabled={!!busy}>{tx.remove}</button>
								{/if}
							</div></td>
						</tr>
						{#if editing === c.id}
							<tr class="editrow">
								<td colspan="4">
									<!-- on a phone the table scrolls sideways: the form stays in view -->
									<div class="edit-inner">
									<form class="row" id="client-{c.id}" onsubmit={(e) => saveClient(e, c)}>
										{#if c.kind !== 'builtin' && c.kind !== 'direct'}
											<label class="grow">{tx.url} <input bind:value={draft.url} required /></label>
											{#if c.kind !== 'deluge'}<label>{tx.username} <input bind:value={draft.username} autocomplete="off" /></label>{/if}
											<label>{tx.password} <input type="password" bind:value={draft.password} placeholder={tx.unchanged} autocomplete="off" /></label>
										{/if}
										{#if c.kind !== 'builtin' && c.kind !== 'direct'}
											<label class="grow">
												{tx.download_folder}
												<input bind:value={draft.folder} placeholder={tx.empty_s_own_folder(c.name)} />
											</label>
										{/if}
										<label class="inline-check" title={tx.off_each_torrent_stops_as_soon}>
											<input type="checkbox" bind:checked={draft.seed} /> {tx.keep_seeding_after_download}
										</label>
										{#if c.kind !== 'builtin'}<button class="primary" disabled={!!busy}>{tx.save}</button>{/if}
									</form>
									{#if c.kind === 'builtin'}
										<div class="mapping">
											<div class="row">
												<label class="grow">
													{tx.only_download_through}
													<select bind:value={draft.iface} onchange={() => (autoPicked = '')}>
														{#if vpnsNow.length}
															<optgroup label={tx.your_vpn_pick_this}>
																{#each vpnsNow as n (n.name)}<option value={n.name}>{tx.vpn_connected(n.name, n.address)}</option>{/each}
															</optgroup>
														{/if}
														<option value="">{tx.any_network_connection_no_vpn_guard}</option>
														{#if otherNow.length}
															<optgroup label={tx.other_connections_not_a_vpn}>
																{#each otherNow as n (n.name)}
																	<option value={n.name}>{n.name}: {n.private_network ? tx.tailscale_not_vpn : n.address}</option>
																{/each}
															</optgroup>
														{/if}
														{#if notConnected.length}
															<optgroup label={tx.not_connected_right_now}>
																{#each notConnected as n (n.name)}<option value={n.name}>{tx.not_connected(n.name)}</option>{/each}
															</optgroup>
														{/if}
														{#if draft.iface && !interfaces.some((n) => n.name === draft.iface)}
															<option value={draft.iface}>{tx.not_found_now(draft.iface)}</option>
														{/if}
													</select>
												</label>
												{#if draft.iface}
													<label class="inline-check"
														><input type="checkbox" bind:checked={draft.kill} /> {tx.pause_all_torrents_if_it_disconnects}</label
													>
												{/if}
											</div>
											<!-- which one, in plain words -->
											{#if interfaces.length}
												{#if vpnsNow.length === 1}
													<p class="vpn-say ok-say">
														{tx.your_vpn_is_connected} <strong>{vpnsNow[0].name}</strong> ({vpnsNow[0].address}).
														{#if draft.iface === vpnsNow[0].name}{autoPicked ? tx.picked_for_you : tx.thats_the_one}{:else}<button class="link" onclick={() => ((draft.iface = vpnsNow[0].name), (autoPicked = ''))}>{tx.use(vpnsNow[0].name)}</button>{/if}
													</p>
												{:else if vpnsNow.length > 1}
													<p class="vpn-say warn-say">
														{tx.more_than_one_vpn_is_connected(vpnsNow.map((n) => n.name).join(', '))}
													</p>
												{:else if interfaces.some((n) => n.vpn)}
													<p class="vpn-say warn-say">
														{tx.your_vpn_isn_t_connected_connect}
													</p>
												{/if}
											{/if}
											<p class="muted small hint">
												{tx.pick_your_vpn_s_connection_to}
											</p>
											{#if interfaces.length && !interfaces.some((n) => n.vpn)}
												<!-- no VPN among this computer's connections: say where it might be -->
												<p class="muted small">
													{tx.no_vpn_here_fetchbox_only_sees}<code>networkingMode=mirrored</code> {tx.under} <code>[wsl2]</code> {tx.in_3} <code>.wslconfig</code>{tx.then}
													<code>wsl --shutdown</code>{tx.a_vpn_on_your_router_has}
												</p>
											{/if}
										</div>
										{#if engine}
											<div class="mapping engine">
												{#if draft.seed}
													<h4>{tx.seeding}</h4>
													<div class="row">
														<label class="narrow">{tx.stop_at_ratio} <input type="number" min="0" step="0.1" bind:value={engine.ratio} placeholder={tx.none} /></label>
														<label class="narrow">{tx.or_after_minutes} <input type="number" min="0" step="1" bind:value={engine.minutes} placeholder={tx.none} /></label>
														<label>{tx.then_2}
															<select bind:value={engine.action}>
																<option value="remove">{tx.remove_the_torrent}</option>
																<option value="pause">{tx.pause_it}</option>
															</select>
														</label>
													</div>
													<p class="muted small hint">{tx.whichever_comes_first_once_it_s}</p>
												{/if}
												<h4>{tx.connections}</h4>
												<div class="row">
													{#if engine.standard}
														<label class="narrow">{tx.port} <input type="number" min="1" max="65535" required bind:value={engine.port} /></label>
													{:else}
														<label class="grow">{tx.listen_on} <input bind:value={engine.listen} required /></label>
													{/if}
													<label class="narrow">{tx.download_limit_kib_s} <input type="number" min="0" bind:value={engine.down} placeholder={tx.none} /></label>
													<label class="narrow">{tx.upload_limit_kib_s} <input type="number" min="0" bind:value={engine.up} placeholder={tx.none} /></label>
													<label class="narrow">{tx.most_connections} <input type="number" min="10" max="5000" required bind:value={engine.conns} /></label>
													<label>{tx.encryption}
														<select bind:value={engine.enc}>
															<option value="enabled">{tx.prefer_encrypted}</option>
															<option value="forced">{tx.encrypted_only}</option>
															<option value="disabled">{tx.off}</option>
														</select>
													</label>
												</div>
												<div class="row checks">
													<label class="inline-check"><input type="checkbox" bind:checked={engine.dht} /> {tx.dht}</label>
													<label class="inline-check"><input type="checkbox" bind:checked={engine.lsd} /> {tx.local_peer_discovery}</label>
													<label class="inline-check"><input type="checkbox" bind:checked={engine.upnp} /> {tx.upnp_nat_pmp_port_mapping}</label>
												</div>
												<p class="muted small hint">
													{tx.peers_connect_to_the_port_forward}
												</p>
												<h4>{tx.search}</h4>
												<div class="row">
													<label class="narrow">{tx.fewest_seeders} <input type="number" min="0" required bind:value={engine.minSeeders} disabled={config?.overridden.includes('search.min_seeders')} /></label>
												</div>
												<p class="muted small hint">
													{tx.a_torrent_with_fewer_seeders_than}
												</p>
											</div>
										{/if}
										<div class="row engine-save"><button class="primary" form="client-{c.id}" disabled={!!busy}>{tx.save}</button></div>
									{/if}
									{#if c.kind !== 'builtin' && c.kind !== 'direct'}
									<div class="mapping">
										<p class="muted small hint">
											<strong>{tx.path_mapping}</strong>{tx.only_if_this_client_runs_on}
										</p>
										<div class="row">
											<label class="grow">{tx.fetchbox_path} <input bind:value={draft.local} placeholder={tx.srv_torrents} /></label>
											<label class="grow">{tx.client_path} <input bind:value={draft.remote} placeholder={tx.users_me_torrents} /></label>
										</div>
									</div>
									{/if}
									{#if c.kind === 'builtin'}
										<p class="muted small hint">{tx.downloads_go_into_the_library_folder} <strong>{tx.keep_seeding}</strong> {tx.on_torrents_go_on_sharing_from}</p>
									{:else}
										<p class="muted small hint">{tx.the_download_folder_applies_to_new} <strong>{tx.keep_seeding}</strong> {tx.off_each_torrent_is_removed_from(c.name)}</p>
									{/if}
									</div>
								</td>
							</tr>
						{/if}
					{/each}
					{#each directClients as c (c.id)}
						<tr class="direct">
							<td><div class="row"><span class="order"></span><strong>{srv(c.name)}</strong>
								{#if c.enabled && c.running}<span class="badge">{tx.used_for_direct_files}</span>{/if}</div>
								<div class="muted small where">{tx.saves_into_each_library_folder}</div></td>
							<td class="muted">{CLIENT_KINDS[c.kind] ?? c.kind}</td>
							<td class="small">
								<span class="badge {c.enabled ? (c.running ? 'ok' : 'warn') : ''}">{c.enabled ? (c.running ? tx.running : tx.not_running) : tx.disabled}</span>
								{#if tests[c.id]}<div class={tests[c.id].ok ? 'okt' : 'errt'}>{srv(tests[c.id].message)}</div>{/if}
							</td>
							<td><div class="row end">
								<button class="small" onclick={() => (editing === c.id ? (editing = null) : editClient(c))} disabled={!!busy}>
				{editing === c.id ? tx.cancel : tx.edit}
			</button>
			<button class="small" onclick={() => test('download-clients', c.id)} disabled={!!busy}>{tx.test}</button>
								<button class="small" onclick={() => act(c.id, () => patch(`/download-clients/${c.id}`, { enabled: !c.enabled }, c.etag))} disabled={!!busy}>
									{c.enabled ? tx.disable : tx.enable}
								</button>
							</div></td>
						</tr>
	{#if editing === c.id}
		<tr class="editrow">
			<td colspan="4">
				<p class="muted small hint">
					{tx.direct_downloads_go_into_the_library}
				</p>
			</td>
		</tr>
	{/if}
{/each}
				</tbody>
			</table>
		</div>
		<p class="muted small hint">
			{tx.torrents_go_to_the_first_torrent}
		</p>
		<form class="card stack add" onsubmit={addClient}>
			<strong>{tx.add_a_download_client}</strong>
			<p class="muted small">{tx.optional_the_built_in_engine_works}</p>
			<!-- labelled fields on a grid, like Add an indexer: kind and name, the address across, sign-in -->
			<div class="add-grid">
				<label class="field">
					<span>{tx.kind}</span>
					<select bind:value={newClient.kind}>
						<optgroup label={tx.torrents}>
							<option value="qbittorrent">{tx.qbittorrent}</option>
							<option value="transmission">{tx.transmission}</option>
							<option value="deluge">{tx.deluge}</option>
						</optgroup>
						<optgroup label={tx.usenet}>
							<option value="sabnzbd">{tx.sabnzbd}</option>
							<option value="nzbget">{tx.nzbget}</option>
						</optgroup>
					</select>
				</label>
				<label class="field">
					<span>{tx.name}</span>
					<input placeholder={tx.eg(CLIENT_KINDS[newClient.kind])} bind:value={newClient.name} required />
				</label>
				<label class="field across">
					<span>{tx.address}</span>
					<input placeholder={tx.eg_localhost({ sabnzbd: 8080, nzbget: 6789, transmission: 9091, deluge: 8112 }[newClient.kind] ?? 8080)} bind:value={newClient.url} required />
				</label>
				{#if newClient.kind === 'sabnzbd'}
					<label class="field across">
						<span>{tx.api_key}</span>
						<input type="password" bind:value={newClient.api_key} autocomplete="off" required />
					</label>
				{:else}
					{#if newClient.kind !== 'deluge'}
						<label class="field">
							<span>{tx.username}</span>
							<input bind:value={newClient.username} autocomplete="off" />
						</label>
					{/if}
					<label class="field" class:across={newClient.kind === 'deluge'}>
						<span>{tx.password}</span>
						<input type="password" bind:value={newClient.password} autocomplete="off" />
					</label>
				{/if}
			</div>
			{#if newClient.kind === 'sabnzbd'}
				<p class="muted small">{tx.sabnzbd_s_api_key_is_under}</p>
			{:else if newClient.kind === 'nzbget'}
				<p class="muted small">{tx.nzbget_s_controlusername_and_controlpassword_set}</p>
			{/if}
			<div class="row add-end"><button class="primary" disabled={busy === 'add-client'}>{tx.add_4}</button></div>
		</form>
	</section>
	</div>

	<div hidden={tab !== 'library'}>
	<section id="library">
		<h2>{tx.library}</h2>
		<p class="muted small">
			{tx.where_finished_downloads_go_and_how} <a href="/library/migrate">{tx.move_your_library_over}</a>.
		</p>
		{#if namingOptions}
			<div class="libs">
				{#each ['movie', 'series'] as const as kind (kind)}
					<LibraryCard {kind} dest={destinations.find((d) => d.media_kind === kind && d.is_default) ?? destinations.find((d) => d.media_kind === kind)} options={namingOptions} onChanged={load} />
				{/each}
				<MusicFolderCard
					dest={destinations.find((d) => d.media_kind === 'music' && d.is_default) ?? destinations.find((d) => d.media_kind === 'music')}
					onChanged={load}
				/>
				<SubtitlesCard />
				<LibraryCheckCard />
			</div>
		{/if}
	</section>
	</div>

	<div hidden={tab !== 'rules'}>
	<section id="rules">
		<h2>{tx.download_rules}</h2>
		<p class="muted small">{tx.what_gets_downloaded_in_one_place}</p>
		{#if tab === 'rules'}<DownloadRules />{/if}
	</section>
	</div>

	<div hidden={tab !== 'connections'}>
	<section id="media-servers">
		<h2>{tx.media_servers}</h2>
		<MediaServersCard {destinations} />
	</section>

	<section id="watchlist">
		<h2>{tx.watchlists}</h2>
		<PlexWatchlistCard />
	</section>

	<section id="notifications">
		<h2>{tx.notifications}</h2>
		<NotificationsCard />
	</section>
	</div>

	<div hidden={tab !== 'users'}>
	<section id="users">
		<h2>{tx.users}</h2>
		{#if tab === 'users'}<UsersCard />{/if}
	</section>
	</div>

	<div hidden={tab !== 'network'}>
	<section id="network">
		<h2>{tx.network}</h2>
		<NetworkCard />
	</section>
	</div>

	<div hidden={tab !== 'plugins'}>
	<section id="plugins">
		<h2>{tx.plugins}</h2>
		<PluginsCard />
	</section>
	</div>

	<div hidden={tab !== 'data'}>
	<section id="backups">
		<h2>{tx.backups}</h2>
		{#key resets}<BackupsCard />{/key}
	</section>

	<section id="move-settings">
		<h2>{tx.move_settings}</h2>
		<ConfigTransferCard />
	</section>

	<section id="logs">
		<h2>{tx.logs}</h2>
		<div class="card stack">
			<p class="muted small">
				{tx.what_fetchbox_is_doing_and_what}
			</p>
			<div class="row">
				<a class="button primary" href="/logs">{tx.open_live_logs}</a>
				<a class="button" href="/api/v1/system/logs/download" download>{tx.download_logs}</a>
			</div>
		</div>
	</section>

	<section id="delete-all-data">
		<h2 class="danger-title">{tx.delete_all_data}</h2>
		<ResetDataCard ondone={() => (resets++, load())} />
	</section>
	</div>
	</div>
	</div>
</main>

<style>
	.layout {
		display: grid;
		grid-template-columns: 11rem minmax(0, 1fr);
		gap: 1.5rem;
		align-items: start;
	}
	.tabs {
		display: flex;
		flex-direction: column;
		gap: 2px;
		position: sticky;
		top: 4.5rem;
	}
	.tabs a {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.5rem 0.75rem;
		border-radius: var(--radius);
		color: var(--muted);
		text-decoration: none;
		white-space: nowrap;
	}
	.tabs a:hover {
		color: var(--text);
		background: var(--surface-2);
	}
	.tabs a.active {
		color: var(--text);
		background: var(--surface-2);
		font-weight: 600;
	}
	.panes > div > section:first-child > :global(h2) {
		margin-top: 0.45rem;
	}
	.dot {
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 50%;
		background: var(--warn);
		flex: none;
	}
	@media (max-width: 760px) {
		.layout {
			grid-template-columns: minmax(0, 1fr);
			gap: 1rem;
		}
		/* phones: every section in view, wrapping onto more lines (a row that scrolled
		   sideways hid what was past the edge, Download rules among them) */
		.tabs {
			flex-direction: row;
			flex-wrap: wrap;
			gap: 0.35rem;
			position: static;
		}
		.tabs a {
			padding: 0.35rem 0.7rem;
			border: 1px solid var(--border);
		}
		.tabs a.active {
			border-color: var(--accent);
		}
	}
	.vpn-say {
		margin: 0.5rem 0 0;
		padding: 0.5rem 0.75rem;
		border-radius: var(--radius);
		font-size: 0.9rem;
	}
	.ok-say {
		background: var(--ok-bg);
		color: var(--text);
	}
	.warn-say {
		background: var(--warn-bg);
		color: var(--text);
	}
	.intro {
		margin: 0 0 0.75rem;
	}
	.ok-text {
		color: var(--ok);
	}
	.inline-check {
		display: flex;
		gap: 0.4rem;
		align-items: center;
		align-self: flex-end;
	}
	section {
		margin-bottom: 1.5rem;
	}
	.libs {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 1rem;
	}
	.grow {
		flex: 1;
		min-width: 14rem;
	}
	.add {
		margin-top: 0.75rem;
		gap: 0.5rem;
	}
	.add p {
		margin: 0;
	}
	.w {
		width: 1%;
		white-space: nowrap;
	}
	/* This computer: long values (a path, the install button's words) wrap in the card; on
	   phones each label sits above its value */
	.about td {
		overflow-wrap: anywhere;
	}
	.about button,
	.about .badge {
		white-space: normal;
		max-width: 100%;
		text-align: left;
	}
	@media (max-width: 640px) {
		.about tr {
			display: block;
			padding: 0.6rem 0;
			border-bottom: 1px solid var(--border);
		}
		.about tr:last-child {
			border-bottom: none;
		}
		.about td {
			display: block;
			width: auto;
			padding: 0;
			border: none;
		}
		.about td.w {
			padding-bottom: 0.25rem;
			font-size: 0.85rem;
		}
	}
	/* small phones: a check's badge and name on one line, its message below */
	@media (max-width: 480px) {
		.health tr {
			display: grid;
			grid-template-columns: auto 1fr auto;
			column-gap: 0.6rem;
			align-items: baseline;
			padding: 0.5rem 0;
			border-bottom: 1px solid var(--border);
		}
		.health tr:last-child {
			border-bottom: none;
		}
		.health td {
			padding: 0;
			border: none;
			width: auto;
		}
		.health td:nth-child(3) {
			grid-column: 1 / -1;
			grid-row: 2;
			padding-top: 0.2rem;
		}
		.health td:nth-child(4) {
			grid-column: 3;
			grid-row: 1;
		}
	}
	/* phones: the check's name may wrap, so its message keeps room */
	@media (max-width: 640px) {
		.health td.w:nth-child(2) {
			white-space: normal;
			min-width: 6rem;
		}
	}
	.end {
		justify-content: flex-end;
	}
	.order {
		display: inline-flex;
		flex-direction: column;
		gap: 2px;
		width: 1.6rem;
	}
	.tiny {
		padding: 0 0.3rem;
		font-size: 0.6rem;
		line-height: 1.3;
	}
	.where {
		margin: 0.2rem 0 0 2.1rem;
	}
	.mapping {
		margin-top: 0.6rem;
	}
	.engine h4 {
		margin: 0.9rem 0 0.3rem;
		font-size: 0.95rem;
	}
	.engine .checks {
		margin-top: 0.4rem;
	}
	.engine-save {
		margin-top: 0.75rem;
	}
	tr.direct td {
		color: var(--muted);
	}
	.editrow td {
		background: var(--surface-2);
	}
	#download-clients .table-wrap {
		container-type: inline-size;
	}
	.edit-inner {
		position: sticky;
		left: 0.75rem;
		max-width: calc(100cqw - 1.5rem);
	}
	.editrow form {
		align-items: end;
	}
	.narrow input {
		width: 6.5rem;
	}
	.hint {
		margin: 0.4rem 0 0;
	}
	.okt {
		color: var(--ok);
	}
	.errt {
		color: var(--error);
	}
	.danger-title {
		color: var(--error);
	}
	button.link {
		border: 0;
		background: none;
		padding: 0;
		font: inherit;
		color: var(--accent);
		cursor: pointer;
	}
	button.link:hover {
		text-decoration: underline;
	}
	/* TMDB / TVDB keys: labelled fields, Save beside them */
	.key-row {
		align-items: end;
	}
	.key-row .field {
		display: grid;
		gap: 0.25rem;
		min-width: 0;
	}
	.key-row .field > span {
		font-size: 0.85rem;
		font-weight: 600;
	}
	.key-row .field.grow {
		flex: 1 1 14rem;
	}
	.key-row .pin {
		flex: 0 1 11rem;
	}
	.key-row input {
		width: 100%;
		box-sizing: border-box;
	}
	.guard {
		margin: 0.2rem 0 0 2.1rem; /* under the name, like the line above it */
	}
	.warn-text {
		color: var(--warn, #d9a441);
	}
	/* Add an indexer: labelled fields, two columns (one on phones) */
	.add-grid {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 0.6rem 0.8rem;
	}
	.add-grid .across {
		grid-column: 1 / -1;
	}
	.add-grid .field {
		display: grid;
		gap: 0.25rem;
		min-width: 0;
	}
	.add-grid .field > span {
		font-size: 0.85rem;
		font-weight: 600;
	}
	.add-grid input,
	.add-grid select {
		width: 100%;
		box-sizing: border-box;
	}
	.add-end {
		justify-content: flex-end;
	}
	@media (max-width: 560px) {
		.add-grid {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
