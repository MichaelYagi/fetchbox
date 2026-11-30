// A plugin's chooser (Subtitles' "Choose subtitles…"): its list in a dialog, one at a
// time. Opened by a plugin button; shown by <Chooser /> in the layout.

export type Opening = {
	plugin: string;
	addon: string;
	method: string;
	label: string;
	item: string;
	done: (message: string) => void; // what happened ('' when closed without choosing)
};

export const chooserState = $state<{ open: Opening | null }>({ open: null });

export function openChooser(o: Opening) {
	chooserState.open = o;
}
