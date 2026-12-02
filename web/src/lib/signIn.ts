// Signing in as a requester (friends and family): with Plex (approve Fetchbox on plex.tv,
// in a new tab, while this page waits), or with a Jellyfin or Emby account.
import { post, type S } from './api.ts';

/** Who may do what: an admin holds every scope; a requester only their requests'. */
export function isAdmin(me: S['Me'] | null | undefined): boolean {
	return !!me && me.scopes.includes('*');
}

/**
 * Plex: a PIN, plex.tv's page opened for it, then `finish` asked every 2 s until Plex says
 * it's approved (or ten minutes pass, or `cancelled()` says stop).
 */
export async function withPlex(
	finish: (pinId: number) => Promise<S['SignedIn']>,
	cancelled: () => boolean = () => false
): Promise<S['SignedIn'] | null> {
	const tab = window.open('', '_blank'); // opened now: a popup blocker allows it
	const pin = await post<S['PinOut']>('/sign-in/plex', {});
	if (tab) tab.location.href = pin.url;
	else window.open(pin.url, '_blank');
	const until = Date.now() + 10 * 60_000;
	while (Date.now() < until && !cancelled()) {
		await new Promise((r) => setTimeout(r, 2000));
		const got = await finish(pin.pin_id);
		if (!got.waiting) {
			try {
				tab?.close();
			} catch {
				/* (another origin by now: the person closes it) */
			}
			return got;
		}
	}
	return null;
}
