<script lang="ts">
	import { goto } from '$app/navigation';
	import { ApiError, get, post, type S, type Title } from '#lib/api.ts';
	import FolderTest from '#lib/FolderTest.svelte';
	import Cover from '#lib/Cover.svelte';
	import PluginKindAdd from '#lib/PluginKindAdd.svelte';
	import { statusOf } from '#lib/PosterCard.svelte';
	import { loadTitles } from '#lib/libraryIndex.ts';
	import Trending from '#lib/Trending.svelte';
	import { CORE_KINDS, defaultProfileId, kindOf, ownProfiles, type CoreKind } from '#lib/kinds.ts';

	let q = $state('');
	let results = $state<S['TitleSummary'][] | null>(null);
	let profiles = $state<S['ProfileOut'][]>([]);
	let profile = $state('');
	let searchNow = $state(true);
	let kind = $state<CoreKind>('movie');
	// Media kinds running plugins add (a button each, beside Music; none without one)
	let pluginKinds = $state<S['MediaKindOut'][]>([]);
	let plugin = $state<string | null>(null);
	const pluginKind = $derived(pluginKinds.find((k) => k.id === plugin) ?? null);
	$effect(() => {
		get<S['MediaKindOut'][]>('/plugins/kinds')
			.then((k) => (pluginKinds = k))
			.catch(() => (pluginKinds = []));
	});
	let artists = $state<S['ArtistHit'][] | null>(null);
	let artistMode = $state('future');
	let albumKinds = $state<string[]>(['album']);
	let addingArtist = $state<string | null>(null);
	const ARTIST_MODES: [string, string][] = [
		['all', 'All their albums'],
		['future', 'Only new albums'],
		['latest', 'The latest album, and new ones'],
		['none', 'Nothing for now']
	];
	const KINDS: [string, string][] = [
		['album', 'Albums'],
		['ep', 'EPs'],
		['single', 'Singles'],
		['live', 'Live'],
		['compilation', 'Compilations'],
		['other', 'Remixes, soundtracks…']
	];
	let monitorMode = $state('future');
	let availability = $state('released');
	const MODES: [string, string][] = [
		['all', 'All episodes'],
		['future', 'Only new episodes'],
		['missing', 'Episodes without a file, and new ones'],
		['first_season', 'First season'],
		['latest_season', 'Latest season'],
		['none', 'Nothing for now']
	];
	const AVAIL: [string, string][] = [
		['released', 'Once released (digital or disc)'],
		['in_cinemas', 'Once in cinemas'],
		['announced', 'Right away']
	];
	const info = $derived(kindOf(kind));
	const noun = $derived(info.noun);
	let error = $state<ApiError | null>(null);
	let busy = $state(false);
	let adding = $state<number | null>(null);
	// what's in the library already, by "movie:438631" / "series:95396" (TMDB numbers movies
	// and shows separately: the same number can be both)
	let owned = $state(new Map<string, string>());
	// each one's state, for its card (In library, Missing, Downloading, Not monitored)
	let titles = $state(new Map<string, Title>());
	const status = (id: string) => {
		const t = titles.get(id);
		return t ? statusOf(t) : { label: '✓ In library', tone: 'acquired' as const };
	};
	// what Plex (or Jellyfin, Emby) has, by "movie:438631": marked "In Plex", and adding one
	// leaves "Search now" off (nothing downloads that the server already has)
	let server = $state<{ app: string; ids: Set<string> }>({ app: '', ids: new Set() });
	$effect(() => {
		Promise.all(
			(['movie', 'series'] as const).map((k) =>
				get<S['HaveOut']>('/media-servers/have', { kind: k }).then((h) => ({ k, h })).catch(() => null)
			)
		).then((all) => {
			const ids = new Set<string>();
			let app = '';
			for (const got of all) {
				if (!got) continue;
				app ||= got.h.app;
				for (const id of got.h.tmdb_ids) ids.add(`${got.k}:${id}`);
			}
			server = { app, ids };
		});
	});
	const inServer = (k: string, tmdbId: number | null | undefined) => !!tmdbId && server.ids.has(`${k}:${tmdbId}`);
	// the second check, when the media server doesn't say: the folder chosen for it is already
	// in the library folder with video files in it
	const onDisk = $derived.by(() => {
		const p = pending;
		if (!p || p.kind === 'music' || inServer(p.kind, p.r.tmdb_id) || !own) return null;
		return own.choices.find((c) => c.files > 0 && ownPick === `use:${c.name}`) ?? null;
	});
	// What "Add" was clicked on: the dialog asks how before anything is added or downloaded.
	let pending = $state<
		{ kind: 'movie' | 'series'; r: S['TitleSummary'] } | { kind: 'music'; a: S['ArtistHit'] } | null
	>(null);
	let dialog = $state<HTMLDialogElement | null>(null);
	// Library folders from Settings: the dialog's Folder starts at the default for the kind.
	let folders = $state<S['DestinationOut'][]>([]);
	let folder = $state('');
	const foldersFor = (k: string) => folders.filter((d) => d.media_kind === k);
	const defaultFolder = (k: string) => foldersFor(k).find((d) => d.is_default) ?? foldersFor(k)[0];
	// only sent when changed: left as is, the title follows Settings
	const folderChoice = (k: string) => {
		const f = folder.trim();
		return f && f !== defaultFolder(k)?.path ? { folder: f } : {};
	};
	$effect(() => {
		if (pending && dialog && !dialog.open) dialog.showModal();
	});
	// A few scenes from the movie or show (TMDB backdrops), to tell it apart from others
	// with the same name. Shown when TMDB has some; the dialog never waits for them.
	let shots = $state<string[]>([]);
	$effect(() => {
		const p = pending;
		shots = [];
		if (!p || p.kind === 'music') return;
		const path = p.kind === 'movie' ? `/discovery/movies/${p.r.tmdb_id}` : `/discovery/series/${p.r.tmdb_id}`;
		get<S['MovieDetail'] | S['SeriesDetail']>(path)
			.then((d) => {
				if (pending === p) shots = (d.backdrop_urls ?? []).slice(0, 4);
			})
			.catch(() => {});
	});
	// A scene opened large over everything (the Add dialog stays as it is behind it):
	// ‹ › and the arrow keys step through the scenes; a click outside it or Esc closes it.
	let viewing = $state<number | null>(null);
	let viewer = $state<HTMLDialogElement | null>(null);
	$effect(() => {
		if (viewing !== null && viewer && !viewer.open) viewer.showModal();
	});
	$effect(() => {
		if (!pending) viewing = null; // the Add dialog closed: so does the scene
	});
	const step = (by: number) => {
		if (viewing !== null && shots.length) viewing = (viewing + by + shots.length) % shots.length;
	};
	// A search result is one big button: a click, Enter or Space opens the Add dialog
	// (not while an add is running). One already in the library links to its page instead.
	const pickIf = (ok: boolean, open: () => void) => {
		if (ok) open();
	};
	const pickKey = (e: KeyboardEvent, ok: boolean, open: () => void) => {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			pickIf(ok, open);
		}
	};
	const viewerKey = (e: KeyboardEvent) => {
		if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
			e.preventDefault();
			step(e.key === 'ArrowLeft' ? -1 : 1);
		}
	};
	// The title's own folder in the library folder: one already there (its id or title in
	// the name) is offered first, so new files join it; else the naming's new folder.
	let own = $state<S['FolderChoicesOut'] | null>(null);
	let ownPick = $state('new'); // 'new' | 'other' | 'use:<name>'
	let ownOther = $state('');
	$effect(() => {
		const p = pending;
		const f = folder.trim();
		if (!p) return;
		const lib = f && f !== defaultFolder(p.kind)?.path ? { folder: f } : {};
		const who =
			p.kind === 'music'
				? { kind: 'music', name: p.a.name }
				: { kind: p.kind, name: p.r.name, year: p.r.year, tmdb_id: p.r.tmdb_id };
		const t = setTimeout(async () => {
			try {
				const r = await get<S['FolderChoicesOut']>('/library/folder-choices', { ...who, ...lib });
				if (pending !== p) return;
				own = r;
				ownPick = r.choices.length ? `use:${r.choices[0].name}` : 'new';
				// the second check (the media server didn't say it has it): its folder is already
				// there with files in it: not searched for now either
				if (p.kind !== 'music' && !inServer(p.kind, p.r.tmdb_id) && r.choices.some((c) => c.files > 0)) searchNow = false;
			} catch {
				if (pending === p) own = null;
			}
		}, 300);
		return () => clearTimeout(t);
	});
	const ownChoice = () =>
		ownPick.startsWith('use:')
			? { title_folder: ownPick.slice(4) }
			: ownPick === 'other' && ownOther.trim()
				? { title_folder: ownOther.trim() }
				: {};
	const found = (k: string, c: S['FolderChoiceOut']) => {
		const n = (x: number, one: string) => `${x} ${one}${x === 1 ? '' : 's'}`;
		if (k === 'series') return c.seasons ? `${n(c.seasons, 'season')}, ${n(c.files, 'episode')}` : n(c.files, 'episode');
		return n(c.files, k === 'music' ? 'track' : 'video file');
	};

	// Settings > Download rules: what a new title of each type gets (changeable per title)
	type KindRules = { default_profile_id: string | null; series_mode: string; minimum_availability: string; album_kinds: string[]; search_on_add: boolean };
	let rules = $state<Record<string, KindRules> | null>(null);
	let tmdbKey = $state(true); // a TMDB key set (else TVmaze and Wikidata are searched)
	$effect(() => {
		get<S['ConfigOut']>('/system/config')
			.then((c) => {
				rules = c.config.rules as Record<string, KindRules>;
				tmdbKey = !!(c.config.tmdb as { api_key?: string | null } | undefined)?.api_key;
			})
			.catch(() => {});
	});

	function ask(p: NonNullable<typeof pending>) {
		error = null;
		// each time: the Download rules' defaults for its type, unless you change them here
		const r = rules?.[p.kind];
		monitorMode = r?.series_mode ?? 'all';
		artistMode = 'future';
		availability = r?.minimum_availability ?? 'released';
		albumKinds = r?.album_kinds ? [...r.album_kinds] : ['album'];
		searchNow = r?.search_on_add ?? p.kind !== 'music';
		if (p.kind !== 'music' && inServer(p.kind, p.r.tmdb_id)) searchNow = false; // in Plex already
		profile = defaultProfileId(p.kind, profiles, rules);
		folder = defaultFolder(p.kind)?.path ?? '';
		own = null;
		ownPick = 'new';
		ownOther = '';
		pending = p;
		// fresh, in case Settings changed since the page opened
		get<S['DestinationOut'][]>('/destinations').then((d) => {
			const before = defaultFolder(p.kind)?.path ?? '';
			folders = d;
			if (pending === p && folder === before) folder = defaultFolder(p.kind)?.path ?? '';
		});
	}

	function close() {
		dialog?.close();
		pending = null;
	}
	// Esc is Cancel: the same close (and, like Cancel, not while an add is running)
	function cancelKey(e: Event) {
		e.preventDefault();
		if (adding === null && addingArtist === null) close();
	}
	// Closing gives the focus back to the result box that opened the dialog, which then
	// shows as highlighted (after a key, the browser shows focus): let it go
	function closed() {
		pending = null;
		setTimeout(() => {
			const el = document.activeElement;
			if (el instanceof HTMLElement && el.classList.contains('pick')) el.blur();
		}, 0);
	}

	async function confirmAdd(e: SubmitEvent) {
		e.preventDefault();
		const p = pending;
		if (!p) return;
		if (p.kind === 'music') await addArtist(p.a);
		else await add(p.r);
		if (!error) close();
	}

	$effect(() => {
		const { profileMedia: media } = info;
		const key = kind;
		get<S['ProfileOut'][]>('/quality-profiles', { media }).then((p) => {
			profiles = ownProfiles(key, p); // best first; the type's own
			profile = defaultProfileId(key, p, rules);
		});
	});
	$effect(() => {
		get<S['DestinationOut'][]>('/destinations').then((d) => (folders = d));
	});
	$effect(() => {
		// every title (all its pages), by id and by "movie:438631"
		loadTitles()
			.then((byId) => {
				const all = new Map<string, string>();
				for (const t of byId.values()) if (t.tmdb_id) all.set(`${t.kind}:${t.tmdb_id}`, t.id);
				owned = all;
				titles = byId;
			})
			.catch(() => {});
	});

	// Movies and TV search as you type (TMDB is quick, and the server caches); music only on
	// Enter, since MusicBrainz allows one request a second. Only the latest search shows.
	const LIVE_MIN = 2;
	const LIVE_PAUSE = 250; // ms after the last key
	let seq = 0;
	let searched = $state(''); // the query the results on screen are for
	let liveTimer: ReturnType<typeof setTimeout> | undefined;

	async function run(query: string, k: typeof kind) {
		const mine = ++seq;
		busy = true;
		error = null;
		try {
			if (k === 'music') {
				const a = await get<S['ArtistHit'][]>('/music/search', { q: query });
				if (mine === seq) artists = a;
			} else {
				const r = await get<S['TitleSummary'][]>('/discovery/search', { q: query, kind: k });
				if (mine === seq) results = r;
			}
			if (mine === seq) searched = query;
		} catch (err) {
			if (mine !== seq) return;
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
			results = null;
		} finally {
			if (mine === seq) busy = false;
		}
	}

	// the box emptied: back to Trending (a search still on its way is dropped)
	$effect(() => {
		if (q.trim()) return;
		seq++;
		results = null;
		artists = null;
		searched = '';
		busy = false;
		error = null;
	});

	$effect(() => {
		const query = q.trim();
		const k = kind;
		clearTimeout(liveTimer);
		if (k === 'music' || query.length < LIVE_MIN) return;
		liveTimer = setTimeout(() => {
			if (query !== searched || results === null) run(query, k);
		}, LIVE_PAUSE);
		return () => clearTimeout(liveTimer);
	});

	function search(e: SubmitEvent) {
		e.preventDefault();
		clearTimeout(liveTimer); // Enter doesn't wait for the pause
		const query = q.trim();
		if (!query) return;
		if (kind !== 'music' && query === searched && results !== null && !busy) return;
		run(query, kind);
	}

	async function addArtist(a: S['ArtistHit']) {
		addingArtist = a.mbid;
		error = null;
		try {
			const t = await post<Title>('/music/artists', {
				mbid: a.mbid,
				profile_id: profile,
				monitor_mode: artistMode,
				album_kinds: albumKinds,
				search: searchNow,
				...folderChoice('music'),
				...ownChoice()
			});
			await goto(`/title/${t.id}`);
		} catch (err) {
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
		} finally {
			addingArtist = null;
		}
	}

	async function add(r: S['TitleSummary']) {
		adding = r.tmdb_id;
		error = null;
		try {
			const t = await post<Title>('/titles', {
				kind,
				tmdb_id: r.tmdb_id,
				profile_id: profile,
				search: searchNow,
				// in Plex already and not searched now: never searched for by itself either
				hold: !searchNow && (inServer(kind, r.tmdb_id) || !!onDisk),
				...folderChoice(kind),
				...ownChoice(),
				...(kind === 'series' ? { monitor_mode: monitorMode } : { minimum_availability: availability })
			});
			// in Plex already: count the file in its folder now (if it's in one of Fetchbox's
			// library folders), rather than at the next library check
			if (inServer(kind, r.tmdb_id) || onDisk) await post(`/titles/${t.id}/rescan`, {}).catch(() => {});
			await goto(`/title/${t.id}`);
		} catch (err) {
			error = err instanceof ApiError ? err : new ApiError(0, String(err));
		} finally {
			adding = null;
		}
	}
