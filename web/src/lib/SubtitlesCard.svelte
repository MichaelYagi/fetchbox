<script lang="ts">
	import { i18n, tx } from '#lib/i18n/index.svelte.ts';
	import { ApiError, get, patch, type S } from './api.ts';

	// Settings > Library > Subtitles: keep the subtitle files a release comes with (in these
	// languages) beside the video, and the languages, which the Subtitles plugin uses too.
	type Subs = { keep: boolean; languages: string[] };
	let subs = $state<Subs | null>(null);
	let english = $state<Record<string, string>>({});
	// a language's name: the server's (English) in English, else the browser's own word for
	// it in the language being read (OpenSubtitles' codes mapped to standard ones)
	const STANDARD: Record<string, string> = { ea: 'es-419', 'zh-cn': 'zh-Hans', 'zh-tw': 'zh-Hant' };
	const names = $derived.by(() => {
		if (i18n.lang === 'en') return english;
		let dn: Intl.DisplayNames | null = null;
		try {
			dn = new Intl.DisplayNames([i18n.lang], { type: 'language' });
		} catch {
			return english;
		}
		return Object.fromEntries(Object.keys(english).map((c) => [c, dn!.of(STANDARD[c] ?? c) ?? english[c]]));
	});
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
				english = Object.fromEntries(langs.map((l) => [l.code, l.name]));
			})
			.catch((e) => (error = e instanceof ApiError ? e.message : String(e)));
	});
	const left = $derived.by(() => {
		const rest = all.filter((l) => !subs?.languages.includes(l.code));
		// English keeps the server's order; another language sorts by its own names
		return i18n.lang === 'en' ? rest : [...rest].sort((a, b) => (names[a.code] ?? '').localeCompare(names[b.code] ?? '', i18n.lang));
	});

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
		save({ ...subs, languages: l }, tx.saved_dot);
	}
	const remove = (code: string) => subs && save({ ...subs, languages: subs.languages.filter((x) => x !== code) }, tx.saved_dot);
	function add() {
		if (!subs || !adding) return;
		save({ ...subs, languages: [...subs.languages, adding] }, tx.saved_dot);
		adding = '';
	}
</script>

<div class="card stack">
	<h3>{tx.subtitles}</h3>
	{#if error}<p class="notice error">{error}</p>{/if}
	{#if message}<p class="notice">{message}</p>{/if}
	{#if subs}
		<label class="check">
			<input
				type="checkbox"
				checked={subs.keep}
				disabled={busy}
				onchange={(e) => subs && save({ ...subs, keep: e.currentTarget.checked }, tx.saved_from_now_on)}
			/>
			{tx.keep_the_subtitles_a_download_comes}
		</label>
		<p class="muted small">
			{tx.on_subtitle_files_in_your_languages}
		</p>
		<div class="field">
			<div class="label">{tx.languages}</div>
			<ol class="langs">
				{#each subs.languages as code, i (code)}
					<li>
						<span class="order">
							<button class="tiny" aria-label={tx.move_up(names[code] ?? code)} onclick={() => move(i, -1)} disabled={busy || i === 0}>▲</button>
							<button class="tiny" aria-label={tx.move_down(names[code] ?? code)} onclick={() => move(i, 1)} disabled={busy || i === subs.languages.length - 1}>▼</button>
						</span>
						<span class="grow">{names[code] ?? code}{#if i === 0}{' '}<span class="muted small">{tx.main}</span>{/if}</span>
						{#if subs.languages.length > 1}
							<button class="small" onclick={() => remove(code)} disabled={busy}>{tx.remove}</button>
						{/if}
					</li>
				{/each}
			</ol>
			<div class="row">
				<select bind:value={adding} aria-label={tx.add_a_language} disabled={busy}>
					<option value="">{tx.add_a_language_2}</option>
					{#each left as l (l.code)}<option value={l.code}>{names[l.code] ?? l.name}</option>{/each}
				</select>
				<button class="small" onclick={add} disabled={busy || !adding}>{tx.add_4}</button>
			</div>
			<p class="muted small">
				{tx.a_subtitle_file_whose_name_doesn}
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
