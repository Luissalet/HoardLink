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

- **At once.** Starting the Hub opens its window before the Hub is read
  (`hoard_link/hub/first_window.py`). While nothing answers, the window shows
  the shape of the page, what it is waiting for and for how long
  (`pages/wait.html`), and loads the page as soon as it is there. An app that
  is off offers to start it; a Hub that is off is started by its own window.
  The window never starts a second Hub: it looks at the port first and tries
  once a minute at most.
- **One bar.** A page of the shared theme whose own header (`.h-barra.h-arriba`,
  or `data-hoard-titlebar`) spans the window gets the whole of it: its header
  is the title bar, dragged and double-clicked like any other, with the
  window's menu (**…**) next to the system's buttons. Buttons, fields and
  links inside it stay buttons. Any other page goes under a 36 px bar in its
  own colours. `<html data-hoard-joined>` and `--hoard-window-right` tell the
  page.
- **Glass.** On Windows 11 the window is drawn over a blurred desktop
  (acrylic) when the page's theme knows how to stand on it (`--hoard-vidrio`).
  The page learns it from `<html data-hoard-glass="acrylic">` and from
  `hoardWindow.glass()` / `onGlass(fn)`, and then only tints its panels. With
  the system's transparency off, high contrast, on battery, on an older
  Windows or in a remote session of few colours, the window is opaque as
  before. Light or dark follow the system.
- **Colours** — read from the page after every load: the shared theme's
  variables, else `<meta name="theme-color">`, else the body background.
- **Menu** (the **…** or ☰ button, or right click on the title) — reload,
  back/forward, start page, zoom, open in the browser, copy the address,
  always on top, developer tools, close.
- **One window per app** — each app gets its own profile folder
  (`--user-data-dir`, the hub passes `data/profiles/<id>`), its own taskbar
  group and icon; launching it again shows the open window, and goes to the
  address it was given when it is one thing of the app.
- **Small windows** — a page of an app can have a window beside the main one
  (`--hoard-window=<key>`), in the same process and session, with its own name,
  icon, size, place and taskbar button. The mini apps of Faustus open like
  this. The process ends with its last window.
- **Its place** — size, position and maximised state are kept for each set of
  monitors as soon as the window rests, and zoom for each app. A monitor that
  hangs somewhere else is followed; without it, the window opens whole on the
  first one (`lib/places.cjs`).
- **Notification area** (Hub only) — closing the Hub window hides it next to
  the clock, with the Hub still running. Click the icon to bring it back;
  right-click, **Cerrar Hoard Hub** stops the Hub, asking first when there is
  work under way. The other apps close as usual.
- **Capture shortcut** (Hub only) — `Ctrl+Alt+G`, in any program, opens a
  small window over the others where anything can be written, dropped or
  recorded and the Hub says where it goes. What is on the clipboard (a
  screenshot, a text, a copied file) is shown there and only sent when asked.
  It works while the Hub window is open or next to the clock. Another key goes
  in the Hub's `outside.json`: `"capture_keys": "Control+Alt+N"`.
- **Over any program** (Hub only) — `Ctrl+Alt+K` opens the palette with what
  is chosen in the program in front, and Escape gives it the keyboard back
  (`lib/palette.cjs`). Something dragged to the edge of the screen brings the
  tray out (`lib/edge.cjs`). A press on the icon next to the clock opens what
  waits, to answer it there; the icon has a mark while something does
  (`lib/panel.cjs`). Settings, routes and tools:
  [docs/facets/outside.md](../docs/facets/outside.md).
- **What Electron cannot ask Windows** is in `win/helper.py` and
  `win/win32.py`, a small process of the Hub's own interpreter that ends with
  the window: which window is in front, the files or the text chosen in it,
  giving it the focus back, a drag near an edge, a game on the whole screen
  (then the keys rest). Without it the palette opens empty and the rest works.
  `HOARD_DESK=<file.py>` puts another desk in its place; `test/desk_x11.py`
  is one for Linux.
- **Taskbar pin** (Windows) — every window can be pinned. The pin keeps the
  app's name and icon and brings back the right thing: the Hub's pin opens
  the Hub (starting it when it is not running); an app's pin asks the Hub to
  open that app, starting both when needed (`hoard_link/hub/relaunch.py`,
  passed as `--hoard-relaunch`).
- **Links** — same-origin links stay in the window; anything else opens in
  the default browser.
- Pages can tell they run inside it: `window.hoardWindow` exists and
  `<html data-hoard-window="1">` is set.
- **Dropped files** — `window.hoardWindow.pathsOf(files)` tells where each file
  of a drop is on this computer (`''` for one that is on no disk), so the tray
  keeps it where it is instead of a copy.
- **Drag files out** — `window.hoardWindow.startDrag(path)`, called from a
  `dragstart` handler after `preventDefault()`, drags a local file as a real
  file, so chats, mail and Explorer accept the drop.

## The files

`main.cjs` starts it and answers for the Hub; `lib/window.cjs` is the window,
`lib/hub.cjs` how it talks to the Hub, `lib/places.cjs` where it opens,
`lib/glass.cjs` whether there is glass, `lib/words.cjs` the language (the
Hub's, else the system's). `preload-app.cjs` is what an app sees.

## Ambient views

`panels.cjs` is a second program in the same folder, started by the Hub as
`electron . --hoard-panels=<hub url> --user-data-dir=<data>/profiles/_panels`.
It draws the views of [Screens](../docs/facets/screens.md), one frameless
window for each, without focus, taskbar button or GPU, where the Hub says. It
ends when there is nothing to draw or the Hub is gone. Its log is
`hoard-panels.log` in that profile.

## Tests

`node --test shell/test/*.test.cjs` tries what needs no window. For the rest:

For an isolated checkout, set `HOARD_WINDOW_TEST_ELECTRON` to the installed
Electron executable before running `tests/hub/test_window_shell.py`. The
upgrade test measures the notice and title before and after scrolling at
desktop and mobile widths in both languages. It then reopens the hidden
window and verifies that writes work again. Use Chrome through Playwright
in headless mode to capture images of the Hub page.
