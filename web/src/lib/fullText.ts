// Text cut short to fit (an ellipsis, a line limit, clipped) can be read in full,
// everywhere:
// - with a mouse: hovering it gives it a tooltip of its whole text (elements with their own
//   tooltip keep it; the tooltip follows the text if it changes);
// - on a touch screen (no hover, no tooltips): pressing and holding it shows its whole text
//   in a bubble; a tap anywhere, or scrolling, closes it. The hold isn't a tap: the card
//   it's on doesn't open.

const MARK = 'data-fulltext'; // a tooltip set here (kept up to date; never one of yours)
const HOLD_MS = 500;
const MOVE_PX = 10; // a finger that moves this far is scrolling, not holding

function cut(el: HTMLElement): boolean {
	const s = getComputedStyle(el);
	const clips =
		s.textOverflow === 'ellipsis' ||
		(s.getPropertyValue('-webkit-line-clamp') || 'none') !== 'none' ||
		/(hidden|clip)/.test(s.overflowX + s.overflowY);
	return clips && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1);
}

/** The hovered or held text, or the box around it that cuts it (a few levels up). */
function cutAt(target: EventTarget | null): HTMLElement | null {
	let el = target instanceof HTMLElement ? target : null;
	for (let i = 0; el && i < 4; i++, el = el.parentElement) {
		if (el.matches('input, textarea, select, option, body, main')) return null;
		if (cut(el)) return el;
	}
	return null;
}

const textOf = (el: HTMLElement) => el.innerText.replace(/\s+/g, ' ').trim();

// ---- mouse: a tooltip ----------------------------------------------------------------------

function onHover(e: Event) {
	const el = cutAt(e.target);
	if (!el) return;
	if (el.getAttribute('title') && !el.hasAttribute(MARK)) return; // its own tooltip
	const text = textOf(el);
	if (text) {
		el.setAttribute('title', text);
		el.setAttribute(MARK, '');
	}
}

// ---- touch: press and hold, a bubble -----------------------------------------------------

let bubble: HTMLDivElement | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;
let start: { x: number; y: number } | null = null;
let swallowClick = false; // the hold showed a bubble: its finger lifting isn't a tap

function close() {
	bubble?.remove();
	bubble = null;
}

function show(el: HTMLElement) {
	const text = textOf(el);
	if (!text) return;
	close();
	const b = document.createElement('div');
	b.setAttribute('role', 'tooltip');
	b.textContent = text;
	Object.assign(b.style, {
		position: 'fixed',
		zIndex: '1000',
		maxWidth: 'min(28rem, calc(100% - 24px))',
		padding: '0.5rem 0.7rem',
		borderRadius: '8px',
		background: 'var(--surface-2)',
		color: 'var(--text)',
		border: '1px solid var(--border)',
		boxShadow: 'var(--shadow, 0 6px 20px rgb(0 0 0 / 0.35))',
		fontSize: '0.9rem',
		lineHeight: '1.4',
		overflowWrap: 'anywhere',
		pointerEvents: 'none'
	});
	document.body.appendChild(b);
	// under the text, or above it when there's no room; kept on screen sideways
	const r = el.getBoundingClientRect();
	const width = document.documentElement.clientWidth;
	const height = document.documentElement.clientHeight;
	const left = Math.max(12, Math.min(r.left, width - b.offsetWidth - 12));
	const below = r.bottom + 6;
	const top = below + b.offsetHeight > height - 8 ? Math.max(8, r.top - b.offsetHeight - 6) : below;
	b.style.left = `${left}px`;
	b.style.top = `${top}px`;
	bubble = b;
}

function onDown(e: PointerEvent) {
	close();
	clearTimeout(timer);
	if (e.pointerType !== 'touch') return;
	const el = cutAt(e.target);
	if (!el) return;
	start = { x: e.clientX, y: e.clientY };
	timer = setTimeout(() => {
		show(el);
		swallowClick = true;
	}, HOLD_MS);
}

function onMove(e: PointerEvent) {
	if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > MOVE_PX) {
		clearTimeout(timer);
		start = null;
	}
}

function onUp() {
	clearTimeout(timer);
	start = null;
}

function onClick(e: MouseEvent) {
	if (!swallowClick) return;
	swallowClick = false;
	e.preventDefault();
	e.stopPropagation();
}

function onMenu(e: Event) {
	if (bubble) e.preventDefault(); // (the phone's own long-press menu: not over the bubble)
}

/** Once, at start: on every page from then on. */
export function showFullTextOnHover(): () => void {
	const opts = { passive: true } as const;
	document.addEventListener('mouseover', onHover, opts);
	document.addEventListener('pointerdown', onDown, opts);
	document.addEventListener('pointermove', onMove, opts);
	document.addEventListener('pointerup', onUp, opts);
	document.addEventListener('pointercancel', onUp, opts);
	document.addEventListener('click', onClick, true);
	document.addEventListener('contextmenu', onMenu);
	window.addEventListener('scroll', close, opts);
	return () => {
		document.removeEventListener('mouseover', onHover);
		document.removeEventListener('pointerdown', onDown);
		document.removeEventListener('pointermove', onMove);
		document.removeEventListener('pointerup', onUp);
		document.removeEventListener('pointercancel', onUp);
		document.removeEventListener('click', onClick, true);
		document.removeEventListener('contextmenu', onMenu);
		window.removeEventListener('scroll', close);
		close();
	};
}
