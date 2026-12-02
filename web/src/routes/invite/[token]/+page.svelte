<script lang="ts">
	// An invite link: the person chooses how they'll sign in from now on (a password, or
	// their Plex, Jellyfin or Emby account) and is signed in.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { ApiError, get, post, type S } from '#lib/api.ts';
	import { session } from '#lib/session.svelte.ts';
	import { withPlex } from '#lib/signIn.ts';

	const token = $derived(page.params.token ?? '');
	let info = $state<S['InviteInfo'] | null>(null);
	let gone = $state('');
	let error = $state('');
	let busy = $state(false);
	let way = $state<'password' | 'server'>('password');
	let username = $state('');
	let password = $state('');
	let repeat = $state('');
	let plexWaiting = $state(false);

	$effect(() => {
		get<S['InviteInfo']>(`/invites/${token}`)
			.then((i) => ((info = i), (username = i.username)))
			.catch((e) => (gone = e instanceof ApiError ? e.message : 'Could not reach Fetchbox.'));
	});
	const jellyName = $derived(info?.jellyfin ? 'Jellyfin' : info?.emby ? 'Emby' : '');

	async function done() {
		session.me = await get<S['Me']>('/auth/me');
		await goto('/', { replaceState: true }); // (the link leaves the address bar)
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		if (way === 'password' && password !== repeat) {
			error = 'The passwords do not match.';
			return;
		}
		busy = true;
		try {
			if (way === 'password') await post(`/invites/${token}/password`, { username, password });
			else await post(`/invites/${token}/media`, { username, password });
			await done();
		} catch (err) {
			error = err instanceof ApiError ? err.message : 'Could not reach Fetchbox.';
		} finally {
			busy = false;
		}
	}

	async function plex() {
		error = '';
		plexWaiting = true;
		try {
			const got = await withPlex((pin) => post<S['SignedIn']>(`/invites/${token}/plex`, { pin_id: pin }), () => !plexWaiting);
			if (got) await done();
		} catch (err) {
			error = err instanceof ApiError ? err.message : 'Could not reach Fetchbox.';
		} finally {
			plexWaiting = false;
		}
	}
</script>

<main class="center">
	<form class="card stack" onsubmit={submit}>
		<div class="row">
			<img src="/favicon.svg" alt="" width="32" height="32" />
			<h1>Fetchbox</h1>
		</div>
		{#if gone}
			<p class="notice error">{gone}</p>
			<a href="/login">Sign in</a>
		{:else if !info}
			<p class="muted">Loading…</p>
		{:else}
			<p>Hi {info.name}! You're invited to ask for movies, shows and music.</p>
			{#if info.plex}
				<button type="button" class="primary plex" onclick={plex} disabled={plexWaiting}>
					{plexWaiting ? 'Waiting for Plex… (approve it in the new tab)' : 'Sign in with Plex'}
				</button>
				<p class="small muted">What you add to your Plex watchlist becomes your requests too.</p>
				<div class="or small muted"><span>or</span></div>
			{/if}
			{#if jellyName}
				<div class="seg" role="tablist" aria-label="How you'll sign in">
					<button type="button" role="tab" aria-selected={way === 'password'} class:on={way === 'password'} onclick={() => (way = 'password')}>A password</button>
					<button type="button" role="tab" aria-selected={way === 'server'} class:on={way === 'server'} onclick={() => (way = 'server')}>Your {jellyName} account</button>
				</div>
			{/if}
			<label>
				{way === 'server' ? `${jellyName} username` : 'Username'}
				<input bind:value={username} autocomplete="username" required />
			</label>
			<label>
				{way === 'server' ? `${jellyName} password` : 'Choose a password'}
				<input type="password" bind:value={password} autocomplete={way === 'server' ? 'current-password' : 'new-password'} required />
			</label>
			{#if way === 'password'}
				<label>Repeat password <input type="password" bind:value={repeat} autocomplete="new-password" required /></label>
			{/if}
			{#if error}<p class="notice error">{error}</p>{/if}
			<button class:primary={!info.plex} disabled={busy}>{way === 'server' ? `Sign in with ${jellyName}` : 'Set password and sign in'}</button>
		{/if}
	</form>
</main>

<style>
	.center {
		display: grid;
		place-items: center;
		min-height: 80vh;
	}
	form {
		width: min(400px, 100%);
	}
	h1,
	p {
		margin: 0;
	}
	.or {
		display: flex;
		align-items: center;
		gap: 0.75rem;
	}
	.or::before,
	.or::after {
		content: '';
		flex: 1;
		border-top: 1px solid var(--border);
	}
	.seg {
		display: flex;
		gap: 0.25rem;
		padding: 0.2rem;
		border: 1px solid var(--border);
		border-radius: 999px;
	}
	.seg button {
		flex: 1;
		border: 0;
		border-radius: 999px;
		background: transparent;
	}
	.seg button.on {
		background: var(--accent);
		color: var(--accent-text);
	}
</style>
