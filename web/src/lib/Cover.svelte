<script lang="ts" module>
	// A title's own colour (the same every time for the same name): a gradient its name
	// sits on until its cover or poster arrives, or instead of one that never does
	function hue(name: string): number {
		let h = 0;
		for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360;
		return h;
	}
	export const generated = (name: string) => {
		const h = hue(name);
		return `linear-gradient(160deg, hsl(${h} 45% 38%), hsl(${(h + 50) % 360} 50% 20%))`;
	};
</script>

<script lang="ts">
	// Every poster and cover, for every kind of media (plugin kinds too): the name on its
	// colour first; the picture fades in over it once it has loaded; one that never does
	// (none, or it won't load) leaves the name.
	let {
		src = null,
		name,
		width = '100%',
		ratio = '2 / 3',
		radius = 'var(--radius)',
		fill = false,
		eager = false,
		alt = ''
	}: {
		src?: string | null;
		name: string;
		width?: string; // its width (the height follows the ratio)
		ratio?: string; // 2 / 3 posters, 1 album covers
		radius?: string;
		fill?: boolean; // fill a sized, positioned parent instead
		eager?: boolean;
		alt?: string;
	} = $props();

	let loaded = $state(false);
	let broken = $state(false);
	let lastSrc = '';
	$effect(() => {
		if (src !== lastSrc) {
			lastSrc = src ?? '';
			loaded = false;
			broken = false;
		}
	});
	const showImage = $derived(!!src && !broken);
	// The name's size, in % of the cover's width: as big as reads well, smaller for a long
	// word (so it fits whole, not broken mid-word) and for a long name (so it fits in lines)
	const longWord = $derived(name.split(/\s+/).some((w) => w.length > 18));
	const size = $derived.by(() => {
		const words = name.split(/\s+/).filter(Boolean);
		const longest = Math.max(1, ...words.map((w) => w.length));
		// a word of n letters is about 0.62em each, fitting 80% of the width; a very long
		// one (over 18 letters) is let break across two lines rather than shrink to nothing
		const byWord = 128 / (longest > 18 ? Math.ceil(longest / 2) : longest);
		const byLength = name.length > 28 ? 12 * Math.sqrt(28 / name.length) : 12;
		return Math.min(12, byWord, byLength);
	});
</script>

<span
	class="cover"
	class:fill
	style:width={fill ? null : width}
	style:aspect-ratio={fill ? null : ratio}
	style:border-radius={radius}
	style:background-image={generated(name)}
>
	{#if !(showImage && loaded)}<span class="name" aria-hidden={!!src}><span class:break={longWord} style:--size={size}>{name}</span></span>{/if}
	{#if showImage}
		<img {src} {alt} loading={eager ? 'eager' : 'lazy'} class:shown={loaded} onload={() => (loaded = true)} onerror={() => (broken = true)} />
	{/if}
</span>

<style>
	.cover {
		position: relative;
		display: block;
		flex: none;
		overflow: hidden;
		background-size: cover;
		/* the name's size follows the cover's width: readable on a thumbnail, not huge on a
		   big poster */
		container-type: inline-size;
	}
	.cover.fill {
		position: absolute;
		inset: 0;
	}
	.name {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		padding: 9%;
	}
	.name > span {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 5;
		line-clamp: 5;
		overflow: hidden;
		text-align: center;
		text-wrap: balance;
		/* whole words (a word longer than the cover is wide still wraps, at the end) */
		overflow-wrap: break-word;
		hyphens: manual;
		font-weight: 700;
		font-size: clamp(0.5rem, calc(var(--size, 12) * 1cqi), 1.6rem);
		line-height: 1.2;
		color: #fff;
		text-shadow: 0 1px 3px rgb(0 0 0 / 0.5);
	}
	.name > span.break {
		overflow-wrap: anywhere;
	}
	img {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		opacity: 0;
		transition: opacity 0.3s ease;
	}
	img.shown {
		opacity: 1;
	}
</style>
