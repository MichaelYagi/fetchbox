// The language Fetchbox is read in: English unless someone chooses another (kept with
// their account; signed out, the last choice on this browser). Messages are typed: en.ts is
// the source (its text is the app's English, word for word), and every other language must
// have each message, with the same parameters, or the type check fails.
//
// In a component: `import { tx } from '#lib/i18n/index.svelte.ts'`, then `{tx.nav_library}`
// or `{tx.files_checked(n)}`. Reading `tx` follows the language: switching re-renders.

import { en, type Messages } from './en.ts';

// Adding a language (docs/translating.md): an entry here (its name in itself, and TMDB's
// tag for it: links open there in it), its folder (xx/messages.ts, typed against en.ts,
// and xx/serverText.ts, the server's text in it) and its pack below; the server's side is
// fetchbox.core.reading and fetchbox.core.lang. tests/test_languages.py checks they agree.
export const LANGUAGES = [
	{ code: 'en', name: 'English', tmdb: 'en-US' },
	{ code: 'ja', name: '日本語', tmdb: 'ja-JP' }
] as const;
export type Lang = (typeof LANGUAGES)[number]['code'];

/** A language's words: its messages, and the server's text in it (rules, activity log). */
export type Pack = { messages: Messages; server: [string, string][]; activity: Record<string, string> };
const ENGLISH: Pack = { messages: en, server: [], activity: {} };
// every other language's pack, loaded only when someone chooses it (a language missing
// here is a type error)
const PACKS: Record<Exclude<Lang, 'en'>, () => Promise<Pack>> = {
	ja: async () => {
		const [m, s] = await Promise.all([import('./ja/messages.ts'), import('./ja/serverText.ts')]);
		return { messages: m.ja, server: s.SERVER_JA, activity: s.ACTIVITY_JA };
	}
};

const KEY = 'fetchbox.language'; // this browser's last choice (for the signed-out pages)

let current = $state<Lang>('en');
let revision = $state(0); // more words arrived (plugins'): what reads them shows them
let loaded = $state.raw<Partial<Record<Lang, Pack>>>({ en: ENGLISH });

async function load(lang: Lang): Promise<Pack> {
	if (loaded[lang]) return loaded[lang]!;
	// other languages load only when chosen: English costs nothing extra
	const p = lang === 'en' ? ENGLISH : await PACKS[lang]();
	loaded = { ...loaded, [lang]: p };
	return p;
}

/** The messages, in the current language. */
export const tx: Messages = new Proxy({} as Messages, {
	get: (_, key: string) => {
		const m = loaded[current]?.messages ?? en;
		return (m as Record<string, unknown>)[key] ?? (en as Record<string, unknown>)[key];
	}
});

export const i18n = {
	get lang(): Lang {
		return current;
	},
	/** Read where words that arrive later are used (plugins'), to show them once they do. */
	get revision(): number {
		return revision;
	},
	touch(): void {
		revision++;
	},
	/** The current language's pack (the server's text in it), once loaded. */
	get pack(): Pack {
		return loaded[current] ?? ENGLISH;
	},
	/** TMDB's tag for the current language ("ja-JP"). */
	get tmdb(): string {
		return LANGUAGES.find((l) => l.code === current)?.tmdb ?? 'en-US';
	},
	/** For Intl (dates, numbers): undefined in English, so English looks as it always has. */
	get locale(): string | undefined {
		return current === 'en' ? undefined : current;
	},
	async use(lang: string | null | undefined): Promise<void> {
		const next: Lang = LANGUAGES.some((l) => l.code === lang) ? (lang as Lang) : 'en';
		await load(next);
		current = next;
		try {
			localStorage.setItem(KEY, next);
		} catch {
			// private window: fine, the account keeps it
		}
		if (typeof document !== 'undefined') document.documentElement.lang = next;
	},
	/** Before anyone is signed in: this browser's last choice, else English. */
	async fromBrowser(): Promise<void> {
		let saved: string | null = null;
		try {
			saved = localStorage.getItem(KEY);
		} catch {
			saved = null;
		}
		if (saved && saved !== current) await this.use(saved);
	}
};
