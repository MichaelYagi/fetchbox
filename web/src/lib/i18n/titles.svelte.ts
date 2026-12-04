// Library titles' names and posters in the reader's language (fetched by the server in the
// background once someone reads Fetchbox in it). Shown in place of the title's own where
// there is one; English readers, and titles without one, see the title as it is.
import { get } from '../api.ts';

type Local = { name?: string | null; poster_url?: string | null };
let local = $state<Record<string, Local>>({});

export async function loadTitleNames(lang: string): Promise<void> {
	if (lang === 'en') {
		local = {};
		return;
	}
	try {
		local = await get<Record<string, Local>>('/titles/local', { language: lang });
	} catch {
		local = {}; // a requester (no media:read) or an older server: the titles' own
	}
}

/** A title's name for showing: in the reader's language where known. */
export function titleName(t: { id?: string | null; name: string }): string {
	return (t.id && local[t.id]?.name) || t.name;
}

/** A title's poster for showing: one in the reader's language where there is one. */
export function titlePoster<T extends string | null | undefined>(t: { id?: string | null; poster_url?: T }): T | string {
	return (t.id && local[t.id]?.poster_url) || (t.poster_url as T);
}
