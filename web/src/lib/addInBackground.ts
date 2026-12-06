// Adding any kind of title (a movie, a show, an artist, a song or album, a plugin kind's
// title) the same way: Fetchbox checks it at once and adds it in the background, asking its
// source again later when that's busy or down. Add follows it and opens its page once it's
// in, as adding always did; closed before then, it carries on (the bell says if it can't).
import { ApiError, get, post, type S } from './api.ts';

export type Added =
	| { titleId: string } // added: open its page
	| { queued: true } // still being added: say so, carry on
	| { failed: string }; // its source said no (it doesn't know it): show why

/** Queue the add (``path`` is the kind's add endpoint, ``body`` what it takes) and follow
 * it while ``watching()`` (the dialog still open). Refused at once (already in the library,
 * a bad choice): thrown, as an ApiError. */
export async function addInBackground(path: string, body: unknown, name: string, watching: () => boolean = () => true): Promise<Added> {
	const { job_id } = await post<S['QueuedOut']>(path, body, { background: 'true', name });
	return follow(job_id, watching);
}

/** Watching for a few seconds only (a button's work: the page shows the rest when it's done). */
export const forAWhile = (ms = 8000): (() => boolean) => {
	const until = Date.now() + ms;
	return () => Date.now() < until;
};

/** Follow a queued add until it's done (its title's page next), or until ``watching()``
 * says no one's waiting any more (the dialog closed: it carries on in the background). */
export async function follow(jobId: string, watching: () => boolean = () => true): Promise<Added> {
	const started = Date.now();
	while (watching()) {
		// quickly at first (most are done in a second or two), then gently
		await new Promise((ok) => setTimeout(ok, Date.now() - started < 5000 ? 400 : 1500));
		let job: S['JobOut'];
		try {
			job = await get<S['JobOut']>(`/jobs/${jobId}`);
		} catch (err) {
			if (err instanceof ApiError && err.status === 403) return { queued: true }; // (can't read jobs)
			continue;
		}
		const result = (job.result ?? {}) as { title_id?: string; added?: boolean; why?: string };
		if (job.status === 'succeeded' && result.title_id) return { titleId: result.title_id };
		if (job.status === 'succeeded' && result.added === false) return { failed: result.why ?? '' };
		if (job.status === 'failed') return { failed: job.error ?? '' };
	}
	return { queued: true };
}
