<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { ago, ApiError, del, get, patch, post, type S } from './api.ts';

	// Plex watchlists: sign in with Plex (its own page: no password here), and what anyone
	// signed in bookmarks with "+ Watchlist" in a Plex app is added and downloaded.
	type Account = S['AccountOut'];
	type Item = S['ItemOut'];
	type Watchlist = {
		movie_profile_id: string | null;
		series_profile_id: string | null;
		series_mode: 'all' | 'future' | 'missing' | 'first_season' | 'latest_season' | 'none';
		ask_first: boolean;
		trakt_client_id: string | null;
	};
	type TraktUser = S['TraktUserOut'];

	let accounts = $state<Account[]>([]);
	let items = $state<Item[]>([]);
	let cfg = $state<Watchlist | null>(null);
	let busy = $state('');
	let error = $state('');
	let message = $state('');
	let signingIn = $state(false);
	let trakt = $state<TraktUser[]>([]);
	let lists = $state<S['ListOut'][]>([]);
	let listUrl = $state('');
	let traktKey = $state('');
	let traktUser = $state('');
	// Plex servers under Media servers: the token each was added with reads its watchlist too
	let servers = $state<{ id: string; name: string; kind: string }[]>([]);

	const STATE: Record<string, [string, string]> = {
		added: ['ok', 'Added'],
		waiting: ['warn', 'Waiting'],
		in_library: ['', 'Already in Fetchbox'],
		dismissed: ['', 'Dismissed'],
		skipped: ['warn', 'Skipped']
	};

	async function load() {
		try {
			let all: { id: string; name: string; kind: string }[];
			[accounts, items, all, trakt, lists] = await Promise.all([
				get<Account[]>('/watchlist/accounts'),
				get<Item[]>('/watchlist/items'),
				get<{ id: string; name: string; kind: string }[]>('/media-servers').catch(() => []),
				get<TraktUser[]>('/watchlist/trakt'),
				get<S['ListOut'][]>('/watchlist/lists').catch(() => [])
			]);
			servers = all.filter((x) => x.kind === 'plex');
			if (!cfg) {
				const c = await get<S['ConfigOut']>('/system/config');
				cfg = c.config.watchlist as Watchlist;
			}
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
		const t = setInterval(load, 30_000);
		return () => clearInterval(t);
	});

	async function act(name: string, fn: () => Promise<unknown>, done = '') {
		busy = name;
		error = message = '';
		try {
			await fn();
			message = done;
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	// Plex's sign-in page opens in a new tab (opened on the click, so it isn't blocked);
	// Fetchbox waits for the approval there, up to the 30 minutes Plex allows.
	async function signIn() {
		error = message = '';
		const tab = window.open('about:blank', '_blank');
		signingIn = true;
		try {
			const start = await post<S['SignInOut']>('/watchlist/sign-in');
			if (tab) tab.location.href = start.url;
			else window.location.href = start.url;
			const until = Date.now() + (start.expires_in ?? 1800) * 1000;
			while (signingIn && Date.now() < until) {
				await new Promise((r) => setTimeout(r, 2000));
				const s = await get<S['SignInStatus']>(`/watchlist/sign-in/${start.pin_id}`);
				if (s.done) {
					message = `Following ${s.account?.username}'s watchlist. New titles arrive within 10 minutes; “Check now” reads it straight away.`;
					await load();
					return;
				}
			}
		} catch (e) {
			tab?.close();
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			signingIn = false;
		}
	}

	const save = (change: Partial<Watchlist>) =>
		act('save', async () => {
			cfg = { ...cfg!, ...change };
			await patch('/system/config', { watchlist: change });
		});

	const following = $derived(accounts.length + trakt.length + lists.length > 0);
	const who = (i: Item) => (i.source === 'list' ? i.account : `${i.account}'s ${i.source === 'trakt' ? 'Trakt' : 'Plex'} watchlist`);
	const LIST_SITE: Record<string, string> = { imdb: 'IMDb', letterboxd: 'Letterboxd', tmdb_list: 'TMDB', tmdb_collection: 'TMDB collection' };
	const countText = (n: number | null | undefined) =>
		n == null ? '' : n === 0 ? ' · watchlist empty' : ` · ${n} title${n === 1 ? '' : 's'}`;

	// Check now: read the watchlists, wait for the answer, and say what each had
	async function checkNow() {
		busy = 'sync';
		error = message = '';
		try {
			const start = await post<{ job_id: string | null }>('/watchlist/sync');
			if (!start.job_id) throw new Error('A read is already running: try again in a moment');
			const until = Date.now() + 120_000;
			let job: S['JobOut'] | null = null;
			while (Date.now() < until) {
				await new Promise((r) => setTimeout(r, 1000));
				job = await get<S['JobOut']>(`/jobs/${start.job_id}`);
				if (job.status === 'succeeded' || job.status === 'failed') break;
			}
			if (!job || job.status === 'failed') throw new Error(job?.error ?? 'The read took too long; try again');
			const reads = ((job.result ?? {}) as { watchlists?: { name: string; source: string; titles?: number; new?: number; error?: string }[] }).watchlists ?? [];
			message = reads.length
				? reads
						.map((r) =>
							r.error
								? `${r.name}'s ${r.source} watchlist: ${r.error}`
								: r.titles === 0
									? `${r.name}'s ${r.source} watchlist is empty`
									: `${r.name}'s ${r.source} watchlist: ${r.titles} title${r.titles === 1 ? '' : 's'}, ${r.new ? `${r.new} new` : 'nothing new'}`
						)
						.join(' · ')
				: 'No watchlist is followed (or all are paused).';
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	const waiting = $derived(items.filter((i) => i.state === 'waiting'));
	const recent = $derived(items.filter((i) => i.state !== 'waiting').slice(0, 8));
</script>

<div class="card stack">
	<h3>{tx.plex}</h3>
	<p class="muted small">
		{tx.anything_bookmarked_with} <strong>{tx.watchlist}</strong> {tx.in_a_plex_app_tv_phone}
	</p>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if message}<p class="notice">{message}</p>{/if}

	{#each accounts as a (a.id)}
		<div class="spread account">
			<div>
				<strong>{a.username}</strong>
				{#if !a.enabled}<span class="badge">{tx.paused}</span>{/if}
				<div class="muted small">
					{#if a.last_error}<span class="warn-text">{a.last_error}</span>{:else if a.last_sync_at}{tx.read(ago(a.last_sync_at), countText(a.last_count))}{:else}{tx.not_read_yet}{/if}
				</div>
			</div>
			<div class="row">
				<button class="small" disabled={!!busy} onclick={() => act(a.id, () => patch(`/watchlist/accounts/${a.id}`, { enabled: !a.enabled }))}>{a.enabled ? 'Pause' : 'Resume'}</button>
				<button
					class="small danger"
					disabled={!!busy}
					onclick={async () =>
						(await ask(`Stop following ${a.username}'s watchlist? What it added stays in the library.`, 'Stop following', true)) &&
						act(a.id, () => del(`/watchlist/accounts/${a.id}`))}>{tx.remove}</button
				>
			</div>
		</div>
	{/each}

	<div class="row">
		{#if !accounts.length}
			{#each servers as srv (srv.id)}
				<button
					class="primary"
					disabled={!!busy || signingIn}
					onclick={() =>
						act('server', () => post('/watchlist/accounts/from-server', { server_id: srv.id }), `Following the watchlist of the Plex account ${srv.name} was added with.`)}
					>{tx.use_s_token(srv.name)}</button
				>
			{/each}
		{/if}
		<button class={accounts.length || servers.length ? '' : 'primary'} onclick={signIn} disabled={signingIn}>
			{signingIn ? 'Waiting for Plex… (approve Fetchbox in the tab that opened)' : accounts.length ? 'Sign in another Plex account' : 'Sign in with Plex'}
		</button>
		{#if signingIn}<button class="link" onclick={() => (signingIn = false)}>{tx.cancel}</button>{/if}
		{#if following}
			<button onclick={checkNow} disabled={!!busy}>{busy === 'sync' ? 'Checking…' : 'Check now'}</button>
		{/if}
	</div>

	<h3>{tx.trakt}</h3>
	<p class="muted small">
		{tx.follow_anyone_s_public_trakt_watchlist} <a href="https://trakt.tv/oauth/applications/new" target="_blank" rel="noreferrer">{tx.api_app}</a>{tx.any_name_redirect_uri} <code>urn:ietf:wg:oauth:2.0:oob</code>{tx.paste_its_client_id_here}
	</p>
	{#each trakt as u (u.id)}
		<div class="spread account">
			<div>
				<strong>{u.username}</strong> <span class="muted small">{tx.on_trakt}</span>
				{#if !u.enabled}<span class="badge">{tx.paused}</span>{/if}
				<div class="muted small">
					{#if u.last_error}<span class="warn-text">{u.last_error}</span>{:else if u.last_sync_at}{tx.read(ago(u.last_sync_at), countText(u.last_count))}{:else}{tx.not_read_yet}{/if}
				</div>
			</div>
			<div class="row">
				<button class="small" disabled={!!busy} onclick={() => act(u.id, () => patch(`/watchlist/trakt/${u.id}`, { enabled: !u.enabled }))}>{u.enabled ? 'Pause' : 'Resume'}</button>
				<button
					class="small danger"
					disabled={!!busy}
					onclick={async () =>
						(await ask(`Stop following ${u.username}'s Trakt watchlist? What it added stays in the library.`, 'Stop following', true)) &&
						act(u.id, () => del(`/watchlist/trakt/${u.id}`))}>{tx.remove}</button
				>
			</div>
		</div>
	{/each}
	{#if cfg && !cfg.trakt_client_id}
		<form
			class="row"
			onsubmit={(e) => (e.preventDefault(), act('trakt-key', async () => { await patch('/system/config', { watchlist: { trakt_client_id: traktKey.trim() } }); cfg = { ...cfg!, trakt_client_id: '********' }; traktKey = ''; }, 'Trakt Client ID saved.'))}
		>
			<input class="grow" type="password" placeholder={tx.trakt_client_id} bind:value={traktKey} autocomplete="off" required />
			<button disabled={!!busy}>{tx.save}</button>
		</form>
	{:else if cfg}
		<form
			class="row"
			onsubmit={(e) => (e.preventDefault(), act('trakt-user', async () => { await post('/watchlist/trakt', { username: traktUser.trim() }); traktUser = ''; }, 'Following that Trakt watchlist.'))}
		>
			<input class="grow" placeholder={tx.trakt_username} bind:value={traktUser} autocomplete="off" required />
			<button disabled={!!busy}>{tx.follow}</button>
			<button type="button" class="link small" onclick={() => (cfg = { ...cfg!, trakt_client_id: null })}>{tx.change_client_id}</button>
		</form>
	{/if}

	<h3>{tx.lists}</h3>
	<p class="muted small">{tx.follow_a_public_list_the_same}</p>
	{#each lists as l (l.id)}
		<div class="spread account">
			<div>
				<a href={l.url} target="_blank" rel="noreferrer"><strong>{l.name}</strong></a> <span class="muted small">{LIST_SITE[l.kind] ?? l.kind}</span>
				{#if !l.enabled}<span class="badge">{tx.paused}</span>{/if}
				<div class="muted small">
					{#if l.last_error}<span class="warn-text">{l.last_error}</span>{:else if l.last_sync_at}{tx.read(ago(l.last_sync_at), countText(l.last_count))}{:else}{tx.not_read_yet}{/if}
				</div>
			</div>
			<div class="row">
				<button class="small" disabled={!!busy} onclick={() => act(l.id, () => patch(`/watchlist/lists/${l.id}`, { enabled: !l.enabled }))}>{l.enabled ? 'Pause' : 'Resume'}</button>
				<button
					class="small danger"
					disabled={!!busy}
					onclick={async () => (await ask(`Stop following ${l.name}? What it added stays in the library.`, 'Stop following', true)) && act(l.id, () => del(`/watchlist/lists/${l.id}`))}
					>{tx.remove}</button
				>
			</div>
		</div>
	{/each}
	<form class="row" onsubmit={(e) => (e.preventDefault(), act('list', async () => { await post('/watchlist/lists', { url: listUrl.trim() }); listUrl = ''; }, 'Following that list.'))}>
		<input class="grow" placeholder={tx.https_letterboxd_com_you_list_or} bind:value={listUrl} autocomplete="off" required />
		<button disabled={!!busy}>{tx.follow}</button>
	</form>

	{#if following && cfg}
		<p class="muted small">
			{tx.watchlisted_titles_get_the_defaults_in} <a href="/settings/rules">{tx.download_rules}</a>{tx.the_quality_for_movies_and_for}
		</p>
		<label class="check">
			<input type="checkbox" checked={cfg.ask_first} onchange={(e) => save({ ask_first: e.currentTarget.checked })} />
			{tx.ask_me_first_watchlisted_titles_wait}
		</label>
	{/if}

	{#if waiting.length}
		<div class="block">
			<strong>{tx.waiting_for_you(waiting.length)}</strong>
			{#each waiting as i (i.id)}
				<div class="spread line">
					<span>{i.name} <span class="muted">{i.year ?? ''} · {i.kind === 'series' ? 'show' : 'movie'} · {who(i)}</span></span>
					<span class="row">
						<button class="small primary" disabled={!!busy} onclick={() => act(i.id, () => post(`/watchlist/items/${i.id}/approve`), `${i.name}: added, and being searched for.`)}>{tx.approve}</button>
						<button class="small" disabled={!!busy} onclick={() => act(i.id, () => post(`/watchlist/items/${i.id}/dismiss`))}>{tx.dismiss}</button>
					</span>
				</div>
			{/each}
		</div>
	{/if}

	{#if recent.length}
		<div class="block">
			<strong>{tx.recently_from_the_watchlists}</strong>
			{#each recent as i (i.id)}
				<div class="line small">
					<span class="badge {STATE[i.state]?.[0] ?? ''}">{STATE[i.state]?.[1] ?? i.state}</span>
					{#if i.title_id}<a href="/title/{i.title_id}">{i.name}</a>{:else}{i.name}{/if}
					<span class="muted">{i.year ?? ''} · {who(i)} · {ago(i.updated_at)}</span>
					{#if i.state === 'skipped' && i.reason}<span class="muted">· {i.reason}</span>{/if}
					{#if i.state === 'skipped' && i.tmdb_id}
						<button class="link small" onclick={() => act(i.id, () => post(`/watchlist/items/${i.id}/approve`), `${i.name}: added.`)}>{tx.try_again}</button>
					{/if}
				</div>
			{/each}
		</div>
	{/if}
</div>

<style>
	h3 {
		margin: 0.5rem 0 0;
		font-size: 1rem;
	}
	p {
		margin: 0;
	}
	.account {
		border-bottom: 1px solid var(--border);
		padding-bottom: 0.5rem;
	}
	.options {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
		gap: 0.75rem;
	}
	.field {
		display: grid;
		gap: 0.25rem;
	}
	.block {
		display: grid;
		gap: 0.35rem;
	}
	.line {
		gap: 0.5rem;
	}
	.warn-text {
		color: var(--warn, #d9a441);
	}
</style>
