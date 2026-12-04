<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, post, type S } from '#lib/api.ts';

	// Move from Radarr / Sonarr / Lidarr: connect, look at what's there, import. None is changed.
	type Scan = {
		kind: Kind;
		app_version: string;
		titles: { arr_id: number; name: string; year: number | null; files: number; monitored: boolean; in_fetchbox: boolean; tmdb_id: number | null; mbid?: string | null }[];
		root_folders: { path: string; titles: number }[];
		profiles: { id: number; name: string; maps_to: string | null }[];
		indexers: { name: string; implementation: string; url: string | null }[];
		download_clients: { name: string; implementation: string; host: string | null }[];
		counts: { titles: number; with_files: number; missing_tmdb: number };
	};
	type Kind = 'radarr' | 'sonarr' | 'lidarr';
	let kind = $state<Kind>('radarr');
	// what each one has, in words; and the next one to move after it
	const APP: Record<Kind, { label: string; port: string; things: string; id: string; next: Kind }> = $derived({
		radarr: { label: 'Radarr', port: '7878', things: tx.noun_movies, id: 'TMDB', next: 'sonarr' },
		sonarr: { label: 'Sonarr', port: '8989', things: tx.noun_shows, id: 'TMDB', next: 'lidarr' },
		lidarr: { label: 'Lidarr', port: '8686', things: tx.noun_artists, id: 'MusicBrainz', next: 'radarr' }
	});
	let url = $state('');
	let key = $state('');
	let scan = $state<Scan | null>(null);
	let seenAs = $state<Record<string, string>>({});
	let profileMap = $state<Record<string, string>>({});
	let profiles = $state<S['ProfileOut'][]>([]);
	let result = $state<{ added: number; files: number; skipped: { name: string; reason: string }[]; library_folders: string[] } | null>(null);
	let progress = $state<number | null>(null);
	let busy = $state('');
	let error = $state('');

	const label = $derived(APP[kind].label);
	const port = $derived(APP[kind].port);
	$effect(() => {
		get<S['ProfileOut'][]>('/quality-profiles', { media: 'video' }).then((p) => (profiles = p));
	});

	async function waitFor(id: string): Promise<Record<string, unknown>> {
		for (;;) {
			const j = await get<S['JobOut']>(`/jobs/${id}`);
			progress = j.progress;
			if (j.status === 'succeeded') return j.result ?? {};
			if (j.status === 'failed') throw new Error(j.error ?? 'failed');
			await new Promise((r) => setTimeout(r, 700));
		}
	}

	async function act(name: string, fn: () => Promise<unknown>) {
		busy = name;
		error = '';
		try {
			await fn();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
			progress = null;
		}
	}

	const connect = (e: SubmitEvent) => {
		e.preventDefault();
		act('scan', async () => {
			result = null;
			const j = await post<S['JobOut']>('/library/migrate/scan', { kind, url: url.trim(), api_key: key.trim() });
			scan = (await waitFor(j.id)) as unknown as Scan;
			seenAs = Object.fromEntries(scan.root_folders.map((r) => [r.path, r.path]));
			profileMap = Object.fromEntries(scan.profiles.map((p) => [String(p.id), p.maps_to ?? '']));
		});
	};
	const importAll = () =>
		act('apply', async () => {
			const path_map = Object.entries(seenAs)
				.filter(([from, to]) => to.trim() && to.trim() !== from)
				.map(([from, to]) => ({ from, to: to.trim() }));
			const j = await post<S['JobOut']>('/library/migrate/apply', {
				kind,
				url: url.trim(),
				api_key: key.trim(),
				path_map,
				profile_map: Object.fromEntries(Object.entries(profileMap).filter(([, v]) => v))
			});
			result = (await waitFor(j.id)) as unknown as typeof result;
		});
	const fresh = $derived(scan ? scan.titles.filter((t) => !t.in_fetchbox && (t.tmdb_id || t.mbid)).length : 0);
</script>

