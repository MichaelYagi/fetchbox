<script lang="ts">
	import { ask } from '#lib/dialogs.svelte.ts';
	const CLIENT_KINDS: Record<string, string> = { builtin: 'Built-in engine', direct: 'Direct', qbittorrent: 'qBittorrent', transmission: 'Transmission', deluge: 'Deluge', sabnzbd: 'SABnzbd', nzbget: 'NZBGet' };
	const CHECKS: Record<string, string> = { database: 'Database', indexers: 'Indexers', library_files: 'Library files', metadata: 'Movie and show information', plugins: 'Plugins', secrets_key: 'Secrets key', storage: 'Library folders', torrent_engine: 'Torrent engine', download_clients: 'Download clients', media_servers: 'Media servers', disk_space: 'Disk space' };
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
		act('tmdb', () => patch('/system/config', { tmdb: { api_key: key } }), key ? 'TMDB key saved.' : 'TMDB key removed: using TVmaze and Wikidata.').then(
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
				installNote = "It's taking longer than expected: look at the Fetchbox tray menu on the computer it runs on.";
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
		act('tvdb', () => patch('/system/config', { tvdb }), key ? 'TVDB key saved.' : 'TVDB key removed.').then(showKeys);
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
		act('add-indexer', () => post('/indexers', body), 'Indexer added.').then(() => {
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
		act('add-client', () => post('/download-clients', { kind: n.kind, name: n.name, settings }), 'Client added.').then(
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
	<h1>Settings</h1>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if saved}<p class="notice">{saved}</p>{/if}

	<div class="layout">
	<nav class="tabs" aria-label="Settings">
		{#each TABS as [k, label] (k)}
			<a href="/settings/{k}" class:active={tab === k} aria-current={tab === k ? 'page' : undefined}
				>{label}{#if attention.has(k)}<span class="dot" title="Something here needs attention"></span>{/if}</a
			>
		{/each}
	</nav>
	<div class="panes">
	<div hidden={tab !== 'general'}>
	<p class="muted small setup-again">New here, or starting over? <a href="/setup">Run the setup</a>: library folders, an indexer, downloads and Plex, one step at a time.</p>
	{#if session.host}
		<section id="computer">
			<h2>This computer</h2>
			<div class="card">
				<table class="about">
					<tbody>
						<tr>
							<td class="w muted">Running on</td>
							<td>
								<strong>{session.host.name}</strong>
								{session.host.wsl_distro
									? `· Linux (${session.host.wsl_distro}) in WSL on Windows`
									: `· ${session.host.os}`}
								<div class="muted small">
									Every folder in these settings is a folder on this machine.
								</div>
							</td>
						</tr>
						<tr><td class="w muted">Fetchbox data</td><td><Path path={session.host.data_dir} /></td></tr>
						<tr>
							<td class="w muted">Version</td>
							<td>
								{update?.current ?? ''}
								{#if update?.update_available}
									<a class="badge warn" href={update.url} target="_blank" rel="noreferrer">Update available: {update.latest}</a>
									{#if update.can_install}
										<button class="small primary" onclick={installUpdate} disabled={!!installing}>
											{installing ? `Installing ${installing}… Fetchbox restarts by itself` : `Install ${update.latest}`}
										</button>
									{/if}
								{:else if update?.checked}
									<span class="muted small">· up to date</span>
								{:else if update?.error}
									<span class="muted small">· {update.error}</span>
								{/if}
								{#if (config?.config.updates?.check ?? true) && !installing}
									<button class="small" onclick={checkNow} disabled={busy === 'check-updates'}>
										{busy === 'check-updates' ? 'Checking…' : 'Check now'}
									</button>
								{/if}
								{#if installNote}<div class="small">{installNote}</div>{/if}
								<label class="muted small inline-check"
									><input type="checkbox" checked={config?.config.updates?.check ?? true}
										onchange={(e) => setUpdates(e.currentTarget.checked)} /> Check for updates (asks GitHub)</label
								>
							</td>
						</tr>
						<tr>
							<td class="w muted">Problems?</td>
							<td>
								<a class="button small" href="/api/v1/system/diagnostics" download>Download diagnostics</a>
								<div class="muted small">A zip for bug reports: versions, health, settings and recent logs, with keys and passwords removed.</div>
							</td>
						</tr>
					</tbody>
				</table>
			</div>
		</section>
	{/if}

	<section id="health">
		<h2>Health</h2>
		{#if health}
			<div class="card">
				<table class="health">
					<tbody>
						{#each health.checks as c (c.name)}
							<tr>
								<td class="w"><span class="badge {tone(c.status)}">{c.status}</span></td>
								<td class="w"><strong>{CHECKS[c.name] ?? c.name.replace(/_/g, ' ').replace(/^./, (m) => m.toUpperCase())}</strong></td>
								<td class="small">{c.message}</td>
								<td class="w">{#if c.status !== 'ok' && c.fix_url}<a href={c.fix_url}>Fix</a>{/if}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>

	<section id="api-keys">
		<h2>API keys</h2>
		{#if tab === 'general'}<KeysCard />{/if}
	</section>
	</div>

	<div hidden={tab !== 'sources'}>
	<section id="tmdb">
		<h2>API keys</h2>
		<!-- the optional keys, TMDB's and TVDB's alike; without one, what's used instead -->
		{#if config && !config.config.tmdb.api_key}
			<!-- without a key it already works: say where it all comes from (with one, the TMDB card says so) -->
			<p class="small intro">
				<span class="ok-text">✓</span> <strong>Using TVmaze and Wikidata: no key needed.</strong>
				Shows come from <a href="https://www.tvmaze.com" target="_blank" rel="noreferrer">TVmaze</a>, movies from
				<a href="https://www.wikidata.org" target="_blank" rel="noreferrer">Wikidata</a> and Wikipedia, music from Deezer and
				MusicBrainz.
			</p>
		{/if}
		<form class="card stack" onsubmit={saveTmdb}>
			<p class="muted small">
				<strong>Posters for every movie, optional:</strong> a free key from TMDB (The Movie Database) adds a poster for every
				movie, scenes behind the title, release dates for cinemas, digital and disc, and search in your language. Get an API
				key at <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer">themoviedb.org/settings/api</a>
				(the API Key, or the longer API Read Access Token). Clear it and Save to go back to TVmaze and Wikidata.
			</p>
			{#if config?.overridden.includes('tmdb.api_key')}
				<p class="notice warn">The key is set by the FETCHBOX_TMDB_API_KEY environment variable.</p>
			{:else}
				<div class="row key-row">
					<label class="field grow">
						<span>TMDB API key</span>
						<input type="password" bind:value={tmdbKey} autocomplete="off" />
					</label>
					<button class="primary" disabled={tmdbKey.trim() === keysNow().tmdb || busy === 'tmdb'}>Save</button>
				</div>
			{/if}
		</form>
		<form class="card stack tvdb" style:margin-top="0.75rem" onsubmit={saveTvdb}>
			<p class="muted small">
				<strong>Anime, optional:</strong> releases numbered by absolute episode (“Show - 1071”) need TheTVDB's numbering,
				which TMDB doesn't have. Get an API key at
				<a href="https://thetvdb.com/api-information" target="_blank" rel="noreferrer">thetvdb.com/api-information</a>
				(a personal key also needs your subscriber PIN). Shows are updated at their next refresh. Clear the key and Save to
				remove it.
			</p>
			<div class="row key-row">
				<label class="field grow">
					<span>TVDB API key</span>
					<input type="password" bind:value={tvdbKey} autocomplete="off" />
				</label>
				<label class="field pin">
					<span>PIN <span class="muted">(if needed)</span></span>
					<input type="password" bind:value={tvdbPin} autocomplete="off" />
				</label>
				<button class="primary" disabled={(tvdbKey.trim() === keysNow().tvdb && tvdbPin.trim() === keysNow().pin) || busy === 'tvdb'}>Save</button>
			</div>
		</form>
	</section>

	<section id="indexers">
		<h2>Indexers</h2>
		<!-- none yet: just the form below (Health says what's missing) -->
		{#if indexers.length}
			<div class="card table-wrap">
				<table>
					<thead><tr><th>Name</th><th>Kind</th><th>Status</th><th></th></tr></thead>
					<tbody>
						{#each indexers as i, n (i.id)}
							<tr>
								<td>
									<div class="row">
										<div class="order">
											<button class="tiny" title="Move up" aria-label="Move {i.name} up" onclick={() => moveIndexer(i, -1)} disabled={!!busy || n === 0}>▲</button>
											<button class="tiny" title="Move down" aria-label="Move {i.name} down" onclick={() => moveIndexer(i, 1)} disabled={!!busy || n === indexers.length - 1}>▼</button>
										</div>
										<strong>{i.name}</strong>
									</div>
								</td>
								<td class="muted">{i.kind === 'definition' ? (i.settings.definition as string) : i.kind}</td>
								<td class="small">
									{#if !i.enabled}<span class="badge">Disabled</span>
									{:else if i.disabled_until}<span class="badge warn" title={i.last_error ?? ''}>Backing off</span>
									{:else}<span class="badge ok">Enabled</span>{/if}
									{#if tests[i.id]}<div class={tests[i.id].ok ? 'okt' : 'errt'}>{tests[i.id].message}</div>{/if}
								</td>
								<td><div class="row end">
									<button class="small" onclick={() => (editing === i.id ? (editing = null) : editIndexer(i))} disabled={!!busy}>
										{editing === i.id ? 'Cancel' : 'Edit'}
									</button>
									<button class="small" onclick={() => test('indexers', i.id)} disabled={!!busy}>Test</button>
									<button class="small" onclick={() => act(i.id, () => patch(`/indexers/${i.id}`, { enabled: !i.enabled }, i.etag))} disabled={!!busy}>
										{i.enabled ? 'Disable' : 'Enable'}
									</button>
									{#if !i.permanent}<button class="small danger" onclick={async () => (await ask(`Remove ${i.name}?`, 'Remove', true)) && act(i.id, () => del(`/indexers/${i.id}`, undefined, i.etag))} disabled={!!busy}>Remove</button>{/if}
								</div></td>
							</tr>
							{#if editing === i.id}
								<tr class="editrow">
									<td colspan="4">
										<form class="row" onsubmit={(e) => saveIndexer(e, i)}>
											<label>Name <input bind:value={draft.name} required /></label>
											{#if FEEDS.includes(i.kind)}
												<label class="grow">URL <input bind:value={draft.url} required placeholder="http://localhost:9696/3" /></label>
											{/if}
											<label>API key <input type="password" bind:value={draft.api_key} placeholder="unchanged" autocomplete="off" /></label>
											<button class="primary" disabled={!!busy}>Save</button>
										</form>
										<p class="muted small hint">Leave the API key empty to keep the stored one.</p>
									</td>
								</tr>
							{/if}
						{/each}
					</tbody>
				</table>
			</div>
			<p class="muted small hint">
				Every enabled indexer is searched. When two releases are equally good, the one from the indexer higher in this
				list wins; use ▲ ▼ to change the order.
			</p>
		{/if}
		<form class="card stack add" onsubmit={addIndexer}>
			<strong>Add an indexer</strong>
			<!-- labelled fields on a grid: the kind and the address across, name and key side by side -->
			<div class="add-grid">
				<label class="field across">
					<span>Kind</span>
					<select bind:value={newIndexer.kind}>
						<option value="prowlarr">Prowlarr (all its indexers)</option>
						<option value="torznab">Torznab feed (Jackett, one Prowlarr indexer…)</option>
						<option value="newznab">Newznab (a Usenet indexer)</option>
						<option value="definition">Built-in definition</option>
					</select>
				</label>
				{#if newIndexer.kind === 'definition'}
					<label class="field across">
						<span>Definition</span>
						<select bind:value={newIndexer.definition} required>
							<option value="" disabled>Choose…</option>
							{#each definitions as d (d.slug)}<option value={d.slug}>{d.name}</option>{/each}
						</select>
					</label>
				{/if}
				<label class="field">
					<span>Name</span>
					<input placeholder="e.g. Prowlarr" bind:value={newIndexer.name} />
				</label>
				{#if FEEDS.includes(newIndexer.kind) || needsKey}
					<label class="field">
						<span>API key</span>
						<input type="password" bind:value={newIndexer.api_key} autocomplete="off" />
					</label>
				{/if}
				{#if newIndexer.kind === 'prowlarr'}
					<label class="field across">
						<span>Address</span>
						<input placeholder="e.g. http://192.168.1.10:9696" bind:value={newIndexer.url} required />
					</label>
				{:else if newIndexer.kind === 'torznab'}
					<label class="field across">
						<span>Torznab URL</span>
						<input bind:value={newIndexer.url} required />
					</label>
				{:else if newIndexer.kind === 'newznab'}
					<label class="field across">
						<span>Address</span>
						<input placeholder="e.g. https://api.nzbgeek.info" bind:value={newIndexer.url} required />
					</label>
				{/if}
			</div>
			{#if newIndexer.kind === 'prowlarr'}
				<p class="muted small">
					The address you open Prowlarr at, and its API key from Prowlarr's Settings → General →
					Security. Every enabled indexer in Prowlarr is searched, torrent and Usenet; ones you add
					there later are picked up automatically.
				</p>
			{:else if newIndexer.kind === 'newznab'}
				<p class="muted small">
					A Usenet indexer's address and your API key from its profile page. Its releases are NZBs:
					they need a Usenet client (SABnzbd or NZBGet) under Download clients, and a news server
					account set up in that client.
				</p>
			{/if}
			{#if defn}<p class="muted small">{defn.description}</p>{/if}
			<div class="row add-end">
				<button class="primary" disabled={busy === 'add-indexer'}>Add indexer</button>
			</div>
		</form>
	</section>

	<section id="download-clients">
		<h2>Download clients</h2>
		<div class="card table-wrap">
			<table>
				<thead><tr><th>Name</th><th>Kind</th><th>Status</th><th></th></tr></thead>
				<tbody>
					{#each torrentClients as c, n (c.id)}
						<tr>
							<td>
								<div class="row">
									<div class="order">
										<button class="tiny" title="Move up" aria-label="Move {c.name} up" onclick={() => move(c, -1)} disabled={!!busy || n === 0}>▲</button>
										<button class="tiny" title="Move down" aria-label="Move {c.name} down" onclick={() => move(c, 1)} disabled={!!busy || n === torrentClients.length - 1}>▼</button>
									</div>
									<strong>{c.name}</strong>
									{#if c.id === inUse}<span class="badge info">Used for torrents</span>{/if}
									{#if c.id === usenetInUse}<span class="badge info">Used for Usenet</span>{/if}
								</div>
								<div class="muted small where">
									{#if c.kind === 'builtin'}Saves into each library folder{:else if c.saves_to}Saves to <Path path={c.saves_to} />{:else}Saves to {c.name}'s own download folder{/if}
									· {isUsenet(c) ? 'removed from it once filed' : c.policy.seed ? 'keeps seeding after download' : 'stops when downloaded (no seeding)'}
								</div>
								{#if c.guard}
									<div class="small guard">
										{#if c.guard.paused}
											<span class="badge warn">Paused</span> <span class="warn-text">{c.guard.paused}</span>
										{:else if c.guard.interface}
											{#if c.guard.following}
												🛡 Only through your VPN, <strong>{c.guard.following}</strong> <span class="muted">(it reconnected under a new name; you chose {c.guard.interface})</span>{c.guard.kill_switch ? ' · kill switch on' : ' · kill switch off'}
											{:else}
												🛡 Only through <strong>{c.guard.interface}</strong>{c.guard.address ? '' : ' (down)'}{c.guard.kill_switch ? ' · kill switch on' : ' · kill switch off'}
											{/if}
											<button class="link small" onclick={() => checkIp(c)} disabled={busy === `ip-${c.id}`}>{busy === `ip-${c.id}` ? 'Checking…' : 'Check'}</button>
										{:else}
											<span class="muted">Any connection: no VPN set (Edit to choose one)</span>
										{/if}
										{#if ipChecks[c.id]}
											{@const k = ipChecks[c.id]}
											<div class={k.protected ? 'okt' : 'errt'}>
												{#if k.protected}✓ Peers see {k.through_vpn}, not your usual {k.usual}: the VPN carries the torrents{:else if !k.through_vpn}Couldn't reach the internet through {k.interface}: is the VPN connected?{:else}Peers see your usual address ({k.usual}): the VPN isn't carrying the torrents{/if}
											</div>
										{/if}
									</div>
								{/if}
							</td>
							<td class="muted">{CLIENT_KINDS[c.kind] ?? c.kind}</td>
							<td class="small">
								<span class="badge {c.enabled ? (c.running ? 'ok' : 'warn') : ''}">{c.enabled ? (c.running ? 'Running' : 'Not running') : 'Disabled'}</span>
								{#if tests[c.id]}<div class={tests[c.id].ok ? 'okt' : 'errt'}>{tests[c.id].message}</div>{/if}
							</td>
							<td><div class="row end">
								<button class="small" onclick={() => (editing === c.id ? (editing = null) : editClient(c))} disabled={!!busy}>
									{editing === c.id ? 'Cancel' : 'Edit'}
								</button>
								<button class="small" onclick={() => test('download-clients', c.id)} disabled={!!busy}>Test</button>
								<button class="small" onclick={() => act(c.id, () => patch(`/download-clients/${c.id}`, { enabled: !c.enabled }, c.etag))} disabled={!!busy}>
									{c.enabled ? 'Disable' : 'Enable'}
								</button>
								{#if c.kind !== 'builtin' && c.kind !== 'direct'}
									<button class="small danger" onclick={async () => (await ask(`Remove ${c.name}?`, 'Remove', true)) && act(c.id, () => del(`/download-clients/${c.id}`, undefined, c.etag))} disabled={!!busy}>Remove</button>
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
											<label class="grow">URL <input bind:value={draft.url} required /></label>
											{#if c.kind !== 'deluge'}<label>Username <input bind:value={draft.username} autocomplete="off" /></label>{/if}
											<label>Password <input type="password" bind:value={draft.password} placeholder="unchanged" autocomplete="off" /></label>
										{/if}
										{#if c.kind !== 'builtin' && c.kind !== 'direct'}
											<label class="grow">
												Download folder
												<input bind:value={draft.folder} placeholder="empty: {c.name}'s own folder" />
											</label>
										{/if}
										<label class="inline-check" title="Off: each torrent stops as soon as it's downloaded and filed; the file stays.">
											<input type="checkbox" bind:checked={draft.seed} /> Keep seeding after download
										</label>
										{#if c.kind !== 'builtin'}<button class="primary" disabled={!!busy}>Save</button>{/if}
									</form>
									{#if c.kind === 'builtin'}
										<div class="mapping">
											<div class="row">
												<label class="grow">
													Only download through
													<select bind:value={draft.iface} onchange={() => (autoPicked = '')}>
														{#if vpnsNow.length}
															<optgroup label="Your VPN: pick this">
																{#each vpnsNow as n (n.name)}<option value={n.name}>{n.name}: VPN, connected ({n.address})</option>{/each}
															</optgroup>
														{/if}
														<option value="">Any network connection (no VPN guard)</option>
														{#if otherNow.length}
															<optgroup label="Other connections: not a VPN">
																{#each otherNow as n (n.name)}
																	<option value={n.name}>{n.name}: {n.private_network ? 'Tailscale or ZeroTier, not a VPN' : n.address}</option>
																{/each}
															</optgroup>
														{/if}
														{#if notConnected.length}
															<optgroup label="Not connected right now">
																{#each notConnected as n (n.name)}<option value={n.name}>{n.name}: not connected</option>{/each}
															</optgroup>
														{/if}
														{#if draft.iface && !interfaces.some((n) => n.name === draft.iface)}
															<option value={draft.iface}>{draft.iface}: not found now</option>
														{/if}
													</select>
												</label>
												{#if draft.iface}
													<label class="inline-check"
														><input type="checkbox" bind:checked={draft.kill} /> Pause all torrents if it disconnects
														(kill switch)</label
													>
												{/if}
											</div>
											<!-- which one, in plain words -->
											{#if interfaces.length}
												{#if vpnsNow.length === 1}
													<p class="vpn-say ok-say">
														✓ Your VPN is connected: <strong>{vpnsNow[0].name}</strong> ({vpnsNow[0].address}).
														{#if draft.iface === vpnsNow[0].name}{autoPicked ? "It's picked for you: Save to use it." : 'That’s the one picked.'}{:else}<button class="link" onclick={() => ((draft.iface = vpnsNow[0].name), (autoPicked = ''))}>Use {vpnsNow[0].name}</button>{/if}
													</p>
												{:else if vpnsNow.length > 1}
													<p class="vpn-say warn-say">
														More than one VPN is connected ({vpnsNow.map((n) => n.name).join(', ')}): pick the one your VPN app is
														using. Not sure? Disconnect the VPN app, Edit again, and see which one goes.
													</p>
												{:else if interfaces.some((n) => n.vpn)}
													<p class="vpn-say warn-say">
														Your VPN isn't connected: connect it in your VPN app, then click Edit again. It shows at the top,
														under "Your VPN".
													</p>
												{/if}
											{/if}
											<p class="muted small hint">
												Pick your VPN's connection to keep torrent traffic on it. If your VPN reconnects under a new name
												(on a Mac: utun4, then utun5), the guard follows it. With the kill switch, every torrent pauses
												while the VPN is down and resumes when it's back. Saving this restarts the engine briefly.
											</p>
											{#if interfaces.length && !interfaces.some((n) => n.vpn)}
												<!-- no VPN among this computer's connections: say where it might be -->
												<p class="muted small">
													No VPN here? Fetchbox only sees the connections of the computer it runs on: connect your VPN app
													and Edit again. In WSL, Windows' VPN is hidden unless WSL mirrors Windows' network
													(<code>networkingMode=mirrored</code> under <code>[wsl2]</code> in <code>.wslconfig</code>, then
													<code>wsl --shutdown</code>). A VPN on your router has no connection here to pick.
												</p>
											{/if}
										</div>
										{#if engine}
											<div class="mapping engine">
												{#if draft.seed}
													<h4>Seeding</h4>
													<div class="row">
														<label class="narrow">Stop at ratio <input type="number" min="0" step="0.1" bind:value={engine.ratio} placeholder="none" /></label>
														<label class="narrow">or after (minutes) <input type="number" min="0" step="1" bind:value={engine.minutes} placeholder="none" /></label>
														<label>Then
															<select bind:value={engine.action}>
																<option value="remove">Remove the torrent</option>
																<option value="pause">Pause it</option>
															</select>
														</label>
													</div>
													<p class="muted small hint">Whichever comes first, once it's in the library. Empty: no limit.</p>
												{/if}
												<h4>Connections</h4>
												<div class="row">
													{#if engine.standard}
														<label class="narrow">Port <input type="number" min="1" max="65535" required bind:value={engine.port} /></label>
													{:else}
														<label class="grow">Listen on <input bind:value={engine.listen} required /></label>
													{/if}
													<label class="narrow">Download limit (KiB/s) <input type="number" min="0" bind:value={engine.down} placeholder="none" /></label>
													<label class="narrow">Upload limit (KiB/s) <input type="number" min="0" bind:value={engine.up} placeholder="none" /></label>
													<label class="narrow">Most connections <input type="number" min="10" max="5000" required bind:value={engine.conns} /></label>
													<label>Encryption
														<select bind:value={engine.enc}>
															<option value="enabled">Prefer encrypted</option>
															<option value="forced">Encrypted only</option>
															<option value="disabled">Off</option>
														</select>
													</label>
												</div>
												<div class="row checks">
													<label class="inline-check"><input type="checkbox" bind:checked={engine.dht} /> DHT</label>
													<label class="inline-check"><input type="checkbox" bind:checked={engine.lsd} /> Local peer discovery</label>
													<label class="inline-check"><input type="checkbox" bind:checked={engine.upnp} /> UPnP / NAT-PMP port mapping</label>
												</div>
												<p class="muted small hint">
													Peers connect to the port; forward it on your router (or let UPnP do it) for more of them. Empty
													limits: no limit. DHT and local peer discovery find peers without a tracker. Encrypted only
													can leave fewer peers. Changing these restarts the engine briefly.
												</p>
												<h4>Search</h4>
												<div class="row">
													<label class="narrow">Fewest seeders <input type="number" min="0" required bind:value={engine.minSeeders} disabled={config?.overridden.includes('search.min_seeders')} /></label>
												</div>
												<p class="muted small hint">
													A torrent with fewer seeders than this isn't grabbed, for every torrent client (also under
													Download rules).
												</p>
											</div>
										{/if}
										<div class="row engine-save"><button class="primary" form="client-{c.id}" disabled={!!busy}>Save</button></div>
									{/if}
									{#if c.kind !== 'builtin' && c.kind !== 'direct'}
									<div class="mapping">
										<p class="muted small hint">
											<strong>Path mapping</strong>, only if this client runs on another machine or in
											Docker: the same folder as Fetchbox sees it and as the client sees it.
										</p>
										<div class="row">
											<label class="grow">Fetchbox path <input bind:value={draft.local} placeholder="/srv/torrents" /></label>
											<label class="grow">Client path <input bind:value={draft.remote} placeholder="/Users/me/Torrents" /></label>
										</div>
									</div>
									{/if}
									{#if c.kind === 'builtin'}
										<p class="muted small hint">Downloads go into the library folder of what they're for (a hidden .incomplete folder there) and are filed there: one file, nowhere else. With <strong>Keep seeding</strong> on, torrents go on sharing from where they're filed; off, each stops as soon as it's filed, and the file stays.</p>
									{:else}
										<p class="muted small hint">The download folder applies to new downloads; ones in progress stay where they are. With <strong>Keep seeding</strong> off, each torrent is removed from {c.name} once it's in your library, with its download (the library has its own copy or link).</p>
									{/if}
									</div>
								</td>
							</tr>
						{/if}
					{/each}
					{#each directClients as c (c.id)}
						<tr class="direct">
							<td><div class="row"><span class="order"></span><strong>{c.name}</strong>
								{#if c.enabled && c.running}<span class="badge">Used for direct files</span>{/if}</div>
								<div class="muted small where">Saves into each library folder</div></td>
							<td class="muted">{CLIENT_KINDS[c.kind] ?? c.kind}</td>
							<td class="small">
								<span class="badge {c.enabled ? (c.running ? 'ok' : 'warn') : ''}">{c.enabled ? (c.running ? 'Running' : 'Not running') : 'Disabled'}</span>
								{#if tests[c.id]}<div class={tests[c.id].ok ? 'okt' : 'errt'}>{tests[c.id].message}</div>{/if}
							</td>
							<td><div class="row end">
								<button class="small" onclick={() => (editing === c.id ? (editing = null) : editClient(c))} disabled={!!busy}>
				{editing === c.id ? 'Cancel' : 'Edit'}
			</button>
			<button class="small" onclick={() => test('download-clients', c.id)} disabled={!!busy}>Test</button>
								<button class="small" onclick={() => act(c.id, () => patch(`/download-clients/${c.id}`, { enabled: !c.enabled }, c.etag))} disabled={!!busy}>
									{c.enabled ? 'Disable' : 'Enable'}
								</button>
							</div></td>
						</tr>
	{#if editing === c.id}
		<tr class="editrow">
			<td colspan="4">
				<p class="muted small hint">
					Direct downloads go into the library folder of what they're for (a hidden .incomplete folder there) and
					are moved into place when finished: one file, nowhere else.
				</p>
			</td>
		</tr>
	{/if}
{/each}
				</tbody>
			</table>
		</div>
		<p class="muted small hint">
			Torrents go to the first torrent client in this list that is enabled and running, and
			Usenet NZBs to the first SABnzbd or NZBGet; use ▲ ▼ to change the order. Direct downloads
			(web-seeded files, e.g. Internet Archive films) always use the direct client.
		</p>
		<form class="card stack add" onsubmit={addClient}>
			<strong>Add a download client</strong>
			<p class="muted small">Optional: the built-in engine works on its own.</p>
			<!-- labelled fields on a grid, like Add an indexer: kind and name, the address across, sign-in -->
			<div class="add-grid">
				<label class="field">
					<span>Kind</span>
					<select bind:value={newClient.kind}>
						<optgroup label="Torrents">
							<option value="qbittorrent">qBittorrent</option>
							<option value="transmission">Transmission</option>
							<option value="deluge">Deluge</option>
						</optgroup>
						<optgroup label="Usenet">
							<option value="sabnzbd">SABnzbd</option>
							<option value="nzbget">NZBGet</option>
						</optgroup>
					</select>
				</label>
				<label class="field">
					<span>Name</span>
					<input placeholder={`e.g. ${CLIENT_KINDS[newClient.kind]}`} bind:value={newClient.name} required />
				</label>
				<label class="field across">
					<span>Address</span>
					<input placeholder={`e.g. http://localhost:${{ sabnzbd: 8080, nzbget: 6789, transmission: 9091, deluge: 8112 }[newClient.kind] ?? 8080}`} bind:value={newClient.url} required />
				</label>
				{#if newClient.kind === 'sabnzbd'}
					<label class="field across">
						<span>API key</span>
						<input type="password" bind:value={newClient.api_key} autocomplete="off" required />
					</label>
				{:else}
					{#if newClient.kind !== 'deluge'}
						<label class="field">
							<span>Username</span>
							<input bind:value={newClient.username} autocomplete="off" />
						</label>
					{/if}
					<label class="field" class:across={newClient.kind === 'deluge'}>
						<span>Password</span>
						<input type="password" bind:value={newClient.password} autocomplete="off" />
					</label>
				{/if}
			</div>
			{#if newClient.kind === 'sabnzbd'}
				<p class="muted small">SABnzbd's API key is under Config → General → Security. Fetchbox hands it each NZB and files the finished download, then removes it from SABnzbd.</p>
			{:else if newClient.kind === 'nzbget'}
				<p class="muted small">NZBGet's ControlUsername and ControlPassword (Settings → Security; nzbget / tegbzn6789 unless you changed them). Fetchbox files each finished download, then removes it and its folder.</p>
			{/if}
			<div class="row add-end"><button class="primary" disabled={busy === 'add-client'}>Add</button></div>
		</form>
	</section>
	</div>

	<div hidden={tab !== 'library'}>
	<section id="library">
		<h2>Library</h2>
		<p class="muted small">
			Where finished downloads go and how they're named. Most people only pick a folder and a style.
			Coming from Radarr, Sonarr or Lidarr? <a href="/library/migrate">Move your library over</a>.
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
		<h2>Download rules</h2>
		<p class="muted small">What gets downloaded, in one place: quality and sizes, words in release names to prefer or avoid, and what a new title gets. A title's own choices still win.</p>
		{#if tab === 'rules'}<DownloadRules />{/if}
	</section>
	</div>

	<div hidden={tab !== 'connections'}>
	<section id="media-servers">
		<h2>Media servers</h2>
		<MediaServersCard {destinations} />
	</section>

	<section id="watchlist">
		<h2>Watchlists</h2>
		<PlexWatchlistCard />
	</section>

	<section id="notifications">
		<h2>Notifications</h2>
		<NotificationsCard />
	</section>
	</div>

	<div hidden={tab !== 'users'}>
	<section id="users">
		<h2>Users</h2>
		{#if tab === 'users'}<UsersCard />{/if}
	</section>
	</div>

	<div hidden={tab !== 'network'}>
	<section id="network">
		<h2>Network</h2>
		<NetworkCard />
	</section>
	</div>

	<div hidden={tab !== 'plugins'}>
	<section id="plugins">
		<h2>Plugins</h2>
		<PluginsCard />
	</section>
	</div>

	<div hidden={tab !== 'data'}>
	<section id="backups">
		<h2>Backups</h2>
		{#key resets}<BackupsCard />{/key}
	</section>

	<section id="move-settings">
		<h2>Move settings</h2>
		<ConfigTransferCard />
	</section>

	<section id="logs">
		<h2>Logs</h2>
		<div class="card stack">
			<p class="muted small">
				What Fetchbox is doing and what went wrong, as it happens. The live page filters by level (errors, warnings…), by area
				(downloads, search, plugins…) and by text; the download has every log file, with keys and passwords removed.
			</p>
			<div class="row">
				<a class="button primary" href="/logs">Open live logs</a>
				<a class="button" href="/api/v1/system/logs/download" download>Download logs</a>
			</div>
		</div>
	</section>

	<section id="delete-all-data">
		<h2 class="danger-title">Delete all data</h2>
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