</script>

<main>
	<h1>{pluginKind ? `Add to ${pluginKind.name}` : `Add a ${noun}`}</h1>
	<div class="tabs" role="tablist">
		{#each CORE_KINDS as { key: k, tab: label } (k)}
			<button
				role="tab"
				aria-selected={!pluginKind && kind === k}
				class:active={!pluginKind && kind === k}
				onclick={() => {
					plugin = null;
					kind = k;
					results = null;
					artists = null;
					searched = '';
					seq++; // a search still on its way is for the other kind
					busy = false;
				}}>{label}</button
			>
		{/each}
		{#each pluginKinds as pk (pk.id)}
			<button role="tab" aria-selected={plugin === pk.id} class:active={plugin === pk.id} onclick={() => (plugin = pk.id)}>{pk.name}</button>
		{/each}
	</div>
	{#if pluginKind}
		<PluginKindAdd kind={pluginKind} />
	{:else}
	<form class="card stack" onsubmit={search}>
		<div class="row">
			<input
				class="grow"
				placeholder={info.placeholder}
				bind:value={q}
				aria-label="Search"
			/>
			<button class="primary" disabled={!q.trim()}>{busy ? 'Searching…' : 'Search'}</button>
		</div>
		{#if kind === 'music'}
			<p class="muted small hint">Artists, albums and track lists come from MusicBrainz.</p>
		{:else if !tmdbKey && (kind === 'movie' || kind === 'series')}
			<p class="muted small hint">
				{kind === 'series' ? 'Shows come from TVmaze' : 'Movies come from Wikidata and Wikipedia'}, no key needed. Not finding it, or want
				a poster for every movie? <a href="/settings/sources#tmdb">Add a TMDB key</a> (optional).
			</p>
		{/if}
	</form>

	{#if error}
		<div class="notice error">
			{error.message}
			{#if error.slug === 'metadata-not-configured'}
				— get a free key at
				<a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer"
					>themoviedb.org/settings/api</a
				>, then <a href="/settings/sources#tmdb">paste it in Settings</a>.
			{/if}
		</div>
	{/if}

	{#if artists !== null}
		{#if artists.length === 0}
			<p class="empty">No artists found for “{searched}”.</p>
		{:else}
			<div class="results">
				{#each artists as a (a.mbid)}
					{@const open = () => ask({ kind: 'music', a })}
					<div class="hit">
					<svelte:element
						this={a.in_library ? 'a' : 'div'}
						href={a.in_library ? `/title/${a.in_library}` : undefined}
						role={a.in_library ? undefined : 'button'}
						tabindex="0"
						class="card result pick"
						class:busy={!a.in_library && (addingArtist !== null || !profile)}
						class:chosen={pending?.kind === 'music' && pending.a.mbid === a.mbid}
						aria-label={a.in_library ? `${a.name}: ${status(a.in_library).label.replace('✓ ', '')}` : `Add ${a.name}`}
						onclick={a.in_library ? undefined : () => pickIf(addingArtist === null && !!profile, open)}
						onkeydown={a.in_library ? undefined : (e: KeyboardEvent) => pickKey(e, addingArtist === null && !!profile, open)}
					>
						<div class="avatar" aria-hidden="true">{a.name.slice(0, 1)}</div>
						<div class="body">
							<div class="spread">
								<strong>{a.name}</strong>
								{#if a.in_library}{@const st = status(a.in_library)}<span class="owned small {st.tone}">{st.label}</span>{/if}
							</div>
							<div class="muted small">
								{[a.type, a.country, a.begin_year ? `since ${a.begin_year}` : null]
									.filter(Boolean)
									.join(' · ')}
							</div>
							{#if a.disambiguation}<p class="muted small overview">{a.disambiguation}</p>{/if}
						</div>
					</svelte:element>
					<a class="away small" href="https://musicbrainz.org/artist/{a.mbid}" target="_blank" rel="noreferrer" title="{a.name} on MusicBrainz">MusicBrainz ↗</a>
					</div>
				{/each}
			</div>
		{/if}
	{/if}

	{#if results === null && artists === null}
		<!-- before a search: what's popular, what's downloaded most; a card opens the same dialog -->
		<Trending
			{kind}
			plural={info.plural}
			statusOf={(id) => status(id)}
			serverApp={server.app}
			inServer={(id) => inServer(kind, id)}
			onpick={(i) => {
				if (i.artist) ask({ kind: 'music', a: i.artist });
				else if (i.summary) ask({ kind: kind as 'movie' | 'series', r: i.summary });
			}}
			onsearch={(text) => {
				q = text;
				run(text, kind);
			}}
		/>
	{/if}

	{#if results !== null}
		{#if results.length === 0}
			<p class="empty">No {info.plural} found for “{searched}”.</p>
		{:else}
			<div class="results">
				{#each results as r (r.tmdb_id)}
					{@const mine = owned.get(`${r.kind}:${r.tmdb_id}`)}
					{@const open = () => ask({ kind: kind as 'movie' | 'series', r })}
					<div class="hit">
					<svelte:element
						this={mine ? 'a' : 'div'}
						href={mine ? `/title/${mine}` : undefined}
						role={mine ? undefined : 'button'}
						tabindex="0"
						class="card result pick"
						class:busy={!mine && (adding !== null || !profile)}
						class:chosen={pending !== null && pending.kind !== 'music' && pending.r.tmdb_id === r.tmdb_id}
						aria-label={mine ? `${r.name}: ${status(mine).label.replace('✓ ', '')}` : `Add ${r.name}${r.year ? ` (${r.year})` : ''}`}
						onclick={mine ? undefined : () => pickIf(adding === null && !!profile, open)}
						onkeydown={mine ? undefined : (e: KeyboardEvent) => pickKey(e, adding === null && !!profile, open)}
					>
						<Cover src={r.poster_url} name={r.name} width="72px" radius="6px" />
						<div class="body">
							<div class="spread">
								<strong>{r.name} {r.year ? `(${r.year})` : ''}{#if r.rating}<span class="star" title="Viewers' rating">★ {r.rating.toFixed(1)}</span>{/if}</strong>
								{#if mine}{@const st = status(mine)}<span class="owned small {st.tone}">{st.label}</span>{:else if inServer(r.kind, r.tmdb_id)}<span class="inplex small">In {server.app}</span>{/if}
							</div>
							{#if r.original_name && r.original_name !== r.name}
								<div class="muted small">{r.original_name}</div>
							{/if}
							<p class="muted small overview">{r.overview}</p>
						</div>
					</svelte:element>
					<!-- its TMDB page (which links on to IMDb), to read about it first -->
					<a class="away small" href="https://www.themoviedb.org/{r.kind === 'movie' ? 'movie' : 'tv'}/{r.tmdb_id}" target="_blank" rel="noreferrer" title="{r.name} on TMDB">TMDB ↗</a>
					</div>
				{/each}
			</div>
		{/if}
	{/if}
	<dialog bind:this={dialog} onclose={closed} oncancel={cancelKey} aria-labelledby="add-title">
		{#if pending}
			{@const isMusic = pending.kind === 'music'}
			{@const name = pending.kind === 'music' ? pending.a.name : `${pending.r.name}${pending.r.year ? ` (${pending.r.year})` : ''}`}
			<form method="dialog" class="stack" onsubmit={confirmAdd}>
				<div class="head">
					{#if pending.kind !== 'music'}
						<Cover src={pending.r.poster_url} name={pending.r.name} width="56px" radius="6px" eager />
					{/if}
					<div>
						<h2 id="add-title">Add {name}</h2>
						<p class="muted small">
							{kindOf(pending.kind).label} · nothing is
							added or downloaded until you confirm
						</p>
						<!-- to be sure it's the right one before anything downloads -->
						{#if pending.kind === 'music'}
							<a class="small verify" href="https://musicbrainz.org/artist/{pending.a.mbid}" target="_blank" rel="noreferrer">Check it on MusicBrainz ↗</a>
						{:else}
							<a class="small verify" href="https://www.themoviedb.org/{pending.kind === 'movie' ? 'movie' : 'tv'}/{pending.r.tmdb_id}" target="_blank" rel="noreferrer">Check it on TMDB ↗</a>
							{#if inServer(pending.kind, pending.r.tmdb_id)}
								<p class="notice small inserver">
									Already in {server.app}: it's added to Fetchbox but not searched for, now or later, until you press Search on its page (or tick "Search for it right away"){pending.kind === 'series' ? '. New episodes still come as they air' : ''}.
								</p>
							{:else if onDisk}
								<p class="notice small inserver">
									Already in your library folder: <strong>{onDisk.name}</strong> ({onDisk.files} file{onDisk.files === 1 ? '' : 's'}{onDisk.seasons ? `, ${onDisk.seasons} season${onDisk.seasons === 1 ? '' : 's'}` : ''}). Fetchbox counts what's there once it's added, and doesn't search for it until you press Search (or tick "Search for it right away"){pending.kind === 'series' ? '. New episodes still come as they air' : ''}.
								</p>
							{/if}
						{/if}
					</div>
				</div>
				<!-- what it's about: to be sure it's the right one (search results and Trending) -->
				{#if pending.kind !== 'music' && pending.r.overview}
					<p class="small about">{pending.r.overview}</p>
				{/if}
				{#if shots.length}
					<div class="shots">
						{#each shots as url, i (url)}
							<button type="button" class="shot" onclick={() => (viewing = i)} aria-label="Show scene {i + 1} of {shots.length} larger">
								<img src={url} alt="" loading="lazy" />
							</button>
						{/each}
					</div>
				{/if}

				<details class="change">
				<summary>
					{profiles.find((x) => x.id === profile)?.name ?? ''}
					{#if pending.kind === 'series'}· {MODES.find(([v]) => v === monitorMode)?.[1] ?? monitorMode}{:else if pending.kind !== 'music'}· {AVAIL.find(([v]) => v === availability)?.[1] ?? availability}{/if}
					<span class="muted small">(from <a href="/settings/rules">Download rules</a>) · Change for this title</span>
				</summary>
				<label class="field">
					Quality
					<select bind:value={profile} required>
						{#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
					</select>
				</label>

				{#if pending.kind === 'series'}
					<label class="field">
						Download
						<select bind:value={monitorMode}>
							{#each MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
				{:else if pending.kind === 'music'}
					<label class="field">
						Download
						<select bind:value={artistMode}>
							{#each ARTIST_MODES as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
					<fieldset class="kinds">
						<legend class="small">Which kinds</legend>
						{#each KINDS as [v, l] (v)}
							<label class="inline check small"><input type="checkbox" value={v} bind:group={albumKinds} /> {l}</label>
						{/each}
					</fieldset>
				{:else}
					<label class="field">
						Start searching
						<select bind:value={availability}>
							{#each AVAIL as [v, l] (v)}<option value={v}>{l}</option>{/each}
						</select>
					</label>
				{/if}
				</details>

				<label class="field">
					Library folder
					<input bind:value={folder} list="folder-choices" spellcheck="false" autocomplete="off" />
					<datalist id="folder-choices">
						{#each foldersFor(pending.kind) as d (d.id)}<option value={d.path}>{d.name}</option>{/each}
					</datalist>
					<span class="muted small">
						{#if !folder.trim() || folder.trim() === defaultFolder(pending.kind)?.path}
							The {defaultFolder(pending.kind)?.name ?? ''} folder from Settings (it follows any change there).
						{:else if foldersFor(pending.kind).some((d) => d.path === folder.trim())}
							One of your library folders.
						{:else}
							A new folder: it's created, and added to Settings → Library with the same naming.
						{/if}
					</span>
				</label>
				<FolderTest path={folder.trim() || (defaultFolder(pending.kind)?.path ?? '')} />

				{#if own && own.suggested !== null}
					<fieldset class="own">
						<legend>{kindOf(pending.kind).folder}</legend>
						{#if own.own}
							{@const it = own.own}
							<div class="notice warn stack">
								<span><strong>{it.name}</strong> looks like the {kindOf(pending.kind).possessive} own folder ({found(pending.kind, it)}), not a library folder.</span>
								<button type="button" onclick={() => (folder = it.library_folder)}>Use {it.library_folder} as the library folder</button>
							</div>
						{/if}
						{#each own.choices as ch (ch.name)}
							<label class="check">
								<input type="radio" name="own" value="use:{ch.name}" bind:group={ownPick} />
								<span>Use existing: <strong>{ch.name}</strong> <span class="muted small">found, {found(pending.kind, ch)}</span></span>
							</label>
						{/each}
						<label class="check">
							<input type="radio" name="own" value="new" bind:group={ownPick} />
							<span>{own.choices.length ? 'New folder: ' : ''}<strong>{own.suggested}</strong> <span class="muted small">(created when the first file arrives)</span></span>
						</label>
						<label class="check">
							<input type="radio" name="own" value="other" bind:group={ownPick} />
							<span class="grow-row">Other:
								<input class="grow" bind:value={ownOther} onfocus={() => (ownPick = 'other')} placeholder="a folder name in there" spellcheck="false" aria-label="Other folder name" /></span>
						</label>
						<span class="muted small">New files go into this folder, whatever the naming says.</span>
					</fieldset>
				{/if}

				{#if !(pending.kind !== 'movie' && (isMusic ? artistMode : monitorMode) === 'none')}
					<label class="inline check">
						<input type="checkbox" bind:checked={searchNow} /> Search for it right away
					</label>
				{/if}
				<p class="muted small hint">
					{#if pending.kind === 'series' && monitorMode === 'future'}
						Episodes that have already aired aren't downloaded; new ones are, as they air.
					{:else if pending.kind === 'music' && artistMode === 'future'}
						Albums already out aren't downloaded; new ones are, when they're released.
					{:else if pending.kind === 'movie'}
						“Any” quality also accepts releases that don't name theirs, such as public-domain films from Internet
						Archive.
					{:else}
						You can change this later on its page.
					{/if}
				</p>

				{#if error}<p class="notice error">{error.message}</p>{/if}
				<div class="row end">
					<button type="button" onclick={close} disabled={adding !== null || addingArtist !== null}>Cancel</button>
					<button
						class="primary"
						disabled={adding !== null || addingArtist !== null || !profile || (isMusic && albumKinds.length === 0)}
					>
						{#if adding !== null || addingArtist !== null}
							{isMusic ? 'Adding… (asking MusicBrainz)' : 'Adding…'}
						{:else}
							Add
						{/if}
					</button>
				</div>
			</form>
		{/if}
	</dialog>
	<dialog class="viewer" bind:this={viewer} onclose={() => (viewing = null)} onkeydown={viewerKey} aria-label="Scene">
		{#if viewing !== null && shots[viewing]}
			<!-- a click anywhere but the picture or the arrows closes it (keys: Esc, ← →) -->
			<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
			<div class="stage" onclick={(e) => { if (e.target === e.currentTarget) viewer?.close(); }}>
				{#if shots.length > 1}
					<button type="button" class="nav prev" onclick={() => step(-1)} aria-label="Previous scene">‹</button>
				{/if}
				<img src={shots[viewing]} alt="Scene {viewing + 1} of {shots.length}" />
				{#if shots.length > 1}
					<button type="button" class="nav next" onclick={() => step(1)} aria-label="Next scene">›</button>
				{/if}
			</div>
		{/if}
	</dialog>
	{/if}
</main>

<style>
	.shots {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 0.4rem;
	}
	.shot {
		padding: 0;
		border: 0;
		background: none;
		cursor: zoom-in;
		border-radius: 6px;
		overflow: hidden;
		display: block;
	}
	.shot:hover img,
	.shot:focus-visible img {
		filter: brightness(1.12);
	}
	.shots img {
		display: block;
		width: 100%;
		aspect-ratio: 16 / 9;
		object-fit: cover;
		border-radius: 6px;
		background: var(--surface-2, rgb(128 128 128 / 0.15));
	}
	@media (max-width: 560px) {
		.shots {
			grid-template-columns: repeat(2, 1fr);
		}
	}
	/* The scene viewer: the whole screen, the picture as large as fits, greyed around it */
	dialog.viewer {
		width: 100vw;
		height: 100dvh;
		max-width: none;
		max-height: none;
		margin: 0;
		padding: 0;
		border: 0;
		border-radius: 0;
		background: transparent;
		overflow: hidden;
	}
	dialog.viewer::backdrop {
		background: rgb(0 0 0 / 0.78);
	}
	.stage {
		width: 100%;
		height: 100%;
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.75rem;
		padding: 1.5rem;
		box-sizing: border-box;
	}
	.stage img {
		/* its own size: not the search results' poster size (the img rule below: 72px, 2:3) */
		width: auto;
		height: auto;
		aspect-ratio: auto;
		flex: 0 1 auto;
		background: none;
		max-width: min(100%, 1280px);
		max-height: 100%;
		min-width: 0;
		object-fit: contain;
		border-radius: 8px;
		box-shadow: 0 10px 40px rgb(0 0 0 / 0.5);
	}
	.nav {
		flex: none;
		width: 2.75rem;
		height: 2.75rem;
		border-radius: 50%;
		border: 0;
		background: rgb(255 255 255 / 0.16);
		color: #fff;
		font-size: 1.9rem;
		line-height: 1;
		cursor: pointer;
	}
	.nav:hover,
	.nav:focus-visible {
		background: rgb(255 255 255 / 0.3);
	}
	@media (max-width: 560px) {
		.stage {
			padding: 0.75rem;
			gap: 0.35rem;
		}
		.nav {
			width: 2.25rem;
			height: 2.25rem;
			font-size: 1.5rem;
		}
	}
	.head {
		display: flex;
		gap: 1rem;
		align-items: flex-start;
	}
	.head h2 {
		margin: 0 0 0.25rem;
		font-size: 1.15rem;
	}
	.head p {
		margin: 0;
	}
	.field {
		display: grid;
		gap: 0.3rem;
	}
	.end {
		justify-content: flex-end;
	}
	.grow {
		flex: 1;
		min-width: 12rem;
	}
	.inline {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.check {
		cursor: pointer;
	}
	.hint {
		margin: 0;
	}
	.own {
		display: grid;
		gap: 0.4rem;
		border: 0;
		padding: 0;
		margin: 0;
		min-width: 0; /* a fieldset is as wide as its content otherwise */
	}
	.own .notice button {
		white-space: normal;
		overflow-wrap: anywhere;
		text-align: left;
	}
	.own legend {
		padding: 0;
		margin-bottom: 0.3rem;
	}
	.own strong {
		overflow-wrap: anywhere;
	}
	.grow-row .grow {
		min-width: 0;
	}
	.grow-row {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex: 1;
		min-width: 0;
	}
	.results {
		display: grid;
		gap: 0.75rem;
		margin-top: 1rem;
	}
	.result {
		display: flex;
		gap: 1rem;
		padding: 0.75rem;
		padding-bottom: 1.9rem; /* room for its link, in the corner */
		height: 100%;
		box-sizing: border-box;
	}
	/* a result and its link elsewhere (beside it: a link can't be inside the result's) */
	.inplex {
		margin-left: 0.4rem;
		color: var(--accent);
		white-space: nowrap;
	}
	.inserver {
		margin: 0.4rem 0 0;
	}
	.about {
		margin: 0;
		max-height: 7.5em;
		overflow-y: auto;
		line-height: 1.5;
	}
	.verify {
		display: inline-block;
		margin-top: 0.2rem;
	}
	.star {
		margin-left: 0.5rem;
		font-weight: 400;
		color: var(--muted);
		white-space: nowrap;
	}
	.hit {
		position: relative;
		min-width: 0;
	}
	.hit .away {
		position: absolute;
		right: 0.75rem;
		bottom: 0.55rem;
		color: var(--muted);
		text-decoration: none;
	}
	.hit .away:hover,
	.hit .away:focus-visible {
		color: var(--accent);
		text-decoration: underline;
	}
	/* Each result is the way in: the whole box opens the Add dialog (or, in the library,
	   its page). Highlighted in the theme's own accent. */
	.pick {
		color: inherit;
		text-decoration: none;
		cursor: pointer;
		transition:
			border-color 0.12s,
			background-color 0.12s,
			box-shadow 0.12s;
	}
	.pick:hover,
	.pick:focus-visible {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 9%, var(--surface));
		box-shadow: 0 0 0 1px var(--accent);
	}
	.pick:focus-visible {
		outline: none;
	}
	.pick.busy {
		cursor: progress;
	}
	.pick.busy:hover {
		border-color: var(--border);
		background: var(--surface);
		box-shadow: var(--shadow);
	}
	/* the one being added stays highlighted behind its Add dialog (until it closes) */
	.pick.chosen,
	.pick.chosen:hover {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 9%, var(--surface));
		box-shadow: 0 0 0 1px var(--accent);
	}
	.owned {
		flex: none;
		padding: 0.15rem 0.55rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--muted);
		white-space: nowrap;
	}
	/* as the Library poster's chip: in the library, missing, downloading */
	.owned.acquired {
		color: var(--ok);
		border-color: currentColor;
	}
	.owned.missing {
		color: var(--warn);
		border-color: currentColor;
	}
	.owned.downloading,
	.owned.upcoming {
		color: var(--accent);
		border-color: currentColor;
	}
	/* (screenshots: see .shots and .stage) */
	img {
		width: 72px;
		aspect-ratio: 2 / 3;
		object-fit: cover;
		border-radius: 6px;
		background: var(--surface-2);
		flex: none;
	}
	.body {
		flex: 1;
		min-width: 0;
	}
	.avatar {
		width: 56px;
		height: 56px;
		border-radius: 50%;
		background: var(--surface-2);
		display: grid;
		place-items: center;
		font-size: 1.4rem;
		font-weight: 600;
		flex: none;
	}
	.kinds {
		border: none;
		padding: 0;
		margin: 0;
		gap: 0.75rem;
	}
	.kinds legend {
		margin-right: 0.5rem;
	}
	.overview {
		margin: 0.35rem 0 0;
		display: -webkit-box;
		-webkit-line-clamp: 3;
		line-clamp: 3;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	.change summary {
		cursor: pointer;
		margin-bottom: 0.5rem;
	}
	.change[open] {
		display: grid;
		gap: 0.75rem;
	}
</style>
