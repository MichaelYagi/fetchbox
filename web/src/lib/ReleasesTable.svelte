<script lang="ts">
	import { srv } from '#lib/i18n/serverText.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { bytes, type S } from './api.ts';

	// Results of an interactive search (movie, episode or season), with a Grab button.
	let {
		result,
		busy = false,
		onGrab
	}: {
		result: S['InteractiveOut'];
		busy?: boolean;
		onGrab: (r: S['ReleaseOut']) => void;
	} = $props();

	function covers(r: S['ReleaseOut']): string {
		const eps = (r.episodes ?? []) as number[][];
		if (eps.length === 0) return '';
		const pad = (n: number) => String(n).padStart(2, '0');
		const [s0, e0] = eps[0];
		const last = eps[eps.length - 1];
		const range = eps.length === 1 ? `S${pad(s0)}E${pad(e0)}` : `S${pad(s0)}E${pad(e0)}–E${pad(last[1])}`;
		return r.season_pack ? tx.season_pack_suffix(range) : range;
	}
</script>

<p class="muted small">
	{tx.result_from_indexer_the_best_are(result.releases.length, result.releases.length === 1 ? '' : 's', result.indexers_searched, result.indexers_searched === 1 ? '' : 's')}
</p>
{#each result.failures as f}<p class="notice warn">{f.indexer_name}: {f.error}</p>{/each}
{#if result.releases.length === 0}
	<p class="empty card">
		{tx.no_releases_found(result.indexers_searched === 0 ? tx.add_an_indexer_in_settings : '')}
	</p>
{:else}
	<div class="card table-wrap">
		<table>
			<thead><tr><th>{tx.release}</th><th>{tx.quality}</th><th>{tx.size}</th><th title={tx.seeders_for_usenet_how_often_it}>{tx.seeds}</th><th>{tx.indexer}</th><th></th></tr></thead>
			<tbody>
				{#each result.releases as r (r.release_id)}
					<tr class:rejected={!r.accepted}>
						<td>
							<div class="name">{#if r.candidate.protocol === 'usenet'}<span class="badge usenet" title={tx.an_nzb_for_sabnzbd_or_nzbget}>{tx.usenet}</span> {/if}{r.candidate.title}</div>
							{#if covers(r)}<div class="small muted">{covers(r)}</div>{/if}
							{#each r.rejections as rej}<div class="small reason">{srv(rej.message)}</div>{/each}
						</td>
						<td>{r.quality}{r.format_score ? ` (${r.format_score > 0 ? '+' : ''}${r.format_score})` : ''}</td>
						<td>{bytes(r.candidate.size)}</td>
						<td>{r.candidate.protocol === 'usenet' ? (r.candidate.grabs != null ? `${r.candidate.grabs} grabs` : '—') : (r.candidate.seeders ?? '—')}</td>
						<td class="muted">{r.candidate.source_name}</td>
						<td>
							<button
								class={r.accepted ? 'primary' : ''}
								onclick={() => onGrab(r)}
								disabled={busy}
								title={r.accepted ? '' : tx.rejected_grab_anyway}>{tx.grab}</button
							>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
{/if}

<style>
	.name {
		word-break: break-all;
	}
	.reason {
		color: var(--warn);
	}
	tr.rejected .name {
		color: var(--muted);
	}
	p {
		margin: 0.25rem 0 0.5rem;
	}
	.usenet {
		margin-right: 0.25rem;
		vertical-align: 1px;
	}
</style>
