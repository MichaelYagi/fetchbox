<script lang="ts">
	import { i18n, tx } from '#lib/i18n/index.svelte.ts';
	// When to expect a title, for Add's and Discover's dialogs: a movie's cinema, digital
	// and disc dates (what's still to come stands out); a show's status, when it started,
	// and its next season or episode.
	import type { S } from './api.ts';

	let { detail }: { detail: S['MovieDetail'] | S['SeriesDetail'] } = $props();

	const today = new Date().toISOString().slice(0, 10);
	const day = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString(i18n.locale, { day: 'numeric', month: 'short', year: 'numeric' });
	const isMovie = (d: S['MovieDetail'] | S['SeriesDetail']): d is S['MovieDetail'] => d.kind === 'movie';

	type Item = { label: string; date: string | null; soon: boolean };
	// labels are keys; shown in the current language
	const HOW: Record<string, string> = $derived({ 'In cinemas': tx.how_in_cinemas, Digital: tx.how_digitally, Disc: tx.how_on_disc, Released: tx.how_out });
	const LABEL: Record<string, string> = $derived({ 'In cinemas': tx.dates_in_cinemas, Digital: tx.dates_digital, Disc: tx.dates_disc, Released: tx.dates_released });
	const movie = $derived.by(() => {
		if (!isMovie(detail)) return null;
		const d = detail;
		const items: Item[] = [
			{ label: 'In cinemas', date: d.theatrical_date ?? null, soon: false },
			{ label: 'Digital', date: d.digital_date ?? null, soon: false },
			{ label: 'Disc', date: d.physical_date ?? null, soon: false }
		]
			.filter((i) => i.date)
			.map((i) => ({ ...i, soon: i.date! > today }));
		if (!items.length && d.release_date) items.push({ label: 'Released', date: d.release_date, soon: d.release_date > today });
		// what to expect: the first way to watch at home that's still to come (else cinemas)
		const home = items.find((i) => i.soon && i.label !== 'In cinemas');
		const next = home ?? items.find((i) => i.soon);
		const status = d.status && !['Released'].includes(d.status) ? d.status : null;
		return { items, next, status, out: items.some((i) => !i.soon && i.label !== 'In cinemas') };
	});
	const headline = $derived(movie && movie.next && !movie.out ? movie.next : null);
	const rest = $derived((movie?.items ?? []).filter((i) => i !== headline));
	const show = $derived.by(() => {
		if (isMovie(detail)) return null;
		const d = detail;
		const seasons = (d.seasons ?? []).filter((s) => s.number > 0 && s.air_date).sort((a, b) => a.number - b.number);
		const first = seasons[0]?.air_date ?? null;
		const upcoming = seasons.find((s) => s.air_date! > today) ?? null;
		const aired = seasons.filter((s) => s.air_date! <= today);
		const latest = aired[aired.length - 1] ?? null;
		const episode = seasons
			.flatMap((s) => s.episodes ?? [])
			.filter((e) => e.air_date && e.air_date > today)
			.sort((a, b) => a.air_date!.localeCompare(b.air_date!))[0];
		const status = d.ended ? tx.show_status_ended : d.status === 'Returning Series' ? tx.show_returning : (d.status ?? null);
		return { first, upcoming, latest, episode, status };
	});
</script>

{#if movie && (movie.items.length || movie.status)}
	<div class="dates small">
		{#if headline}
			<strong class="expect">{tx.not_out_yet(HOW[headline.label] ?? tx.how_out, day(headline.date!))}</strong>
		{:else if movie.status}
			<strong class="expect">{movie.status}</strong>
		{/if}
		<!-- the other dates (the one in the line above isn't said twice) -->
		{#if rest.length}
			<span class="list">
				{#each rest as i (i.label)}
					<span class:soon={i.soon}>{LABEL[i.label] ?? i.label} {day(i.date!)}</span>
				{/each}
			</span>
		{/if}
	</div>
{:else if show && (show.status || show.first)}
	<div class="dates small">
		{#if show.upcoming}
			<strong class="expect">{tx.season_starts(show.upcoming.number, day(show.upcoming.air_date!))}</strong>
		{:else if show.episode}
			<strong class="expect">{tx.next_episode(day(show.episode.air_date!))}</strong>
		{/if}
		<span class="list">
			{#if show.status}<span>{show.status}</span>{/if}
			{#if show.first}<span>{tx.started(show.first.slice(0, 4))}</span>{/if}
			{#if show.latest && show.latest !== show.upcoming}<span>{tx.latest_season(show.latest.number, show.latest.air_date!.slice(0, 4))}</span>{/if}
		</span>
	</div>
{/if}

<style>
	.dates {
		display: grid;
		gap: 0.2rem;
	}
	.expect {
		color: var(--accent);
	}
	.list {
		display: flex;
		flex-wrap: wrap;
		gap: 0.15rem 0;
		color: var(--muted);
	}
	.list > span + span::before {
		content: '·';
		margin: 0 0.45rem;
	}
	.soon {
		color: var(--text);
		font-weight: 600;
	}
</style>
