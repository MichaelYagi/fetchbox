<script lang="ts">
	import { applyTheme, currentTheme, THEMES, type ThemeId } from './themes.ts';
	import { i18n, LANGUAGES, tx, type Lang } from './i18n/index.svelte.ts';
	import { patch } from './api.ts';

	// The colour theme, as swatches in the top bar; and the language (kept with the account).
	let theme = $state<ThemeId>(currentTheme());
	let open = $state(false);
	let root = $state<HTMLElement>();
	const now = $derived(THEMES.find((t) => t.id === theme) ?? THEMES[0]);
	const langName = $derived(LANGUAGES.find((l) => l.code === i18n.lang)?.name ?? 'English');

	function pick(id: ThemeId) {
		theme = id;
		applyTheme(id);
	}
	async function speak(lang: Lang) {
		if (lang === i18n.lang) return;
		await i18n.use(lang);
		try {
			await patch('/auth/me', { language: lang });
		} catch {
			// not kept (an API key session): this browser still remembers it
		}
	}
	$effect(() => {
		if (!open) return;
		const away = (e: PointerEvent) => {
			if (root && !root.contains(e.target as Node)) open = false;
		};
		const esc = (e: KeyboardEvent) => {
			if (e.key === 'Escape') open = false;
		};
		document.addEventListener('pointerdown', away);
		document.addEventListener('keydown', esc);
		return () => {
			document.removeEventListener('pointerdown', away);
			document.removeEventListener('keydown', esc);
		};
	});
</script>

{#snippet swatch(colors: readonly string[])}
	<span class="swatch" aria-hidden="true">{#each colors as c (c)}<span style="background: {c}"></span>{/each}</span>
{/snippet}

<div class="picker" bind:this={root}>
	<button
		type="button"
		class="small trigger"
		aria-haspopup="dialog"
		aria-expanded={open}
		title={tx.theme_and_language(now.name, langName)}
		aria-label={tx.theme_and_language(now.name, langName)}
		onclick={() => (open = !open)}>{@render swatch(now.swatch)}<span class="code" aria-hidden="true">{i18n.lang.toUpperCase()}</span></button
	>
	{#if open}
		<!-- two dropdowns: any number of themes and languages fit -->
		<div class="menu" role="dialog" aria-label={tx.appearance}>
			<label class="choice">
				<span>{tx.theme_word}</span>
				<span class="pick">
					{@render swatch(now.swatch)}
					<select value={theme} onchange={(e) => pick(e.currentTarget.value as ThemeId)}>
						{#each THEMES as th (th.id)}<option value={th.id}>{th.name}</option>{/each}
					</select>
				</span>
			</label>
			<label class="choice">
				<span>{tx.language}</span>
				<select value={i18n.lang} onchange={(e) => speak(e.currentTarget.value as Lang)}>
					{#each LANGUAGES as l (l.code)}<option value={l.code} lang={l.code}>{l.name}</option>{/each}
				</select>
			</label>
		</div>
	{/if}
</div>

<style>
	.picker {
		position: relative;
	}
	.trigger {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		padding: 0.35rem 0.45rem;
	}
	.code {
		font-size: 0.7rem;
		font-weight: 600;
		letter-spacing: 0.03em;
		line-height: 1;
	}
	.swatch {
		display: inline-flex;
		width: 24px;
		height: 16px;
		border-radius: 4px;
		overflow: hidden;
		border: 1px solid var(--border);
		flex-shrink: 0;
	}
	.swatch span {
		flex: 1;
	}
	.menu {
		position: absolute;
		top: calc(100% + 6px);
		right: 0;
		z-index: 20;
		width: 14rem;
		padding: 0.7rem;
		display: grid;
		gap: 0.6rem;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 6px 20px rgb(0 0 0 / 0.25);
	}
	.choice {
		display: grid;
		gap: 0.25rem;
		font-size: 0.85rem;
	}
	.choice > span:first-child {
		color: var(--muted);
		font-size: 0.75rem;
	}
	.pick {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.choice select {
		flex: 1;
		min-width: 0;
		width: 100%;
	}
</style>
