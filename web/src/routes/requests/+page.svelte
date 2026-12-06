<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	import { tx } from '#lib/i18n/index.svelte.ts';
	// Requests. An admin: everyone's, what's waiting first, grouped (by person, status,
	// title, kind or date); approve (as asked or with changes), decline with a reason, and
	// say how long what's here is kept. A requester: My requests, only their own.
	import { ago, ApiError, get, post, type S } from '#lib/api.ts';
	import Cover from '#lib/Cover.svelte';
	import { ask as confirm, askText } from '#lib/dialogs.svelte.ts';
	import { session } from '#lib/session.svelte.ts';
	import { isAdmin } from '#lib/signIn.ts';

	type R = S['RequestOut'];
	const admin = $derived(isAdmin(session.me));
	let rows = $state<R[] | null>(null);
	let error = $state('');
	let busy = $state<string | null>(null);
	let profiles = $state(new Map<string, string>());

	async function load() {
		try {
			rows = await get<R[]>(admin ? '/requests' : '/requests/mine');
			error = '';
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		void admin;
		load();
		const t = setInterval(load, 30_000);
		return () => clearInterval(t);
	});
	$effect(() => {
		const from = admin
			? get<S['ProfileOut'][]>('/quality-profiles').then((ps) => ps.map((p) => [p.id, p.name] as [string, string]))
			: get<S['DiscoverOptions']>('/requests/options').then((o) => o.profiles.map((p) => [p.id, p.name] as [string, string]));
		from.then((pairs) => (profiles = new Map(pairs))).catch(() => {});
	});

	// ---- grouping and filtering (admins) --------------------------------------------------
	type Group = 'person' | 'status' | 'title' | 'kind' | 'date';
	const GROUPS: [Group, string][] = $derived([
		['person', tx.group_person],
		['status', tx.status],
		['title', tx.group_title],
		['kind', tx.kind],
		['date', tx.group_date]
	]);
	const GROUP_KEY = 'fetchbox-requests-group';
	let group = $state<Group>(saved());
	let waitingOnly = $state(false);
	let showEnded = $state(false);
	function saved(): Group {
		try {
			const g = localStorage.getItem(GROUP_KEY);
			return ['person', 'status', 'title', 'kind', 'date'].includes(g ?? '') ? (g as Group) : 'person';
		} catch {
			return 'person';
		}
	}
	$effect(() => {
		try {
			localStorage.setItem(GROUP_KEY, group);
		} catch {
			/* this page only */
		}
	});
	const ENDED = ['declined', 'cancelled', 'removed', 'done'];
	const STATUS_ORDER = $derived([tx.rq_waiting_for_you, tx.rq_leaving_soon, tx.on_its_way, tx.tone_in_library, tx.rq_declined, tx.rq_ended]);
	const KIND_NAME: Record<string, string> = $derived({ movie: tx.movies, series: tx.kind_shows, music: tx.tab_music });
	const soon = (r: R) => !!r.expires_at && new Date(r.expires_at).getTime() - Date.now() < 3 * 86400_000;
	function statusGroup(r: R): string {
		if (r.state === 'pending') return admin ? tx.rq_waiting_for_you : tx.rq_waiting_approval;
		if (r.state === 'approved') return r.available_at ? (soon(r) ? tx.rq_leaving_soon : tx.tone_in_library) : tx.on_its_way;
		if (r.state === 'declined') return tx.rq_declined;
		return tx.rq_ended;
	}
	function dateGroup(iso: string): string {
		const days = (Date.now() - new Date(iso).getTime()) / 86400_000;
		return days < 1 ? tx.today : days < 7 ? tx.date_this_week : days < 31 ? tx.date_this_month : tx.date_earlier;
	}
	const visible = $derived(
		(rows ?? []).filter((r) => (waitingOnly ? r.state === 'pending' : showEnded || !ENDED.includes(r.state) || r.state === 'declined'))
	);
	const groups = $derived.by(() => {
		const by = new Map<string, R[]>();
		const key = (r: R) =>
			!admin
				? statusGroup(r)
				: group === 'person'
					? r.user
					: group === 'status'
						? statusGroup(r)
						: group === 'title'
							? tx.title_year(r.name, r.year)
							: group === 'kind'
								? (KIND_NAME[r.kind] ?? r.kind)
								: dateGroup(r.created_at);
		// waiting first, in every group
		const sorted = [...visible].sort((a, b) => Number(b.state === 'pending') - Number(a.state === 'pending'));
		for (const r of sorted) by.set(key(r), [...(by.get(key(r)) ?? []), r]);
		const out = [...by.entries()];
		const order = !admin || group === 'status' ? STATUS_ORDER.concat([tx.rq_waiting_approval]) : null;
		if (order) out.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
		else if (group === 'date') {
			const when = [tx.today, tx.date_this_week, tx.date_this_month, tx.date_earlier];
			out.sort((a, b) => when.indexOf(a[0]) - when.indexOf(b[0]));
		}
		else out.sort((a, b) => waiting(b[1]) - waiting(a[1]) || a[0].localeCompare(b[0]));
		return out;
	});
	const waiting = (rs: R[]) => rs.filter((r) => r.state === 'pending').length;
	const pendingCount = $derived((rows ?? []).filter((r) => r.state === 'pending').length);

	// ---- what a row says --------------------------------------------------------------------
	const MODE: Record<string, string> = $derived({
		all: tx.import_mode_all,
		future: tx.import_mode_future,
		first_season: tx.first_season,
		latest_season: tx.latest_season_opt,
		missing: tx.missing_episodes,
		none: tx.nothing_yet_mode
	});
	function choices(r: R): string {
		const o = r.options as Record<string, string | undefined>;
		return [
			o.profile_id ? profiles.get(o.profile_id) : null,
			r.kind === 'series' && o.monitor_mode ? MODE[o.monitor_mode] : null,
			r.kind === 'music' && o.artist_mode ? (o.artist_mode === 'all' ? tx.all_albums : o.artist_mode === 'future' ? tx.new_albums : tx.latest_album) : null,
			keepText(r)
		]
			.filter(Boolean)
			.join(' · ');
	}
	function keepText(r: R): string {
		if (r.owned_before) return tx.kept_was_here;
		if (r.keep === 'forever') return tx.kept_for_good;
		if (r.state === 'approved' && r.expires_at) return left(r.expires_at);
		return r.keep === 'days' ? tx.keep_n_days(r.keep_days) : tx.keep_until_watched;
	}
	function left(iso: string): string {
		const ms = new Date(iso).getTime() - Date.now();
		if (ms <= 0) return tx.leaving_now;
		const d = Math.round(ms / 86400_000);
		return d < 1 ? tx.leaving_today : tx.n_days_left(d);
	}
	function badge(r: R): { label: string; tone: string } {
		if (r.state === 'pending') return { label: admin ? tx.rq_waiting_for_you : tx.rq_waiting_approval, tone: 'missing' };
		if (r.state === 'declined') return { label: tx.rq_declined, tone: 'error' };
		if (r.state === 'cancelled') return { label: tx.rq_cancelled, tone: 'muted' };
		if (r.state === 'removed') return { label: tx.rq_removed, tone: 'muted' };
		if (r.state === 'done') return { label: tx.rq_ended_still, tone: 'muted' };
		if (r.available_at && soon(r)) return { label: tx.rq_leaving_soon, tone: 'missing' };
		return r.title ?? { label: tx.rq_approved, tone: 'downloading' };
	}

	// ---- acting -----------------------------------------------------------------------------
	async function act(r: R, path: string, body: object = {}) {
		busy = r.id;
		try {
			// approving: at once; its title is added in the background ("On its way" meanwhile)
			await post(`/requests/${r.id}/${path}`, body, path === 'approve' ? { background: 'true' } : undefined);
			await load();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = null;
		}
	}
	async function decline(r: R) {
		const why = await askText(tx.decline_confirm(r.name, r.user), { ok: tx.decline_word });
		if (why !== null) await act(r, 'decline', { reason: why || null });
	}
	async function remove(r: R) {
		if (admin && !(await confirm(tx.remove_request_confirm(r.name), tx.remove, true))) return;
		if (!admin && !(await confirm(tx.done_with_confirm(r.name), tx.remove_it, true))) return;
		await act(r, admin ? 'keep' : 'done', admin ? { action: 'remove' } : {});
	}
	async function extend(r: R) {
		const days = await askText(tx.keep_more_days(r.name), { ok: tx.extend_word });
		const n = Number(days);
		if (days !== null && n > 0) await act(r, 'keep', { action: 'extend', days: Math.round(n) });
	}

	// approve with changes: the request's choices, editable
	let editing = $state<R | null>(null);
	let dialog = $state<HTMLDialogElement | null>(null);
	let eProfile = $state('');
	let eMode = $state('all');
	let eKeep = $state('watched');
	$effect(() => {
		if (editing && dialog && !dialog.open) dialog.showModal();
	});
	function change(r: R) {
		const o = r.options as Record<string, string | undefined>;
		eProfile = o.profile_id ?? '';
		eMode = o.monitor_mode ?? 'all';
		eKeep = r.keep === 'days' ? `days:${r.keep_days}` : r.keep;
		editing = r;
	}
	async function approveChanged(e: SubmitEvent) {
		e.preventDefault();
		const r = editing;
		if (!r) return;
		dialog?.close();
		const [keep, d] = eKeep.split(':');
		await act(r, 'approve', {
			options: { profile_id: eProfile || null, ...(r.kind === 'series' ? { monitor_mode: eMode } : {}) },
			keep,
			keep_days: d ? Number(d) : null
		});
	}
	const profileList = $derived([...profiles.entries()]);
