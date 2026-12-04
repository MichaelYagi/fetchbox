<script lang="ts">
	import { applyTheme, currentTheme, THEMES, type ThemeId } from './themes.ts';
	import { i18n, LANGUAGES, tx, type Lang } from './i18n/index.svelte.ts';
	import { patch } from './api.ts';
	import { loadPluginWords } from './i18n/pluginWords.ts';
	import { loadTitleNames } from './i18n/titles.svelte.ts';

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
	// The theme dropdown: a list with each theme's swatch (a plain <select> shows text only)
	let listOpen = $state(false);
	let active = $state(0); // the option the keyboard is on
	let list = $state<HTMLElement>();
	let themeButton = $state<HTMLButtonElement>();
	function openList() {
		active = Math.max(0, THEMES.findIndex((t) => t.id === theme));
		listOpen = true;
		queueMicrotask(() => list?.focus());
	}
	function choose(i: number) {
		pick(THEMES[i].id);
		listOpen = false;
		themeButton?.focus();
	}
	function listKey(e: KeyboardEvent) {
		if (e.key === 'ArrowDown') active = Math.min(THEMES.length - 1, active + 1);
		else if (e.key === 'ArrowUp') active = Math.max(0, active - 1);
		else if (e.key === 'Home') active = 0;
		else if (e.key === 'End') active = THEMES.length - 1;
		else if (e.key === 'Enter' || e.key === ' ') choose(active);
		else if (e.key === 'Escape' || e.key === 'Tab') {
			e.stopPropagation(); // closes the list, not the panel
			listOpen = false;
			if (e.key === 'Escape') themeButton?.focus();
			return;
		} else return;
		e.preventDefault();
	}
	async function speak(lang: Lang) {
		if (lang === i18n.lang) return;
		await i18n.use(lang);
		void loadPluginWords(lang);
		void loadTitleNames(lang);
		try {
			await patch('/auth/me', { language: lang });
			// the server starts fetching the titles in it now: what it's found by then
			if (lang !== 'en') setTimeout(() => i18n.lang === lang && void loadTitleNames(lang), 30_000);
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
			<div class="choice">
				<span id="theme-label">{tx.theme_word}</span>
				<div class="dropdown">
					<button
						type="button"
						class="select"
						bind:this={themeButton}
						aria-haspopup="listbox"
						aria-expanded={listOpen}
						aria-labelledby="theme-label theme-now"
						onclick={() => (listOpen ? (listOpen = false) : openList())}
						onkeydown={(e) => {
							if (e.key === 'ArrowDown' || e.key === 'ArrowUp') (e.preventDefault(), openList());
						}}
					>
						{@render swatch(now.swatch)}<span id="theme-now">{now.name}</span><span class="caret" aria-hidden="true">▾</span>
					</button>
					{#if listOpen}
						<ul
							class="options"
							role="listbox"
							tabindex="-1"
							aria-labelledby="theme-label"
							aria-activedescendant="theme-{THEMES[active].id}"
							bind:this={list}
							onkeydown={listKey}
							onblur={(e) => {
								if (!e.currentTarget.contains(e.relatedTarget as Node | null) && e.relatedTarget !== themeButton) listOpen = false;
							}}
						>
							{#each THEMES as th, i (th.id)}
								<li
									id="theme-{th.id}"
									role="option"
									aria-selected={th.id === theme}
									class:active={i === active}
									class:on={th.id === theme}
									onpointerenter={() => (active = i)}
									onclick={() => choose(i)}
									onkeydown={listKey}
								>
									{@render swatch(th.swatch)}<span>{th.name}</span>
								</li>
							{/each}
						</ul>
					{/if}
				</div>
			</div>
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
	.dropdown {
		position: relative;
	}
	.select {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		width: 100%;
		text-align: left;
	}
	.select #theme-now {
		flex: 1;
	}
	.caret {
		font-size: 0.75rem;
		color: var(--muted);
	}
	.options {
		position: absolute;
		top: calc(100% + 4px);
		left: 0;
		right: 0;
		z-index: 21;
		margin: 0;
		padding: 0.25rem;
		list-style: none;
		max-height: 16rem;
		overflow-y: auto;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 6px 20px rgb(0 0 0 / 0.25);
		outline: none;
	}
	.options li {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.35rem 0.5rem;
		border-radius: calc(var(--radius) - 2px);
		cursor: pointer;
	}
	.options li.active {
		background: var(--surface-2);
	}
	.options li.on {
		color: var(--accent);
		font-weight: 600;
	}
	.choice select {
		flex: 1;
		min-width: 0;
		width: 100%;
	}
</style>
