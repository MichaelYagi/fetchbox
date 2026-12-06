<script lang="ts" module>
	// One picture of a set, and what it is ("Scene 2", "#61")
	export type Slide = { url: string; alt: string };
</script>

<script lang="ts">
	// Pictures opened large over everything (the dialog it's opened from stays as it is
	// behind it): ‹ › and the arrow keys step through them; a click outside the picture or
	// Esc closes it (only it). `at` is the one shown, null: closed.
	import { tx } from '#lib/i18n/index.svelte.ts';

	let { slides, at = $bindable(null) }: { slides: Slide[]; at: number | null } = $props();

	let viewer = $state<HTMLDialogElement | null>(null);
	$effect(() => {
		if (at !== null && viewer && !viewer.open) viewer.showModal();
		if (at === null && viewer?.open) viewer.close();
	});
	const step = (by: number) => {
		if (at !== null && slides.length) at = (at + by + slides.length) % slides.length;
	};
	const key = (e: KeyboardEvent) => {
		if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
			e.preventDefault();
			step(e.key === 'ArrowLeft' ? -1 : 1);
		}
	};
</script>

<dialog class="viewer" bind:this={viewer} onclose={() => (at = null)} onkeydown={key} aria-label={tx.picture}>
	{#if at !== null && slides[at]}
		<!-- a click anywhere but the picture or the arrows closes it (keys: Esc, ← →) -->
		<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
		<div class="stage" onclick={(e) => { if (e.target === e.currentTarget) viewer?.close(); }}>
			{#if slides.length > 1}
				<button type="button" class="nav prev" onclick={() => step(-1)} aria-label={tx.previous_picture}>‹</button>
			{/if}
			<figure>
				<img src={slides[at].url} alt={slides[at].alt} />
				{#if slides.length > 1}<figcaption>{tx.n_of_m(at + 1, slides.length)}</figcaption>{/if}
			</figure>
			{#if slides.length > 1}
				<button type="button" class="nav next" onclick={() => step(1)} aria-label={tx.next_picture}>›</button>
			{/if}
		</div>
	{/if}
</dialog>

<style>
	/* the whole screen, the picture as large as fits, greyed around it */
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
	figure {
		margin: 0;
		flex: 0 1 auto;
		min-width: 0;
		max-height: 100%;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 0.4rem;
	}
	img {
		width: auto;
		height: auto;
		max-width: min(100%, 1280px);
		max-height: calc(100dvh - 5rem);
		min-width: 0;
		object-fit: contain;
		border-radius: 8px;
		box-shadow: 0 10px 40px rgb(0 0 0 / 0.5);
	}
	figcaption {
		color: rgb(255 255 255 / 0.8);
		font-size: 0.85rem;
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
</style>
