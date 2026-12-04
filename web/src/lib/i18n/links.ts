// Links to other sites in the reader's language, where the site takes it in the link
// (TMDB ?language=ja-JP, YouTube hl=, Wikidata uselang=). English: the link as it is.
import { i18n } from './index.svelte.ts';

const TMDB_TAGS: Record<string, string> = { ja: 'ja-JP' };

export function localUrl<T extends string | null | undefined>(url: T): T {
	const lang = i18n.lang;
	if (!url || lang === 'en') return url;
	try {
		const u = new URL(url);
		if (u.hostname === 'www.themoviedb.org') u.searchParams.set('language', TMDB_TAGS[lang] ?? lang);
		else if (/(^|\.)youtube\.com$/.test(u.hostname) || u.hostname === 'youtu.be') u.searchParams.set('hl', lang);
		else if (u.hostname === 'www.wikidata.org') u.searchParams.set('uselang', lang);
		else return url;
		return u.toString() as T;
	} catch {
		return url;
	}
}
