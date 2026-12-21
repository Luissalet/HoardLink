# Hoard Window

The desktop window the Hoard Hub opens for every app: the app's own UI under
a 36 px title bar that takes the app's colours, with the native Windows
caption buttons (Snap layouts included) drawn over its right edge. It is one
small Electron program shared by every app; nothing is packaged per app.

```
npm install            # once, inside this folder (Electron ~110 MB)
npx electron . --hoard-url=http://127.0.0.1:5181/ --hoard-id=links --hoard-name="Links Hoard" --hoard-icon=..\app-icon.png
```

The hub uses it automatically when `shell/node_modules/electron` exists
(`window_engine: auto`); otherwise it falls back to a Chromium `--app`
window. Set `window_engine` to `shell` or `chromium` in `data/hub.json` to
force one.

The Hub window restores its write session on each page load. Its main process
reads the Hub launcher credential from the data directory and requests a
single-use ticket. Only the ticket passes to the Hub page. If a write needs a
new session, **Restore session** keeps the current page and note in place.

What the window does:

- **Colours** — read from the page after every load: `--hoard-deep`,
  `--hoard-text`, `--hoard-accent` from the shared Hoard theme
  (`hoard_link/ui/hoard-theme.css`), else `<meta name="theme-color">`, else
  the body background.
- **Menu** (the ☰ button) — reload, back/forward, home, zoom, open in the
  browser, copy the address, always on top, developer tools, close.
- **One window per app** — each app gets its own profile folder
  (`--user-data-dir`, the hub passes `data/profiles/<id>`), its own taskbar
  group and icon; launching it again focuses the open window. Size,
  position, maximised state and zoom are remembered per app.
- **Notification area** (Hub only) — closing the Hub window hides it next to
  the clock, with the Hub still running. Click the icon to bring it back;
  right-click, **Cerrar Hoard Hub** stops the Hub, asking first when there is
  work under way. The other apps close as usual.
- **Taskbar pin** (Windows) — every window can be pinned. The pin keeps the
  app's name and icon and brings back the right thing: the Hub's pin opens
  the Hub (starting it when it is not running); an app's pin asks the Hub to
  open that app, starting both when needed (`hoard_link/hub/relaunch.py`,
  passed as `--hoard-relaunch`).
- **Links** — same-origin links stay in the window; anything else opens in
  the default browser.
- Pages can tell they run inside it: `window.hoardWindow` exists and
  `<html data-hoard-window="1">` is set.
- **Drag files out** — `window.hoardWindow.startDrag(path)`, called from a
  `dragstart` handler after `preventDefault()`, drags a local file as a real
  file, so chats, mail and Explorer accept the drop.

## Ambient views

`panels.cjs` is a second program in the same folder, started by the Hub as
`electron . --hoard-panels=<hub url> --user-data-dir=<data>/profiles/_panels`.
It draws the views of [Screens](../docs/facets/screens.md), one frameless
window for each, without focus, taskbar button or GPU, where the Hub says. It
ends when there is nothing to draw or the Hub is gone. Its log is
`hoard-panels.log` in that profile.

## Testing the Hub window

For an isolated checkout, set `HOARD_WINDOW_TEST_ELECTRON` to the installed
Electron executable before running `tests/hub/test_window_shell.py`. The
upgrade test measures the notice and title before and after scrolling at
desktop and mobile widths in both languages. It then reopens the hidden
window and verifies that writes work again. Use Chrome through Playwright
in headless mode to capture images of the Hub page.
