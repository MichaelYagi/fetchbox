<script lang="ts">
	// Settings > Users (admins): who signs in. Add someone (invite-only: there's no sign-up),
	// say who they are on your media server, and send them their invite: a message to copy
	// or share, or to email when email is set up. Switch them on or off; how their requests
	// are handled; a new link (a forgotten password); delete them.
	import { ago, ApiError, del, get, patch, post, type S } from './api.ts';
	import { ask as confirm, askText } from './dialogs.svelte.ts';
	import { session } from './session.svelte.ts';

	type U = S['UserOut'];
	type M = S['MediaUser'];
	let users = $state<U[] | null>(null);
	let opts = $state<S['InviteOptions'] | null>(null);
	let people = $state<M[]>([]);
	let error = $state('');
	let busy = $state<string | null>(null);
	let name = $state('');
	let email = $state('');
	let role = $state<'requester' | 'admin'>('requester');
	let pick = $state(''); // "plex:7"
	let adding = $state(false);
	let adding_mode = $state<'plex' | 'invite' | null>(null);
	let openPlex = $state(false);

	async function load() {
		try {
			[users, opts] = await Promise.all([get<U[]>('/users'), get<S['InviteOptions']>('/users/invite-options')]);
			people = await get<M[]>('/users/media-users').catch(() => []);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});
	const key = (m: M | null | undefined) => (m ? `${m.kind}:${m.id}` : '');
	const byKey = (k: string) => people.find((m) => key(m) === k) ?? null;
	const label = (m: M) =>
		m.where === 'home' ? `${m.name} (Plex Home${m.managed ? ', managed' : ''})` : m.where === 'friend' ? `${m.name} (friend)` : m.name;
	// a protected Plex Home user: their Home PIN, to read their watchlist (asked once)
	async function withPin(m: M | null): Promise<M | null | undefined> {
		if (!m || !m.protected) return m;
		const pin = await askText(`${m.name} has a Plex Home PIN. Enter it so Fetchbox can read their watchlist (it's kept sealed).`, { ok: 'Link', password: true });
		return pin === null ? undefined : { ...m, pin };
	}
	// how requesters may sign in besides their password (Settings: requests.sign_in)
	let ways = $state<string[]>(['password']);
	async function loadWays() {
		const cfg = await get<{ config: { requests?: { sign_in?: string[] } } }>('/system/config').catch(() => null);
		ways = cfg?.config.requests?.sign_in ?? ['password'];
		openPlex = !!(cfg?.config.requests as { plex_open?: boolean } | undefined)?.plex_open;
	}
	$effect(() => {
		loadWays();
	});
	async function setWay(w: string, on: boolean) {
		const next = ['password', ...['plex', 'jellyfin', 'emby'].filter((x) => (x === w ? on : ways.includes(x)))];
		try {
			await patch('/system/config', { requests: { sign_in: next } });
			ways = next;
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		}
	}
	const hasPlex = $derived(people.some((m) => m.kind === 'plex') || opts?.server === 'Plex');
	// Plex people without a Fetchbox account yet
	const notAdded = $derived(
		people.filter((m) => m.kind === 'plex' && m.where !== 'server' && !(users ?? []).some((u) => u.media_user && key(u.media_user) === key(m)))
	);
	async function setOpen(on: boolean) {
		try {
			await patch('/system/config', { requests: { plex_open: on, sign_in: on ? ['password', 'plex'] : ways } });
			openPlex = on;
			await loadWays();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		}
	}
	async function addFromPlex(m: M) {
		adding = true;
		error = '';
		try {
			const who = await withPin(m);
			if (who === undefined) return;
			const managed = m.managed; // no Plex sign-in of their own: a password instead
			if (!managed && !ways.includes('plex')) await setWay('plex', true);
			const u = await post<S['UserCreated']>('/users', { name: m.name, media_user: who, invite: managed });
			if (managed) openInvite(u, u.invite, u.invite_url);
			else openPlexNote(u);
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			adding = false;
		}
	}
	// what to tell someone added from Plex (no link: they sign in with Plex)
	function openPlexNote(u: U | S['UserCreated']) {
		const base = opts?.public_url ?? location.origin;
		invite = {
			user: u,
			link: base,
			to: u.email ?? '',
			message: `Hi ${u.name}! You can now ask me for movies and shows.\n1. Accept my Plex invite (check your email or Plex notifications), if you haven't yet.\n2. Go to ${base} and press "Sign in with Plex".\nAnything you add to your Plex watchlist gets asked for too. You'll get a notification when it's ready to watch in Plex.`
		};
		copied = false;
		sent = '';
	}
	const serverKind = $derived(people.find((m) => m.kind !== 'plex')?.kind ?? (people.length ? 'plex' : ''));
	function watchlistLine(u: U): string {
		const w = u.watchlist;
		if (!w) return '';
		if (w.error) return `Watchlist: ${w.error}`;
		if (!w.last_read) return 'Watchlist followed: not read yet';
		const bits = [`${w.titles ?? 0} on it`, `${w.requested} requested`];
		if (w.already_there) bits.push(`${w.already_there} already in ${opts?.server || 'the library'}`);
		return `Watchlist: ${bits.join(' · ')} · read ${ago(w.last_read)}`;
	}
	// a name, or an email, that matches someone on the server: suggested
	$effect(() => {
		const n = name.trim().toLowerCase();
		if (pick || !n) return;
		const hit = people.find((m) => m.name.toLowerCase() === n || m.name.toLowerCase().startsWith(n + ' '));
		if (hit) pick = key(hit);
	});
	const noServer = $derived(!!opts && !opts.server);

	async function add(e: SubmitEvent) {
		e.preventDefault();
		if (!name.trim()) return;
		adding = true;
		error = '';
		try {
			const who = role === 'requester' ? await withPin(byKey(pick)) : null;
			if (who === undefined) return; // (the PIN was cancelled)
			const u = await post<S['UserCreated']>('/users', {
				name: name.trim(),
				role,
				email: email.trim() || null,
				media_user: who
			});
			openInvite(u, u.invite, u.invite_url);
			name = email = pick = '';
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			adding = false;
		}
	}
	async function change(u: U, body: Record<string, unknown>) {
		busy = u.id;
		error = '';
		try {
			await patch(`/users/${u.id}`, body);
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = null;
			await load();
		}
	}
	async function newLink(u: U) {
		const got = await post<S['InviteOut']>(`/users/${u.id}/invite`, {});
		openInvite(u, got.invite, got.invite_url);
	}
	async function remove(u: U) {
		const msg = `Delete ${u.name}? Their waiting requests and notifications go too; what they asked for that's already here stays.`;
		if (!(await confirm(msg, 'Delete', true))) return;
		busy = u.id;
		try {
			await del(`/users/${u.id}`);
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = null;
		}
	}

	// ---- the invite: a message to copy, share or email ------------------------------------
	const TEMPLATE_KEY = 'fetchbox-invite-message';
	const DEFAULT =
		"Hi {name}! I've set you up on Fetchbox, so you can ask for movies, shows and music. Open this link to choose your password: {link} (it works once, for 7 days).{server}";
	function template(): string {
		try {
			return localStorage.getItem(TEMPLATE_KEY) || DEFAULT;
		} catch {
			return DEFAULT;
		}
	}
	type Invite = { user: U | S['UserCreated']; link: string; message: string; to: string };
	let invite = $state<Invite | null>(null);
	let copied = $state(false);
	let sending = $state(false);
	let sent = $state('');
	function openInvite(user: U | S['UserCreated'], path: string, full: string | null) {
		const link = full ?? location.origin + path;
		const server = opts?.server ? ` Once something's ready, watch it in ${opts.server} as usual.` : '';
		const message = template().replaceAll('{name}', user.name).replaceAll('{link}', link).replaceAll('{server}', server);
		invite = { user, link, message, to: user.email ?? '' };
		copied = false;
		sent = '';
	}
	// the wording kept for next time (the name and the link put back as placeholders)
	function keepWording() {
		if (!invite) return;
		const server = opts?.server ? ` Once something's ready, watch it in ${opts.server} as usual.` : '';
		let t = invite.message.replaceAll(invite.link, '{link}').replaceAll(invite.user.name, '{name}');
		if (server) t = t.replaceAll(server, '{server}');
		try {
			if (t.includes('{link}')) localStorage.setItem(TEMPLATE_KEY, t);
		} catch {
			/* not kept: the default next time */
		}
	}
	async function copy() {
		if (!invite) return;
		keepWording();
		try {
			await navigator.clipboard.writeText(invite.message);
			copied = true;
		} catch {
			copied = false;
		}
	}
	const canShare = typeof navigator !== 'undefined' && 'share' in navigator;
	async function share() {
		if (!invite) return;
		keepWording();
		try {
			await navigator.share({ title: 'Fetchbox', text: invite.message });
		} catch {
			/* closed, or not allowed: the message is still there to copy */
		}
	}
	async function sendEmail() {
		if (!invite || !invite.to.trim()) return;
		keepWording();
		sending = true;
		error = '';
		try {
			await post(`/users/${invite.user.id}/invite/email`, {
				to: invite.to.trim(),
				subject: `${opts?.from_name ?? 'Fetchbox'} invited you to Fetchbox`,
				message: invite.message
			});
			sent = invite.to.trim();
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			sending = false;
		}
	}
	// the link only works at home: no public address, and this page is on a home address
	const homeOnly = $derived.by(() => {
		if (opts?.public_url || typeof location === 'undefined') return false;
		const h = location.hostname;
		return h === 'localhost' || h.endsWith('.local') || /^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(h) || !h.includes('.');
	});

	const KINDS: [string, string][] = [
		['movie', 'Movies'],
		['series', 'TV'],
		['music', 'Music']
	];
	const allows = (u: U, k: string) => !u.kinds || u.kinds.includes(k);
	function toggleKind(u: U, k: string, on: boolean) {
		const now = KINDS.map(([x]) => x).filter((x) => (x === k ? on : allows(u, x)));
		change(u, now.length === KINDS.length ? { every_kind: true } : { kinds: now });
	}
	const WAYS: Record<string, string> = { password: 'a password', plex: 'Plex', jellyfin: 'Jellyfin', emby: 'Emby' };
	const me = $derived(session.me?.id);
	let expanded = $state<string | null>(null);
	let checking = $state<string | null>(null);
	// one line under their name: where they are, and their requests
	function summary(u: U): string {
		if (u.role === 'admin') return u.invite_pending ? 'Admin · hasn\'t set a password yet' : 'Manages Fetchbox';
		const parts = [
			u.media_user ? `${opts?.server || 'Server'}: ${u.media_user.name}` : `Not linked to ${opts?.server || 'the media server'}`,
			u.auto_approve ? 'approved automatically' : 'you approve',
			`${u.requests} request${u.requests === 1 ? '' : 's'}`
		];
		if (u.watchlist && !u.watchlist.error) parts.push('watchlist followed');
		return parts.join(' · ');
	}
	// a person's watchlist titles, and what became of each (shown on asking)
	let titles = $state<Record<string, S['WatchlistTitle'][]>>({});
	async function loadTitles(u: U) {
		titles = { ...titles, [u.id]: await get<S['WatchlistTitle'][]>(`/users/${u.id}/watchlist`).catch(() => []) };
	}
	function fate(t: S['WatchlistTitle']): string {
		if (t.state === 'requested') return 'requested';
		if (t.state === 'in_library') return t.reason?.includes('already in') ? t.reason.slice(t.reason.indexOf('already in')) : 'already here';
		return t.reason ? `skipped: ${t.reason}` : 'skipped';
	}
	let tested = $state<Record<string, string>>({});
	async function testNotify(u: U) {
		tested = { ...tested, [u.id]: 'Sending…' };
		try {
			const r = await post<S['TestSent']>(`/users/${u.id}/notify-test`, {});
			const bits = [r.email && `Email: ${r.email}`, r.push && `Push: ${r.push}`].filter(Boolean);
			tested = { ...tested, [u.id]: bits.join(' · ') || 'Nothing to send to' };
		} catch (err) {
			tested = { ...tested, [u.id]: err instanceof ApiError ? err.message : String(err) };
		}
	}
	async function checkNow(u: U) {
		checking = u.id;
		error = '';
		try {
			await post(`/users/${u.id}/watchlist/check`, {});
			if (titles[u.id]) await loadTitles(u);
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			checking = null;
		}
	}
	const serverName = $derived(opts?.server || 'the media server');
