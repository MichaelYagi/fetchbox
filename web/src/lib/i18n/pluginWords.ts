// Running plugins' words in the reader's language (each plugin's translations), loaded
// when someone reads Fetchbox in a language other than English.
import { get } from '../api.ts';
import { setPluginWords } from './serverText.ts';

export async function loadPluginWords(lang: string): Promise<void> {
	if (lang === 'en') return;
	try {
		const r = await get<{ language: string; rules: [string, string][] }>('/plugins/translations', { language: lang });
		setPluginWords(lang, r.rules);
	} catch {
		// a requester (no plugins:read) or an older server: plugins' words stay English
	}
}
