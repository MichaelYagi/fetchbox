<script lang="ts">
	// Notifications (the bell): approved, declined, ready, leaving soon, removed; for an
	// admin, new requests and asks to keep. Looked at every minute and on every page.
	import { page } from '$app/state';
	import { ago, get, post, type S } from './api.ts';
	import Cover from './Cover.svelte';

	let { admin = false }: { admin?: boolean } = $props();
	let data = $state<S['Notices']>({ unread: 0, items: [] });
	let open = $state(false);
	let box = $state<HTMLDivElement | null>(null);

	async function load() {
		try {
			data = await get<S['Notices']>('/notices');
		} catch {
			/* signed out, or offline: the last list stays */
		}
	}
	$effect(() => {
		void page.url.pathname;
		load();
		const t = setInterval(load, 60_000);
		return () => clearInterval(t);
	});
	async function toggle() {
		open = !open;
		if (open && data.unread) {
			await post('/notices/read', {}).catch(() => {});
			setTimeout(load, 2500); // (the dots stay a moment: what was new is still seen)
		}
	}
	// a click outside, or Esc, closes it
	$effect(() => {
		if (!open) return;
		const away = (e: MouseEvent) => box && !box.contains(e.target as Node) && (open = false);
		const esc = (e: KeyboardEvent) => e.key === 'Escape' && (open = false);
		document.addEventListener('click', away, true);
		document.addEventListener('keydown', esc);
		return () => (document.removeEventListener('click', away, true), document.removeEventListener('keydown', esc));
	});
	const where = (n: S['NoticeOut']) => (admin && n.title_id && n.kind !== 'removed' ? `/title/${n.title_id}` : '/requests');
</script>

<div class="bell" bind:this={box}>
	<button class="small icon" onclick={toggle} aria-expanded={open} aria-label={data.unread ? `Notifications: ${data.unread} new` : 'Notifications'} title="Notifications">
		<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="currentColor" d="M12 22a2.5 2.5 0 0 0 2.45-2h-4.9A2.5 2.5 0 0 0 12 22Zm7-6V11a7 7 0 0 0-5.5-6.84V3.5a1.5 1.5 0 0 0-3 0v.66A7 7 0 0 0 5 11v5l-2 2v1h18v-1l-2-2Z" /></svg>
		{#if data.unread}<span class="count">{data.unread > 9 ? '9+' : data.unread}</span>{/if}
	</button>
	{#if open}
		<div class="panel card" role="dialog" aria-label="Notifications">
			{#if data.items.length === 0}
				<p class="muted small empty">Nothing yet. You'll hear here when a request is approved, ready to watch, or leaving soon.</p>
			{:else}
				<ul>
					{#each data.items as n (n.id)}
						<li class:new={!n.read}>
							<a href={where(n)} onclick={() => (open = false)}>
								<Cover src={n.poster_url} name={n.text} width="34px" radius="4px" />
								<span class="text">
									<span>{n.text}</span>
									<span class="muted small">{ago(n.created_at)}</span>
								</span>
							</a>
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}
</div>

<style>
	.bell {
		position: relative;
	}
	.icon {
		position: relative;
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
	}
	.count {
		min-width: 1.1rem;
		padding: 0 0.3rem;
		border-radius: 999px;
		background: var(--accent);
		color: var(--accent-text);
		font-size: 0.7rem;
		font-weight: 700;
		line-height: 1.1rem;
		text-align: center;
	}
	.panel {
		position: absolute;
		right: 0;
		top: calc(100% + 0.4rem);
		width: 22rem;
		max-height: min(28rem, 70dvh);
		overflow-y: auto;
		padding: 0.4rem;
		z-index: 30;
		box-shadow: var(--shadow, 0 8px 24px rgb(0 0 0 / 0.3));
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li a {
		display: flex;
		gap: 0.6rem;
		align-items: center;
		padding: 0.45rem;
		border-radius: calc(var(--radius) - 2px);
		color: var(--text);
		text-decoration: none;
	}
	li a:hover {
		background: var(--surface-2);
	}
	li.new a {
		background: color-mix(in srgb, var(--accent) 10%, transparent);
	}
	.text {
		display: grid;
		gap: 0.1rem;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.empty {
		margin: 0.5rem;
	}
	/* phones: the panel under the bar, the screen's width */
	@media (max-width: 640px) {
		.panel {
			position: fixed;
			left: 1rem;
			right: 1rem;
			top: 6.5rem;
			width: auto;
		}
	}
</style>
