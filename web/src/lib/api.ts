// Typed access to the Fetchbox API. Types come from the OpenAPI document
// (`npm run gen` regenerates src/lib/schema.d.ts).
import type { components } from './schema.d.ts';
import { tx } from './i18n/index.svelte.ts';
import { srv } from './i18n/serverText.ts';

export type S = components['schemas'];
export type Title = S['TitleOut'];
export type Wanted = S['WantedOut'];
export type Download = S['DownloadOut'];

export class ApiError extends Error {
	constructor(
		public status: number,
		message: string,
		public slug: string | null = null,
		public fields: { field: string; message: string }[] = []
	) {
		super(message);
	}
}

/** Raised for 401 so the layout can send the user to sign in. */
export class SignedOut extends ApiError {}

function csrf(): string {
	const m = document.cookie.match(/(?:^|;\s*)fb_csrf=([^;]+)/);
	return m ? decodeURIComponent(m[1]) : '';
}

type Query = Record<string, string | number | boolean | null | undefined>;

// Browsers pause or cut requests in a tab you're not looking at (and phones do it more):
// a request that only reads is tried again rather than shown as "can't reach". While the tab
// is hidden it waits for you to come back; while it's shown, two more tries.
const RETRY_WAITS = [500, 1000];
const shown = (): Promise<void> =>
	typeof document === 'undefined' || document.visibilityState === 'visible'
		? Promise.resolve()
		: new Promise((resolve) => {
				const back = () => {
					if (document.visibilityState !== 'visible') return;
					document.removeEventListener('visibilitychange', back);
					resolve();
				};
				document.addEventListener('visibilitychange', back);
			});
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function api<T>(
	method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
	path: string,
	opts: { body?: unknown; query?: Query; etag?: string } = {}
): Promise<T> {
	const headers: Record<string, string> = { Accept: 'application/json' };
	if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
	if (method !== 'GET') headers['X-CSRF-Token'] = csrf();
	if (opts.etag) headers['If-Match'] = opts.etag;
	const qs = new URLSearchParams();
	for (const [k, v] of Object.entries(opts.query ?? {})) {
		if (v !== null && v !== undefined && v !== '') qs.set(k, String(v));
	}
	const url = `/api/v1${path}${qs.size ? `?${qs}` : ''}`;
	let r: Response | null = null;
	const send = () =>
		fetch(url, {
			method,
			headers,
			credentials: 'same-origin',
			body: opts.body === undefined ? undefined : JSON.stringify(opts.body)
		});
	// a change (POST, PATCH, DELETE…) isn't sent again: it may have arrived already
	const waits = method === 'GET' ? RETRY_WAITS : [];
	for (let attempt = 0; r === null; attempt++) {
		try {
			r = await send();
		} catch {
			if (method === 'GET' && typeof document !== 'undefined' && document.visibilityState !== 'visible') {
				await shown(); // a hidden tab's request: again once you're back (not counted)
				continue;
			}
			if (attempt >= waits.length)
				// the browser's own "Failed to fetch" says nothing useful
				throw new ApiError(0, tx.cant_reach_fetchbox, null, []);
			await pause(waits[attempt]);
		}
	}
	if (r.status === 204) return undefined as T;
	const text = await r.text();
	const data = text ? JSON.parse(text) : null;
	if (!r.ok) {
		const p = (data ?? {}) as Partial<S['Problem']> & { type?: string };
		const slug = p.type ? (p.type.split('/').pop() ?? null) : null;
		const fields = (p.errors ?? []).map((e) => ({ field: e.field, message: e.message }));
		const message =
			fields.length > 0
				? fields.map((f) => f.message).join('; ')
				: (p.detail ?? p.title ?? `HTTP ${r.status}`);
		const E = r.status === 401 ? SignedOut : ApiError;
		throw new E(r.status, srv(message), slug, fields.map((f) => ({ ...f, message: srv(f.message) })));
	}
	return data as T;
}

export const get = <T>(path: string, query?: Query) => api<T>('GET', path, { query });
/** POST a file as multipart form data (field "file"), same credentials as api(). */
export async function upload<T>(path: string, file: File): Promise<T> {
	const form = new FormData();
	form.append('file', file);
	const r = await fetch(`/api/v1${path}`, {
		method: 'POST',
		headers: { Accept: 'application/json', 'X-CSRF-Token': csrf() },
		credentials: 'same-origin',
		body: form
	});
	const data = (await r.text()) || 'null';
	const parsed = JSON.parse(data);
	if (!r.ok) throw new ApiError(r.status, srv(parsed?.detail ?? parsed?.title ?? `HTTP ${r.status}`), null, []);
	return parsed as T;
}
export const post = <T>(path: string, body?: unknown, query?: Query) =>
	api<T>('POST', path, { body, query });
export const put = <T>(path: string, body: unknown) => api<T>('PUT', path, { body });
export const patch = <T>(path: string, body: unknown, etag?: string) =>
	api<T>('PATCH', path, { body, etag });
export const del = (path: string, query?: Query, etag?: string) =>
	api<void>('DELETE', path, { query, etag });

// ---- formatting ---------------------------------------------------------------------------

export function bytes(n: number | null | undefined): string {
	if (!n) return '—';
	const units = ['B', 'KB', 'MB', 'GB', 'TB'];
	let i = 0;
	let v = n;
	while (v >= 1000 && i < units.length - 1) {
		v /= 1000;
		i++;
	}
	return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

export function rate(n: number | null | undefined): string {
	return n ? `${bytes(n)}/s` : '—';
}

export function duration(s: number | null | undefined): string {
	if (s === null || s === undefined) return '—';
	if (s < 60) return tx.dur_seconds(Math.round(s));
	if (s < 3600) return tx.dur_minutes(Math.round(s / 60));
	if (s < 86400) return tx.dur_hours((s / 3600).toFixed(1));
	return tx.dur_days((s / 86400).toFixed(1));
}

export function ago(iso: string | null | undefined): string {
	if (!iso) return tx.time_never;
	const s = (Date.now() - new Date(iso).getTime()) / 1000;
	if (s < 0) return tx.time_in(duration(-s));
	if (s < 45) return tx.time_just_now;
	return tx.time_ago(duration(s));
}

// (getters: each read is in the current language)
export const STATE_LABELS: Record<string, string> = {
	get missing() {
		return tx.state_missing;
	},
	get searching() {
		return tx.state_searching;
	},
	get grabbed() {
		return tx.state_grabbed;
	},
	get downloading() {
		return tx.state_downloading;
	},
	get importing() {
		return tx.state_importing;
	},
	get acquired() {
		return tx.state_acquired;
	}
};
