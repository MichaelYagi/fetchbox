<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, patch, type S } from '#lib/api.ts';

	// Reverse proxy (nginx, Caddy, Traefik; Authelia / Authentik) and webhook limits.
	type Net = { trusted_proxies: string[]; auth_header: string | null; block_private_webhooks: boolean; public_url?: string | null };
	let me = $state<S['Me'] | null>(null);
	let proxies = $state('');
	let headerOn = $state(false);
	let header = $state('Remote-User');
	let blockPrivate = $state(false);
	let publicUrl = $state('');
	let error = $state('');
	let saved = $state('');
	let busy = $state(false);

	async function load() {
		const cfg = await get<{ config: { network?: Net } }>('/system/config');
		const n = cfg.config.network;
		proxies = (n?.trusted_proxies ?? []).join('\n');
		headerOn = !!n?.auth_header;
		header = n?.auth_header ?? 'Remote-User';
		blockPrivate = n?.block_private_webhooks ?? false;
		publicUrl = n?.public_url ?? '';
		me = await get<S['Me']>('/auth/me');
	}
	$effect(() => {
		load().catch(() => {});
	});

	async function save(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = saved = '';
		try {
			await patch('/system/config', {
				network: {
					trusted_proxies: proxies.split(/[\s,]+/).filter(Boolean),
					auth_header: headerOn ? header.trim() || 'Remote-User' : null,
					block_private_webhooks: blockPrivate,
					public_url: publicUrl.trim() || null
				}
			});
			await load();
			saved = tx.saved_dot;
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}

	const behindProxy = $derived(me && me.connected_from && me.ip !== me.connected_from);
</script>

<form class="card stack" onsubmit={save}>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if me}
		<p class="small">
			{tx.fetchbox_sees_this_browser_at} <strong class="mono">{me.ip}</strong>{#if behindProxy}{tx.through_the_proxy_at}
				<span class="mono">{me.connected_from}</span>{/if}.
		</p>
	{/if}

	<h3>{tx.public_address}</h3>
	<p class="muted small">
		{tx.the_address_people_use_to_reach}
	</p>
	<label>{tx.public_address}
		<input bind:value={publicUrl} spellcheck="false" autocomplete="off" placeholder={tx.https_fetchbox_example_com} />
	</label>

	<h3>{tx.reverse_proxy}</h3>
	<p class="muted small">
		{tx.only_if_fetchbox_sits_behind_nginx}
		<span class="mono">172.18.0.0/16</span> {tx.for_docker_so_fetchbox_shows_and}
		{#if me?.connected_from && !behindProxy}{tx.the_address_connecting_right_now_is}
			<span class="mono">{me.connected_from}</span>.{/if}
	</p>
	<label>{tx.trusted_proxies} <span class="muted small">{tx.one_per_line}</span>
		<textarea rows="2" bind:value={proxies} spellcheck="false" placeholder="127.0.0.1"></textarea>
	</label>
	<label class="check"
		><input type="checkbox" bind:checked={headerOn} /> {tx.sign_in_whoever_the_proxy_says}</label
	>
	{#if headerOn}
		<label class="small">{tx.header}
			<input bind:value={header} spellcheck="false" autocomplete="off" />
		</label>
		<p class="notice warn small">
			{tx.anyone_who_can_reach_fetchbox_through}
		</p>
	{/if}

	<h3>{tx.webhooks}</h3>
	<label class="check"
		><input type="checkbox" bind:checked={blockPrivate} /> {tx.only_send_webhooks_and_discord_messages}</label
	>
	<p class="muted small">
		{tx.for_a_fetchbox_reachable_from_the}
	</p>

	<div class="row">
		<button class="primary" disabled={busy}>{busy ? tx.saving_ellipsis : tx.save}</button>
		{#if saved}<span class="small">{saved}</span>{/if}
	</div>
</form>

<style>
	.mono {
		font-family: var(--mono, ui-monospace, monospace);
	}
	.check {
		display: flex;
		gap: 0.4rem;
		align-items: center;
	}
	h3 {
		margin: 0.4rem 0 0;
	}
</style>
