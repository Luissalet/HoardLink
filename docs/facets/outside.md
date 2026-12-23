# The house outside its windows (`outside`)

Four things that work in any program, with no window of the family in front: the palette, the tray at the edge of the screen, what waits next to the clock, and the buttons of a Windows notification. The window shell of the Hub draws them (`shell/lib/house.cjs`); the Hub serves their pages and keeps their settings (`hoard_link/hub/outside.py`).

| | How |
|---|---|
| Palette | A key (`Ctrl+Alt+J`) in any program. What is chosen there comes in front: files of the Explorer or the desktop, a text, and at hand, without being chosen, what was copied in the last minute and a half and the page that a browser shows. It does, searches, converts, asks Faustus and notes down. Escape, and that program has the keyboard again |
| Tray | Something dragged from any program to the edge of the screen brings it out; it takes files, texts and links, says where each would go and leaves. Its pieces, and any thing of a page of the family, can be dragged out to any program as a real file |
| What waits | The icon next to the clock has a mark while something waits. A press opens the list ([waiting](../commons/waiting.md)) to answer it there |
| Notifications | What interrupts (`now`, [summaries](summaries.md)) brings its answers: those of the proposal or the piece it is about, or done, tomorrow, later, do not tell me this |

## Settings

`<data>/outside.json`, also in **Help and settings** of the Hub. The shell reads it again when it changes.

| Key | Values |
|---|---|
| `keys` | A shortcut (`Ctrl+Alt+J`), or empty for none. If another program has it, the next free one of `Ctrl+Alt+K`, `Ctrl+Alt+Shift+K`, `Ctrl+Alt+Insert` works, and Settings says so |
| `edge` | `bottom` (default), `top`, `left`, `right`, `off` |
| `notices` | `false`: no mark, and a press on the icon opens the Hub |
| `glass` | `auto`, `off` ([the shell](../../shell/README.md)) |
| `theme` | `system`, `dark`, `light`: the theme of the windows' glass and menus. The Hub's page keeps it equal to its own |
| `capture_keys` | The key of the capture window |

## Routes

| Route | |
|---|---|
| `GET /outside/palette`, `/tray`, `/waiting` | The three pages. In a browser they work the same, whole |
| `GET /api/outside` | `{settings, defaults, choices, window}`. `window` is what the shell last said: `{keys, taken, glass: {material, why}, helper, version, at}` |
| `POST /api/outside` | Changes any of the settings |
| `POST /api/outside/look` | `{paths?, text?, url?, title?}` as things: `{things: [{path\|text\|url\|uri, title, type, preview}], folders}` |
| `GET /api/outside/file/<key>` | The bytes of one of those files, with ranges |
| `POST /api/outside/show` | `{what: palette\|tray\|waiting, things?, query?}` on the person's screen; `409` when the window is closed |
| `POST /api/outside/act` | `{uri}`: what a button of a notification says |
| `POST /api/outside/front` | `{window}`: a window that Windows did not let come forward asks the house to bring it, which it does if the person has just asked for something there |
| `POST /api/outside/now` | The shell's own word |

Tools: `hub_outside`, `hub_outside_set`, `hub_outside_show`.

Addresses that `act` understands, besides the things of the family (`hoard://cicero/deck/7`, which it opens): `hoard://hub/notice/<id>?do=open|done|snooze|mute&until=`, `hoard://hub/waiting?id=&do=`, `hoard://hub/show/<what>`. A notification with buttons registers `hoard:` for the current user (`HKCU\Software\Classes\hoard`), answered by `hoard_link/hub/relaunch.py --uri`.

Events: `outside.changed`, `outside.show`, `outside.open` and `outside.front` (for the shell).

## From the start of Windows

A Hub that starts without a window (`--no-window`, as at login) starts the shell too, next to the clock, with no window open (`--hoard-hidden`). With no key, no edge and no notices it does not; turning one of them on starts it. Only on Windows, in the session of a person, and for the Hub of the family (port 8810, its own data): an isolated copy or a service starts nothing.

The shell stays when the Hub ends. If the Hub that starts next has newer files of it, the shell starts again with them: at once, or as soon as no window of the Hub is open (`renew` in `hoard-window.log`).

## The Hub is off

The palette is there all the same. What is noted down is kept in `<data>/outside-notes.json` and comes in through the capture door when the Hub is back, once.
