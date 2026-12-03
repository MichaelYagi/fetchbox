// The language Fetchbox is read in: English unless someone chooses another (kept with
// their account; signed out, the last choice on this browser). Messages are typed: en.ts is
// the source (its text is the app's English, word for word), and every other language must
// have each message, with the same parameters, or the type check fails.
//
// In a component: `import { tx } from '#lib/i18n/index.svelte.ts'`, then `{tx.nav_library}`
// or `{tx.files_checked(n)}`. Reading `tx` follows the language: switching re-renders.

import { en, type Messages } from './en.ts';

export const LANGUAGES = [
	{ code: 'en', name: 'English' },
	{ code: 'ja', name: '日本語' }
] as const;
export type Lang = (typeof LANGUAGES)[number]['code'];

const KEY = 'fetchbox.language'; // this browser's last choice (for the signed-out pages)

let current = $state<Lang>('en');
let revision = $state(0); // more words arrived (plugins'): what reads them shows them
let loaded = $state.raw<Partial<Record<Lang, Messages>>>({ en });

async function load(lang: Lang): Promise<Messages> {
	if (loaded[lang]) return loaded[lang]!;
	// other languages load only when chosen: English costs nothing extra
	const m = lang === 'ja' ? (await import('./ja.ts')).ja : en;
	loaded = { ...loaded, [lang]: m };
	return m;
}

/** The messages, in the current language. */
export const tx: Messages = new Proxy({} as Messages, {
	get: (_, key: string) => {
		const m = loaded[current] ?? en;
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
