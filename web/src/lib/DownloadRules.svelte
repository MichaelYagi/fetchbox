<script lang="ts">
	import { ApiError, del, get, patch, post, type S } from './api.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { defaultProfileId } from '#lib/kinds.ts';
	import SizeSlider, { type Sizes } from '#lib/SizeSlider.svelte';

	// Settings > Download rules: what gets downloaded, per media type and for everything.
	// Each type's own quality profiles (sizes in its own terms: per movie, per episode, per
	// album, per item), release-name words, and the defaults a new title gets. A title's own
	// choices still win.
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
		sizes?: Record<string, Sizes>; // a plugin type's, MB per item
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
			rules.kinds[pluginKind.id] = { default_profile_id: null, never: [], must: [], prefer: [], patterns: [], series_mode: 'all', minimum_availability: 'released', album_kinds: ['album'], search_on_add: true, qualities: [], cutoff: null, sizes: {} };
	});
	const pk = $derived(rules && pluginKind ? (rules.kinds[pluginKind.id] ?? null) : null);
	const pluginItem = $derived(pluginKind?.levels[pluginKind.levels.length - 1] ?? 'item'); // "issue"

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
	const mine = $derived(profiles.filter((p) => p.kind === tab)); // each type has its own
	const kr = $derived(rules && (tab === 'movie' || tab === 'series' || tab === 'music') ? rules[tab as Kind] : null);
	// what a new title gets: the one chosen here, else 1080p (Lossless), as the server picks
	const effectiveDefault = (kind: string) => defaultProfileId(kind, profiles, rules) || null;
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
	// sizes are stored per minute; shown in the type's own terms
	const MINUTES = $derived(tab === 'movie' ? 120 : 45);
	const per = $derived(tab === 'movie' ? 'a 2-hour movie' : tab === 'series' ? 'a 45-minute episode' : 'a 45-minute album');
	// the axis (GB): from the smallest to the largest anyone would want
	const AXIS = $derived<[number, number]>(tab === 'movie' ? [0.1, 200] : tab === 'series' ? [0.05, 80] : [10, 5000]);
	// music in MB per album (0.1 GB reads worse than 110 MB); video in GB
	const UNIT = $derived(tab === 'music' ? 'MB' : 'GB');
	const PER_UNIT = $derived(tab === 'music' ? 1 : 1024);
	// what releases usually are, GB for a 2-hour movie (TV: x 1.5 per minute) or per album
	const TYPICAL: Record<string, [number, number]> = {
		SDTV: [0.4, 1.5], DVD: [1.4, 4.4], 'WEBDL-480p': [0.6, 2], 'WEBRip-480p': [0.6, 2], 'Bluray-480p': [1, 3], 'Bluray-576p': [1.2, 4],
		'DVD-Remux': [4, 8], 'HDTV-720p': [1, 3], 'WEBDL-720p': [1.5, 4], 'WEBRip-720p': [1.5, 4], 'Bluray-720p': [3, 7],
		'HDTV-1080p': [2, 6], 'WEBDL-1080p': [3, 8], 'WEBRip-1080p': [2.5, 7], 'Bluray-1080p': [6, 15], 'Remux-1080p': [20, 35],
		'HDTV-2160p': [8, 20], 'WEBDL-2160p': [12, 25], 'WEBRip-2160p': [10, 22], 'Bluray-2160p': [30, 60], 'Remux-2160p': [50, 90],
		'MP3-128': [0.04, 0.06], 'MP3-192': [0.06, 0.09], 'MP3-256': [0.08, 0.12], 'MP3-320': [0.1, 0.15], 'MP3-VBR-V0': [0.08, 0.13],
		'MP3-VBR-V2': [0.06, 0.1], AAC: [0.06, 0.12], FLAC: [0.2, 0.45], ALAC: [0.2, 0.45], 'FLAC-24bit': [0.6, 2]
	};
	function typical(q: string): [number, number] | null {
		const t = TYPICAL[q];
		if (!t) return null;
		const k = tab === 'music' ? 1024 : (MINUTES / 120) * (tab === 'series' ? 1.5 : 1);
		return [t[0] * k, t[1] * k];
	}

	type Draft = { id: string; etag: string; name: string; on: Set<string>; cutoff: string; upgrades: boolean; sizes: Record<string, { min: number; preferred: number | null; max: number | null }> };
	let editing = $state<Draft | null>(null);

	function pick(id: string | null) {
		// this tab's own: the one asked for, else the type's default, else its first
		const p = mine.find((x) => x.id === id) ?? mine.find((x) => x.id === effectiveDefault(tab)) ?? mine[0];
		if (!p) return (editing = null);
		const sizes: Draft['sizes'] = {};
		for (const t of catalog) {
			const q = t.qualities[0];
			const s = (p.sizes as Record<string, S['SizeLimit']> | undefined)?.[q] ?? (p.default_sizes as Record<string, S['SizeLimit']> | undefined)?.[q];
			if (s) sizes[t.name] = { min: s.min, preferred: s.preferred ?? null, max: s.max ?? null };
		}
		editing = { id: p.id, etag: p.etag, name: p.name, on: new Set(p.ladder.map((t) => t.name)), cutoff: p.cutoff, upgrades: p.upgrade_allowed ?? true, sizes };
	}
	$effect(() => {
		void tab;
		if (profiles.length && (!editing || !mine.some((p) => p.id === editing?.id))) pick(null);
	});

	// MB per minute <-> GB for the type's runtime
	const toGb = (mbPerMin: number | null) => (mbPerMin == null ? null : (mbPerMin * MINUTES) / PER_UNIT);
	const fromGb = (gb: number | null) => (gb == null ? null : (gb * PER_UNIT) / MINUTES);
	const gb = (mbPerMin: number | null) => (mbPerMin == null ? '' : +((mbPerMin * MINUTES) / PER_UNIT).toFixed(2));
	const shown = (tier: string): Sizes => {
		const s = editing?.sizes[tier] ?? { min: 0, preferred: null, max: null };
		return { min: toGb(s.min) ?? 0, preferred: toGb(s.preferred), max: toGb(s.max) };
	};
	function setSizes(tier: string, v: Sizes) {
		if (!editing) return;
		editing.sizes = { ...editing.sizes, [tier]: { min: fromGb(v.min) ?? 0, preferred: fromGb(v.preferred), max: fromGb(v.max) } };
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
					const def = (profiles.find((p) => p.id === d.id)?.default_sizes as Record<string, S['SizeLimit']> | undefined)?.[q];
					if (s && !(def && same(s.min, def.min) && same(s.preferred, def.preferred) && same(s.max, def.max))) sizes[q] = s;
				}
			await patch(`/quality-profiles/${d.id}`, { name: d.name, ladder, cutoff, upgrade_allowed: d.upgrades, sizes }, d.etag);
			await load();
			pick(d.id);
		}, 'Quality profile saved.');

	const newProfile = () =>
		act('new', async () => {
			const from = profiles.find((p) => p.id === editing?.id)!;
			const { id, etag, created_at, updated_at, default_sizes, ...spec } = from as Profile & Record<string, unknown>;
			void id, etag, created_at, updated_at, default_sizes;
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
				<label class="field"><span>Name</span><input bind:value={editing.name} /></label>
				<div class="tiers" role="table" aria-label="Qualities">
					<div class="tier head" role="row">
						<span role="columnheader">Allowed</span><span role="columnheader">Quality</span><span role="columnheader" title="Once a copy is this good, no more upgrades">Good enough at</span><span role="columnheader">Sizes, {UNIT} for {per}</span>
					</div>
					{#each catalog as t (t.name)}
						<div class="tier" class:off={!editing.on.has(t.name)} role="row">
							<span class="allow" role="cell"><input type="checkbox" checked={editing.on.has(t.name)} aria-label="Allow {t.name}" onchange={(e) => { const on = new Set(editing!.on); if (e.currentTarget.checked) on.add(t.name); else on.delete(t.name); editing!.on = on; }} /></span>
							<span class="qname" role="cell">{t.name}</span>
							<span class="enough" role="cell"><label><input type="radio" name="cutoff" checked={editing.cutoff === t.name} disabled={!editing.on.has(t.name)} aria-label="Good enough at {t.name}" onchange={() => (editing!.cutoff = t.name)} /><span class="phone-only small">Good enough</span></label></span>
							<div class="sizes" role="cell">
								<SizeSlider value={shown(t.name)} lo={AXIS[0]} hi={AXIS[1]} unit={UNIT} label={t.name} typical={typical(t.qualities[0])} disabled={!editing.on.has(t.name)} onchange={(v) => setSizes(t.name, v)} />
							</div>
						</div>
					{/each}
				</div>
				<p class="muted small">
					Sizes are {UNIT} for {per}, and scale with runtime. <strong>Smallest</strong> and <strong>Largest</strong> (the big handles):
					files outside are refused (far left: no smallest; far right: no limit). <strong>Ideal</strong> (the small dot): between
					equally good releases, the one closest to it wins. The grey band: what releases usually are. Select a handle for ◀ ▶
					steps, or type a size. <strong>Good enough at:</strong> once a copy is this good, Fetchbox stops looking for a better one.
				</p>
				<label class="check"><input type="checkbox" bind:checked={editing.upgrades} /> Upgrade to a better copy when one turns up (up to “Good enough at”)</label>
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
		<div class="tiers" role="table" aria-label="Sizes">
			<div class="tier head plugin" role="row"><span role="columnheader">Format</span><span role="columnheader">Sizes, MB per {pluginItem}</span></div>
			{#each all as q (q)}
				{@const declared = (pluginKind.sizes as Record<string, (number | null)[]> | undefined)?.[q]}
				{@const v = pk.sizes?.[q] ?? (declared ? { min: declared[0] ?? 0, preferred: null, max: declared[1] ?? null } : { min: 0, preferred: null, max: null })}
				<div class="tier plugin" class:off={!on.includes(q)} role="row">
					<span class="qname" role="cell">{q}{#if pk.sizes?.[q]} <button class="small link" onclick={() => { const { [q]: _gone, ...rest } = pk.sizes ?? {}; void _gone; pk.sizes = rest; }}>{declared ? "the plugin's" : 'any size'}</button>{/if}</span>
					<div class="sizes" role="cell">
						<SizeSlider value={v} lo={1} hi={5000} unit="MB" label={q} disabled={!on.includes(q)} onchange={(nv) => (pk.sizes = { ...(pk.sizes ?? {}), [q]: nv })} />
					</div>
				</div>
			{/each}
		</div>
		<p class="muted small">Sizes are MB per {pluginItem} (a pack counts per {pluginItem} it holds): smaller or bigger files are passed over; between equally good releases the one closest to the ideal wins. {pluginKind.sized ? `Unset: what the ${pluginKind.name} plugin says.` : 'Unset: any size.'}</p>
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
		<label class="field"><span>A season pack, when this share of its episodes is monitored</span><input type="number" min="0" max="1" step="0.05" bind:value={search.season_pack_share} /></label>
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
	/* the quality rows: allowed, name, good enough at, the slider; on phones the slider
	   takes the whole width under the rest */
	.tiers {
		display: grid;
		gap: 0;
	}
	.tier {
		display: grid;
		grid-template-columns: 4.5rem 9rem 6.5rem minmax(0, 1fr);
		gap: 0.5rem;
		align-items: center;
		padding: 0.5rem 0;
		border-bottom: 1px solid var(--border);
	}
	.tier:last-child {
		border-bottom: none;
	}
	.tier.plugin {
		grid-template-columns: 9rem minmax(0, 1fr);
	}
	.tier.head {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--muted);
		padding-top: 0;
	}
	.tier.off .qname {
		opacity: 0.55;
	}
	.allow,
	.enough {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}
	.phone-only {
		display: none;
	}
	.link {
		border: 0;
		background: none;
		color: var(--accent);
		padding: 0 0.2rem;
		font-size: 0.8rem;
	}
	@media (max-width: 640px) {
		.tier,
		.tier.plugin {
			grid-template-columns: auto 1fr auto;
			row-gap: 0.3rem;
		}
		.tier.head {
			display: none;
		}
		.tier .sizes {
			grid-column: 1 / -1;
		}
		.tier.plugin .qname {
			grid-column: 1 / -1;
		}
		.phone-only {
			display: inline;
		}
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
