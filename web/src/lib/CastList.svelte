<script lang="ts">
	import { localUrl } from '#lib/i18n/links.ts';
	// A title's cast: a row of faces that scrolls sideways, each opening that person's TMDB
	// page (IMDb's when there's no TMDB one). The title page and Add's dialog alike.
	import type { S } from './api.ts';

	let { cast }: { cast: S['CastMember'][] } = $props();
</script>

<div class="cast">
	{#each cast as m, i (i)}
		<!-- each opens their TMDB page, as titles do (it links on to IMDb); IMDb's only
		     when there's no TMDB page (a movie's cast from Wikidata, without a TMDB key) -->
		{@const href = m.tmdb_id ? localUrl(`https://www.themoviedb.org/person/${m.tmdb_id}`) : m.imdb_id ? `https://www.imdb.com/name/${m.imdb_id}/` : null}
		<svelte:element this={href ? 'a' : 'div'} class="person" {href} target={href ? '_blank' : null} rel={href ? 'noreferrer' : null} title={href ? `${m.name} on ${m.tmdb_id ? 'TMDB' : 'IMDb'}` : null}>
			{#if m.photo_url}<img src={m.photo_url} alt="" loading="lazy" />{:else}<span class="face">{m.name.split(' ').map((w) => w[0]).slice(0, 2).join('')}</span>{/if}
			<span class="who">{m.name}</span>
			{#if m.character}<span class="muted small role">{m.character}</span>{/if}
		</svelte:element>
	{/each}
</div>

<style>
	/* cast */
	.cast {
		display: flex;
		gap: 1rem;
		overflow-x: auto;
		/* room for a hovered photo's outline (see the Library's shelves) */
		padding: 5px 5px 0.6rem;
		margin: -5px -5px 0;
	}
	.cast::-webkit-scrollbar {
		height: 6px;
	}
	.cast::-webkit-scrollbar-track {
		background: transparent;
	}
	.cast::-webkit-scrollbar-thumb {
		background: var(--border);
		border-radius: 3px;
	}
	/* a slim scrollbar in the theme's colours: Chrome, Edge and Safari style it below
	   (no arrow buttons); Firefox, which can't, gets the standard properties */
	@supports not selector(::-webkit-scrollbar) {
		.cast {
			scrollbar-width: thin;
			scrollbar-color: var(--border) transparent;
		}
		.cast:hover {
			scrollbar-color: var(--muted) transparent;
		}
	}
	.cast::-webkit-scrollbar-button {
		display: none;
	}
	.cast::-webkit-scrollbar-thumb:hover {
		background: var(--muted);
	}
	a.person {
		color: var(--text);
		text-decoration: none;
	}
	a.person:hover .who {
		color: var(--accent);
	}
	a.person:hover img,
	a.person:focus-visible img,
	a.person:hover .face {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.person {
		flex: 0 0 92px;
		display: grid;
		justify-items: center;
		text-align: center;
		gap: 0.15rem;
	}
	.person img,
	.person .face {
		width: 76px;
		height: 76px;
		border-radius: 50%;
		object-fit: cover;
		background: var(--surface-2);
		border: 1px solid var(--border);
	}
	.person .face {
		display: grid;
		place-items: center;
		font-weight: 700;
		color: var(--muted);
	}
	.who {
		font-size: 0.85rem;
		font-weight: 600;
		line-height: 1.2;
	}
	.role {
		line-height: 1.2;
	}
</style>
