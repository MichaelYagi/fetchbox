<script lang="ts">
	import { i18n, tx  } from '#lib/i18n/index.svelte.ts';
	import { ask, askText } from '#lib/dialogs.svelte.ts';
	import { ApiError, bytes, del, get, post, upload, type S } from './api.ts';

	// Backups of the database and settings: made weekly and before updates, or now.
	type Backup = S['BackupOut'];
	let backups = $state<Backup[]>([]);
	let password = $state('');
	let withKey = $state(false);
	let busy = $state('');
	let error = $state('');
	let message = $state('');

	const REASONS: Record<string, string> = $derived({
		manual: tx.backup_manual,
		scheduled: tx.backup_scheduled,
		'pre-migration': tx.backup_pre_migration,
		'before-restore': tx.backup_before_restore,
		'before-reset': tx.backup_before_reset,
		uploaded: tx.backup_uploaded
	});

	async function load() {
		try {
			backups = await get<Backup[]>('/backups');
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});

	async function act(name: string, fn: () => Promise<unknown>, done = '') {
		busy = name;
		error = message = '';
		try {
			await fn();
			if (done) message = done;
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	const make = () =>
		act('make', () => post('/backups', withKey ? { password } : {}), tx.backup_made).then(() => {
			password = '';
			withKey = false;
		});
	const remove = async (b: Backup) => (await ask(tx.backup_delete_confirm(when(b.created_at)), tx.delete, true)) && act(`rm-${b.id}`, () => del(`/backups/${b.id}`));
	async function restore(b: Backup) {
		if (!(await ask(tx.backup_restore_confirm(when(b.created_at)), tx.restore, true))) return;
		const pw = b.includes_secrets_key ? await askText(tx.backup_password_prompt, { ok: tx.restore, password: true }) : null;
		if (b.includes_secrets_key && pw === null) return;
		act(`restore-${b.id}`, async () => {
			const r = await post<S['RestoreOut']>(`/backups/${b.id}/restore`, pw ? { password: pw } : {});
			message = r.restarting
				? tx.restoring_restarting
				: tx.staged_restart;
		});
	}
	const onFile = (e: Event) => {
		const f = (e.currentTarget as HTMLInputElement).files?.[0];
		if (f) act('upload', () => upload('/backups/upload', f), `${f.name} added.`);
		(e.currentTarget as HTMLInputElement).value = '';
	};
	const when = (iso: string) => new Date(iso).toLocaleString(i18n.locale);
</script>

<div class="card stack">
	<p class="muted small">
		{tx.the_database_and_settings_backed_up} <code>backups</code>{tx.download_one_to_keep_it_elsewhere}
	</p>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if message}<p class="notice">{message}</p>{/if}
	<div class="row">
		<button class="primary" onclick={make} disabled={!!busy || (withKey && password.length < 8)}>{busy === 'make' ? tx.backing_up : tx.back_up_now}</button>
		<label class="inline"><input type="checkbox" bind:checked={withKey} /> {tx.include_the_secrets_key_to_restore}</label>
		{#if withKey}<input type="password" placeholder={tx.password_for_it_8_characters} bind:value={password} autocomplete="new-password" />{/if}
	</div>
	{#if backups.length}
		<div class="table-wrap">
			<table>
				<tbody>
					{#each backups as b (b.id)}
						<tr>
							<td>{when(b.created_at)}</td>
							<td class="muted small">{REASONS[b.reason] ?? b.reason}{b.includes_secrets_key ? tx.with_key : ''}</td>
							<td class="muted small">{bytes(b.size)} · v{b.app_version}</td>
							<td>
								<div class="row end">
									<a class="button small" href="/api/v1/backups/{b.id}" download>{tx.download}</a>
									<button class="small" onclick={() => restore(b)} disabled={!!busy}>{tx.restore}</button>
									<button class="small danger" onclick={() => remove(b)} disabled={!!busy}>{tx.delete}</button>
								</div>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else}
		<p class="muted small">{tx.no_backups_yet}</p>
	{/if}
	<label class="small muted">{tx.restore_from_a_file} <input type="file" accept=".zip" onchange={onFile} disabled={!!busy} /></label>
</div>

<style>
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
	}
	.end {
		justify-content: flex-end;
		flex-wrap: wrap;
	}
</style>
