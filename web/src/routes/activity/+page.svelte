<script lang="ts">
	import { titleName } from '#lib/i18n/titles.svelte.ts';
	import { activityLine, srv } from '#lib/i18n/serverText.ts';
	import { i18n, tx  } from '#lib/i18n/index.svelte.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { ago, ApiError, del, get, type S } from '#lib/api.ts';

	// Activity: what Fetchbox did, newest first (the activity log), and the releases it
	// won't grab again (the blocklist), each with Unblock.
	type Entry = S['ActivityOut'];
	type Block = S['BlockOut'];
	let tab = $state<'history' | 'blocklist'>('history');
	let entries = $state<Entry[] | null>(null);
	let cursor = $state<string | null>(null);
	let blocks = $state<Block[] | null>(null);
	let names = $state<Record<string, string>>({}); // title id -> name, for links
	let category = $state('');
	let problems = $state(false);
	let error = $state('');
	let busy = $state(false);

	// What there is to filter by (the log's categories, in words)
	const CATEGORIES: [string, string][] = $derived([
		['', tx.cat_everything],
		['title', tx.cat_titles],
		['release', tx.cat_grabs],
		['download', tx.cat_downloads],
		['import', tx.cat_imports],
		['file', tx.cat_files],
		['library', tx.cat_library],
		['plugin', tx.cat_plugins],
		['source', tx.cat_indexers],
		['storage', tx.cat_folders],
		['system', tx.cat_system],
		['job', tx.cat_jobs]
	]);

	async function loadHistory(more = false) {
		busy = true;
		error = '';
		try {
			const params: Record<string, string | number> = { limit: 100 };
			if (category) params['filter[category]'] = category;
			if (problems) params['filter[outcome]'] = 'failure';
			if (more && cursor) params.cursor = cursor;
			const page = await get<S['ActivityPage']>('/activity', params);
			entries = more && entries ? [...entries, ...page.items] : page.items;
			cursor = page.next_cursor ?? null;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
	async function loadBlocks() {
		try {
			blocks = await get<Block[]>('/blocklist');
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	async function loadNames() {
		try {
			const page = await get<S['TitlePage']>('/titles', { limit: 500 });
			names = Object.fromEntries(page.items.map((t) => [t.id, t.year ? `${titleName(t)} (${t.year})` : titleName(t)]));
		} catch {
			names = {};
		}
	}
	$effect(() => {
		loadNames();
		loadBlocks();
	});
	$effect(() => {
		// again whenever a filter changes
		void category;
		void problems;
		loadHistory();
	});

	// the title an entry is about, if it's one still in the library
	function titleOf(e: Entry): string | null {
		const id = e.subject_type === 'title' ? e.subject_id : ((e.data?.title_id as string | undefined) ?? null);
		return id && names[id] ? id : null;
	}
	const label = (c: string) => CATEGORIES.find(([k]) => k === c)?.[1] ?? c;

	async function unblock(b: Block) {
		const what = b.release_title ?? b.info_hash ?? tx.this_release;
		if (!(await ask(tx.unblock_confirm(what), tx.unblock))) return;
		try {
			await del(`/blocklist/${b.id}`);
			blocks = (blocks ?? []).filter((x) => x.id !== b.id);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
</script>

<main>
	<div class="spread">
		<h1>{tx.activity}</h1>
		<div class="row tabs" role="tablist">
			<button role="tab" aria-selected={tab === 'history'} class:active={tab === 'history'} onclick={() => (tab = 'history')}>{tx.history}</button>
			<button role="tab" aria-selected={tab === 'blocklist'} class:active={tab === 'blocklist'} onclick={() => (tab = 'blocklist')}>
				{tx.blocklist}{#if blocks?.length} ({blocks.length}){/if}
			</button>
		</div>
	</div>
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if tab === 'history'}
		<div class="row small filters">
			<select bind:value={category} aria-label={tx.what}>
				{#each CATEGORIES as [value, name] (value)}<option {value}>{name}</option>{/each}
			</select>
			<label class="inline"><input type="checkbox" bind:checked={problems} /> {tx.only_problems}</label>
		</div>
		{#if entries === null}
			<p class="muted">{tx.loading}</p>
		{:else if entries.length === 0}
			<p class="muted">{tx.nothing_yet_2(category || problems ? tx.for_that : '')}</p>
		{:else}
			<div class="table-wrap">
				<table class="log">
					<tbody>
						{#each entries as e (e.id)}
							{@const tid = titleOf(e)}
							<tr class:failed={e.outcome === 'failure'}>
								<td class="when muted small" title={new Date(e.created_at).toLocaleString(i18n.locale)}>{ago(e.created_at)}</td>
								<td class="what"><span class="badge">{label(e.category)}</span></td>
								<td>
									{activityLine(e)}
									{#if tid}<a class="small" href="/title/{tid}">{names[tid]}</a>{/if}
								</td>
								<td class="who muted small">{srv(e.actor ?? '')}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			{#if cursor}<button onclick={() => loadHistory(true)} disabled={busy}>{busy ? tx.loading : tx.older}</button>{/if}
		{/if}
	{:else if blocks === null}
		<p class="muted">{tx.loading}</p>
	{:else if blocks.length === 0}
		<p class="muted">{tx.nothing_is_blocklisted_a_release_is}</p>
	{:else}
		<p class="muted small">{tx.releases_fetchbox_won_t_grab_again}</p>
		<div class="table-wrap">
			<table class="log">
				<tbody>
					{#each blocks as b (b.id)}
						<tr>
							<td class="when muted small" title={new Date(b.created_at).toLocaleString(i18n.locale)}>{ago(b.created_at)}</td>
							<td>
								<span class="release">{b.release_title ?? b.info_hash ?? b.guid ?? '?'}</span>
								{#if b.title_id && names[b.title_id]}<a class="small" href="/title/{b.title_id}">{names[b.title_id]}</a>{/if}
								{#if b.reason}<div class="muted small">{b.reason}</div>{/if}
							</td>
							<td class="act"><button class="small" onclick={() => unblock(b)}>{tx.unblock}</button></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</main>

<style>
	.filters {
		margin: 0.5rem 0 0.75rem;
	}
	.log {
		width: 100%;
	}
	.log td {
		vertical-align: middle;
	}
	.log a {
		margin-left: 0.4rem;
	}
	.when {
		white-space: nowrap;
		width: 6rem;
	}
	.what {
		width: 6.5rem;
	}
	.who {
		white-space: nowrap;
		text-align: right;
	}
	.act {
		text-align: right;
		width: 6rem;
	}
	.release {
		overflow-wrap: anywhere;
	}
	tr.failed td:not(.when) {
		color: var(--error, #e5484d);
	}
	@media (max-width: 640px) {
		.who,
		.what {
			display: none;
		}
	}
</style>
