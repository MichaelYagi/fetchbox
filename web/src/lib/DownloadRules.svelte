<script lang="ts">
	import { ApiError, del, get, patch, post, type S } from './api.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { defaultProfileId } from '#lib/kinds.ts';

	// Settings > Download rules: what gets downloaded, per media type and for everything.
	// Quality profiles (shared by Movies and TV; Music has its own), release-name words,
	// and the defaults a new title gets. A title's own choices still win.
	type Profile = S['ProfileOut'];
	type Quality = S['QualityOut'];
	type Pattern = { pattern: string; score: number; name?: string | null };
	type KindRules = {
		default_profile_id: string | null;
		never: string[];
		must: string[];
		prefer: string[];
		patterns: Pattern[];
		series_mode: string;
		minimum_availability: string;
		album_kinds: string[];
		search_on_add: boolean;
		qualities?: string[];
		cutoff?: string | null;
		size_allowance?: number | null;
	};
	type Rules = { never: string[]; prefer_protocol: string; movie: KindRules; series: KindRules; music: KindRules; kinds: Record<string, KindRules> };
	type Search = { min_seeders: number; season_pack_share: number; automatic: boolean; missing_every_hours: number; upgrade_every_hours: number };
	type Kind = 'movie' | 'series' | 'music';

	// a plugin's media types (Comics): each gets a tab, from what the plugin declares
	let kinds = $state<S['MediaKindOut'][]>([]);
	$effect(() => {
		get<S['MediaKindOut'][]>('/plugins/kinds').then((k) => (kinds = k)).catch(() => {});
	});
	const TABS = $derived<[string, string][]>([
		['movie', 'Movies'], ['series', 'TV'], ['music', 'Music'],
		...kinds.map((k) => [k.id, k.plural] as [string, string]),
		['everything', 'Everything']
	]);

	let tab = $state('movie');
	let rules = $state<Rules | null>(null);
	let search = $state<Search | null>(null);
	let profiles = $state<Profile[]>([]);
	let qualities = $state<Quality[]>([]);
	let titles = $state<{ kind: string; profile_id: string }[]>([]);
	let busy = $state('');
	let error = $state('');
	let message = $state('');
	const pluginKind = $derived(kinds.find((k) => k.id === tab) ?? null);
	// a plugin type's rules (made when first edited)
	$effect(() => {
		if (rules && pluginKind && !rules.kinds[pluginKind.id])
			rules.kinds[pluginKind.id] = { default_profile_id: null, never: [], must: [], prefer: [], patterns: [], series_mode: 'all', minimum_availability: 'released', album_kinds: ['album'], search_on_add: true, qualities: [], cutoff: null, size_allowance: null };
	});
	const pk = $derived(rules && pluginKind ? (rules.kinds[pluginKind.id] ?? null) : null);

	async function load() {
		try {
			const [c, p, q, t] = await Promise.all([
				get<S['ConfigOut']>('/system/config'),
				get<Profile[]>('/quality-profiles'),
				get<Quality[]>('/qualities'),
				get<S['TitlePage']>('/titles', { limit: 500 })
			]);
			rules = structuredClone(c.config.rules) as Rules;
			search = structuredClone(c.config.search) as Search;
			profiles = p;
			qualities = q;
			titles = t.items.map((x) => ({ kind: x.kind, profile_id: x.profile_id }));
			if (!editing || !p.some((x) => x.id === editing?.id)) pick(null);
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
			message = done;
		} catch (e) {
			error = e instanceof ApiError ? [e.message, ...e.fields.map((f) => f.message)].join(' · ') : String(e);
		} finally {
			busy = '';
		}
	}

	const saveRules = () =>
		act('rules', async () => {
			await patch('/system/config', { rules, search });
		}, 'Saved. New searches and new titles follow these rules.');

	// ---- quality profiles ----------------------------------------------------------------

	const media = $derived(tab === 'music' ? 'music' : 'video');
	const mine = $derived(profiles.filter((p) => p.media === media));
	const kr = $derived(rules && (tab === 'movie' || tab === 'series' || tab === 'music') ? rules[tab as Kind] : null);
	// what a new title gets: the one chosen here, else 1080p (Lossless), as the server picks
	const effectiveDefault = (kind: Kind) => defaultProfileId(kind, profiles, rules) || null;
	const others = (kind: Kind) => titles.filter((t) => t.kind === kind && t.profile_id !== effectiveDefault(kind)).length;

	// The tiers a profile can have: every tier any profile of this media has, best first
	const rank = (q: string) => qualities.findIndex((x) => x.name === q);
	// The tiers to choose from: the edited profile's own, then other profiles' that don't
	// overlap them (so a grouped tier like "Any"'s "1080p" doesn't sit beside WEB 1080p)
	const catalog = $derived.by(() => {
		const own = profiles.find((p) => p.id === editing?.id)?.ladder ?? [];
		const rest = mine.flatMap((p) => p.ladder).sort((a, b) => a.qualities.length - b.qualities.length);
		const taken = new Set<string>();
		const out: { name: string; qualities: string[] }[] = [];
		for (const t of [...own, ...rest]) {
			if (out.some((x) => x.name === t.name) || t.qualities.some((q) => taken.has(q))) continue;
			t.qualities.forEach((q) => taken.add(q));
			out.push({ name: t.name, qualities: t.qualities });
		}
		return out.sort((a, b) => Math.max(...b.qualities.map(rank)) - Math.max(...a.qualities.map(rank)));
	});
	// sizes are stored per minute; shown for a typical runtime
	const MINUTES = $derived(media === 'music' ? 45 : 120);
	const per = $derived(media === 'music' ? 'a 45-minute album' : 'a 2-hour movie');

	type Draft = { id: string; etag: string; name: string; on: Set<string>; cutoff: string; upgrades: boolean; sizes: Record<string, { min: number; preferred: number | null; max: number | null }> };
	let editing = $state<Draft | null>(null);

	function pick(id: string | null) {
		const p = profiles.find((x) => x.id === id) ?? profiles.find((x) => x.id === effectiveDefault(tab === 'music' ? 'music' : 'movie')) ?? mine[0];
		if (!p) return (editing = null);
		const sizes: Draft['sizes'] = {};
		for (const t of catalog) {
			const q = t.qualities[0];
			const s = (p.sizes as Record<string, S['SizeLimit']> | undefined)?.[q] ?? qualities.find((x) => x.name === q)?.default_size;
			if (s) sizes[t.name] = { min: s.min, preferred: s.preferred ?? null, max: s.max ?? null };
		}
		editing = { id: p.id, etag: p.etag, name: p.name, on: new Set(p.ladder.map((t) => t.name)), cutoff: p.cutoff, upgrades: p.upgrade_allowed ?? true, sizes };
	}
	$effect(() => {
		void tab;
		if (profiles.length && (!editing || !mine.some((p) => p.id === editing?.id))) pick(null);
	});

	const gb = (mbPerMin: number | null) => (mbPerMin == null ? '' : +((mbPerMin * MINUTES) / 1024).toFixed(1));
	const fromGb = (v: string) => (v.trim() === '' ? null : (parseFloat(v) * 1024) / MINUTES);
	function setSize(tier: string, key: 'min' | 'preferred' | 'max', v: string) {
		if (!editing) return;
		const cur = editing.sizes[tier] ?? { min: 0, preferred: null, max: null };
		const val = fromGb(v);
		editing.sizes = { ...editing.sizes, [tier]: { ...cur, [key]: key === 'min' ? (val ?? 0) : val } };
	}

	const saveProfile = () =>
		act('profile', async () => {
			const d = editing!;
			const ladder = [...catalog].reverse().filter((t) => d.on.has(t.name)); // worst first
			if (!ladder.length) throw new Error('Choose at least one quality');
			const cutoff = d.on.has(d.cutoff) ? d.cutoff : ladder[ladder.length - 1].name;
			const sizes: Record<string, S['SizeLimit']> = {};
			// only the sizes changed from the defaults: the rest follow the defaults as they change
			const same = (a: number | null | undefined, b: number | null | undefined) => gb(a ?? null) === gb(b ?? null); // as shown
			for (const t of ladder)
				for (const q of t.qualities) {
					const s = d.sizes[t.name];
					const def = qualities.find((x) => x.name === q)?.default_size;
					if (s && !(def && same(s.min, def.min) && same(s.preferred, def.preferred) && same(s.max, def.max))) sizes[q] = s;
				}
			await patch(`/quality-profiles/${d.id}`, { name: d.name, ladder, cutoff, upgrade_allowed: d.upgrades, sizes }, d.etag);
			await load();
			pick(d.id);
		}, 'Quality profile saved.');

	const newProfile = () =>
		act('new', async () => {
			const from = profiles.find((p) => p.id === editing?.id)!;
			const { id, etag, created_at, updated_at, ...spec } = from as Profile & Record<string, unknown>;
			void id, etag, created_at, updated_at;
			const made = await post<Profile>('/quality-profiles', { ...spec, name: `${from.name} (copy)` });
			await load();
			pick(made.id);
		}, 'A copy to edit: rename it and change what you like.');

	const removeProfile = async () => {
		const d = editing!;
		if (!(await ask(`Delete the quality profile ${d.name}? Titles using it keep it until you change them.`, 'Delete', true))) return;
		await act('delete', async () => {
			await del(`/quality-profiles/${d.id}`, undefined, d.etag);
			await load();
			pick(null);
		}, 'Deleted.');
	};

	// ---- release names -------------------------------------------------------------------

	const lines = (v: string[]) => v.join('\n');
	const words = (v: string) => v.split(/[\n,]/).map((w) => w.trim()).filter(Boolean);
	let trial = $state('');
	let previewRows = $state<S['RulesPreviewRow'][]>([]);
	let previewTimer: ReturnType<typeof setTimeout> | undefined;
	$effect(() => {
		const kind = tab;
		const draft = $state.snapshot(rules);
		const t = trial.trim();
		if (!draft || kind === 'everything') return;
		clearTimeout(previewTimer);
		previewTimer = setTimeout(async () => {
			try {
				previewRows = await post<S['RulesPreviewRow'][]>('/download-rules/preview', { kind, rules: draft, ...(t ? { titles: [t] } : {}) });
			} catch {
				previewRows = [];
			}
		}, 400);
	});

	const MODES: [string, string][] = [['all', 'Every episode'], ['future', 'New episodes only'], ['first_season', 'The first season'], ['latest_season', 'The latest season'], ['none', 'None (choose later)']];
	const WHEN: [string, string][] = [['released', 'Once released (digital or disc)'], ['in_cinemas', 'Once in cinemas'], ['announced', 'As soon as announced']];
	const ALBUMS: [string, string][] = [['album', 'Albums'], ['ep', 'EPs'], ['single', 'Singles'], ['live', 'Live'], ['compilation', 'Compilations'], ['other', 'Other']];
