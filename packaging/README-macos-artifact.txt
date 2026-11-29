Open the .dmg and drag Fetchbox to Applications, then open it from there. It runs in
the menu bar (the blue box icon at the top right, no Dock icon) and opens Fetchbox in
your browser. Click the icon to open Fetchbox again, pause downloads, stop or restart
it, open its data or logs folder, start it at login, or quit.

Fetchbox is signed with its own certificate, the same for every release, so after an
update macOS still knows it and keeps the folders you let it use (Downloads, a network
drive). It isn't Apple's, though, so the first time macOS says it "cannot be opened" or
"can't be checked for malicious software". Open System Settings > Privacy & Security and
click "Open Anyway" next to Fetchbox, or right-click the app > Open > Open.

At the Mac, once: installing and that first open, and allowing the folders it asks for.
macOS asks the first time Fetchbox uses each protected place (Downloads, Documents, a
network drive such as a NAS), which can be later than installing: when you first add a
library folder there. The question shows on the Mac's screen only.

From anywhere after that: updates included. In Settings > General, "Install" (shown
when a newer version is out) works from any browser that reaches Fetchbox, a phone or
another computer: the Fetchbox in the menu bar downloads it, replaces itself and starts
again, and no permission questions come back. The Mac has to be on and logged in with
Fetchbox running (its menu has "Start at login"). You're needed at the Mac again only to
allow a new protected place (a second network drive, say).

Your data is kept
in ~/Library/Application Support/Fetchbox. To uninstall, quit Fetchbox and move it to
the Bin; delete that folder too if you want your settings gone.
