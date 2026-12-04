<script lang="ts" module>
	import type { S } from './api.ts';
	// What the dialog downloads from: a title Fetchbox couldn't identify, and its releases
	// (from Trending, asked for when it opens; from an indexer search, already there)
	export type OtherPick = {
		name: string;
		load: () => Promise<{ folder: string | null; releases: S['OfferedOut'][] }>;
	};
</script>

<script lang="ts">
	// Download a release as it is, with no title (Other downloads): the same dialog as
	// adding, its best release chosen, the rest a click away. It goes to the download
	// client's Other folder and isn't added to the library, renamed or upgraded.
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, bytes, post } from './api.ts';
	import Cover from './Cover.svelte';

	let { pick, onclose }: { pick: OtherPick | null; onclose: () => void } = $props();

	let dialog = $state<HTMLDialogElement | null>(null);
	let releases = $state<S['OfferedOut'][] | null>(null);
	let folder = $state<string | null>(null);
	let chosen = $state('');
	let busy = $state(false);
	let done = $state(false);
	let error = $state('');

	$effect(() => {
		const p = pick;
		if (!p) return;
		releases = null;
		chosen = '';
		done = false;
		error = '';
		if (dialog && !dialog.open) dialog.showModal();
		p.load()
			.then((got) => {
				if (pick !== p) return;
				releases = got.releases;
				folder = got.folder;
				chosen = got.releases[0]?.release_id ?? '';
			})
			.catch((e) => {
				if (pick === p) error = e instanceof ApiError ? e.message : String(e);
			});
	});

	function line(r: S['OfferedOut']): string {
		const people = r.downloading
			? tx.n_downloading(r.downloading)
			: r.sharing
				? tx.n_sharing(r.sharing)
				: '';
		return tx.release_line(r.size ? bytes(r.size) : '', people, r.indexer);
	}

	async function download(e: SubmitEvent) {
		e.preventDefault();
		if (!chosen) return;
		busy = true;
		error = '';
		try {
			await post('/downloads/other', { release_id: chosen });
			done = true;
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}
	const close = () => dialog?.close();
</script>

<dialog bind:this={dialog} onclose={onclose} aria-labelledby="other-title">
	{#if pick}
		<form method="dialog" class="stack" onsubmit={download}>
			<div class="head">
				<Cover src={null} name={pick.name} width="56px" radius="6px" />
				<div>
					<h2 id="other-title">{tx.download_what(pick.name)}</h2>
					<p class="muted small">
						{#if releases !== null}{folder ? tx.downloads_to_other(folder) : tx.downloads_to_client_folder}{/if}
					</p>
				</div>
			</div>

			{#if done}
				<p class="small">{tx.downloading_it_see_queue} <a href="/queue">{tx.queue_lower}</a>.</p>
				<div class="row end">
					<button type="button" class="primary" onclick={close}>{tx.close}</button>
				</div>
			{:else}
				{#if releases === null && !error}
					<p class="muted small">{tx.loading}</p>
				{:else if releases && !releases.length}
					<p class="muted small">{tx.no_releases_left}</p>
				{:else if releases}
					<fieldset class="releases">
						<legend class="small muted">{tx.best_release}</legend>
						{@render option(releases[0])}
						{#if releases.length > 1}
							<details>
								<summary class="small">{tx.other_releases_n(releases.length - 1)}</summary>
								{#each releases.slice(1) as r (r.release_id)}{@render option(r)}{/each}
							</details>
						{/if}
					</fieldset>
				{/if}
				{#if error}<p class="notice error small">{error}</p>{/if}
				<div class="row end">
					<button type="button" onclick={close} disabled={busy}>{tx.cancel}</button>
					<button class="primary" disabled={busy || !chosen}>{busy ? tx.downloading_ellipsis : tx.download}</button>
				</div>
			{/if}
		</form>
	{/if}
</dialog>

{#snippet option(r: S['OfferedOut'])}
	<label class="release">
		<input type="radio" name="release" value={r.release_id} bind:group={chosen} />
		<span class="what">
			<span class="name">{r.name}</span>
			<span class="small muted">{[r.quality?.split('-').pop(), line(r)].filter(Boolean).join(' · ')}</span>
		</span>
	</label>
{/snippet}

<style>
	.head {
		display: flex;
		gap: 1rem;
		align-items: flex-start;
	}
	.head > div {
		min-width: 0;
	}
	.head h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
		overflow-wrap: anywhere;
	}
	.head p {
		margin: 0;
		overflow-wrap: anywhere;
	}
	.releases {
		border: 0;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.4rem;
		min-width: 0;
	}
	.releases legend {
		padding: 0;
		margin-bottom: 0.3rem;
	}
	.release {
		display: flex;
		gap: 0.55rem;
		align-items: flex-start;
		padding: 0.45rem 0.55rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		cursor: pointer;
		min-width: 0;
	}
	.release:has(input:checked) {
		border-color: var(--accent);
	}
	.release input {
		margin-top: 0.2rem;
		flex: none;
	}
	.what {
		display: grid;
		gap: 0.1rem;
		min-width: 0;
	}
	.name {
		overflow-wrap: anywhere;
		font-size: 0.9rem;
	}
	details {
		display: grid;
		gap: 0.4rem;
	}
	details summary {
		cursor: pointer;
		margin: 0.2rem 0 0.4rem;
	}
	details .release {
		margin-bottom: 0.4rem;
	}
	.end {
		justify-content: flex-end;
	}
</style>
