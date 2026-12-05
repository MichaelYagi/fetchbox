<script lang="ts">
	import { srv } from '#lib/i18n/serverText.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	import '#lib/app.css';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { get, post, rate, SignedOut, type Download, type S } from '#lib/api.ts';
	import { session } from '#lib/session.svelte.ts';
	import ThemePicker from '#lib/ThemePicker.svelte';
	import Dialogs from '#lib/Dialogs.svelte';
	import Chooser from '#lib/Chooser.svelte';
	import Bell from '#lib/Bell.svelte';
	import { isAdmin } from '#lib/signIn.ts';
	import { showFullTextOnHover } from '#lib/fullText.ts';
	import { letGoAfterDialogs } from '#lib/dialogFocus.ts';
	import { i18n } from '#lib/i18n/index.svelte.ts';
	import { loadPluginWords } from '#lib/i18n/pluginWords.ts';
	import { loadTitleNames } from '#lib/i18n/titles.svelte.ts';
	// signed out (sign-in, an invite): this browser's last language; signed in, the account's
	i18n.fromBrowser();
	// text cut short anywhere shows in full on hover
	$effect(() => showFullTextOnHover());
	// a dialog closed with Escape leaves no highlight on the row that opened it
	$effect(() => letGoAfterDialogs());

	let { children } = $props();

	// An admin sees everything (and Requests once someone can request); a requester (a
	// friend or family member) only Discover and their own requests.
	const admin = $derived(isAdmin(session.me));
	let asks = $state<S['Summary'] | null>(null);
	const nav = $derived(
		admin
			? [
					{ href: '/', label: tx.nav_library },
					{ href: '/add', label: tx.nav_add },
					...(asks?.requesters ? [{ href: '/requests', label: tx.nav_requests }] : []),
					{ href: '/calendar', label: tx.nav_calendar },
					{ href: '/queue', label: tx.nav_queue },
					{ href: '/activity', label: tx.nav_activity },
					{ href: '/settings', label: tx.nav_settings }
				]
			: [
					{ href: '/discover', label: tx.nav_discover },
					{ href: '/requests', label: tx.nav_my_requests }
				]
	);
	async function loadAsks() {
		if (!admin) return;
		try {
			asks = await get<S['Summary']>('/requests/summary');
		} catch {
			asks = null;
		}
	}
	$effect(() => {
		void page.url.pathname;
		if (!admin) return;
		loadAsks();
		const t = setInterval(loadAsks, 60_000);
		return () => clearInterval(t);
	});
	// a requester's pages: Discover and My requests (anything else: Discover)
	const REQUESTER_PAGES = ['/discover', '/requests'];
	$effect(() => {
		const p = page.url.pathname;
		if (session.me && !admin && !isOpen(p) && !REQUESTER_PAGES.some((r) => p.startsWith(r))) {
			goto('/discover', { replaceState: true });
		}
	});
	const isOpen = (p: string) => p === '/login' || p.startsWith('/invite/');
	const open = { includes: isOpen };

	async function check() {
		try {
			const me = await get<S['Me']>('/auth/me');
			await i18n.use(me.language); // before the page shows: no flash of another language
			void loadPluginWords(me.language);
			void loadTitleNames(me.language);
			session.me = me;
		} catch (e) {
			session.me = null;
			if (e instanceof SignedOut && !open.includes(page.url.pathname)) {
				await goto(`/login?next=${encodeURIComponent(page.url.pathname)}`);
			}
		} finally {
			session.checked = true;
		}
	}

	async function loadHost() {
		if (!admin) return;
		try {
			const status = await get<S['StatusInfo']>('/system/status');
			session.host = status.host ?? null;
			session.version = status.version;
		} catch {
			session.host = null;
		}
	}

	async function loadHealth() {
		if (!session.me || !admin) return;
		try {
			session.health = await get<S['HealthReport']>('/system/health');
		} catch {
			session.health = null;
		}
	}

	// Downloads at a glance: running / queued counts, overall progress, speed.
	let downloads = $state<Download[]>([]);
	let attention = $state(0);
	async function loadDownloads() {
		if (!session.me || !admin) return;
		try {
			const [d, imports] = await Promise.all([
				get<Download[]>('/downloads'),
				get<S['ImportOut'][]>('/imports')
			]);
			downloads = d;
			attention = imports.filter((i) => i.status === 'needs_attention').length;
		} catch {
			/* the queue page shows errors; the bar just keeps its last state */
		}
	}
	$effect(() => {
		if (!session.me || !admin) return;
		loadDownloads();
		const t = setInterval(loadDownloads, 3000);
		// back to this tab: fresh at once (the browser slowed its timers while it was hidden)
		const back = () => {
			if (document.visibilityState === 'visible') (loadDownloads(), loadHealth());
		};
		document.addEventListener('visibilitychange', back);
		return () => (clearInterval(t), document.removeEventListener('visibilitychange', back));
	});
	const inFlight = $derived(downloads.filter((d) => ['queued', 'downloading', 'paused'].includes(d.status)));
	const running = $derived(inFlight.filter((d) => d.status === 'downloading'));
	const speed = $derived(inFlight.reduce((n, d) => n + (d.live?.download_rate ?? 0), 0));
	const overall = $derived.by(() => {
		const sized = inFlight.filter((d) => d.size);
		const total = sized.reduce((n, d) => n + (d.size ?? 0), 0);
		return total ? sized.reduce((n, d) => n + (d.size ?? 0) * d.progress, 0) / total : 0;
	});
	const summary = $derived(
		inFlight.length === 0
			? tx.no_downloads
			: [
					running.length ? tx.n_downloading(running.length) : null,
					inFlight.length - running.length ? tx.n_waiting(inFlight.length - running.length) : null
				]
					.filter(Boolean)
					.join(', ')
	);

	async function signOut() {
		await post('/auth/logout');
		session.me = null;
		await goto('/login');
	}

	$effect(() => {
		void page.url.pathname;
		if (!session.me) check();
	});

	// A fresh install: the setup opens by itself, from the library, once a visit (skipping it
	// or finishing it stops that for good)
	let setupOffered = false;
	$effect(() => {
		if (!session.me || !admin || page.url.pathname !== '/' || setupOffered) return;
		setupOffered = true;
		try {
			if (sessionStorage.getItem('fb-setup-offered')) return;
			sessionStorage.setItem('fb-setup-offered', '1');
		} catch {
			// no storage: still once per page load
		}
		get<S['SetupStatus']>('/system/setup')
			.then((s) => (s.show ? goto('/setup') : undefined))
			.catch(() => {});
	});

	$effect(() => {
		void page.url.pathname; // fresh on every page change, and once a minute
		if (!session.me) return;
		if (!session.host) loadHost();
		loadHealth();
		const t = setInterval(loadHealth, 60_000);
		return () => clearInterval(t);
	});

	const active = (href: string) =>
		href === '/' ? page.url.pathname === '/' || page.url.pathname.startsWith('/title') : page.url.pathname.startsWith(href);
	const health = $derived(session.health);
	const problems = $derived(health?.checks.filter((c) => c.status !== 'ok') ?? []);
