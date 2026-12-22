# Coming back to things

What one is in the middle of, where each thing was left, and what happened while away. The Hub's facet `coming_back`
(`hoard_link/hub/coming_back.py`, `since_left.py`, `matter_groups.py`); in a page, `place.js`. Everything answers without a
language model; with one that is already loaded, the sentence of each matter reads better.

## In an app

Nothing is needed to be noted: `gestures.js` loads `/api/family/place.js` in every page, and the thing the page is about (its
address against `x-family.open`, or `<meta name="hoard-thing">`) is written down with when it was open and for how long. On
opening it again after two days or more, a notice says once what was done last and what was left.

An editor says more and gets more back:

```js
import { track } from '/api/family/place.js';              // or window.hoardPlace.track
const stop = track('hoard://writer/chapter/7', {
  title: 'El desván',
  text: () => editor.getText(),          // from here come «the last thing you wrote» and what was left half done
  where: () => 'La cocina',              // the part one is in, in words
  view: () => ({ line: 212 }),           // what the app needs to go back there (JSON, up to 8 KB)
  restore: (view, found, asked) => editor.goTo(view),   // on opening it again, before anything is touched; `asked` when «Go back there» was pressed
  left: () => ['Revisar la fecha'],      // what is still to do, if the app knows it better than the text
});
stop();                                  // on leaving the thing; hiding or closing the page saves it too
```

- `text` is compared with what it was on arriving: words more or fewer, and the last sentence touched. Open boxes (`- [ ]`),
  `TODO`, `[completar: …]` and headings with nothing under them count as left to do.
- `did: () => ({ text: { es, en } })` replaces the comparison where there is no text (a model, a canvas).
- `tell: false` leaves the notice out. `<hoard-place uri="hoard://…"></hoard-place>` says the same in a line of the page, with
  «Go back there» and what was open beside it, and takes the place of the notice. `after="2"` is the days it waits for. In a
  page with `<hoard-related>` it is already in the margin (`margin.md`).
- `hoard-place-back` `{uri, view}` on `document`: the person asked to go back there.
- Without a page: `POST /api/places` with the app's token (`fam_place.left(...)`, `placeLeft({...})`).
- A page turns it off with `data-hoard-place="off"` on `<html>`.

## Places

`GET /api/places?uri=`

```json
{"ok": true, "uri": "hoard://writer/chapter/c3", "title": "Inés miente", "app": "writer", "days": 12.2,
 "last": {"at": 1796677550.8, "by": "me", "text": {"es": "Escribiste 412 palabras en «La cocina»", "en": "…"}, "quote": "La mentira cabía entera en la cocina."},
 "left": [{"text": {"es": "2 cambios propuestos por decidir", "en": "…"}, "kind": "proposal"}],
 "since": [{"at": 1797290000.0, "by": "Faustus", "text": {"es": "3 cambios: corregir las cifras", "en": "…"}}],
 "place": {"view": {"line": 212}, "line": ""}, "beside": [{"uri": "…", "title": "…", "app_name": "…", "type": "…"}],
 "chat": {"uri": "hoard://faustus/chat/77", "id": "77", "title": "…"}, "window": null, "matter": {"id": "82cbaf97", "name": "La casa del faro"}}
```

`last.idle`: it was only looked at (its `text` says for how long). `left[].kind`: `deadline`, `proposal` or `own` (what the app or the text says). `GET /api/places/recent?limit=` the last ones,
each with a sentence. `POST /api/places/open {uri, beside?, chat?, only?}` opens it as it was, the thing itself on top.

## Matters

The four or five things one is in the middle of. Nobody declares them: they come out of what is used in the same sitting, open
side by side, made one from the other, of the same project, or about the same words. A thing looked up a couple of times on
the evenings of something else is not part of it, and a dozen changes at once are an import. Days away do not cool a matter.
A project of the Desk gives its matter the name. What is put right by hand always wins.

| | |
|---|---|
| `GET /api/matters?limit=5` | `{matters: [{id, name, named, pinned, things, last, heat, waiting, due, apps, top, uris}], more, closed}` |
| `GET /api/matters/one?id=` | one, by id or name, with `all`: every thing and `why` it is there |
| `GET /api/matters/of?uri=` (repeatable) | the matter of each thing, or `null` |
| `POST /api/matters/edit` | `{id, name?, add?, remove?, merge?, pin?, close?}`; without `id`, `{name, add}` makes one. Answers with `undo` |
| `POST /api/matters/undo` | `{undo}` |

## While you were away

`GET /api/comeback[?since=]`: since the person was last here (two hours or more without a sign of them), or since a moment said
in words («3d», «ayer», «el viernes», a date).

```json
{"ok": true, "away": {"from": 1796686721.3, "to": 1797896321.3, "seconds": 1209600, "length": {"es": "14 días", "en": "14 days"}, "open": true},
 "headline": {"es": "14 días fuera. 7 cosas esperan tu decisión; lo primero vence hoy a las 20:00; 1 ya venció. …", "en": "…"},
 "first": ["d:kafka:deadline:D_luz@20261217"], "counts": {"decide": 7, "broken": 0, "arrived": 4, "done": 2, "fixed": 1, "missed": 1, "info": 8, "total": 15},
 "matters": [{"id": "…", "name": "Calle Olmo", "shown": 3, "lead": {"es": "…", "en": "…"}, "items": [
   {"id": "p:writer/01K…", "what": "decide", "title": "Inés miente", "text": {"es": "Faustus propone 2 cambios: …", "en": "…"}, "at": 1797231041.3, "expires": null,
    "when": {"es": "el 14 de diciembre", "en": "on 14 Dec"}, "app": "writer", "things": ["hoard://writer/chapter/c3"], "actions": ["keep", "discard", "review"],
    "ref": {"kind": "proposal", "app": "writer", "id": "01K…"}}]}]}
```

- `what`: `decide` (waits for the person), `broken` (failed and still does), `arrived`, `done`, `fixed` (failed and came out later),
  `missed` (its date went by). The life of the machine is not here: apps that fell and rose, copies, indexing.
- Pieces of an order, shortcuts, things with no place yet and results made again come from the list of everything that waits
  ([waiting.md](waiting.md)) and are answered through it (`ref.kind` `waiting`).
- `first`: what has a date, nearest first. How long one was away changes how many informative lines each matter shows (`shown`).
- `POST /api/comeback/settle {ids | matter, action, until?}`: `keep`, `discard`, `done`, `snooze`, `seen`, `retry`, `undo`. Each goes to
  the owner of the line (the proposal in its app, the deadline in its app, the notice in the notices).
- `POST /api/comeback/close`: caught up. What only informs is seen; what waits stays in its usual place. An absence left half
  way goes on in the next one.
- Events: `comeback.ready {away_s, waiting, expiring, lines}` once, on coming back; `comeback.changed`; `matters.changed`.

Nothing is written twice: what changed in each thing comes from the Desk's history, what agents did from `agent.write`, the
rest from proposals, the night, notices, the agenda, conversions and jobs. This facet's own file (`coming-back.db`) keeps where
the person left each thing, when they have been here, the corrections of the matters and which lines are settled.

Tools: `hub_comeback` (`format: "text"` to read out), `hub_comeback_settle`, `hub_matters`, `hub_matter_edit`, `hub_resume`,
`hub_resume_open`. On the Desk: a line on coming back, the page `#mesa/vuelta`, the group «Matters» of the left column and
both in Ctrl K.
