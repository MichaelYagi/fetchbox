<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { ApiError, post, type S } from './api.ts';

	// Settings → Delete all data: the data goes, the settings stay, a backup comes first.
	let { ondone }: { ondone?: () => void } = $props();
	const PHRASE = 'delete all data';
	let deleteFiles = $state(false);
	let typed = $state('');
	let busy = $state(false);
	let error = $state('');
	let result = $state<S['ResetOut'] | null>(null);
	const ready = $derived(typed.trim().toLowerCase() === PHRASE);

	async function run(e: SubmitEvent) {
		e.preventDefault();
		if (!ready) return;
		const what = deleteFiles
			? 'all data AND the media files in your library folders'
			: 'all data (your media files stay)';
		if (!(await ask(`Delete ${what}?\n\nSettings are kept, and a backup is made first.`, 'Delete', true))) return;
		busy = true;
		error = '';
		result = null;
		try {
			result = await post<S['ResetOut']>('/system/reset-data', { confirm: PHRASE, delete_files: deleteFiles });
			typed = '';
			deleteFiles = false;
			ondone?.();
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}
</script>

<div class="card zone">
	<p>
		{tx.deletes_your_movies_shows_artists_and}
	</p>
	<p>
		<strong>{tx.kept}</strong> {tx.everything_on_this_page_indexers_download}
		<a href="#backups">{tx.backups}</a>.
	</p>
	<form onsubmit={run}>
		<label class="check">
			<input type="checkbox" bind:checked={deleteFiles} />
			<span>
				{tx.also_delete_the_media_files_in}
				<span class="muted small">{tx.into_each_folder_s_recycle_folder}</span>
			</span>
		</label>
		{#if !deleteFiles}
			<p class="muted small">
				{tx.your_media_files_stay_where_they} <em>{tx.import_what_s_already_here}</em> {tx.on_each_folder_under} <a href="#library">{tx.library}</a>.
			</p>
		{/if}
		<div class="row">
			<label class="grow">
				<span>{tx.type} <code>{PHRASE}</code> {tx.to_confirm}</span>
				<input bind:value={typed} autocomplete="off" spellcheck="false" placeholder={PHRASE} />
			</label>
			<button class="danger solid" disabled={!ready || busy}>{busy ? 'Deleting…' : 'Delete all data'}</button>
		</div>
	</form>
	{#if error}<p class="err">{error}</p>{/if}
	{#if result}
		<p class="ok">
			{tx.all_data_deleted_download_stopped(result.downloads_stopped, result.downloads_stopped === 1 ? '' : 's')}{#if result.files_deleted}{tx.media_file_deleted(result.files_deleted, result.files_deleted === 1 ? '' : 's')}{/if}{tx.backup}
			<code>{result.backup}</code>.
		</p>
		{#if result.not_stopped.length}
			<p class="err small">{tx.couldn_t_stop_is_the_client(result.not_stopped.join(', '))}</p>
		{/if}
		{#if result.not_deleted.length}
			<p class="err small">{tx.couldn_t_delete(result.not_deleted.join(', '))}</p>
		{/if}
	{/if}
</div>

<style>
	.zone {
		border: 1px solid var(--error);
		background: var(--error-bg);
	}
	.zone p {
		margin: 0 0 0.6rem;
	}
	.check {
		display: flex;
		gap: 0.5rem;
		align-items: flex-start;
		margin: 0.4rem 0;
	}
	.grow {
		flex: 1;
		min-width: 14rem;
	}
	.row {
		align-items: end;
	}
	button.solid {
		background: var(--error);
		border-color: var(--error);
		color: #fff;
	}
	button.solid:disabled {
		opacity: 0.5;
	}
	.ok {
		color: var(--ok);
		margin-top: 0.6rem;
	}
	.err {
		color: var(--error);
	}
</style>
