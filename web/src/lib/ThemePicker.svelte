<script lang="ts">
	import { applyTheme, currentTheme, THEMES, type ThemeId } from './themes.ts';
	import { i18n, LANGUAGES, tx, type Lang } from './i18n/index.svelte.ts';
	import { patch } from './api.ts';

	// The colour theme, as swatches in the top bar; and the language (kept with the account).
	let theme = $state<ThemeId>(currentTheme());
	let open = $state(false);
	let root = $state<HTMLElement>();
	const now = $derived(THEMES.find((t) => t.id === theme) ?? THEMES[0]);

	function pick(id: ThemeId) {
		theme = id;
		applyTheme(id);
		open = false;
	}
	async function speak(lang: Lang) {
		open = false;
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
		aria-haspopup="menu"
		aria-expanded={open}
		title={tx.theme(now.name)}
		aria-label={tx.theme(now.name)}
		onclick={() => (open = !open)}>{@render swatch(now.swatch)}</button
	>
	{#if open}
		<div class="menu" role="menu" aria-label={tx.theme_2}>
			{#each THEMES as th (th.id)}
				<button type="button" role="menuitemradio" aria-checked={th.id === theme} class:on={th.id === theme} onclick={() => pick(th.id)}>
					{@render swatch(th.swatch)}
					<span>{th.name}</span>
				</button>
			{/each}
			<div class="sep" role="separator"></div>
			<div class="group" role="group" aria-label={tx.language}>
				<div class="label">{tx.language}</div>
				{#each LANGUAGES as l (l.code)}
					<button type="button" role="menuitemradio" lang={l.code} aria-checked={l.code === i18n.lang} class:on={l.code === i18n.lang} onclick={() => speak(l.code)}>
						<span>{l.name}</span>
					</button>
				{/each}
			</div>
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
		padding: 0.35rem 0.45rem;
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
		min-width: 10rem;
		padding: 0.3rem;
		display: grid;
		gap: 0.1rem;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 6px 20px rgb(0 0 0 / 0.25);
	}
	.menu button {
		display: flex;
		align-items: center;
		gap: 0.6rem;
		width: 100%;
		border: 0;
		background: none;
		text-align: left;
		padding: 0.4rem 0.55rem;
		font-size: 0.9rem;
	}
	.menu button:hover {
		background: var(--surface-2);
	}
	.sep {
		height: 1px;
		margin: 0.25rem 0.2rem;
		background: var(--border);
	}
	.group {
		display: grid;
		gap: 0.1rem;
	}
	.label {
		padding: 0.2rem 0.55rem 0;
		font-size: 0.75rem;
		color: var(--muted);
	}
	.menu button.on {
		color: var(--accent);
		font-weight: 600;
	}
</style>