</script>

<div class="card stack">
	<p class="muted small">
		Friends and family can ask for movies and shows (and music); you approve, and they watch in {opts?.server || 'your media server'}.
		<a href="https://github.com/MichaelYagi/fetchbox/blob/main/docs/requests.md" target="_blank" rel="noreferrer">How it works</a>
	</p>
	{#if noServer}
		<p class="notice warn small">
			Requests need a media server, where people watch what they asked for. <a href="/settings/connections#media-servers">Connect Plex, Jellyfin or Emby</a> first.
		</p>
	{:else}
		<div class="adders">
			{#if hasPlex}<button class:primary={adding_mode !== 'plex'} class:on={adding_mode === 'plex'} onclick={() => (adding_mode = adding_mode === 'plex' ? null : 'plex')}>Add from Plex</button>{/if}
			<button class:on={adding_mode === 'invite'} onclick={() => (adding_mode = adding_mode === 'invite' ? null : 'invite')}>Invite someone</button>
		</div>

		{#if adding_mode === 'plex'}
			<!-- the people you share Plex with, not in Fetchbox yet: one click each -->
			<div class="panel">
				<p class="small muted">People you share Plex with. They sign in with Plex; a managed Plex Home user gets an invite link for a password instead.</p>
				{#if notAdded.length}
					<ul class="plexlist">
						{#each notAdded as m (key(m))}
							<li>
								<span>{m.name} <span class="muted small">{m.where === 'home' ? (m.managed ? 'Plex Home · managed' : 'Plex Home') : 'friend'}</span></span>
								<button class="small" disabled={adding} onclick={() => addFromPlex(m)}>Add</button>
							</li>
						{/each}
					</ul>
				{:else}
					<p class="small">Everyone you share Plex with is here already. To add someone new, share Plex with them first (Plex › Manage Library Access).</p>
				{/if}
			</div>
		{:else if adding_mode === 'invite'}
			<!-- anyone else: a link to choose a password -->
			<form class="panel add" onsubmit={add}>
				<label class="grow">Name <input bind:value={name} placeholder="Sam" maxlength="100" /></label>
				<label class="grow">Email <input type="email" bind:value={email} placeholder="Optional: to email the link" maxlength="320" /></label>
				<label>Role
					<select bind:value={role}>
						<option value="requester">Requester</option>
						<option value="admin">Admin</option>
					</select>
				</label>
				<button class="primary" disabled={adding || !name.trim()}>{adding ? 'Adding…' : 'Create invite'}</button>
			</form>
		{/if}
	{/if}

	{#if invite}
		<div class="notice info invite stack">
			<strong>Send {invite.user.name} their invite</strong>
			<textarea bind:value={invite.message} rows="4" aria-label="Invite message"></textarea>
			{#if homeOnly}
				<p class="small warn-text">This link only works on your home network. To let people in from anywhere, set a public address under <a href="/settings/network">Settings › Network</a>.</p>
			{/if}
			<div class="row wrap">
				<button class="small" onclick={copy}>{copied ? 'Copied ✓' : 'Copy message'}</button>
				{#if canShare}<button class="small" onclick={share}>Share…</button>{/if}
				{#if opts?.email}
					<span class="mail">
						<input type="email" bind:value={invite.to} placeholder="Their email" aria-label="Their email" />
						<button class="small" onclick={sendEmail} disabled={sending || !invite.to.trim()}>{sending ? 'Sending…' : 'Send by email'}</button>
					</span>
				{/if}
				<button class="small" onclick={() => (invite = null)}>Done</button>
			</div>
			{#if sent}<p class="small ok-text">Emailed to {sent} ✓</p>{/if}
			{#if !opts?.email}<p class="small muted">To email invites, set up email under <a href="/settings/connections#notifications">Notifications</a>.</p>{/if}
		</div>
	{/if}
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if !noServer && hasPlex}
		<div class="ways small">
			<label class="switch"><input type="checkbox" checked={openPlex} onchange={(e) => setOpen(e.currentTarget.checked)} /> Anyone I share Plex with can sign in</label>
			<span class="muted">(off: only people added here)</span>
		</div>
	{/if}

	{#if users === null}
		<p class="muted">Loading…</p>
	{:else}
		<ul class="users">
			{#each users as u (u.id)}
				{@const isOpen = expanded === u.id}
				<li class:off={!u.enabled} class:open={isOpen}>
					<!-- the row: who, and a line of what matters; click to change anything -->
					<button class="row-head" aria-expanded={isOpen} onclick={() => (expanded = isOpen ? null : u.id)}>
						<span class="avatar" aria-hidden="true">{u.name.slice(0, 1).toUpperCase()}</span>
						<span class="names">
							<span class="line1">
								<strong>{u.name}{u.id === me ? ' (you)' : ''}</strong>
								<span class="tag">{u.role === 'admin' ? 'Admin' : 'Requester'}</span>
								{#if !u.enabled}<span class="tag warn">Off</span>{/if}
								{#if u.invite_pending}<span class="tag warn">Invite not used</span>{/if}
								{#if u.watchlist?.error}<span class="tag warn">Watchlist problem</span>{/if}
								{#if u.waiting}<span class="tag accent">{u.waiting} waiting</span>{/if}
							</span>
							<span class="muted small">{summary(u)}</span>
						</span>
						<span class="chev" aria-hidden="true">{isOpen ? '▾' : '▸'}</span>
					</button>

					{#if isOpen}
						<div class="details">
							{#if u.role === 'requester'}
								<section>
									<h4>{opts?.server || 'Media server'}</h4>
									<label class="field">Who they are there
										<select
											value={key(u.media_user)}
											disabled={busy === u.id}
											onchange={async (e) => {
												const target = e.currentTarget;
												const who = await withPin(byKey(target.value));
												if (who === undefined) target.value = key(u.media_user);
												else change(u, { media_user: who });
											}}
										>
											<option value="">Not linked</option>
											{#if u.media_user && !byKey(key(u.media_user))}<option value={key(u.media_user)}>{u.media_user.name}</option>{/if}
											{#each people as m (key(m))}<option value={key(m)}>{label(m)}</option>{/each}
										</select>
									</label>
									<p class="hint small">
										{u.media_user
											? `Linked: “keep until watched” follows what ${u.media_user.name} watches.`
											: 'Not linked: they can keep requests for some days, not “until watched”.'}
									</p>
									{#if u.watchlist}
										<div class="wl" class:bad={!!u.watchlist.error}>
											<span class="small">{watchlistLine(u)}</span>
											<span class="wl-buttons">
												{#if u.watchlist.titles}
													<button class="small" onclick={() => (titles[u.id] ? (titles = { ...titles, [u.id]: undefined as never }) : loadTitles(u))}>
														{titles[u.id] ? 'Hide titles' : 'Show titles'}
													</button>
												{/if}
												<button class="small" disabled={checking === u.id} onclick={() => checkNow(u)}>{checking === u.id ? 'Checking…' : 'Check now'}</button>
											</span>
											{#if titles[u.id]}
												<ul class="wl-titles">
													{#each titles[u.id] as t (t.name + t.seen_at)}
														<li class="small">
															<span>{t.name}{t.year ? ` (${t.year})` : ''} <span class="muted">· {t.kind === 'series' ? 'show' : 'movie'}</span></span>
															<span class="fate {t.state}">{fate(t)}</span>
														</li>
													{:else}
														<li class="small muted">Nothing read from it yet.</li>
													{/each}
												</ul>
											{/if}
										</div>
									{/if}
								</section>

								<section>
									<h4>Requests</h4>
									<label class="field">When they request something
										<select value={u.auto_approve ? 'auto' : 'ask'} disabled={busy === u.id} onchange={(e) => change(u, { auto_approve: e.currentTarget.value === 'auto' })}>
											<option value="ask">Ask me first</option>
											<option value="auto">Approve it automatically</option>
										</select>
									</label>
									<div class="field">
										<span>They can request</span>
										<span class="checks" role="group" aria-label="What they can request">
											{#each KINDS as [k, label] (k)}
												<label class="switch"><input type="checkbox" checked={allows(u, k)} disabled={busy === u.id} onchange={(e) => toggleKind(u, k, e.currentTarget.checked)} /> {label}</label>
											{/each}
										</span>
									</div>
									<label class="switch">
										<input type="checkbox" checked={u.keep_forever} disabled={busy === u.id} onchange={(e) => change(u, { keep_forever: e.currentTarget.checked })} />
										They can choose to keep things for good
									</label>
								</section>
							{/if}

							<section>
								<h4>Notify them</h4>
								<p class="hint small">Besides the bell in Fetchbox.</p>
								<div class="notify">
									<label class="switch">
										<input type="checkbox" checked={u.notify_email} disabled={busy === u.id || !opts?.email} onchange={(e) => change(u, { notify_email: e.currentTarget.checked })} />
										By email
									</label>
									<input
										type="email"
										placeholder="Their email"
										value={u.email ?? ''}
										aria-label="Their email"
										onchange={(e) => change(u, { email: e.currentTarget.value })}
									/>
								</div>
								{#if !opts?.email}<p class="hint small">To email, set up email under <a href="/settings/connections#notifications">Notifications</a>.</p>{/if}
								<label class="field">Push to their phone (ntfy)
									<input
										placeholder="https://ntfy.sh/a-topic-only-they-know"
										value={u.ntfy_url ?? ''}
										spellcheck="false"
										onchange={(e) => change(u, { ntfy_url: e.currentTarget.value })}
									/>
								</label>
								{#if u.notify_email || u.ntfy_url}
									<div class="actions">
										<button class="small" onclick={() => testNotify(u)}>Send a test</button>
										{#if tested[u.id]}<span class="small muted">{tested[u.id]}</span>{/if}
									</div>
								{/if}
							</section>

							<section>
								<h4>Account</h4>
								<label class="switch" title={u.id === me ? "You can't switch yourself off" : ''}>
									<input type="checkbox" checked={u.enabled} disabled={busy === u.id || u.id === me} onchange={(e) => change(u, { enabled: e.currentTarget.checked })} />
									Allowed to sign in
								</label>
								<p class="hint small">
									Signs in with {u.invite_pending ? 'nothing yet (invite not used)' : u.signs_in_with.map((w) => WAYS[w] ?? w).join(' or ') || '—'}{u.email ? ` · ${u.email}` : ''}
								</p>
								<div class="actions">
									<button class="small" onclick={() => newLink(u)}>{u.invite_pending ? 'Send a new invite' : 'Send a link to set a new password'}</button>
									{#if u.id !== me}
										<button class="small" onclick={() => post(`/users/${u.id}/sign-out`, {})}>Sign out everywhere</button>
										<button class="small" onclick={() => change(u, { role: u.role === 'admin' ? 'requester' : 'admin' })}>{u.role === 'admin' ? 'Make requester' : 'Make admin'}</button>
										<button class="small danger" onclick={() => remove(u)}>Delete</button>
									{/if}
								</div>
							</section>
						</div>
					{/if}
				</li>
			{/each}
		</ul>
	{/if}
</div>

<style>
	.add {
		display: flex;
		flex-wrap: wrap;
		gap: 0.6rem;
		align-items: flex-end;
	}
	.add .grow {
		flex: 1 1 11rem;
		min-width: 0;
	}
	.add select {
		width: auto;
	}
	.invite textarea {
		width: 100%;
		box-sizing: border-box;
		resize: vertical;
		font: inherit;
	}
	.wrap {
		flex-wrap: wrap;
		gap: 0.4rem;
	}
	.mail {
		display: inline-flex;
		gap: 0.4rem;
		flex: 1 1 16rem;
		min-width: 0;
	}
	.mail input {
		flex: 1;
		min-width: 0;
	}
	.warn-text {
		color: var(--warn);
		margin: 0;
	}
	.ok-text {
		color: var(--ok);
		margin: 0;
	}
	.invite p {
		margin: 0;
	}
	.adders {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.adders button.on {
		border-color: var(--accent);
		color: var(--accent);
	}
	.panel {
		padding: 0.75rem;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface-2);
	}
	.panel p {
		margin: 0 0 0.5rem;
	}
	.plexlist {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.35rem;
	}
	.plexlist li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 0.5rem;
		overflow-wrap: anywhere;
	}
	.ways {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem 1rem;
	}
	.users {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.5rem;
	}
	.users li {
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface);
	}
	.users li.open {
		border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
	}
	.row-head {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		width: 100%;
		padding: 0.65rem 0.8rem;
		border: 0;
		background: transparent;
		color: inherit;
		text-align: left;
		cursor: pointer;
		font: inherit;
	}
	.row-head:hover {
		background: var(--surface-2);
	}
	.users li.off .avatar,
	.users li.off strong {
		opacity: 0.55;
	}
	.avatar {
		flex: none;
		width: 2.2rem;
		height: 2.2rem;
		border-radius: 50%;
		display: grid;
		place-items: center;
		background: var(--surface-2);
		font-weight: 700;
	}
	.names {
		flex: 1;
		display: grid;
		gap: 0.15rem;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.line1 {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.3rem 0.5rem;
	}
	.tag {
		font-size: 0.72rem;
		padding: 0.05rem 0.5rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--muted);
		white-space: nowrap;
	}
	.tag.warn {
		color: var(--warn);
		border-color: currentColor;
	}
	.tag.accent {
		color: var(--accent);
		border-color: currentColor;
	}
	.chev {
		flex: none;
		color: var(--muted);
	}
	.details {
		display: grid;
		gap: 1rem;
		padding: 0.3rem 0.9rem 0.9rem;
		border-top: 1px solid var(--border);
	}
	section {
		display: grid;
		gap: 0.5rem;
		padding-top: 0.6rem;
	}
	h4 {
		margin: 0;
		font-size: 0.8rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--muted);
	}
	.field {
		display: grid;
		gap: 0.25rem;
		max-width: 26rem;
	}
	.notify {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem 0.8rem;
		max-width: 26rem;
	}
	.notify input[type='email'] {
		flex: 1 1 12rem;
		min-width: 0;
	}
	.checks {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem 1rem;
	}
	.hint {
		margin: 0;
		color: var(--muted);
	}
	.wl {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
		padding: 0.5rem 0.7rem;
		border-radius: calc(var(--radius) - 2px);
		background: var(--surface-2);
	}
	.wl.bad {
		color: var(--warn);
	}
	.wl-buttons {
		display: inline-flex;
		gap: 0.4rem;
	}
	.wl-titles {
		flex-basis: 100%;
		list-style: none;
		margin: 0.2rem 0 0;
		padding: 0;
		display: grid;
		gap: 0.3rem;
	}
	.wl-titles li {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 0.2rem 0.75rem;
		padding-top: 0.3rem;
		border-top: 1px solid var(--border);
		overflow-wrap: anywhere;
	}
	.fate {
		color: var(--muted);
	}
	.fate.requested {
		color: var(--accent);
	}
	.switch {
		display: inline-flex;
		align-items: center;
		gap: 0.45rem;
	}
	.switch input {
		width: auto;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem;
	}
	.danger {
		color: var(--error);
	}
</style>
