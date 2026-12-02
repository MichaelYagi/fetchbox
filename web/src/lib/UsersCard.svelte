<script lang="ts">
	// Settings > Users (admins): who signs in. Add someone and send them their invite link;
	// switch them on or off; how their requests are handled; delete them.
	import { ApiError, del, get, patch, post, type S } from './api.ts';
	import { ask as confirm } from './dialogs.svelte.ts';
	import { session } from './session.svelte.ts';

	type U = S['UserOut'];
	let users = $state<U[] | null>(null);
	let error = $state('');
	let busy = $state<string | null>(null);
	let name = $state('');
	let role = $state<'requester' | 'admin'>('requester');
	let adding = $state(false);
	// a link just made: shown until copied or dismissed (it isn't shown again)
	let link = $state<{ who: string; url: string } | null>(null);
	let copied = $state(false);

	async function load() {
		try {
			users = await get<U[]>('/users');
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});

	async function add(e: SubmitEvent) {
		e.preventDefault();
		if (!name.trim()) return;
		adding = true;
		error = '';
		try {
			const u = await post<S['UserCreated']>('/users', { name: name.trim(), role });
			link = { who: u.name, url: location.origin + u.invite };
			copied = false;
			name = '';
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
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
			await load();
		} finally {
			busy = null;
		}
	}
	async function invite(u: U) {
		const got = await post<S['InviteOut']>(`/users/${u.id}/invite`, {});
		link = { who: u.name, url: location.origin + got.invite };
		copied = false;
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
	async function signOut(u: U) {
		await post(`/users/${u.id}/sign-out`, {});
	}
	async function copy() {
		if (!link) return;
		try {
			await navigator.clipboard.writeText(link.url);
			copied = true;
		} catch {
			copied = false; // (the link is selectable below)
		}
	}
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
	const WAYS: Record<string, string> = { password: 'Password', plex: 'Plex', jellyfin: 'Jellyfin', emby: 'Emby' };
	const me = $derived(session.me?.id);
	let menu = $state<string | null>(null);
</script>

<div class="card stack">
	<p class="muted small">
		Friends and family can ask for movies, shows and music. Add someone, send them their invite link, and they choose how to sign in: a password, or their Plex, Jellyfin or Emby account. They only see Discover and their own requests; you approve them under Requests.
	</p>
	<form class="add" onsubmit={add}>
		<label class="grow">Name <input bind:value={name} placeholder="Sam" maxlength="100" /></label>
		<label>Role
			<select bind:value={role}>
				<option value="requester">Requester</option>
				<option value="admin">Admin</option>
			</select>
		</label>
		<button class="primary" disabled={adding || !name.trim()}>{adding ? 'Adding…' : 'Add user'}</button>
	</form>
	{#if link}
		<div class="notice info invite">
			<p>Send this link to <strong>{link.who}</strong> (it works once, for 7 days):</p>
			<div class="row">
				<input readonly value={link.url} onfocus={(e) => e.currentTarget.select()} aria-label="Invite link" />
				<button class="small" onclick={copy}>{copied ? 'Copied ✓' : 'Copy'}</button>
				<button class="small" onclick={() => (link = null)}>Done</button>
			</div>
		</div>
	{/if}
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if users === null}
		<p class="muted">Loading…</p>
	{:else}
		<ul class="users">
			{#each users as u (u.id)}
				<li class:off={!u.enabled}>
					<div class="who">
						<span class="avatar" aria-hidden="true">{u.name.slice(0, 1).toUpperCase()}</span>
						<div class="names">
							<strong>{u.name}{u.id === me ? ' (you)' : ''}</strong>
							<span class="muted small">
								{u.role === 'admin' ? 'Admin' : 'Requester'} ·
								{u.invite_pending ? 'Invite not used yet' : `Signs in with ${u.signs_in_with.map((w) => WAYS[w] ?? w).join(', ') || '—'}`}
								{#if u.media_user_name} ({u.media_user_name}){/if}
								{#if u.role === 'requester'} · {u.requests} request{u.requests === 1 ? '' : 's'}{u.waiting ? `, ${u.waiting} waiting` : ''}{/if}
							</span>
						</div>
					</div>
					<div class="settings">
						<label class="switch small" title={u.id === me ? "You can't switch yourself off" : 'Off: they can\'t sign in or request'}>
							<input type="checkbox" checked={u.enabled} disabled={busy === u.id || u.id === me} onchange={(e) => change(u, { enabled: e.currentTarget.checked })} />
							Allowed
						</label>
						{#if u.role === 'requester'}
							<label class="small">Approval
								<select value={u.auto_approve ? 'auto' : 'ask'} disabled={busy === u.id} onchange={(e) => change(u, { auto_approve: e.currentTarget.value === 'auto' })}>
									<option value="ask">Ask me</option>
									<option value="auto">Approve automatically</option>
								</select>
							</label>
							<label class="switch small" title="May choose to keep what they request for good (otherwise until watched, or for some days)">
								<input type="checkbox" checked={u.keep_forever} disabled={busy === u.id} onchange={(e) => change(u, { keep_forever: e.currentTarget.checked })} />
								Can keep for good
							</label>
							<span class="kinds small" role="group" aria-label="What they can request">
								{#each KINDS as [k, label] (k)}
									<label class="switch"><input type="checkbox" checked={allows(u, k)} disabled={busy === u.id} onchange={(e) => toggleKind(u, k, e.currentTarget.checked)} /> {label}</label>
								{/each}
							</span>
						{/if}
						<div class="more">
							<button class="small" aria-expanded={menu === u.id} onclick={() => (menu = menu === u.id ? null : u.id)} aria-label="More for {u.name}">⋯</button>
							{#if menu === u.id}
								<div class="menu card" role="menu">
									<button role="menuitem" onclick={() => ((menu = null), invite(u))}>{u.invite_pending ? 'New invite link' : 'Send a link to reset their sign-in'}</button>
									{#if u.id !== me}
										<button role="menuitem" onclick={() => ((menu = null), signOut(u))}>Sign out everywhere</button>
										<button role="menuitem" onclick={() => ((menu = null), change(u, { role: u.role === 'admin' ? 'requester' : 'admin' }))}>
											{u.role === 'admin' ? 'Make requester' : 'Make admin'}
										</button>
										<button role="menuitem" class="danger" onclick={() => ((menu = null), remove(u))}>Delete</button>
									{/if}
								</div>
							{/if}
						</div>
					</div>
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
		flex: 1 1 12rem;
	}
	.add select {
		width: auto;
	}
	.invite p {
		margin: 0 0 0.4rem;
	}
	.invite .row {
		flex-wrap: nowrap;
	}
	.invite input {
		flex: 1;
		min-width: 0;
	}
	.users {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
	}
	.users li {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 0.6rem 1rem;
		padding: 0.75rem 0;
		border-top: 1px solid var(--border);
	}
	.users li.off .who {
		opacity: 0.55;
	}
	.who {
		display: flex;
		gap: 0.7rem;
		align-items: center;
		min-width: 0;
	}
	.avatar {
		flex: none;
		width: 2.1rem;
		height: 2.1rem;
		border-radius: 50%;
		display: grid;
		place-items: center;
		background: var(--surface-2);
		font-weight: 700;
	}
	.names {
		display: grid;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.settings {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
	}
	.settings > label:not(.switch) {
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
	}
	.settings select {
		width: auto;
	}
	.switch {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
	}
	.switch input {
		width: auto;
	}
	.kinds {
		display: inline-flex;
		gap: 0.6rem;
	}
	.more {
		position: relative;
	}
	.menu {
		position: absolute;
		right: 0;
		top: calc(100% + 0.3rem);
		z-index: 20;
		display: grid;
		min-width: 14rem;
		padding: 0.3rem;
	}
	.menu button {
		text-align: left;
		border: 0;
		background: transparent;
	}
	.menu button:hover {
		background: var(--surface-2);
	}
	.menu .danger {
		color: var(--error);
	}
</style>
