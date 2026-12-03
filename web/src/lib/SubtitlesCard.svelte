<script lang="ts">
	import { ApiError, get, patch, type S } from './api.ts';

	// Settings > Library > Subtitles: keep the subtitle files a release comes with (in these
	// languages) beside the video, and the languages, which the Subtitles plugin uses too.
	type Subs = { keep: boolean; languages: string[] };
	let subs = $state<Subs | null>(null);
	let names = $state<Record<string, string>>({});
	let all = $state<S['SubtitleLanguage'][]>([]);
	let adding = $state('');
	let busy = $state(false);
	let error = $state('');
	let message = $state('');

	$effect(() => {
		Promise.all([
			get<{ config: { subtitles?: Subs } }>('/system/config'),
			get<S['SubtitleLanguage'][]>('/system/subtitle-languages')
		])
			.then(([c, langs]) => {
				subs = c.config.subtitles ?? { keep: true, languages: ['en'] };
				all = langs;
				names = Object.fromEntries(langs.map((l) => [l.code, l.name]));
			})
			.catch((e) => (error = e instanceof ApiError ? e.message : String(e)));
	});
	const left = $derived(all.filter((l) => !subs?.languages.includes(l.code)));

	async function save(next: Subs, done: string) {
		busy = true;
		error = message = '';
		try {
			await patch('/system/config', { subtitles: next });
			subs = next;
			message = done;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
	function move(i: number, by: -1 | 1) {
		if (!subs) return;
		const l = [...subs.languages];
		[l[i], l[i + by]] = [l[i + by], l[i]];
		save({ ...subs, languages: l }, 'Saved.');
	}
	const remove = (code: string) => subs && save({ ...subs, languages: subs.languages.filter((x) => x !== code) }, 'Saved.');
	function add() {
		if (!subs || !adding) return;
		save({ ...subs, languages: [...subs.languages, adding] }, 'Saved.');
		adding = '';
	}
</script>

<div class="card stack">
	<h3>Subtitles</h3>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if message}<p class="notice">{message}</p>{/if}
	{#if subs}
		<label class="check">
			<input
				type="checkbox"
				checked={subs.keep}
				disabled={busy}
				onchange={(e) => subs && save({ ...subs, keep: e.currentTarget.checked }, 'Saved: it applies to downloads from now on.')}
			/>
			Keep the subtitles a download comes with
		</label>
		<p class="muted small">
			On: subtitle files in your languages are kept beside the video, named for Plex (Movie.en.srt; forced ones
			Movie.en.forced.srt, hearing impaired Movie.en.sdh.srt). Off: they're deleted with the rest of the download.
			Subtitles inside the video file are never touched.
		</p>
		<div class="field">
			<div class="label">Languages</div>
			<ol class="langs">
				{#each subs.languages as code, i (code)}
					<li>
						<span class="order">
							<button class="tiny" aria-label="Move {names[code] ?? code} up" onclick={() => move(i, -1)} disabled={busy || i === 0}>▲</button>
							<button class="tiny" aria-label="Move {names[code] ?? code} down" onclick={() => move(i, 1)} disabled={busy || i === subs.languages.length - 1}>▼</button>
						</span>
						<span class="grow">{names[code] ?? code}{#if i === 0}{' '}<span class="muted small">(main)</span>{/if}</span>
						{#if subs.languages.length > 1}
							<button class="small" onclick={() => remove(code)} disabled={busy}>Remove</button>
						{/if}
					</li>
				{/each}
			</ol>
			<div class="row">
				<select bind:value={adding} aria-label="Add a language" disabled={busy}>
					<option value="">Add a language…</option>
					{#each left as l (l.code)}<option value={l.code}>{l.name}</option>{/each}
				</select>
				<button class="small" onclick={add} disabled={busy || !adding}>Add</button>
			</div>
			<p class="muted small">
				A subtitle file whose name doesn't say its language is kept, as your main language, only when it's the
				download's only one. The Subtitles plugin uses these languages too, and doesn't download one a download came
				with.
			</p>
		</div>
	{/if}
</div>

<style>
	.langs {
		list-style: none;
		margin: 0.25rem 0 0.5rem;
		padding: 0;
		display: grid;
		gap: 0.3rem;
	}
	.langs li {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		min-width: 0;
	}
	.grow {
		flex: 1;
		min-width: 0;
	}
	.order {
		display: inline-flex;
		flex-direction: column;
		gap: 2px;
	}
	.tiny {
		padding: 0 0.3rem;
		font-size: 0.6rem;
		line-height: 1.2;
	}
	.check {
		display: flex;
		gap: 0.5rem;
		align-items: center;
	}
	h3 {
		margin: 0;
	}
</style>