</script>

<div class="tabs" role="tablist">
	{#each TABS as [k, label] (k)}
		<button role="tab" aria-selected={tab === k} class:active={tab === k} onclick={() => ((tab = k), (message = error = ''))}>{label}</button>
	{/each}
</div>
{#if error}<p class="notice error">{error}</p>{/if}
{#if message}<p class="notice">{message}</p>{/if}

{#snippet allowance(r: KindRules, def: number, why: string)}
	<label class="field allowance"
		><span>File sizes: × </span>
		<input type="number" inputmode="decimal" min="0.1" max="10" step="0.1" placeholder={String(def)} value={r.size_allowance ?? ''} onchange={(e) => { const v = parseFloat(e.currentTarget.value); r.size_allowance = Number.isFinite(v) && v > 0 ? v : null; }} /></label
	>
	<p class="muted small">{why} Empty: the default ({def}).</p>
{/snippet}

{#if rules && search && kr}
	{@const kind = tab as Kind}
	<!-- 1. quality -->
	<div class="card stack">
		<h3>Quality</h3>
		<label class="field"
			><span>Default quality for new {kind === 'movie' ? 'movies' : kind === 'series' ? 'shows' : 'artists'}</span>
			<select value={effectiveDefault(kind)} onchange={(e) => (kr.default_profile_id = e.currentTarget.value)}>
				{#each mine as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
			</select></label
		>
		{#if others(kind)}<p class="muted small">{others(kind)} {kind === 'movie' ? 'movie' : kind === 'series' ? 'show' : 'artist'}{others(kind) === 1 ? ' uses' : 's use'} another quality (chosen on its page).</p>{/if}
		{@render allowance(kr, kind === 'series' ? 1.5 : 1, kind === 'series' ? 'Episodes run bigger per minute than movies, so TV takes 1.5 × the sizes in the table below by default.' : kind === 'music' ? 'Albums may be this many times the sizes in the table below.' : 'Movies may be this many times the sizes in the table below.')}
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>

		{#if editing}
			<div class="editor stack">
				<div class="row">
					<strong>Edit a profile</strong>
					<select value={editing.id} onchange={(e) => pick(e.currentTarget.value)}>
						{#each mine as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
					</select>
					<button class="small" onclick={newProfile} disabled={!!busy}>New (a copy)</button>
					<button class="small danger" onclick={removeProfile} disabled={!!busy}>Delete</button>
				</div>
				{#if media === 'video'}<p class="muted small">Movies and TV share these profiles.</p>{/if}
				<label class="field"><span>Name</span><input bind:value={editing.name} /></label>
				<div class="table-wrap">
					<table class="tiers">
						<thead><tr><th>Allowed</th><th>Quality</th><th>Stop upgrading here</th><th class="gbh" title="Smaller files are refused">Smallest (GB)</th><th class="gbh" title="Between equally good releases, the one closest to this size">Ideal (GB)</th><th class="gbh" title="Bigger files are refused">Largest (GB)</th></tr></thead>
						<tbody>
							{#each catalog as t (t.name)}
								{@const s = editing.sizes[t.name]}
								<tr class:off={!editing.on.has(t.name)}>
									<td><input type="checkbox" checked={editing.on.has(t.name)} onchange={(e) => { const on = new Set(editing!.on); if (e.currentTarget.checked) on.add(t.name); else on.delete(t.name); editing!.on = on; }} /></td>
									<td>{t.name}</td>
									<td><input type="radio" name="cutoff" checked={editing.cutoff === t.name} disabled={!editing.on.has(t.name)} onchange={() => (editing!.cutoff = t.name)} /></td>
									<td><input class="gb" inputmode="decimal" value={gb(s?.min ?? 0)} onchange={(e) => setSize(t.name, 'min', e.currentTarget.value)} /></td>
									<td><input class="gb" inputmode="decimal" placeholder="any" title="No preference" value={gb(s?.preferred ?? null)} onchange={(e) => setSize(t.name, 'preferred', e.currentTarget.value)} /></td>
									<td><input class="gb" inputmode="decimal" placeholder="no limit" value={gb(s?.max ?? null)} onchange={(e) => setSize(t.name, 'max', e.currentTarget.value)} /></td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<p class="muted small">
					Sizes are for {per}{media === 'video' ? ', and scale with runtime (a 45-minute episode is about ⅜ of these)' : ''}.
					<strong>Smallest:</strong> smaller files are refused. <strong>Ideal:</strong> between equally good releases, the one
					closest to it wins (empty: no preference). <strong>Largest:</strong> bigger files are refused (empty: no limit).
					{#if media === 'video'}TV takes {rules?.series.size_allowance ?? 1.5} × these (File sizes, on the TV tab).{/if}
				</p>
				<label class="check"><input type="checkbox" bind:checked={editing.upgrades} /> Upgrade to a better copy when one turns up (up to “Stop upgrading here”)</label>
				<button class="primary narrow" onclick={saveProfile} disabled={!!busy}>Save profile</button>
			</div>
		{/if}
	</div>

	<!-- 2. release names -->
	<div class="card stack">
		<h3>Release names</h3>
		<p class="muted small">One per line. Whole words, any case, whatever separates them: “web dl” also matches WEB-DL and WEB.DL.</p>
		<div class="lists">
			<label class="field"><span>Prefer (ranks higher)</span><textarea rows="4" value={lines(kr.prefer)} onchange={(e) => (kr.prefer = words(e.currentTarget.value))} placeholder="REPACK&#10;Atmos"></textarea></label>
			<label class="field"><span>Never</span><textarea rows="4" value={lines(kr.never)} onchange={(e) => (kr.never = words(e.currentTarget.value))} placeholder="x265"></textarea></label>
			<label class="field"><span>Must include one of</span><textarea rows="4" value={lines(kr.must)} onchange={(e) => (kr.must = words(e.currentTarget.value))} placeholder="(rarely needed)"></textarea></label>
		</div>
		<details>
			<summary>Advanced patterns ({kr.patterns.length})</summary>
			<p class="muted small">Regular expressions, each with a score: positive ranks a release higher, negative lower.</p>
			{#each kr.patterns as p, i (i)}
				<div class="row">
					<input class="grow mono" bind:value={p.pattern} placeholder={'\\bDV\\b'} />
					<input class="score" type="number" bind:value={p.score} />
					<input placeholder="Label" bind:value={p.name} />
					<button class="small" onclick={() => (kr.patterns = kr.patterns.filter((_, j) => j !== i))}>Remove</button>
				</div>
			{/each}
			<button class="small" onclick={() => (kr.patterns = [...kr.patterns, { pattern: '', score: 10, name: null }])}>Add a pattern</button>
		</details>
		<div class="preview stack">
			<div class="row"><strong>Try them</strong><input class="grow" placeholder="A release name to test (empty: recent ones)" bind:value={trial} /></div>
			{#each previewRows as r (r.title)}
				<div class="small line">
					{#if r.rejected}<span class="badge warn">Never</span>{:else}<span class="badge ok">OK</span>{/if}
					<span class="mono">{r.title}</span>
					{#if r.rejected}<span class="muted">{r.rejected}</span>{:else if r.bonus}<span class="muted">+{r.bonus} ({r.matched.join(', ')})</span>{/if}
				</div>
			{:else}
				<p class="muted small">No recent releases of this type yet: type a name above.</p>
			{/each}
		</div>
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>
	</div>

	<!-- 3. when adding -->
	<div class="card stack">
		<h3>When adding</h3>
		<p class="muted small">What a new {kind === 'movie' ? 'movie' : kind === 'series' ? 'show' : 'artist'} gets, from the Add page, a watchlist or an import. You can still change it for one title as you add it.</p>
		{#if kind === 'series'}
			<label class="field"><span>Download</span><select bind:value={kr.series_mode}>{#each MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}</select></label>
		{:else if kind === 'movie'}
			<label class="field"><span>Start searching</span><select bind:value={kr.minimum_availability}>{#each WHEN as [v, l] (v)}<option value={v}>{l}</option>{/each}</select></label>
		{:else}
			<div class="field">
				<span>Which releases</span>
				<div class="row">
					{#each ALBUMS as [v, l] (v)}
						<label class="check"><input type="checkbox" checked={kr.album_kinds.includes(v)} onchange={(e) => (kr.album_kinds = e.currentTarget.checked ? [...kr.album_kinds, v] : kr.album_kinds.filter((x) => x !== v))} /> {l}</label>
					{/each}
				</div>
			</div>
		{/if}
		<label class="check"><input type="checkbox" bind:checked={kr.search_on_add} /> Search for it straight away</label>
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>
	</div>
{:else if rules && pk && pluginKind}
	{@const all = pluginKind.qualities}
	{@const on = pk.qualities?.length ? pk.qualities : all}
	<div class="card stack">
		<h3>Formats</h3>
		<p class="muted small">Which formats a {pluginKind.name.toLowerCase()} title takes, best first, and when it's good enough (no more upgrades). A title can choose its own on its page.</p>
		<div class="row">
			{#each all as q (q)}
				<label class="check"><input type="checkbox" checked={on.includes(q)} onchange={(e) => (pk.qualities = all.filter((x) => (x === q ? e.currentTarget.checked : on.includes(x))))} /> {q}</label>
			{/each}
		</div>
		<label class="field"
			><span>Good enough at</span>
			<select value={pk.cutoff && on.includes(pk.cutoff) ? pk.cutoff : on[0]} onchange={(e) => (pk.cutoff = e.currentTarget.value)}>
				{#each on as q (q)}<option value={q}>{q}</option>{/each}
			</select></label
		>
		<label class="check"><input type="checkbox" bind:checked={pk.search_on_add} /> Search for a new title straight away</label>
		{#if pluginKind.sized}
			{@render allowance(pk, 1, `Files may be this many times the sizes the ${pluginKind.name} plugin allows for each format.`)}
		{/if}
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>
	</div>
	<div class="card stack">
		<h3>Release names</h3>
		<p class="muted small">One per line. Whole words, any case, whatever separates them.</p>
		<div class="lists">
			<label class="field"><span>Prefer (ranks higher)</span><textarea rows="4" value={lines(pk.prefer)} onchange={(e) => (pk.prefer = words(e.currentTarget.value))}></textarea></label>
			<label class="field"><span>Never</span><textarea rows="4" value={lines(pk.never)} onchange={(e) => (pk.never = words(e.currentTarget.value))}></textarea></label>
			<label class="field"><span>Must include one of</span><textarea rows="4" value={lines(pk.must)} onchange={(e) => (pk.must = words(e.currentTarget.value))}></textarea></label>
		</div>
		<div class="preview stack">
			<div class="row"><strong>Try them</strong><input class="grow" placeholder="A release name to test (empty: recent ones)" bind:value={trial} /></div>
			{#each previewRows as r (r.title)}
				<div class="small line">
					{#if r.rejected}<span class="badge warn">Never</span>{:else}<span class="badge ok">OK</span>{/if}
					<span class="mono">{r.title}</span>
					{#if r.rejected}<span class="muted">{r.rejected}</span>{:else if r.bonus}<span class="muted">+{r.bonus} ({r.matched.join(', ')})</span>{/if}
				</div>
			{:else}
				<p class="muted small">No recent releases of this type yet: type a name above.</p>
			{/each}
		</div>
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>
	</div>
{:else if rules && search && tab === 'everything'}
	<div class="card stack">
		<h3>Never, for everything</h3>
		<p class="muted small">Releases whose names contain any of these are never downloaded, for every type, no exceptions. For junk nobody wants: CAM, TS, fake releases.</p>
		<textarea rows="4" value={lines(rules.never)} onchange={(e) => (rules!.never = words(e.currentTarget.value))} placeholder="CAM&#10;HDCAM&#10;TS"></textarea>
	</div>
	<div class="card stack">
		<h3>Searching</h3>
		<label class="field"
			><span>Between equally good releases, prefer</span>
			<select bind:value={rules.prefer_protocol}><option value="either">Either</option><option value="torrent">Torrents</option><option value="usenet">Usenet</option></select></label
		>
		<label class="field"><span>Fewest seeders a torrent may have</span><input type="number" min="0" bind:value={search.min_seeders} /></label>
		<label class="field"><span>A season pack, when this share of its episodes is wanted</span><input type="number" min="0" max="1" step="0.05" bind:value={search.season_pack_share} /></label>
		<label class="check"><input type="checkbox" bind:checked={search.automatic} /> Search automatically</label>
		<label class="field"><span>Search again for what's missing every (hours)</span><input type="number" min="1" bind:value={search.missing_every_hours} /></label>
		<label class="field"><span>Look for upgrades every (hours)</span><input type="number" min="1" bind:value={search.upgrade_every_hours} /></label>
		<p class="muted small">Releases you've rejected are in <a href="/activity">Activity → Blocklist</a>.</p>
		<button class="primary narrow" onclick={saveRules} disabled={!!busy}>Save</button>
	</div>
{:else}
	<p class="muted">Loading…</p>
{/if}

<style>
	h3 {
		margin: 0;
		font-size: 1rem;
	}
	.card + .card {
		margin-top: 0.75rem;
	}
	.card p {
		margin: 0;
	}
	.field {
		display: grid;
		gap: 0.25rem;
		max-width: 32rem;
	}
	.narrow {
		justify-self: start;
	}
	.editor {
		border-top: 1px solid var(--border);
		padding-top: 0.75rem;
	}
	.allowance input {
		width: 6rem;
	}
	.tiers .gb {
		width: 5.5rem;
	}
	.tiers .gbh {
		white-space: nowrap;
	}
	.tiers tr.off td {
		opacity: 0.5;
	}
	.lists {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr));
		gap: 0.75rem;
	}
	.lists .field {
		max-width: none;
	}
	textarea {
		font: inherit;
		width: 100%;
	}
	.score {
		width: 5rem;
	}
	.preview .line {
		display: flex;
		gap: 0.4rem;
		flex-wrap: wrap;
		align-items: baseline;
	}
	.mono {
		font-family: var(--mono, monospace);
		overflow-wrap: anywhere;
	}
</style>
