// Text the server writes (in English: health checks, release rejections, import problems,
// errors, the activity log) in the reader's language. The server and its API stay as they
// are: a known message is matched here and reworded, anything else is shown as the server
// wrote it. In English nothing is touched.
//
// A rule is the server's English with {placeholders} for its values, and the same with
// the values placed in the other language. tests/test_server_text.py checks that every
// English rule still exists in the server's code, so a changed message is noticed.

import { i18n } from './index.svelte.ts';
import { ACTIVITY_JA, SERVER_JA } from './server_ja.ts';

type Rule = { re: RegExp; names: string[]; out: string };

function compile(rules: [string, string][]): Rule[] {
	return rules.map(([en, out]) => {
		const names: string[] = [];
		const re = en
			.split(/(\{\w+\})/)
			.map((part) => {
				const m = part.match(/^\{(\w+)\}$/);
				if (m) {
					names.push(m[1]);
					return '([\\s\\S]*?)';
				}
				return part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
			})
			.join('');
		return { re: new RegExp(`^${re}$`), names, out };
	});
}

const RULES: Record<string, Rule[]> = {};
function rules(lang: string): Rule[] {
	if (lang !== 'ja') return [];
	return (RULES[lang] ??= compile(SERVER_JA));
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
	// several messages joined: each on its own
	for (const sep of ['; ', ': ', ' · ']) {
		if (!text.includes(sep)) continue;
		const parts = text.split(sep);
		const done = parts.map((p) => one(p, list));
		if (done.some((d) => d !== null)) return parts.map((p, i) => done[i] ?? p).join(sep === '; ' ? '。' : sep);
	}
	return text;
}

/** An activity entry, worded from its event (type and values) in the reader's language;
 *  the server's own line in English, or for an event not known here. */
export function activityLine(e: { category: string; action: string; message: string; data: Record<string, unknown> }): string {
	if (i18n.lang === 'en') return e.message;
	const template = ACTIVITY_JA[`${e.category}.${e.action}`];
	if (!template) return srv(e.message);
	return template.replace(/\{(\w+)\}/g, (_, k) => {
		const v = e.data?.[k];
		if (v === undefined || v === null) return '?';
		if (typeof v === 'boolean') return v ? 'オン' : 'オフ';
		return srv(String(v));
	});
}
