<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	// Settings > General: API keys, for apps that talk to Fetchbox (Bazarr, nzb360, LunaSea
	// through its Sonarr/Radarr addresses; scripts). A new key is shown once.
	import { ago, ApiError, del, get, post, type S } from './api.ts';
	import { ask } from './dialogs.svelte.ts';

	type K = S['ApiKeyOut'];
	let keys = $state<K[]>([]);
	let name = $state('');
	let access = $state<'full' | 'read'>('full');
	let made = $state<{ name: string; key: string } | null>(null);
	let copied = $state(false);
	let error = $state('');
	let busy = $state(false);
	const READ = ['media:read', 'discovery:read', 'downloads:read', 'library:read', 'profiles:read', 'storage:read'];

	async function load() {
		try {
			keys = (await get<K[]>('/auth/keys')).filter((k) => !k.revoked_at);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});
	async function create(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = '';
		try {
			const k = await post<S['ApiKeyCreated']>('/auth/keys', { name: name.trim(), scopes: access === 'full' ? ['*'] : READ });
			made = { name: k.name, key: k.key };
			copied = false;
			name = '';
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}
	async function revoke(k: K) {
		if (!(await ask(`Revoke "${k.name}"? Apps using it stop working.`, 'Revoke', true))) return;
		try {
			await del(`/auth/keys/${k.id}`);
			await load();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		}
	}
	async function copy() {
		if (!made) return;
		try {
			await navigator.clipboard.writeText(made.key);
			copied = true;
		} catch {
			copied = false;
		}
	}
	const full = (k: K) => k.scopes.includes('*');
</script>

<div class="card stack">
	<p class="muted small">
		{tx.for_apps_that_talk_to_fetchbox} <code>/sonarr</code>{tx.or_radarr}<code>/radarr</code>{tx.with_a_key} <a href="https://github.com/MichaelYagi/fetchbox/blob/main/docs/compatibility.md" target="_blank" rel="noreferrer">{tx.how}</a>
	</p>
	{#if made}
		<div class="notice info stack">
			<span>{tx.your_new_key_for} <strong>{made.name}</strong> {tx.shown_once}</span>
			<div class="row">
				<input readonly value={made.key} onfocus={(e) => e.currentTarget.select()} aria-label={tx.new_key} />
				<button class="small" onclick={copy}>{copied ? 'Copied ✓' : 'Copy'}</button>
				<button class="small" onclick={() => (made = null)}>{tx.done}</button>
			</div>
		</div>
	{/if}
	{#if error}<p class="notice error">{error}</p>{/if}
	{#each keys as k (k.id)}
		<div class="spread key">
			<div>
				<strong>{k.name}</strong> <span class="muted small">{full(k) ? 'Full access' : 'Read only'}</span>
				<div class="muted small">{k.last_used_at ? `Used ${ago(k.last_used_at)}` : 'Not used yet'}</div>
			</div>
			<button class="small danger" onclick={() => revoke(k)}>{tx.revoke}</button>
		</div>
	{/each}
	<form class="row new" onsubmit={create}>
		<input class="grow" bind:value={name} placeholder={tx.what_it_s_for_bazarr} required maxlength="100" />
		<select bind:value={access} aria-label={tx.access}>
			<option value="full">{tx.full_access}</option>
			<option value="read">{tx.read_only}</option>
		</select>
		<button class="primary" disabled={busy || !name.trim()}>{tx.new_key}</button>
	</form>
</div>

<style>
	.key {
		padding: 0.5rem 0;
		border-top: 1px solid var(--border);
	}
	.row input {
		flex: 1;
		min-width: 0;
	}
	select {
		width: auto;
	}
	.new {
		flex-wrap: wrap;
	}
	.new input {
		flex: 1 1 14rem;
	}
	code {
		font-size: 0.85em;
	}
</style>
