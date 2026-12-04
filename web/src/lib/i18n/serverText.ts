// Text the server writes (in English: health checks, release rejections, import problems,
// errors, the activity log) in the reader's language. The server and its API stay as they
// are: a known message is matched here and reworded, anything else is shown as the server
// wrote it. In English nothing is touched.
//
// A rule is the server's English with {placeholders} for its values, and the same with
// the values placed in the other language. tests/test_server_text.py checks that every
// English rule still exists in the server's code, so a changed message is noticed.

import { i18n, tx } from './index.svelte.ts';

type Rule = { re: RegExp; names: string[]; out: string };

// a value: anything (the server's rules); a plugin's values never span its joins (" · ",
// "; ", ": "), so "{a} of {b}" reads "English: 8 of 8 · all there" piece by piece
const ANY = '([\\s\\S]*?)';
const ONE_PIECE = '((?:(?! · |; |: )[\\s\\S])*?)';
function compile(rules: [string, string][], value = ANY): Rule[] {
	return rules.map(([en, out]) => {
		const names: string[] = [];
		const re = en
			.split(/(\{\w+\})/)
			.map((part) => {
				const m = part.match(/^\{(\w+)\}$/);
				if (m) {
					names.push(m[1]);
					return value;
				}
				return part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
			})
			.join('');
		return { re: new RegExp(`^${re}$`), names, out };
	});
}

const RULES: Record<string, Rule[]> = {};
let pluginRules: { lang: string; rules: Rule[] } = { lang: 'en', rules: [] };
function rules(lang: string): Rule[] {
	void i18n.revision; // (plugins' words may arrive later)
	const pack = i18n.pack;
	const own = lang !== 'en' && i18n.lang === lang ? (RULES[lang] ??= compile(pack.server)) : [];
	return pluginRules.lang === lang ? [...pluginRules.rules, ...own] : own;
}

/** Running plugins' words in ``lang`` (their translations), from the server. */
export function setPluginWords(lang: string, pairs: [string, string][]): void {
	pluginRules = { lang, rules: compile(pairs, ONE_PIECE) };
	i18n.touch();
}

function fill(out: string, names: string[], values: string[]): string {
	return out.replace(/\{(\w+)\}/g, (all, n) => {
		const i = names.indexOf(n);
		return i < 0 ? all : srv(values[i]);
	});
}

function one(text: string, list: Rule[]): string | null {
	for (const r of list) {
		const m = r.re.exec(text);
		if (m) return fill(r.out, r.names, m.slice(1));
	}
	return null;
}

/** A message from the server, in the reader's language (as written when unknown). */
export function srv(text: string | null | undefined): string {
	if (text == null || text === '') return text ?? '';
	const lang = i18n.lang;
	if (lang === 'en') return text;
	const list = rules(lang);
	const whole = one(text, list);
	if (whole !== null) return whole;
	// several messages joined ("English: added · French: waiting"): each piece on its own,
	// the outermost joins first
	return joined(text, list, 0) ?? text;
}

const JOINS = [' · ', '; ', ': '];
function joined(text: string, list: Rule[], from: number): string | null {
	for (let j = from; j < JOINS.length; j++) {
		const sep = JOINS[j];
		if (!text.includes(sep)) continue;
		const parts = text.split(sep).map((p) => one(p, list) ?? joined(p, list, j + 1));
		if (parts.some((d) => d !== null)) {
			const raw = text.split(sep);
			return parts.map((p, i) => p ?? raw[i]).join(sep === '; ' ? '。' : sep === ': ' ? '：' : sep);
		}
	}
	return null;
}

/** An activity entry, worded from its event (type and values) in the reader's language;
 *  the server's own line in English, or for an event not known here. */
export function activityLine(e: { category: string; action: string; message: string; data: Record<string, unknown> }): string {
	if (i18n.lang === 'en') return e.message;
	const template = i18n.pack.activity[`${e.category}.${e.action}`];
	if (!template) return srv(e.message);
	return template.replace(/\{(\w+)\}/g, (_, k) => {
		const v = e.data?.[k];
		if (v === undefined || v === null) return '?';
		if (typeof v === 'boolean') return v ? tx.value_on : tx.value_off;
		return srv(String(v));
	});
}

/** A plugin's media kind with its words (name, plural, levels) in the reader's language. */
export function localKind<T extends { name: string; plural: string; levels: string[] }>(k: T): T {
	return {
		...k,
		get name() {
			return srv(k.name);
		},
		get plural() {
			return srv(k.plural);
		},
		get levels() {
			return k.levels.map((l) => srv(l));
		}
	};
}