<main>
	<p><a href="/settings/library">{tx.library_settings}</a></p>
	<h1>{tx.move_from_radarr_sonarr_or_lidarr}</h1>
	<p class="muted small">
		{tx.fetchbox_reads_your_movies_shows_or(label)}
	</p>
	{#if error}<p class="notice error">{error}</p>{/if}

	<form class="card stack" onsubmit={connect}>
		<div class="row seg" role="radiogroup" aria-label={tx.app}>
			{#each [['radarr', tx.radarr_movies], ['sonarr', tx.sonarr_tv], ['lidarr', tx.lidarr_music]] as [k, l] (k)}
				<button type="button" role="radio" aria-checked={kind === k} class:on={kind === k}
					onclick={() => ((kind = k as typeof kind), (scan = null), (result = null))}>{l}</button>
			{/each}
		</div>
		<div class="row">
			<label class="grow">{tx.address} <input bind:value={url} required placeholder={tx.http_192_168_1_10(port)} /></label>
			<label class="grow">{tx.api_key} <input type="password" bind:value={key} required autocomplete="off" spellcheck="false" placeholder={tx.settings_general_api_key(label)} /></label>
			<button class="primary" disabled={!!busy}>{busy === 'scan' ? tx.reading_pct(progress != null ? Math.round(progress * 100) + '%' : '') : tx.connect}</button>
		</div>
	</form>

	{#if scan && !result}
		<div class="card stack">
			<h2>{label} {scan.app_version}</h2>
			<p>
				<strong>{scan.counts.titles}</strong> {tx.with_files_new_to_fetchbox(APP[kind].things, scan.counts.with_files, fresh, scan.counts.missing_tmdb ? tx.skipped_without_id(scan.counts.missing_tmdb, APP[kind].id) : '')}
			</p>

			<h3>{tx.folders}</h3>
			<p class="muted small">{tx.each_becomes_a_fetchbox_library_folder(label)}</p>
			{#each scan.root_folders as r, i (i)}
				<div class="row">
					<span class="mono grow">{r.path} <span class="muted small">({r.titles})</span></span>
					<label class="grow small">{tx.fetchbox_sees_it_at} <input bind:value={seenAs[r.path]} /></label>
				</div>
			{/each}

			<h3>{tx.quality_profiles}</h3>
			{#each scan.profiles as p (p.id)}
				<div class="row">
					<span class="grow">{p.name}</span>
					<select bind:value={profileMap[String(p.id)]} aria-label={tx.fetchbox_profile_for(p.name)}>
						{#each profiles as ours (ours.id)}<option value={ours.id}>{ours.name}</option>{/each}
					</select>
				</div>
			{/each}

			{#if scan.indexers.length || scan.download_clients.length}
				<h3>{tx.add_these_in_fetchbox_yourself}</h3>
				<p class="muted small">{tx.doesn_t_share_passwords_or_api(label)}</p>
				{#each scan.indexers as i (i.name)}<div class="small">{tx.indexer} <strong>{i.name}</strong> ({i.implementation}) <span class="mono">{i.url ?? ''}</span></div>{/each}
				{#each scan.download_clients as d (d.name)}<div class="small">{tx.download_client} <strong>{d.name}</strong> ({d.implementation}) <span class="mono">{d.host ?? ''}</span></div>{/each}
				<p class="small"><a href="/settings">{tx.open_settings}</a></p>
			{/if}

			<div>
				<button class="primary" onclick={importAll} disabled={!!busy || fresh === 0 && scan.counts.with_files === 0}>
					{busy === 'apply' ? tx.importing_pct(progress != null ? Math.round(progress * 100) + '%' : '') : tx.import_n_noun(scan.counts.titles, APP[kind].things)}
				</button>
			</div>
		</div>
	{/if}

	{#if result}
		<div class="card stack">
			<h2>{tx.done}</h2>
			<p>{tx.added_file_recorded_in_place_library(result.added, result.files, result.files === 1 ? '' : 's', result.library_folders.join(', '))}</p>
			{#if result.skipped.length}<p class="notice warn small">{tx.skipped(result.skipped.map((s) => `${s.name} (${s.reason})`).join('; '))}</p>{/if}
			<p class="muted small">{tx.fetchbox_starts_searching_for_what_s}</p>
			<div class="row"><a class="button primary" href="/">{tx.go_to_the_library}</a>
				<button onclick={() => ((scan = null), (result = null), (kind = APP[kind].next))}>{tx.now(APP[APP[kind].next].label)}</button></div>
		</div>
	{/if}
</main>

<style>
	.grow {
		flex: 1;
		min-width: 12rem;
	}
	.seg {
		gap: 0.35rem;
	}
	.seg button.on {
		border-color: var(--accent);
		box-shadow: inset 0 0 0 1px var(--accent);
	}
	.mono {
		font-family: var(--mono, ui-monospace, monospace);
		overflow-wrap: anywhere;
	}
	h3 {
		margin: 0.5rem 0 0;
	}
</style>
