<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { ApiError, get, post, type S } from '#lib/api.ts';
	import { session } from '#lib/session.svelte.ts';
	import { withPlex } from '#lib/signIn.ts';

	let setup = $state<boolean | null>(null);
	// the username last signed in with here (a family member's phone keeps theirs), else admin
	const USER_KEY = 'fetchbox-username';
	let username = $state(savedUser());
	function savedUser(): string {
		try {
			return localStorage.getItem(USER_KEY) || 'admin';
		} catch {
			return 'admin';
		}
	}
	let password = $state('');
	let repeat = $state('');
	let remember = $state(true); // signed in until 14 days after the last use
	let error = $state('');
	let busy = $state(false);

	$effect(() => {
		// A one-time sign-in link from the tray ("Open Fetchbox"): no password prompt.
		const code = page.url.searchParams.get('code');
		if (code) {
			post('/auth/login-code', { code })
				.then(async () => {
					session.me = await get<S['Me']>('/auth/me');
					await goto('/', { replaceState: true }); // the code leaves the address bar
				})
				.catch((err) => {
					error = err instanceof ApiError ? err.message : 'Could not reach Fetchbox.';
				});
		}
		get<{ setup_required: boolean }>('/auth/status').then((s) => (setup = s.setup_required));
	});

	// friends and family: their media-server account instead of a Fetchbox password
	let ways = $state<S['SignInOptions'] | null>(null);
	$effect(() => {
		get<S['SignInOptions']>('/sign-in/options')
			.then((w) => (ways = w))
			.catch(() => (ways = null));
	});
	const jellyName = $derived(ways?.jellyfin ? 'Jellyfin' : ways?.emby ? 'Emby' : '');
	let withServer = $state(false); // the form signs in with Jellyfin or Emby
	let plexWaiting = $state(false);

	async function signedIn() {
		session.me = await get<S['Me']>('/auth/me');
		const next = page.url.searchParams.get('next');
		await goto(next && next.startsWith('/') && !next.startsWith('//') ? next : '/');
	}

	async function plex() {
		error = '';
		plexWaiting = true;
		try {
			const got = await withPlex((pin) => post<S['SignedIn']>('/sign-in/plex/finish', { pin_id: pin }), () => !plexWaiting);
			if (got) await signedIn();
		} catch (err) {
			error = err instanceof ApiError ? err.message : 'Could not reach Fetchbox.';
		} finally {
			plexWaiting = false;
		}
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		if (setup && password !== repeat) {
			error = 'The passwords do not match.';
			return;
		}
		busy = true;
		try {
			if (withServer && !setup) {
				await post('/sign-in/media', { username, password });
				await signedIn();
				return;
			}
			await post(setup ? '/auth/setup' : '/auth/login', setup ? { username, password } : { username, password, remember });
			try {
				localStorage.setItem(USER_KEY, username);
			} catch {
				/* storage blocked: admin next time */
			}
			session.me = await get<S['Me']>('/auth/me');
			const next = page.url.searchParams.get('next');
			await goto(next && next.startsWith('/') && !next.startsWith('//') ? next : '/');
		} catch (err) {
			error = err instanceof ApiError ? err.message : 'Could not reach Fetchbox.';
		} finally {
			busy = false;
		}
	}
</script>

<main class="center">
	<form class="card stack" onsubmit={submit}>
		<div class="row">
			<img src="/favicon.svg" alt="" width="32" height="32" />
			<h1>{tx.fetchbox}</h1>
		</div>
		{#if setup === null}
			<p class="muted">{tx.loading}</p>
		{:else}
			<p class="muted">
				{setup
					? 'Welcome. Choose the admin username and password for this Fetchbox.'
					: 'Sign in to continue.'}
			</p>
			<label>{tx.username} <input bind:value={username} autocomplete="username" required /></label>
			<label>
				{tx.password}
				<input
					type="password"
					bind:value={password}
					autocomplete={setup ? 'new-password' : 'current-password'}
					required
				/>
			</label>
			{#if setup}
				<label>
					{tx.repeat_password}
					<input type="password" bind:value={repeat} autocomplete="new-password" required />
				</label>
			{/if}
			{#if !setup}
				<label class="check" title={tx.stay_signed_in_until_14_days}>
					<input type="checkbox" bind:checked={remember} /> {tx.remember_me}
				</label>
			{/if}
			{#if error}<p class="notice error">{error}</p>{/if}
			<button class="primary" disabled={busy}>
				{setup ? 'Create and sign in' : withServer ? `Sign in with ${jellyName}` : 'Sign in'}
			</button>
			{#if !setup && (ways?.plex || jellyName)}
				<!-- friends and family: invited, they sign in with their media server's account -->
				<div class="or small muted"><span>{tx.or}</span></div>
				{#if ways?.plex}
					<button type="button" class="plex" onclick={plex} disabled={plexWaiting}>
						{plexWaiting ? 'Waiting for Plex… (approve it in the new tab)' : 'Sign in with Plex'}
					</button>
				{/if}
				{#if jellyName}
					<button type="button" onclick={() => ((withServer = !withServer), (error = ''))}>
						{withServer ? 'Use a Fetchbox password instead' : `Sign in with ${jellyName}`}
					</button>
				{/if}
			{/if}
		{/if}
	</form>
</main>

<style>
	.check {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.check input {
		width: auto;
	}
	.center {
		display: grid;
		place-items: center;
		min-height: 80vh;
	}
	form {
		width: min(380px, 100%);
	}
	h1 {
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
	.plex {
		border-color: color-mix(in srgb, #e5a00d 55%, var(--border));
	}
	p {
		margin: 0;
	}
</style>
