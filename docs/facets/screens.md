# Screens (facet `screens`)

What lives on each monitor, in each mode, and everything back in its place by itself: when the computer starts, when the
[mode](modes.md) changes, with a shortcut and when a monitor comes back. Page **Pantallas** (`#hub/screens`,
`ui/screens.js`), module `hoard_link/hub/screens.py`, store `<data>/screens.json`.

## What a monitor can hold

One thing, or several in parts of it. An item is `{what, as, area, params?}`.

| `what` | | `as` |
|---|---|---|
| `mesa`, `mapa`, `faustus`, `sparks`, `camara` | the Desk with what waits for a decision (`/api/waiting`), the live map, Faustus, the Sparks (through Prometheus), what Baird sees | `ambient`, `window` |
| `dia` | the hour, what expires, today's agenda, what waits in the summary | `ambient` |
| `negro` | off, for a monitor that distracts | `ambient` |
| `app:<id>` | an app's window | `window` |
| `cosa:hoard://…` | one thing of an app: a reference picture, an outline, a table | `ambient`, `window` |
| `programa:<exe>` | the window of a program that is already open; it is never started | `window` |

`area` is a name (`full`, `left`, `right`, `top`, `bottom`, thirds, quarters) or `[x, y, width, height]` from 0 to 1 of what
the taskbar leaves free.

The base scene (mode `todo`) is what there is without a mode. A mode names only the monitors it changes. What is put with
`show` stays until the mode changes, or for good with `save`.

## Three rules

- **A monitor is known by itself.** Maker, product and serial from its EDID, then its connector when two are equal and say
  no serial. Never by its number. A person can say *arriba derecha*, *vertical izquierda*, *principal*, its name or its model.
- **A window moved by hand stays there.** Until everything is asked back (`force`, which is what the button and the shortcut
  do), it is closed, or it is saved there. Windows that no scene names are never touched by a mode.
- **Nothing is lost with a monitor.** Every few seconds the Hub notes where each window is. When a monitor disappears, what
  was on it is written down with its place, anything left outside is brought into view, and what the system piled up on the
  other monitors goes back to where it was. When the monitor returns, its windows and views return to it, unless the person
  has taken them elsewhere meanwhile. Monitors that sleep and wake one by one are waited for (3 s of stillness).

Nothing here gives a window the focus. While the session is seen from another computer nothing is moved. A restart of the Hub
moves nothing: only after the computer starts are windows opened and placed. Baird is never started by a scene on its own,
because it opens a device.

## Ambient views

`/ambient/<view>` is a page drawn under every other window by one process of the window shell (`shell/panels.cjs`) with
hardware acceleration off. The frame (`ui/ambient/frame.js`) does what every view needs:

- **Size.** `--u` is one minute of arc on that monitor at its reading distance (EDID millimetres, 2 m unless it is told).
  The smallest text is `14u`, the usual one `20u`, the figure read first `44u` or more. With room to spare the letters grow.
- **Light.** It goes down over half an hour at night (22:30 to 7:30, to 35 %), goes black at night after ten minutes with
  nobody, and dims by day after twenty. A white page is dimmed so that its mean light stays under a third.
- **Wear.** The view drifts round a margin of about a line, one step every two minutes.
- **Cost.** One request waits in the Hub until there is news for that view. A view is painted only when what it read is
  different. While a game or a film fills a monitor, it looks once every five minutes.

A view is a module `ui/ambient/<view>.js`:

```js
export default {
  name: {es: 'Mapa', en: 'Map'},
  every: 30,                                   // seconds between looks
  events: ['hub.*', 'materials.*'],            // and when one of these goes through the bus (at most one look every 2 s)
  async load(ctx) { return ctx.api('/api/map/now'); },
  paint(root, data, ctx) { /* DOM, SVG or canvas 2D */ },
  actions: ctx => [{label: {es, en}, run}],    // optional: more buttons on the bar that appears with the mouse
  turn: 600,                                   // optional: paint again every so many seconds with the same data
  grows: false,                                // optional: it fills the monitor by itself
};
```

`ctx` is `{w, h, u, lang, L, tr, api, el, when, clock, params, night, tame, repaint}`. `el(tag, class, …children)` makes
nodes; `when(epoch, 'ago' | 'left' | 'at')` a time that writes itself; `tame(img)` dims a picture. Rows with
`data-amb-least="n"` go away whole when not everything fits, the highest first of those that make room; with room to spare
the letters grow while no `una` or `dos` line is cut. Under `300 * u` of height it is a quarter of a monitor: show less, not
smaller. Colours: `--amb-tinta`, `-2`, `-3`, `--amb-acento`,
`--amb-mal`, `--amb-linea`, `--amb-pozo`. No WebGL, no animation, no blur, and no times or counters inside the data.
`tests/hub/test_ambient_budget.py` tries every view in the folder: add what yours reads to `SAMPLES`.

## Routes

| | |
|---|---|
| `GET /api/screens` | everything the page shows |
| `GET /api/screens/plan?mode=&force=` | one step for each thing (`show`, `move`, `open`, `keep`, `stay` with `why`, `minimize`, `wait`), without doing it |
| `POST /api/screens/place {mode?, force?, wait?, dry?}` | put everything in its place |
| `POST /api/screens/show {monitor, what, as?, area?, save?}` · `/clear {monitor, what?, save?}` | one monitor |
| `POST /api/screens/save {mode?, monitors: {id: [items] \| null}}` · `{mode?, now: true, programs?}` | a scene; `null` is the same as without a mode; `now` writes down how everything is |
| `POST /api/screens/monitor {id, name?, distance_cm?, dim?, forget?}` · `/settings {…}` | |
| `POST /api/screens/undo` · `/dark {on?}` · `/identify` | |
| `GET /api/screens/suggest` | a first arrangement for this desk |
| `GET /api/screens/panels`, `/panel?key=`, `/feed?view=` | what the shell and the views read; with `seq` and `wait` the first two answer when something changes |

Events: `hub.screens.placed`, `hub.screens.changed {gone, back, here}`, `hub.screens.saved`.
Tools: `hub_screens`, `hub_screens_show`, `hub_screens_place` (also `dry_run`, `undo`, `dark`, `identify`), `hub_screens_save`.

## The system behind it

`screens_layer.Layer` is all the facet knows of the computer: monitors, windows, place, minimise, idle time, full screen,
keys. `screens_win32.py` is the one of Windows, with `ctypes` alone. Elsewhere scenes can be edited and nothing moves.
`HOARD_SCREENS_SIM=<file.json>` gives a Hub a desk that lives in that file: `{"monitors": [...], "windows": [...]}`.

On Windows, `python scripts/check_screens.py` reads the monitors and says what the Hub would move, without moving anything;
with `--move` it asks first, and moves only a small window of its own through every monitor. `tests/hub/test_screens_win32.py`
needs a Windows desktop nobody is using (`HOARD_DESKTOP_TESTS=1`): the «Windows desktop» workflow runs it.
