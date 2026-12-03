// Media kinds as the pages show them: the same list as fetchbox.core.kinds on the server.
// Movies, TV and music are built in, always first and in this order. Plugin kinds join
// this list later (from the server), and the pages that read it show them the same way.

import { tx } from './i18n/index.svelte.ts';

export type CoreKind = 'movie' | 'series' | 'music';

export type MediaKind = {
	key: string;
	tab: string; // the Add page's tab: "TV shows"
	noun: string; // "Add a TV show"
	label: string; // a title's kind, capitalised: "TV show"
	plural: string; // "No TV shows found"
	placeholder: string; // the search box
	folder: string; // the add dialog's folder legend: "Show folder"
	possessive: string; // "looks like the show's own folder"
	profileMedia: 'video' | 'music'; // which quality profiles fit
	defaultProfile: string; // picked first when adding
};

// (getters: each read is in the current language)
export const CORE_KINDS: readonly (MediaKind & { key: CoreKind })[] = [
	{
		key: 'movie',
		get tab() {
			return tx.kind_movie_tab;
		},
		get noun() {
			return tx.kind_movie_noun;
		},
		get label() {
			return tx.kind_movie_label;
		},
		get plural() {
			return tx.kind_movie_plural;
		},
		get placeholder() {
			return tx.kind_movie_placeholder;
		},
		get folder() {
			return tx.kind_movie_folder;
		},
		get possessive() {
			return tx.kind_movie_possessive;
		},
		profileMedia: 'video',
		defaultProfile: '1080p'
	},
	{
		key: 'series',
		get tab() {
			return tx.kind_series_tab;
		},
		get noun() {
			return tx.kind_series_noun;
		},
		get label() {
			return tx.kind_series_label;
		},
		get plural() {
			return tx.kind_series_plural;
		},
		get placeholder() {
			return tx.kind_series_placeholder;
		},
		get folder() {
			return tx.kind_series_folder;
		},
		get possessive() {
			return tx.kind_series_possessive;
		},
		profileMedia: 'video',
		defaultProfile: '1080p'
	},
	{
		key: 'music',
		get tab() {
			return tx.kind_music_tab;
		},
		get noun() {
			return tx.kind_music_noun;
		},
		get label() {
			return tx.kind_music_label;
		},
		get plural() {
			return tx.kind_music_plural;
		},
		get placeholder() {
			return tx.kind_music_placeholder;
		},
		get folder() {
			return tx.kind_music_folder;
		},
		get possessive() {
			return tx.kind_music_possessive;
		},
		profileMedia: 'music',
		defaultProfile: 'Lossless'
	}
];

const BY_KEY = new Map<string, MediaKind>(CORE_KINDS.map((k) => [k.key, k]));

export function kindOf(key: string): MediaKind {
	const k = BY_KEY.get(key);
	if (!k) throw new Error(`${key}: not a media kind`);
	return k;
}

/** Which quality profiles fit a title of this kind. */
export function profileMedia(key: string): 'video' | 'music' {
	return BY_KEY.get(key)?.profileMedia ?? 'video';
}

/** A type's own profiles (each type has its own; a plugin's type: those of its media). */
export function ownProfiles<P extends { media: string; kind?: string | null }>(key: string, profiles: readonly P[]): P[] {
	const own = profiles.filter((p) => p.kind === key);
	return own.length ? own : profiles.filter((p) => p.media === profileMedia(key));
}

/** The quality profile a new title of this kind starts on: the one chosen in Settings >
 *  Download rules, else 1080p (Lossless for music), else the best (profiles come best
 *  first). The server picks the same (releases/rules.py, default_profile_id). */
export function defaultProfileId(
	key: string,
	profiles: readonly { id: string; name: string; media: string; kind?: string | null }[],
	rules?: object | null // Settings > Download rules (config.rules)
): string {
	const media = profileMedia(key);
	const mine = ownProfiles(key, profiles);
	const of = rules as Record<string, { default_profile_id?: string | null } | undefined> | null | undefined;
	const chosen = of?.[key]?.default_profile_id;
	if (chosen && mine.some((p) => p.id === chosen)) return chosen;
	const fallback = media === 'music' ? 'Lossless' : '1080p';
	return (mine.find((p) => p.name === fallback) ?? mine[0])?.id ?? '';
}
