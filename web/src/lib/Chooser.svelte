<script lang="ts">
	import { srv } from '#lib/i18n/serverText.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	// A plugin's chooser in a dialog: its list (OpenSubtitles' subtitles), filters, a
	// checkbox per row, those already done marked; the ticked ones go to the plugin as a
	// job, and what it did is said where the button was pressed. Full screen on phones.
	import { ApiError, get, post, type S } from './api.ts';
	import { chooserState } from './chooser.svelte.ts';

	let el = $state<HTMLDialogElement | null>(null);
	let data = $state<S['ChoicesOut'] | null>(null);
	let loading = $state(false);
	let error = $state('');
	let busy = $state(false);
	let picked = $state<Set<string>>(new Set());
	let groups = $state<Set<string>>(new Set()); // none ticked = every group
	let wanted = $state<Set<string>>(new Set()); // tags a row must have
	const open = $derived(chooserState.open);

	$effect(() => {
		const o = open;
		if (!el) return;
		if (o && !el.open) {
			data = null;
			error = '';
			picked = new Set();
			groups = new Set();
			wanted = new Set();
			el.showModal();
			load(o.plugin, o.addon, o.method, o.item);
		} else if (!o && el.open) el.close();
	});

	async function load(plugin: string, addon: string, method: string, item: string) {
		loading = true;
		try {
			data = await get<S['ChoicesOut']>(`/plugins/${plugin}/choosers/${addon}/${method}`, { item });
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			loading = false;
		}
	}

	const rows = $derived(
		// any of the groups ticked (languages), and every tag ticked
		(data?.items ?? []).filter((r) => (!groups.size || groups.has(r.group ?? '')) && [...wanted].every((t) => (r.tags ?? []).includes(t)))
	);
	const first = $derived(data?.columns[0] ?? '');
	const rest = $derived((data?.columns ?? []).slice(1).filter((c) => !(data?.groups.length && c === 'Language')));

	function toggle(set: Set<string>, v: string): Set<string> {
		const next = new Set(set);
		if (next.has(v)) next.delete(v);
		else next.add(v);
		return next;
	}

	function close(message = '') {
		const o = chooserState.open;
		chooserState.open = null;
		el?.close();
		o?.done(message);
	}

	async function confirm() {
		const o = chooserState.open;
		if (!o || !picked.size) return;
		busy = true;
		error = '';
		try {
			const r = await post<S['PluginJobOut']>(`/plugins/${o.plugin}/choosers/${o.addon}/${o.method}`, {
				item: o.item,
				ids: [...picked]
			});
			let said = 'done';
			for (let i = 0; r.job_id && i < 400; i++) {
				await new Promise((ok) => setTimeout(ok, 1000));
				const j = await get<S['JobOut']>(`/jobs/${r.job_id}`);
				if (j.status === 'succeeded') {
					const res = (j.result ?? {}) as Record<string, unknown>;
					said = typeof res.message === 'string' ? res.message : tx.done_lower;
					break;
				}
				if (j.status === 'failed' || j.status === 'cancelled') throw new Error(j.error ?? tx.failed_see_activity);
			}
			close(`${o.label.replace(/…$/, '')}: ${said}`);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
</script>

<dialog
	bind:this={el}
	class="chooser"
	aria-labelledby="chooser-title"
	oncancel={(e) => {
		e.preventDefault();
		if (!busy) close();
	}}
>
	{#if open}
		<header class="top">
			<div class="title-row">
				<h2 id="chooser-title">{open.label.replace(/…$/, '')}</h2>
				<button class="small" onclick={() => close()} disabled={busy} aria-label={tx.close}>✕</button>
			</div>
			{#if data?.note}<p class="muted small">{srv(data.note)}</p>{/if}
			{#if data?.intro}<p class="small">{srv(data.intro)}</p>{/if}
			{#if data && (data.groups.length > 1 || data.filters.length)}
				<div class="filters" role="group" aria-label={tx.filters}>
					{#if data.groups.length > 1}
						<button class="chip" class:on={!groups.size} aria-pressed={!groups.size} onclick={() => (groups = new Set())}>{tx.all}</button>
						{#each data.groups as g (g)}
							<button class="chip" class:on={groups.has(g)} aria-pressed={groups.has(g)} onclick={() => (groups = toggle(groups, g))}>{g}</button>
						{/each}
						<span class="sep" aria-hidden="true"></span>
					{/if}
					{#each data.filters as t (t)}
						<button class="chip" class:on={wanted.has(t)} aria-pressed={wanted.has(t)} onclick={() => (wanted = toggle(wanted, t))}>{srv(t)}</button>
					{/each}
				</div>
			{/if}
		</header>

		<div class="list">
			{#if loading}
				<p class="muted">{tx.looking}</p>
			{:else if error && !data}
				<p class="notice error">{error}</p>
			{:else if data && !data.items.length}
				<p class="muted">{srv(data.empty)}</p>
			{:else if data && !rows.length}
				<p class="muted">{tx.none_match_these_filters}</p>
			{:else}
				{#each rows as r (r.id)}
					<label class="choice" class:picked={picked.has(r.id)}>
						<input type="checkbox" checked={picked.has(r.id)} onchange={() => (picked = toggle(picked, r.id))} disabled={busy} />
						<span class="body">
							<span class="name">{r.cells[first] ?? r.id}</span>
							<span class="meta small">
								{#if r.mark}<span class="pill ok">{r.mark}</span>{/if}
								{#if data?.groups.length && r.group}<span class="pill">{srv(r.group)}</span>{/if}
								{#each r.tags ?? [] as t (t)}<span class="pill">{srv(t)}</span>{/each}
								{#each rest as col (col)}{#if r.cells[col] !== undefined && r.cells[col] !== ''}<span class="muted">{srv(col)}: {srv(String(r.cells[col]))}</span>{/if}{/each}
							</span>
						</span>
					</label>
				{/each}
			{/if}
		</div>

		<footer class="bottom">
			{#if error && data}<p class="notice error small">{error}</p>{/if}
			<span class="muted small">{picked.size ? tx.n_chosen(picked.size) : tx.none_chosen}</span>
			<div class="buttons">
				<button onclick={() => close()} disabled={busy}>{tx.cancel}</button>
				<button class="primary" onclick={confirm} disabled={busy || !picked.size}>
					{busy ? tx.downloading_ellipsis : `${data?.confirm ? srv(data.confirm) : tx.download}${picked.size > 1 ? ` ${picked.size}` : ''}`}
				</button>
			</div>
		</footer>
	{/if}
</dialog>

<style>
	dialog.chooser {
		width: min(46rem, calc(100% - 2rem));
		max-height: min(42rem, calc(100% - 2rem));
		padding: 0;
		display: none;
		flex-direction: column;
		overflow: hidden;
	}
	dialog.chooser[open] {
		display: flex;
	}
	.top,
	.bottom {
		padding: 0.8rem 1rem;
		background: var(--surface);
	}
	.top {
		border-bottom: 1px solid var(--border);
		display: grid;
		gap: 0.4rem;
	}
	.top p {
		margin: 0;
	}
	.title-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
	}
	.title-row h2 {
		margin: 0;
		font-size: 1.1rem;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		align-items: center;
	}
	.chip {
		border-radius: 999px;
		padding: 0.2rem 0.7rem;
		font-size: 0.8rem;
	}
	.chip.on {
		background: var(--accent);
		border-color: var(--accent);
		color: var(--accent-text, var(--bg));
	}
	.sep {
		width: 1px;
		align-self: stretch;
		background: var(--border);
		margin: 0 0.2rem;
	}
	.list {
		flex: 1 1 auto;
		overflow-y: auto;
		padding: 0.4rem 1rem;
		min-height: 6rem;
	}
	.choice {
		display: flex;
		gap: 0.6rem;
		align-items: flex-start;
		padding: 0.55rem 0;
		border-bottom: 1px solid var(--border);
		cursor: pointer;
	}
	.choice:last-child {
		border-bottom: none;
	}
	.choice input {
		margin-top: 0.2rem;
		flex: none;
	}
	.body {
		display: grid;
		gap: 0.25rem;
		min-width: 0;
	}
	.name {
		overflow-wrap: anywhere;
	}
	.meta {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		align-items: center;
	}
	.pill {
		display: inline-block;
		white-space: nowrap;
		padding: 0 0.45rem;
		border-radius: 999px;
		border: 1px solid var(--border);
	}
	.pill.ok {
		color: var(--ok);
		border-color: currentColor;
	}
	.bottom {
		border-top: 1px solid var(--border);
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
	}
	.bottom .notice {
		flex-basis: 100%;
		margin: 0;
	}
	.buttons {
		display: flex;
		gap: 0.5rem;
	}
	/* phones: the whole screen, the Download button always in reach */
	@media (max-width: 640px) {
		dialog.chooser {
			width: 100%;
			max-width: 100%;
			height: 100%;
			max-height: 100%;
			margin: 0;
			border-radius: 0;
			border: none;
		}
	}
</style>
