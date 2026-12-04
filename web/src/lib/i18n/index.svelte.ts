// The language Fetchbox is read in: English unless someone chooses another (kept with
// their account; signed out, the last choice on this browser). Messages are typed: en.ts is
// the source (its text is the app's English, word for word), and every other language must
// have each message, with the same parameters, or the type check fails.
//
// In a component: `import { tx } from '#lib/i18n/index.svelte.ts'`, then `{tx.nav_library}`
// or `{tx.files_checked(n)}`. Reading `tx` follows the language: switching re-renders.

import { en, type Messages } from './en.ts';

// The other languages: one file each beside en.ts, named by the language's code (ja.ts,
// pt-BR.ts), found here on their own and loaded only when someone chooses one (English
// costs nothing extra). docs/translating.md; tests/test_languages.py checks each has its
// server file, src/fetchbox/core/lang/<code>.py.
type LanguageFile = {
	messages: Messages;
	server: [string, string][];
	activity: Record<string, string>;
	tmdb: string;
	style?: { fonts?: string; lineBreak?: string; wrap?: string };
};
const FILES = import.meta.glob<LanguageFile>(['./[a-z][a-z].ts', './[a-z][a-z]-[A-Z][A-Z].ts', '!./en.ts']);
const codeOf = (path: string) => path.slice(2, -3); // "./ja.ts" -> "ja"
const OTHERS = Object.keys(FILES).map(codeOf).sort();

export type Lang = string;
/** Each language by its code, named in itself ("日本語"; the browser's own names). */
export const LANGUAGES: { code: Lang; name: string }[] = [
	{ code: 'en', name: 'English' },
	...OTHERS.map((code) => ({ code, name: nameOf(code) }))
];
function nameOf(code: string): string {
	try {
		const n = new Intl.DisplayNames([code], { type: 'language' }).of(code) ?? code;
		return n.charAt(0).toLocaleUpperCase(code) + n.slice(1);
	} catch {
		return code;
	}
}

/** A language's words: its messages, the server's text in it (rules, activity log), TMDB's
 *  tag for it and how its text is set. */
export type Pack = LanguageFile;
const ENGLISH: Pack = { messages: en, server: [], activity: {}, tmdb: 'en-US' };

const KEY = 'fetchbox.language'; // this browser's last choice (for the signed-out pages)

let current = $state<Lang>('en');
let revision = $state(0); // more words arrived (plugins'): what reads them shows them
let loaded = $state.raw<Partial<Record<Lang, Pack>>>({ en: ENGLISH });

async function load(lang: Lang): Promise<Pack> {
	if (loaded[lang]) return loaded[lang]!;
	// other languages load only when chosen: English costs nothing extra
	const file = FILES[`./${lang}.ts`];
	const p = lang === 'en' || !file ? ENGLISH : await file();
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

// the page in the language: <html lang>, and its fonts and line breaking (app.css reads
// them while data-lang-style is set; English: none of it, the page as it always was)
function setStyle(lang: Lang, style: Pack['style']): void {
	const html = document.documentElement;
	html.lang = lang;
	const vars = { '--lang-fonts': style?.fonts, '--lang-line-break': style?.lineBreak, '--lang-wrap': style?.wrap };
	for (const [k, v] of Object.entries(vars)) {
		if (v) html.style.setProperty(k, v);
		else html.style.removeProperty(k);
	}
	if (style?.fonts) html.dataset.langStyle = '';
	else delete html.dataset.langStyle;
}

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
		return loaded[current]?.tmdb ?? 'en-US';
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
		if (typeof document !== 'undefined') setStyle(next, loaded[next]?.style);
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