</script>

{#if session.me && !open.includes(page.url.pathname)}
	<header>
		<div class="bar">
			<a class="brand" href={admin ? '/' : '/discover'} aria-label={tx.fetchbox}>
				<img src="/favicon.svg" alt="" width="24" height="24" />
				<span class="brand-name">{tx.fetchbox}</span>
			</a>
			<nav>
				{#each nav as n (n.href)}
					<a href={n.href} class:active={active(n.href)}>
						{n.label}{#if n.href === '/requests' && admin && asks?.pending}<span class="waiting" title={tx.waiting_for_you_2(asks.pending)}>{asks.pending}</span>{/if}
					</a>
				{/each}
			</nav>
			<div class="row right">
				{#if admin}
				<a
					class="dl"
					class:idle={inFlight.length === 0}
					href="/queue"
					title={inFlight.length ? [summary, ...inFlight.map((d) => `${d.name}: ${Math.floor(d.progress * 100)}%`)].join('\n') : tx.nothing_downloading}
				>
					<span class="arrow" aria-hidden="true">↓</span>
					<span class="label">{summary}</span>
					{#if inFlight.length}<span class="count">{inFlight.length}</span>{/if}
					{#if inFlight.length}
						<span class="dlbar" aria-label={tx.overall_progress}><span style="width: {Math.round(overall * 100)}%"></span></span>
						<span class="muted">{Math.floor(overall * 100)}%{speed ? ` · ${rate(speed)}` : ''}</span>
					{/if}
					{#if attention}<span class="badge warn">{tx.to_import(attention)}</span>{/if}
				</a>
				{#if health}
					<a
						class="badge {health.status === 'ok' ? 'ok' : health.status === 'warning' ? 'warn' : 'error'}"
						href="/settings/general#health"
						title={problems.map((p) => `${p.name}: ${srv(p.message)}`).join('\n') || tx.all_checks_pass}
					>
						{health.status === 'ok' ? tx.healthy : tx.n_issues(problems.length)}
					</a>
				{/if}
				{/if}
				<Bell {admin} />
				<ThemePicker />
				<button class="small" onclick={signOut}>{tx.sign_out}</button>
			</div>
		</div>
	</header>
	{@render children()}
	{#if session.host && admin}
		<footer>
			{tx.fetchbox_is_running_on(session.version ? ` ${session.version}` : '')} <strong>{session.host.name}</strong>
			({session.host.wsl_distro ? tx.linux_in_wsl(session.host.wsl_distro) : session.host.os}).
			<a href="/settings/general#computer">{tx.details}</a>
		</footer>
	{/if}
{:else if open.includes(page.url.pathname)}
	{@render children()}
{:else if session.checked}
	<main><p class="muted">{tx.signing_in}</p></main>
{/if}
<Dialogs />
<Chooser />

<style>
	.waiting {
		margin-left: 0.35rem;
		min-width: 1.1rem;
		padding: 0 0.3rem;
		border-radius: 999px;
		background: var(--warn);
		color: var(--bg);
		font-size: 0.7rem;
		font-weight: 700;
		line-height: 1.1rem;
		display: inline-block;
		text-align: center;
	}
	header {
		background: var(--surface);
		border-bottom: 1px solid var(--border);
		position: sticky;
		top: 0;
		z-index: 10;
	}
	.bar {
		max-width: 1200px;
		margin: 0 auto;
		padding: 0.6rem 1rem;
		display: flex;
		align-items: center;
		gap: 1.5rem;
		flex-wrap: wrap;
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		font-weight: 700;
		color: var(--text);
		font-size: 1.05rem;
	}
	.brand:hover {
		text-decoration: none;
	}
	nav {
		display: flex;
		gap: 0.25rem;
		flex-wrap: wrap;
	}
	nav a {
		color: var(--muted);
		padding: 0.35rem 0.7rem;
		border-radius: 8px;
	}
	nav a:hover {
		background: var(--surface-2);
		text-decoration: none;
	}
	nav a.active {
		color: var(--text);
		background: var(--surface-2);
		font-weight: 600;
	}
	footer {
		max-width: 1200px;
		margin: 0 auto;
		padding: 1rem 1rem 2rem;
		font-size: 0.8rem;
		color: var(--muted);
		border-top: 1px solid var(--border);
	}
	.dl {
		display: inline-flex;
		align-items: center;
		gap: 0.45rem;
		font-size: 0.85rem;
		color: var(--text);
		padding: 0.25rem 0.6rem;
		border: 1px solid var(--border);
		border-radius: 999px;
		white-space: nowrap;
	}
	.dl:hover {
		text-decoration: none;
		border-color: var(--accent);
	}
	.dl.idle {
		color: var(--muted);
	}
	.arrow {
		color: var(--accent);
		font-weight: 700;
	}
	.dl.idle .arrow {
		color: var(--muted);
	}
	.dlbar {
		width: 56px;
		height: 5px;
		border-radius: 999px;
		background: var(--surface-2);
		overflow: hidden;
		display: inline-block;
	}
	.dlbar > span {
		display: block;
		height: 100%;
		background: var(--accent);
		transition: width 0.4s;
	}
	@media (max-width: 640px) {
		.dlbar,
		.dl .muted {
			display: none;
		}
	}
	.right {
		margin-left: auto;
	}
	.dl .count {
		display: none;
	}
	/* While downloads run: the arrow and how many (the words, "3 downloading, 8 waiting",
	   in its tooltip), so the bar stays one line beside the menu */
	.dl:not(.idle) .label {
		display: none;
	}
	.dl:not(.idle) .count {
		display: inline;
	}
	/* narrower screens: the bar without its figures (the tooltip has each download's) */
	@media (max-width: 1279px) {
		.dl .muted {
			display: none;
		}
	}
	/* Phones: the status beside "Fetchbox" on the first line, the menu under them; the
	   downloads link is just its arrow (and how many, while any are going) */
	@media (max-width: 640px) {
		.bar {
			gap: 0.5rem 1rem;
		}
		.brand {
			order: 0;
		}
		.right {
			order: 1;
			gap: 0.4rem;
		}
		nav {
			order: 2;
			flex-basis: 100%;
			flex-wrap: nowrap; /* one line, scrolled sideways if it doesn't fit */
			overflow-x: auto;
			scrollbar-width: none;
			gap: 0;
		}
		nav a {
			padding: 0.35rem 0.45rem;
			font-size: 0.95rem;
			white-space: nowrap;
		}
		.dl .label {
			display: none;
		}
		.dl .count {
			display: inline;
		}
	}
	/* Narrow phones: the icon without the name, and a tighter menu, so each is one line */
	@media (max-width: 400px) {
		.brand-name {
			display: none;
		}
		nav {
			gap: 0;
		}
		nav a {
			padding: 0.35rem 0.4rem;
			font-size: 0.95rem;
		}
	}
</style>
