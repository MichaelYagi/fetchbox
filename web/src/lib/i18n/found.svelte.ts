// Search results' and trending titles' names, overviews and posters in the reader's
// language (TMDB's, with a key), for showing only: what's added or requested keeps the
// English. English readers: nothing is fetched, everything as it is.
import { get } from '../api.ts';
import { i18n } from './index.svelte.ts';

type Found = { name?: string | null; overview?: string | null; poster_url?: string | null };
let found = $state<Record<string, Found>>({});
const asked = new Set<string>();
let askedIn = 'en';

type Ref = { kind?: string | null; tmdb_id?: number | null } | null | undefined;
const keyOf = (r: Ref) => (r && r.tmdb_id && (r.kind === 'movie' || r.kind === 'series') ? `${r.kind}:${r.tmdb_id}` : null);

/** Ask the server for these titles' words in the reader's language (once each). */
export async function loadFound(refs: Ref[]): Promise<void> {
	const lang = i18n.lang;
	if (lang === 'en') return;
	if (askedIn !== lang) {
		asked.clear();
		found = {};
		askedIn = lang;
	}
	const keys = [...new Set(refs.map(keyOf).filter((k): k is string => !!k && !asked.has(k)))];
	for (let i = 0; i < keys.length; i += 60) {
		const part = keys.slice(i, i + 60);
		part.forEach((k) => asked.add(k));
		try {
			const got = await get<Record<string, Found>>('/discovery/local', { language: lang, ids: part.join(',') });
			if (i18n.lang === lang) found = { ...found, ...got };
		} catch {
			// no TMDB key, or an older server: English
		}
	}
}

/** What's known of this title in the reader's language (nothing in English). */
export function local(r: Ref): Found | undefined {
	const k = keyOf(r);
	return k && i18n.lang !== 'en' ? found[k] : undefined;
}
