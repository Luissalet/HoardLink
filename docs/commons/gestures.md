# Gestures and look: what an app does to have them

Three gestures, the same in every app, and one theme. The code is `hoard_link/ui/gestures.js` (its header lists the API), served by
`hoard_link/fam_gestures.py` in Python apps and `js/hoard-commons/fam-gestures.js` in Node ones; `hoard_link/ui/hoard-theme.css`
gives the tone of each app.

The windows take the look of the page they come out in: ground, text, lines, accent, corners and letter are read as painted (`pageLook` in
`gestures.js`), again when the theme changes and each time one opens. The accent is `--hoard-accent`, `--accent` or `--primary` when the page has
one, else the colour of its main buttons. A page that says nothing gets a plain grey.

* **Space**: a large look at what is selected, growing from its thumbnail: image, gallery, text, table, audio with its waveform, video,
  a model that turns with its sizes, PDF, link, colours, data. Arrows go to the next thing; Space or Escape closes it.
* **Ctrl K**: do something with what is selected. Turn it into something else (the Hub's routes, with their path and time), the app's own
  actions, ask Faustus with it in front, have it done tonight, listen to it later, go to another app, find anything in the family. Any words, in Spanish
  or English. Held instead of pressed, it listens ([talk](talk.md)).
* **Tray**: the bottom edge. What is left there is the same in every window and survives a reload, because the Hub keeps it. Drag to it,
  from it, and onto anything that can take what you drag.

* **Back**: what was opened from somewhere else says where from («Volver a la búsqueda «alquiler»», «Volver a «Capítulo 7» · Writer») at the
  bottom edge, on the left. One press, `Alt+Shift+V` or the first row of Ctrl K goes back to that window with the page, the scroll and the
  row as they were, the focus on the row.

On touch, a long press opens the look with its actions below; the tray stays folded, above the app's bar of destinations when it has one
(`--hoard-tray-bottom` on `:root` moves it by hand). On a phone one thing floats at most: the tray is joined to the button of Faustus. That
button rests on top of the bars at the bottom of the page (tabs, and actions over them), and the list under it gets as much room at its end
as it covers (`data-hoard-rest`), so its last row can be read and pressed.

## Bring it to an app

```
python scripts/sync_vendored.py --apps kafka                      # or --files fam_gestures.py for this alone
python scripts/sync_theme.py --apps "Kafka's Hoard"
```

`install_spa` / `installSpa` put the module in every page and serve `/api/family/gestures.js`, `/api/family/gestures/info`,
`/api/family/theme.css`, `/api/family/fonts/*` and `/api/family/hub/<path>` (a short list of the Hub's routes, asked with the app's token,
which never reaches the page). `gestures=False` or `HOARD_GESTURES=0` leaves them out. An app that serves its pages some other way calls
`fam_gestures.install_fastapi(app)` or `installGestures(app)` and `injectGestures(html)`. A session guard lets
`GESTURES_PUBLIC_PATHS` through (they are part of `COPILOT_PUBLIC_PATHS`).

## The least: one attribute per row

```html
<tr tabindex="0" data-hoard-thing="hoard://kafka/document/41" data-hoard-type="document" data-hoard-title="Electricity bill">
```

The selection is, in this order: what `hoardGestures.selection()` says; rows with `aria-selected`, `aria-current` or `aria-pressed`; the row with
the focus; the last one pressed; the thing the page is about (its address against `x-family.open`, or
`<meta name="hoard-thing" content="hoard://…">`); the row under the pointer. Space never acts in fields, buttons, media or editors, except
on a button that is itself a thing. What the look shows is the app's `preview` ([materials](materials.es.md)).

## The rest: `window.hoardGestures`

```js
window.hoardGestures = Object.assign(window.hoardGestures || {}, {
  selection: () => ['hoard://kafka/document/41'],
  actions: [{ id: 'paid', title: { es: 'Marcar pagado', en: 'Mark as paid' }, icon: 'ok', keywords: 'pagar pay',
              when: (things) => things.length > 0, run: (things) => markPaid(things) }],
  ctrlK: true,                              // the app gives all its commands here: one palette, always this one
  open: (thing) => navigate(thing.id),      // open one of the app's things without leaving the page
  onDrop: (things, target) => false,        // true when the app took the drop itself
  prepare: async (thing, purpose) => thing, // the last moment to turn a loose thing into the one that leaves: 'convert', 'tray', 'night'
  prefer: (route, things) => 0,             // more or less weight for one conversion, when the page knows better
  pathsOf: (files) => ['E:\\piezas\\a.stl'],  // where dropped files are on this computer ('' if on no disk); the desktop window already tells
  calm: () => false,                        // true: nothing opens by itself, a missing detail waits in its notice
  place: () => ({ title: 'Capítulo 7' }),   // where the person is, when the page's title or its thing does not say it
  off: [],                                  // 'space', 'palette', 'search' (the family search inside Ctrl K), 'tray', 'trayUI', 'drag', 'touch', 'talk', 'back', or true for all
});
```

A thing is `{uri, app, kind, id, title, type, el}`. A page that already had Ctrl K keeps it when nothing is selected; with a selection the
shared palette opens and has a row for the page's own. `provide(id, async (text, things, signal) => rows)` adds rows that depend on what is
typed: `{title, detail, group, icon, keys, after, badge, keywords, always, weight, confirm, danger, run, alt: {run}}`.

It gives back `preview(what, {from, list, step, onClose})`, `palette({things, query})` (`{input, take(things), things(), close()}`; `take` puts
something else in front while it is open), `convert(things, {to, into, args})`, `ask(things, text)`,
`tonight(things, text, {convert?: {to, route, args}})`, `listen(things, {style, first})`, `tray`, `toast(text, {actions, progress, ms, bad, detail, whole})` (`detail`: a second line; `whole`: a sentence on as many lines as it takes), `paint(container, preview, {small})`, `ratio(preview)`, `selected()`,
`dragData(event)`, `openThing(thing)` and `openApp(id)` (a window on the Hub's computer, this page on a phone, inside the Hub on a trip); the module exports the same names. Events on `document`: `hoard-gestures`, `hoard-look`
`{uri, el}`, `hoard-converted` `{job, result}`, `hoard-tray` `{items}`.

`<hoard-preview uri="hoard://…" small></hoard-preview>` paints a thing anywhere, at the shape it has; without `small`, large; with
`.data = {type, title, blocks}`, without asking.

«Add to» offers the things a material can go into (a project, a list, a document with that part), from `GET /api/materials/places?uri=|from=&q=&limit=`.

## Drag and drop

Anything with `data-hoard-thing` drags by itself, unless it already had its own drag; `data-hoard-drag="off"` turns it off. A drop on a row
offers what the app accepts `into` that thing; anywhere else, what the app accepts. One route runs, several ask. `data-hoard-drop="hoard://…"`
makes a place take drops for that thing; `data-hoard-own-drop` leaves a place to the app. The data is `application/x-hoard-thing` (JSON
`[{uri, title, type}]`), `text/uri-list` and `text/plain`; one thing alone also goes as a real file (`DownloadURL`) for the Explorer, a mail or a
chat. A file dropped in the tray from this computer's disk stays where it is; what a program only lent for the drop is copied.

## The tray in the Hub

`GET /api/tray?rev=` (`same: true` when nothing changed since that `rev`), `POST /api/tray/add {items: [{uri | text | url | path, title?, type?}]}`, `/file {name, type, data}`, `/remove {id | uri}`, `/clear`,
`/undo`, `/order {ids}`; event `tray.changed`; tools `hub_tray`, `hub_tray_add`, `hub_tray_remove`, `hub_tray_undo`.

## The theme

`<html data-hoard-app="kafka">`, `<body class="h">` and `hoard-theme.css` before the app's CSS. Dark is the default; `data-theme="light"` on `<html>`
turns it light. One accent for every app, only on what is on; the app's own tone, `--hoard-tono`, only on its mark (`.h-canal`); a page that names several apps takes each one from
`var(--hoard-tono-<app>)`. The fonts,
Radio Canada for the interface and Literata for literary text, are packaged (SIL OFL).

| | |
|---|---|
| Surfaces | `--hoard-pozo` `base` `alza` `tecla` `papel`; glass only for what floats: `.h-panel` `.h-barra` `.h-suelto` |
| Ink | `--hoard-tinta` `tinta-2` `tinta-3` `tinta-off` |
| Lines | `--hoard-linea` between areas, `--hoard-linea-suave` between rows |
| On | `--hoard-acento`, `--hoard-acento-tinta` for text, `--hoard-acento-velo`, `--hoard-elegido` for the selection |
| Frame | `.h-app` with `.h-barra` `.h-lateral` `.h-centro` `.h-inspector` `.h-estado`, `.h-herr`, `.h-rueda` |
| Controls | `.h-btn` (`-1` main, `-0` flat, `-x` danger, `-i` icon, `-s` small) `.h-campo` `.h-sel` `.h-seg` `.h-tabs` `.h-int` `.h-cas` `.h-des` `.h-dato` `.h-error` |
| Content | `.h-fila` `.h-tabla` `.h-num` `.h-ins` `.h-prog` `.h-carga` `.h-esq` `.h-aviso` `.h-toast` `.h-vacio` `.h-cosas` `.h-cosa` `.h-hoja` `.h-lee` |
| Floating | `.h-menu` `.h-velo` `.h-dialogo` `.h-vistazo` `.h-paleta` `.h-flot` |

The names of the earlier theme (`--hoard-surface`, `--hoard-text-muted`, `--hoard-font-serif`…) stay and point at the new values, so an app that only
receives the file already changes. `--hoard-font-serif` dressed headings and is now the interface's own type.
