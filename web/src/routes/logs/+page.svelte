<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	// Live logs: what Fetchbox is writing to its log, as it happens. New lines every two
	// seconds (paused while you read, or with Pause); filtered by level, area and text;
	// a line opens to show all it says.
	import { ApiError, get, type S } from '#lib/api.ts';
	import { onDestroy } from 'svelte';

	type Line = S['LogLineOut'];
	const KEEP = 2000; // lines shown at most (the oldest go)
	const LEVELS: [string, string][] = [
		['debug', 'Everything'],
		['info', 'Info and up'],
		['warning', 'Warnings and errors'],
		['error', 'Errors only']
	];

	let lines = $state<Line[]>([]);
	let last = 0;
	let areas = $state<string[]>([]);
	let level = $state('info');
	let picked = $state<Set<string>>(new Set()); // none: every area
	let text = $state('');
	let query = $state(''); // the text, once you've stopped typing
	let paused = $state(false);
	let error = $state('');
	let open = $state<Set<number>>(new Set());
	let list = $state<HTMLDivElement | null>(null);
	let atBottom = $state(true);
	let unseen = $state(0);

	async function fetchNew(reset = false) {
		if (reset) {
			lines = [];
			last = 0;
			open = new Set();
			unseen = 0;
		}
		try {
			const got = await get<S['LogsOut']>('/system/logs', {
				after: last,
				level,
				areas: [...picked].join(','),
				q: query,
				limit: reset ? 500 : 1000
			});
			error = '';
			areas = got.areas;
			last = got.last;
			if (got.lines.length) {
				const stick = atBottom;
				lines = [...lines, ...got.lines].slice(-KEEP);
				if (stick) requestAnimationFrame(() => list?.scrollTo({ top: list.scrollHeight }));
				else unseen += got.lines.length;
			}
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}

	// the filters: the matching lines from the start
	$effect(() => {
		void level, picked, query;
		fetchNew(true);
	});
	// new ones every two seconds, unless paused
	let timer: ReturnType<typeof setInterval> | undefined;
	$effect(() => {
		clearInterval(timer);
		if (!paused) timer = setInterval(() => fetchNew(), 2000);
		return () => clearInterval(timer);
	});
	onDestroy(() => clearInterval(timer));
	// the search box: once you've stopped typing
	let typing: ReturnType<typeof setTimeout> | undefined;
	$effect(() => {
		const t = text;
		clearTimeout(typing);
		typing = setTimeout(() => (query = t.trim()), 400);
	});

	function scrolled() {
		if (!list) return;
		atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 24;
		if (atBottom) unseen = 0;
	}
	function toBottom() {
		list?.scrollTo({ top: list.scrollHeight, behavior: 'smooth' });
		unseen = 0;
	}
	function toggleArea(a: string) {
		const next = new Set(picked);
		if (next.has(a)) next.delete(a);
		else next.add(a);
		picked = next;
	}
	function toggleOpen(seq: number) {
		const next = new Set(open);
		if (next.has(seq)) next.delete(seq);
		else next.add(seq);
		open = next;
	}
	const time = (iso: string) => {
		const d = new Date(iso);
		return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString([], { hour12: false });
	};
	const day = (iso: string) => {
		const d = new Date(iso);
		return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString();
	};
	const tone = (l: string) => (l === 'error' || l === 'critical' ? 'error' : l === 'warning' ? 'warn' : l === 'debug' ? 'muted' : 'ok');
	// a line's details in brief: key=value, the long ones left for its open view
	const brief = (f: Record<string, unknown> | undefined) =>
		Object.entries(f ?? {})
			.filter(([, v]) => v !== null && v !== '' && typeof v !== 'object')
			.slice(0, 4)
			.map(([k, v]) => `${k}=${String(v).length > 60 ? String(v).slice(0, 57) + '…' : v}`)
			.join('  ');
</script>

<svelte:head><title>{tx.logs_fetchbox}</title></svelte:head>

<main class="page stack">
	<div class="spread head">
		<div>
			<a class="small" href="/settings/data#logs">{tx.settings}</a>
			<h1>{tx.logs}</h1>
		</div>
		<div class="row">
			<button onclick={() => (paused = !paused)} aria-pressed={paused}>{paused ? '▶ Resume' : '⏸ Pause'}</button>
			<a class="button" href="/api/v1/system/logs/download" download>{tx.download}</a>
		</div>
	</div>

	<div class="card stack filters">
		<div class="row levels" role="radiogroup" aria-label={tx.level}>
			{#each LEVELS as [v, label] (v)}
				<button class="chip" class:on={level === v} role="radio" aria-checked={level === v} onclick={() => (level = v)}>{label}</button>
			{/each}
		</div>
		<div class="row" role="group" aria-label={tx.areas}>
			<button class="chip" class:on={!picked.size} aria-pressed={!picked.size} onclick={() => (picked = new Set())}>{tx.all_areas}</button>
			{#each areas as a (a)}
				<button class="chip" class:on={picked.has(a)} aria-pressed={picked.has(a)} onclick={() => toggleArea(a)}>{a}</button>
			{/each}
		</div>
		<input type="search" placeholder={tx.search_the_lines_a_title_an} bind:value={text} aria-label={tx.search_the_lines} />
	</div>

	{#if error}<p class="notice error">{error}</p>{/if}

	<div class="card log" bind:this={list} onscroll={scrolled}>
		{#if !lines.length}
			<p class="muted">{paused ? 'Paused.' : 'No lines match yet. New ones appear here as Fetchbox writes them.'}</p>
		{:else}
			{#each lines as l, i (l.seq)}
				{#if i === 0 || day(l.time) !== day(lines[i - 1].time)}<p class="day muted small">{day(l.time)}</p>{/if}
				<button class="line" class:open={open.has(l.seq)} onclick={() => toggleOpen(l.seq)} aria-expanded={open.has(l.seq)}>
					<span class="when muted">{time(l.time)}</span>
					<span class="badge {tone(l.level)}">{l.level}</span>
					<span class="area muted">{l.area}</span>
					<span class="what">{l.event}{#if brief(l.fields)}<span class="muted kv">{brief(l.fields)}</span>{/if}</span>
				</button>
				{#if open.has(l.seq)}
					<pre class="detail">{JSON.stringify({ time: l.time, level: l.level, logger: l.logger, event: l.event, ...l.fields }, null, 2)}</pre>
				{/if}
			{/each}
		{/if}
	</div>
	{#if unseen && !atBottom}
		<button class="newer primary" onclick={toBottom}>{tx.new_line(unseen, unseen === 1 ? '' : 's')}</button>
	{/if}
	<p class="muted small">
		{tx.the_last_few_thousand_lines_older(paused ? 'Paused: nothing new is fetched.' : 'Live: new lines every two seconds.')}
	</p>
</main>

<style>
	.head h1 {
		margin: 0.2rem 0 0;
	}
	.filters .row {
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.chip {
		border-radius: 999px;
		padding: 0.2rem 0.7rem;
		font-size: 0.8rem;
	}
	.chip.on {
		background: var(--accent);
		border-color: var(--accent);
		color: var(--accent-text);
	}
	.filters input {
		width: 100%;
	}
	.log {
		height: min(65vh, 44rem);
		overflow-y: auto;
		padding: 0.3rem 0;
		font-family: var(--mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
		font-size: 0.8rem;
	}
	.log > p {
		padding: 0 0.8rem;
	}
	.day {
		margin: 0.6rem 0 0.2rem;
		font-family: inherit;
	}
	.line {
		display: grid;
		grid-template-columns: 4.6rem 4.8rem 8.5rem minmax(0, 1fr);
		gap: 0.5rem;
		align-items: baseline;
		width: 100%;
		text-align: left;
		padding: 0.25rem 0.8rem;
		border: 0;
		border-radius: 0;
		background: transparent;
		font: inherit;
		color: inherit;
		white-space: normal;
		cursor: pointer;
	}
	.line:hover,
	.line.open {
		background: var(--surface-2);
	}
	.line .badge {
		justify-self: start;
		font-size: 0.7rem;
	}
	.badge.muted {
		color: var(--muted);
	}
	.what {
		overflow-wrap: anywhere;
	}
	.kv {
		margin-left: 0.8em;
	}
	.area {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.detail {
		margin: 0 0.8rem 0.4rem;
		padding: 0.6rem;
		background: var(--surface-2);
		border-radius: 6px;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		font-size: 0.75rem;
	}
	.newer {
		position: sticky;
		bottom: 1rem;
		justify-self: center;
		align-self: center;
		margin-top: -3.2rem;
		box-shadow: var(--shadow, 0 4px 14px rgb(0 0 0 / 0.35));
	}
	/* phones: time, level and area on a line, the message under it */
	@media (max-width: 640px) {
		.line {
			grid-template-columns: auto auto minmax(0, 1fr);
			row-gap: 0.1rem;
		}
		.what {
			grid-column: 1 / -1;
		}
		.log {
			height: 60vh;
		}
	}
</style>