</script>

<main>
	<div class="head">
		<h1>{admin ? tx.requests_heading : tx.my_requests}</h1>
		{#if admin}
			<div class="controls">
				<label class="small">{tx.group_by}
					<select bind:value={group}>{#each GROUPS as [g, l] (g)}<option value={g}>{l}</option>{/each}</select>
				</label>
				<label class="check small"><input type="checkbox" bind:checked={waitingOnly} /> {tx.waiting_only(pendingCount ? ` (${pendingCount})` : '')}</label>
				<label class="check small"><input type="checkbox" bind:checked={showEnded} /> {tx.show_ended}</label>
			</div>
		{:else}
			<a class="button primary" href="/discover">{tx.request_something}</a>
		{/if}
	</div>
	{#if error}<p class="notice error">{error}</p>{/if}

	{#if rows === null}
		<p class="muted">{tx.loading}</p>
	{:else if visible.length === 0}
		<p class="empty">
			{admin
				? waitingOnly
					? tx.nothing_waiting
					: tx.no_requests_yet
				: tx.nothing_requested_yet}
		</p>
	{:else}
		{#each groups as [name, list] (name)}
			<section>
				<h2>
					{name}
					<span class="muted small">
						{tx.request_3(list.length, list.length === 1 ? '' : 's', admin && waiting(list) ? ` · ${waiting(list)} waiting` : '')}
					</span>
				</h2>
				<ul class="rows">
					{#each list as r (r.id)}
						{@const b = badge(r)}
						<li class="card row-card" class:pending={r.state === 'pending'}>
							{#if admin && r.title_id && r.state === 'approved'}
								<a class="art" href="/title/{r.title_id}" aria-label={tx.open(r.name)}><Cover src={r.poster_url} name={r.name} width="100%" radius="6px" ratio={r.kind === 'music' ? '1' : '2 / 3'} /></a>
							{:else}
								<span class="art"><Cover src={r.poster_url} name={r.name} width="100%" radius="6px" ratio={r.kind === 'music' ? '1' : '2 / 3'} /></span>
							{/if}
							<div class="body">
								<div class="top">
									<div class="title">
										{#if admin && r.title_id && r.state === 'approved'}<a class="name" href="/title/{r.title_id}">{r.name}</a>{:else}<strong class="name">{r.name}</strong>{/if}
										{#if r.year}<span class="muted">{r.year}</span>{/if}
										{#if r.tmdb_id}<a class="away small" href={localUrl(`https://www.themoviedb.org/${r.kind === 'movie' ? 'movie' : 'tv'}/${r.tmdb_id}`)} target="_blank" rel="noreferrer">{tx.tmdb}</a>{/if}
									</div>
									{#if admin || b.label !== name}<span class="status small {b.tone}">{b.label}</span>{/if}
								</div>
								<div class="small muted meta">
									{#if admin && group !== 'person'}<strong class="who">{r.user}</strong> ·{/if}
									{r.source === 'watchlist' ? tx.from_plex_watchlist : tx.requested} {ago(r.created_at)}
									{#if choices(r)} · {choices(r)}{/if}
								</div>
								{#if r.note}<p class="note small">“{r.note}”</p>{/if}
								{#if r.state === 'declined' && r.reason}<p class="small muted">{tx.why(r.reason)}</p>{/if}
								{#if r.keep_asked && r.state === 'approved'}<p class="small asked">{admin ? tx.user_asks_keep(r.user) : tx.asked_to_keep}</p>{/if}
								<div class="actions">
									{#if admin}
										{#if r.state === 'pending'}
											<button class="small primary" disabled={busy === r.id} onclick={() => act(r, 'approve')}>{tx.approve}</button>
											<button class="small" disabled={busy === r.id} onclick={() => change(r)}>{tx.approve_with_changes}</button>
											<button class="small" disabled={busy === r.id} onclick={() => decline(r)}>{tx.decline}</button>
										{:else if r.state === 'approved' && !r.owned_before}
											{#if r.keep !== 'forever'}<button class="small" disabled={busy === r.id} onclick={() => act(r, 'keep', { action: 'forever' })}>{tx.keep_for_good}</button>{/if}
											{#if r.available_at && r.keep !== 'forever'}<button class="small" disabled={busy === r.id} onclick={() => extend(r)}>{tx.extend}</button>{/if}
											<button class="small danger" disabled={busy === r.id} onclick={() => remove(r)}>{tx.remove_now}</button>
										{:else if r.state === 'declined'}
											<button class="small" disabled={busy === r.id} onclick={() => act(r, 'approve')}>{tx.approve_after_all}</button>
										{:else if r.restorable}
											<button class="small" disabled={busy === r.id} onclick={() => act(r, 'restore')} title={tx.put_it_back_from_the_recycle}>{tx.restore}</button>
										{/if}
									{:else}
										{#if r.state === 'pending'}
											<button class="small" disabled={busy === r.id} onclick={() => act(r, 'cancel')}>{tx.cancel_request}</button>
										{:else if r.state === 'approved' && r.available_at && !r.owned_before && r.keep !== 'forever'}
											{#if !r.keep_asked}<button class="small" disabled={busy === r.id} onclick={() => act(r, 'ask-keep')}>{tx.ask_to_keep_it}</button>{/if}
											<button class="small" disabled={busy === r.id} onclick={() => remove(r)}>{tx.i_m_done_with_it}</button>
										{/if}
									{/if}
								</div>
							</div>
						</li>
					{/each}
				</ul>
			</section>
		{/each}
	{/if}
</main>

<dialog bind:this={dialog} onclose={() => (editing = null)} aria-label={tx.approve_with_changes_2}>
	{#if editing}
		<form class="stack" onsubmit={approveChanged}>
			<h2>{tx.approve_with_changes_3(editing.name)}</h2>
			<label>{tx.quality}
				<select bind:value={eProfile}>
					<option value="">{tx.the_default}</option>
					{#each profileList as [id, name] (id)}<option value={id}>{name}</option>{/each}
				</select>
			</label>
			{#if editing.kind === 'series'}
				<label>{tx.episodes}
					<select bind:value={eMode}>{#each Object.entries(MODE).filter(([k]) => k !== 'none') as [v, l] (v)}<option value={v}>{l}</option>{/each}</select>
				</label>
			{/if}
			<label>{tx.keep_it}
				<select bind:value={eKeep}>
					<option value="watched">{tx.until_they_ve_watched_it}</option>
					<option value="days:30">{tx.for_30_days}</option>
					<option value="days:90">{tx.for_90_days}</option>
					<option value="forever">{tx.for_good}</option>
				</select>
			</label>
			<div class="row end">
				<button type="button" onclick={() => dialog?.close()}>{tx.cancel}</button>
				<button class="primary">{tx.approve}</button>
			</div>
		</form>
	{/if}
</dialog>

<style>
	.head {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem 1rem;
		align-items: center;
		justify-content: space-between;
	}
	.head h1 {
		margin: 0;
	}
	.controls {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
		align-items: center;
	}
	.controls label {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}
	.controls select {
		width: auto;
	}
	.check input {
		width: auto;
	}
	section {
		margin-top: 1.5rem;
	}
	h2 {
		font-size: 1.05rem;
		display: flex;
		align-items: baseline;
		gap: 0.6rem;
		flex-wrap: wrap;
	}
	.rows {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.75rem;
	}
	.row-card {
		display: flex;
		gap: 0.9rem;
		align-items: flex-start;
		padding: 0.75rem;
	}
	.row-card.pending {
		border-color: color-mix(in srgb, var(--warn) 55%, var(--border));
	}
	.art {
		flex: none;
		width: 64px;
	}
	.body {
		flex: 1;
		min-width: 0;
		display: grid;
		gap: 0.3rem;
	}
	.top {
		display: flex;
		justify-content: space-between;
		gap: 0.6rem;
		align-items: flex-start;
		flex-wrap: wrap;
	}
	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.2rem 0.5rem;
		min-width: 0;
	}
	.name {
		font-weight: 700;
		color: var(--text);
		overflow-wrap: anywhere;
	}
	a.name {
		text-decoration: none;
	}
	a.name:hover {
		color: var(--accent);
	}
	.away {
		color: var(--accent);
		text-decoration: none;
	}
	.meta {
		overflow-wrap: anywhere;
	}
	.who {
		color: var(--text);
	}
	.note {
		margin: 0;
		font-style: italic;
	}
	.asked {
		margin: 0;
		color: var(--warn);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem;
		margin-top: 0.15rem;
	}
	.actions:empty {
		display: none;
	}
	.status {
		flex: none;
		padding: 0.15rem 0.55rem;
		border-radius: 999px;
		border: 1px solid var(--border);
		color: var(--muted);
		white-space: nowrap;
	}
	.status.acquired {
		color: var(--ok);
		border-color: currentColor;
	}
	.status.missing {
		color: var(--warn);
		border-color: currentColor;
	}
	.status.error {
		color: var(--error);
		border-color: currentColor;
	}
	.status.downloading,
	.status.upcoming {
		color: var(--accent);
		border-color: currentColor;
	}
	.end {
		justify-content: flex-end;
	}
	dialog h2 {
		margin: 0;
	}
	@media (max-width: 520px) {
		.art {
			width: 54px;
		}
		.row-card {
			gap: 0.7rem;
			padding: 0.65rem;
		}
	}
</style>
