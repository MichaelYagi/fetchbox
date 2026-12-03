<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, post, type S } from './api.ts';

	// Move settings between installs: export to a JSON file, import with a preview first.
	let password = $state('');
	let importPassword = $state('');
	let doc = $state<Record<string, unknown> | null>(null);
	let fileName = $state('');
	let plan = $state<S['ConfigImportOut'] | null>(null);
	let busy = $state('');
	let error = $state('');
	let message = $state('');

	const AREAS: Record<string, string> = $derived({
		quality_profile: tx.area_quality_profile,
		custom_format: tx.area_custom_format,
		naming_template: tx.area_naming_template,
		indexer_definition: tx.area_indexer_definition,
		indexer: tx.area_indexer,
		download_client: tx.area_download_client,
		storage_node: tx.area_storage_node,
		destination: tx.area_destination,
		media_server: tx.area_media_server,
		notification_target: tx.area_notification_target,
		schedule: tx.area_schedule,
		system: tx.area_system
	});

	async function act(name: string, fn: () => Promise<unknown>) {
		busy = name;
		error = message = '';
		try {
			await fn();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	const exportNow = () =>
		act('export', async () => {
			const data = password ? await post('/config/export', { password }) : await get('/config/export');
			const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
			const a = document.createElement('a');
			a.href = URL.createObjectURL(blob);
			a.download = `fetchbox-settings-${new Date().toISOString().slice(0, 10)}.json`;
			a.click();
			URL.revokeObjectURL(a.href);
			message = password ? tx.exported_encrypted : tx.exported_plain;
			password = '';
		});

	async function onFile(e: Event) {
		const f = (e.currentTarget as HTMLInputElement).files?.[0];
		if (!f) return;
		plan = null;
		error = '';
		try {
			doc = JSON.parse(await f.text());
			fileName = f.name;
		} catch {
			error = `${f.name} isn't a settings export`;
			doc = null;
		}
	}
	const preview = () =>
		act('preview', async () => {
			plan = await post<S['ConfigImportOut']>('/config/import', { document: doc, password: importPassword || null });
		});
	const apply = () =>
		act('apply', async () => {
			const r = await post<S['ConfigImportOut']>('/config/import', { document: doc, password: importPassword || null, apply: true });
			plan = null;
			doc = null;
			message = r.restarting ? tx.imported_restarting : tx.imported_restart;
		});
	const changes = (p: S['ConfigImportOut']) =>
		Object.values(p.plan).reduce((n, x) => n + x.create.length + x.update.length, 0);
</script>

<div class="card stack">
	<p class="muted small">
		{tx.copy_every_setting_profiles_indexers_clients}
	</p>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if message}<p class="notice">{message}</p>{/if}
	<div class="row">
		<button onclick={exportNow} disabled={!!busy || (password.length > 0 && password.length < 8)}>{tx.export_settings}</button>
		<input class="grow" type="password" placeholder={tx.password_to_include_secrets_optional} bind:value={password} autocomplete="new-password" />
	</div>
	<div class="row">
		<label class="small muted">{tx.import} <input type="file" accept=".json,application/json" onchange={onFile} /></label>
		{#if doc}
			<input type="password" placeholder={tx.its_password_if_it_has_secrets} bind:value={importPassword} autocomplete="off" />
			<button onclick={preview} disabled={!!busy}>{busy === 'preview' ? tx.comparing : tx.show_what_changes}</button>
		{/if}
	</div>
	{#if plan}
		<div class="plan">
			<strong>{tx.change(fileName, changes(plan), changes(plan) === 1 ? '' : 's')}</strong>
			{#each Object.entries(plan.plan) as [area, p] (area)}
				{#if p.create.length || p.update.length}
					<div class="small">
						<span class="area">{AREAS[area] ?? area}</span>
						{#if p.create.length}<span class="badge ok">+ {p.create.join(', ')}</span>{/if}
						{#if p.update.length}<span class="badge">{tx.changed(p.update.join(', '))}</span>{/if}
					</div>
				{/if}
			{/each}
			<p class="muted small">{tx.nothing_is_deleted_applying_restarts_fetchbox}</p>
			<div><button class="primary" onclick={apply} disabled={!!busy || changes(plan) === 0}>{busy === 'apply' ? tx.importing_ellipsis : tx.import_these_changes}</button></div>
		</div>
	{/if}
</div>

<style>
	.plan {
		display: grid;
		gap: 0.35rem;
		border-top: 1px solid var(--border);
		padding-top: 0.5rem;
	}
	.area {
		display: inline-block;
		min-width: 9rem;
		color: var(--muted);
	}
	.badge {
		margin-right: 0.3rem;
	}
</style>
