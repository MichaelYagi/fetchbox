<script lang="ts">
	import { tx } from '#lib/i18n/index.svelte.ts';
	// One quality's file sizes on a log scale: two handles (smallest, largest) and a smaller
	// dot between them (ideal). Drag them; or select one and use ◀ ▶ (or the arrow keys)
	// for single steps, or type a value. Far left: no smallest; far right: no largest (∞).
	export type Sizes = { min: number; preferred: number | null; max: number | null };
	type Handle = 'min' | 'preferred' | 'max';

	let {
		value,
		lo,
		hi,
		unit,
		label,
		typical = null,
		disabled = false,
		onchange
	}: {
		value: Sizes;
		lo: number; // the axis, in the unit shown (GB, MB)
		hi: number;
		unit: string;
		label: string; // the quality, for screen readers
		typical?: [number, number] | null; // a faint band: what releases usually are
		disabled?: boolean;
		onchange: (v: Sizes) => void;
	} = $props();

	let track = $state<HTMLDivElement | null>(null);
	let sel = $state<Handle | null>(null);
	let dragging = $state<Handle | null>(null);

	const L = $derived(Math.log(lo));
	const R = $derived(Math.log(hi));
	// 0..1 along the track; 0 (no smallest) at the left end, null (no largest) at the right
	const at = (v: number | null, _end: 'left' | 'right' = 'right') =>
		v === null || v >= hi ? 1 : v <= lo ? 0 : (Math.log(v) - L) / (R - L);
	const valueAt = (x: number) => Math.exp(L + Math.min(1, Math.max(0, x)) * (R - L));

	// sensible steps: 0.1 under 2, 0.5 under 10, 1 under 20, 5 under 100 (of the unit)…
	function step(v: number) {
		const m = 10 ** Math.floor(Math.log10(Math.max(v, lo)));
		return v / m < 2 ? m / 10 : m / 2;
	}
	const snap = (v: number) => {
		const s = step(v);
		return +(Math.round(v / s) * s).toFixed(3);
	};
	// sensible figures: 0.35, 4.5, 28
	const round = (v: number) => (v < 1 ? +v.toFixed(2) : v < 10 ? +v.toFixed(1) : Math.round(v));
	const show = (v: number | null, h: Handle) =>
		v === null ? (h === 'max' ? 'no limit' : 'any') : h === 'min' && v <= 0 ? 'none' : `${round(v)} ${unit}`;

	// keep the order: smallest ≤ ideal ≤ largest
	function set(h: Handle, raw: number | null) {
		const v = { ...value };
		if (h === 'min') {
			const top = v.preferred ?? v.max ?? Infinity;
			v.min = raw === null || raw <= lo ? 0 : Math.min(snap(raw), top);
		} else if (h === 'max') {
			const bottom = v.preferred ?? v.min;
			v.max = raw === null || raw >= hi ? null : Math.max(snap(raw), bottom);
		} else {
			const bottom = v.min;
			const top = v.max ?? Infinity;
			v.preferred = raw === null ? null : Math.min(Math.max(snap(raw), bottom), top);
		}
		onchange(v);
	}

	function nudge(h: Handle, dir: 1 | -1) {
		const cur = h === 'min' ? value.min : h === 'max' ? value.max : value.preferred;
		if (cur === null) {
			// no largest / no ideal yet: start from the far end, or the middle of the range
			if (h === 'max') return set('max', dir < 0 ? hi / 1.2 : null);
			const mid = Math.sqrt(Math.max(value.min, lo) * (value.max ?? hi));
			return set('preferred', mid);
		}
		if (h === 'min' && cur <= 0) return dir > 0 ? set('min', lo * 1.2) : undefined;
		const s = step(dir > 0 ? cur : cur - step(cur) / 10);
		set(h, cur + dir * s);
	}

	function pointer(e: PointerEvent) {
		if (!track) return 0;
		const r = track.getBoundingClientRect();
		return (e.clientX - r.left) / r.width;
	}
	function grab(h: Handle, e: PointerEvent) {
		if (disabled) return;
		e.stopPropagation();
		sel = dragging = h;
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function move(e: PointerEvent) {
		if (!dragging) return;
		const x = pointer(e);
		set(dragging, x >= 0.995 && dragging === 'max' ? null : valueAt(x));
	}
	// a tap on the track: the nearest handle comes to it
	function tap(e: PointerEvent) {
		if (disabled) return;
		const x = pointer(e);
		const near = (['min', 'preferred', 'max'] as Handle[])
			.filter((h) => h !== 'preferred' || value.preferred !== null)
			.map((h) => [h, Math.abs(at(h === 'min' ? value.min : h === 'max' ? value.max : value.preferred, h === 'min' ? 'left' : 'right') - x)] as const)
			.sort((a, b) => a[1] - b[1])[0][0];
		sel = near;
		set(near, valueAt(x));
	}
	function key(h: Handle, e: KeyboardEvent) {
		if (disabled) return;
		if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') (nudge(h, -1), e.preventDefault());
		else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') (nudge(h, 1), e.preventDefault());
		else if ((e.key === 'Delete' || e.key === 'Backspace') && h === 'preferred') (set('preferred', null), e.preventDefault());
	}

	const pMin = $derived(at(value.min, 'left'));
	const pMax = $derived(value.max === null ? 1 : at(value.max, 'right'));
	const pIdeal = $derived(value.preferred === null ? null : at(value.preferred, 'right'));
	const ticks = $derived(
		[0.01, 0.1, 1, 10, 100, 1000, 10000].filter((t) => t > lo * 1.05 && t < hi / 1.05).map((t) => [t, at(t, 'right')] as const)
	);
	const NAMES: Record<Handle, string> = $derived({ min: tx.size_smallest, preferred: tx.size_ideal, max: tx.size_largest });
	let typed = $state('');
	$effect(() => {
		const h = sel;
		if (!h) return;
		const v = h === 'min' ? value.min : h === 'max' ? value.max : value.preferred;
		typed = v === null || (h === 'min' && v <= 0) ? '' : String(+v.toFixed(2));
	});
	function typedIn() {
		if (!sel) return;
		const v = typed.trim() === '' ? null : parseFloat(typed);
		if (v !== null && !Number.isFinite(v)) return;
		set(sel, sel === 'min' && v === null ? 0 : v);
	}
</script>

<div class="slider" class:disabled>
	<div class="summary small">
		<span>{show(value.min, 'min')} – {show(value.max, 'max')}</span>
		<span class="muted">{tx.ideal_2(show(value.preferred, 'preferred'))}</span>
	</div>
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="track" bind:this={track} onpointerdown={tap} onpointermove={move} onpointerup={() => (dragging = null)} onpointercancel={() => (dragging = null)}>
		<div class="rail"></div>
		{#if typical}
			<div class="typical" style:left="{at(typical[0], 'left') * 100}%" style:width="{(at(typical[1], 'right') - at(typical[0], 'left')) * 100}%" title={tx.what_releases_usually_are}></div>
		{/if}
		<div class="range" style:left="{pMin * 100}%" style:width="{(pMax - pMin) * 100}%"></div>
		{#each ticks as [t, p] (t)}<span class="tick" style:left="{p * 100}%"><span>{t}</span></span>{/each}
		{#each ['min', 'max'] as const as h (h)}
			<button
				type="button"
				class="handle"
				class:sel={sel === h}
				style:left="{(h === 'min' ? pMin : pMax) * 100}%"
				role="slider"
				aria-label={tx.size_2(label, NAMES[h].toLowerCase())}
				aria-valuetext={show(h === 'min' ? value.min : value.max, h)}
				aria-valuenow={(h === 'min' ? value.min : value.max) ?? hi}
				aria-valuemin={lo}
				aria-valuemax={hi}
				{disabled}
				onpointerdown={(e) => grab(h, e)}
				onfocus={() => (sel = h)}
				onkeydown={(e) => key(h, e)}
			></button>
		{/each}
		{#if pIdeal !== null}
			<button
				type="button"
				class="handle ideal"
				class:sel={sel === 'preferred'}
				style:left="{pIdeal * 100}%"
				role="slider"
				aria-label={tx.ideal_size(label)}
				aria-valuetext={show(value.preferred, 'preferred')}
				aria-valuenow={value.preferred ?? 0}
				aria-valuemin={lo}
				aria-valuemax={hi}
				{disabled}
				onpointerdown={(e) => grab('preferred', e)}
				onfocus={() => (sel = 'preferred')}
				onkeydown={(e) => key('preferred', e)}
			></button>
		{/if}
	</div>
	{#if sel && !disabled}
		<div class="fine">
			<button type="button" class="small" aria-label={tx.smaller} onclick={() => nudge(sel!, -1)}>◀</button>
			<label class="value">
				<span class="muted small">{NAMES[sel]}</span>
				<input inputmode="decimal" bind:value={typed} onchange={typedIn} placeholder={sel === 'max' ? '∞' : sel === 'preferred' ? tx.size_any : '0'} aria-label={tx.size_3(label, NAMES[sel].toLowerCase(), unit)} />
				<span class="muted small">{unit}</span>
			</label>
			<button type="button" class="small" aria-label={tx.bigger} onclick={() => nudge(sel!, 1)}>▶</button>
			{#if sel === 'preferred'}<button type="button" class="small link" onclick={() => (set('preferred', null), (sel = null))}>{tx.no_ideal}</button>{/if}
			{#if value.preferred === null && sel !== 'preferred'}<button type="button" class="small link" onclick={() => ((sel = 'preferred'), nudge('preferred', 1))}>{tx.set_an_ideal}</button>{/if}
		</div>
	{/if}
</div>

<style>
	.slider {
		min-width: 0;
		width: 100%;
	}
	.slider.disabled {
		opacity: 0.5;
	}
	.summary {
		display: flex;
		gap: 0.3rem;
		flex-wrap: wrap;
	}
	.track {
		position: relative;
		height: 2.6rem;
		margin: 0 0.75rem; /* the end handles stay inside */
		touch-action: none;
		cursor: pointer;
	}
	.rail,
	.range,
	.typical {
		position: absolute;
		top: 0.85rem;
		height: 0.35rem;
		border-radius: 999px;
	}
	.rail {
		left: 0;
		right: 0;
		background: var(--surface-2);
		border: 1px solid var(--border);
	}
	.typical {
		top: 0.7rem;
		height: 0.65rem;
		background: color-mix(in srgb, var(--muted) 22%, transparent);
	}
	.range {
		background: var(--accent);
	}
	.tick {
		position: absolute;
		top: 1.45rem;
		width: 0;
		border-left: 1px solid var(--border);
		height: 0.3rem;
	}
	.tick span {
		position: absolute;
		top: 0.3rem;
		transform: translateX(-50%);
		font-size: 0.65rem;
		color: var(--muted);
		white-space: nowrap;
	}
	.handle {
		position: absolute;
		top: 1.025rem;
		width: 2.5rem; /* a finger-sized target… */
		height: 2.5rem;
		margin: -1.25rem 0 0 -1.25rem;
		padding: 0;
		border: 0;
		background: transparent;
		cursor: grab;
		touch-action: none;
	}
	.handle::after {
		/* …around a smaller visible knob */
		content: '';
		position: absolute;
		left: 50%;
		top: 50%;
		width: 1.2rem;
		height: 1.2rem;
		transform: translate(-50%, -50%);
		border-radius: 50%;
		background: var(--surface);
		border: 2px solid var(--accent);
		box-shadow: 0 1px 3px rgb(0 0 0 / 0.3);
	}
	.handle.ideal::after {
		width: 0.7rem;
		height: 0.7rem;
		background: var(--accent);
		border-color: var(--surface);
	}
	.handle.sel::after,
	.handle:focus-visible::after {
		outline: 3px solid color-mix(in srgb, var(--accent) 45%, transparent);
		outline-offset: 2px;
	}
	.handle:hover:not(:disabled) {
		background: transparent;
	}
	.handle:focus,
	.handle:focus-visible {
		outline: none; /* the ring on the knob shows it instead */
	}
	.fine {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		flex-wrap: wrap;
		margin-top: 0.2rem;
	}
	.fine button {
		min-width: 2.4rem;
		min-height: 2.2rem;
	}
	.value {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
	}
	.value input {
		width: 4.5rem;
	}
	.link {
		border: 0;
		background: none;
		color: var(--accent);
		padding: 0.2rem;
		min-width: 0;
	}
</style>
