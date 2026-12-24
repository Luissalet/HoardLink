# Orders: a sentence becomes pieces of several apps

«Make the art of this character, its 3D model, a render and a figure to print from the model.» The Hub splits the sentence
into pieces, works out which app makes each and out of what, makes them on its own, looks at them, and leaves them to the
person, who keeps, discards or says «not like that: older».

The Agora's production orders ([ORDERS.md](../ORDERS.md)) are the ones agents work on by claiming jobs. Both live in the
Orders page: these in **Orders to the apps** (`#hub/app_orders`, `ui/app_orders_page.js`), with the usual ones to start from, things of the person put in front,
and each piece beside its earlier version. `#orders/new?words=&u=` and `#orders/<id>` lead there.

Code: `hoard_link/hub/orders.py` (store, routes, tools), `order_words.py` (reading the sentence), `order_plan.py` (the plan),
`order_run.py` (the crew), `order_checks.py` (looking at a piece), `order_kinds.py` (the usual orders). State:
`<data>/orders.db`.

## What an app does for it

Nothing, if it declares its [materials](materials.md): the steps of a plan come only from there. A new app takes part from the
day it is installed, and its things can be ordered by the name it gives them (`things[].label`). Three optional fields help:

| Field | Where | What for |
|---|---|---|
| `says` | an entry of `accepts` or `delivers` | the argument of the tool that takes the person's own words: `"says": "prompt"`. Without it, an `asks` or a live argument called `instructions`, `prompt`, `brief`, `request`, `direction` or `guidance` is used. «Not like that» can only reach a tool that has one |
| `words` | an entry of `things` | other names for the kind: `{"es": ["cartel"], "en": ["poster"]}` |
| `default` | an entry of `asks` | the likely answer, so the order can start without a question |
| `options` | an entry of `asks` | `[{"value": "back", "label": {"es": "De espaldas", "en": "From behind"}}]`: a sentence that names one chooses it |

`does` decides between two tools that give the same thing, so it says what comes out with the noun a person would use
(«Saca un render del modelo», «Prepara la figura para imprimir»). A tool that only files what it is given says so («Guarda…»,
«Añade…») and is not taken for one that makes it; nor is one that opens or looks («Abre…», «Busca…», «Comprueba…»). A `gives.formats` of only
video formats makes a clip that an app keeps among its pictures count as a video.

A 3D model of something that is not a picture is made from the picture the same order draws of it, though the thing brings one: what the person
says of the picture has to reach the model.

## The plan

`POST /api/orders/plan {words, things?, without?, answers?, drop?, lang?, think?}` starts nothing and answers in milliseconds.

* `things`: `hoard://` addresses, file paths, web addresses, or `{path|text|url|uri, title?}`. A thing called by its title in the
  sentence is found by itself (`"named": true`); `without` lists the addresses of those the person took away.
* `answers`: by question id. `drop`: pieces to leave out; what is made only from them goes too.
* `think: true` also asks the language model to read the sentence. Without a model the words are enough for most.

```json
{"ok": true, "title": "Odila Brenn: arte, modelo 3D y figura", "lang": "es", "seconds": 310, "time": "minutes", "unclear": false,
 "pieces": [{"id": "p2", "want": 1, "implicit": false, "name": {"es": "Modelo 3D", "en": "3D model"}, "title": "Modelo 3D de Odila Brenn", "type": "mesh",
   "from": {"piece": "p1"}, "adds": [], "after": ["p1"], "level": 1, "route": "…", "finish": null, "args": {}, "says": [],
   "app": "vulcan", "app_name": "Vulcan", "does": {"es": "…", "en": "…"}, "steps": [{"app", "tool", "does", "time", "needs", "seconds"}],
   "seconds": 150, "time": "minutes", "machine": {"es": "Spark 4", "en": "Spark 4"}, "starts": ["vulcan"]}],
 "questions": [{"id": "thing:character", "kind": "thing", "label": {"es": "¿Qué personaje?", "en": "Which character?"}, "value": "hoard://…", "options": [{"uri", "title", "app_name"}], "pieces": ["p1"]},
               {"id": "vulcan:figure_make|size_mm", "kind": "value", "label": {…}, "arg": "size_mm", "value": 80, "pieces": ["p3"]}],
 "missing": [{"want": 2, "name": {…}, "why": {…}}], "things": [{"id": "t0", "uri", "title", "type", "used": true}], "details": [{"text": "vestido rojo", "colour": "red", "of": "vestido"}]}
```

`from` is `{thing: "t0"}`, `{piece: "p1"}` or `{words: "1"}` (the sentence itself). `adds` is what is put into the piece. `implicit` pieces were not
asked for: they are on the way and worth seeing, because that is where a correction can be heard. A question always carries the
likeliest answer: what the sentence says, what was answered last time, or what the app declares.

## The order

| | |
|---|---|
| `POST /api/orders` | the same body as the plan (and `title`, `project`); starts it and answers it |
| `GET /api/orders?archived=&limit=` | the list: `{id, title, state, total, made, ready, kept, making, stopped, left_s, shows: [{piece, uri, preview}]}` |
| `GET /api/orders/one?id=` | one, whole |
| `GET /api/orders/waiting` | what waits for the person, one row per piece: `{id, kind: "piece"\|"question", uri, title, text: {es, en}, at, actions, stopped, ref: {order, piece, url, preview}}` |
| `POST /api/orders/decide` | `{id, pieces: [ids] \| ["all"], decision: "keep" \| "discard" \| "change" \| "again", note?, values?}` |
| `POST /api/orders/undo` | `{undo}` (every decision gives one), or `{id}` for the last |
| `POST /api/orders/answer` | `{id, piece, args}` for a stopped piece that `asks` |
| `POST /api/orders/pause` | `{id, paused}` |
| `POST /api/orders/restore` | `{id, version}`: an earlier version of a piece |
| `POST /api/orders/edit` | `{id, title?, archived?}` |
| `GET /api/orders/preview?order=&piece=&version=` | the piece in the `blocks` of [materials](materials.md), also when it is no app's thing |
| `GET /api/orders/kinds` | the usual orders with things of the person that fit |

State of an order: `working`, `deciding` (all made, the person has to look), `stopped`, `paused`, `done`, `archived`. State of a piece: `waiting`,
`making` (`progress`), `ready`, `kept`, `discarded`, `stopped` (`error`, `asks`).

* **It runs by itself.** Every piece starts as soon as what it comes from is out: four at once, two when they need a model or the
  graphics card. Nothing waits for a decision, because everything is new and can be discarded.
* **It is looked at first.** A blank picture, a silent sound, an open mesh, a presentation with other than the slides asked for, a
  dress that is not red: the piece is made again with what was wrong added to what its tool is told, or by another way, up to
  three times. What a tool fails at twice is told to it from the start the next time (`lessons`). What cannot be measured is said
  to be unmeasured. The detail check of colours works on pictures, video frames, 3MF and GLB; the rest is asked to a vision model only
  while one is loaded.
* **«Not like that».** `change` goes to the piece, or to the nearest one it came from whose tool takes words (`hears`). Only what comes from it is made
  again. Its details («the dress blue») replace the ones they contradict and travel to every later piece. What was there stays in `versions`.
  Pieces of the same subject that did not come from it are marked `behind`, not touched.
  A measure said of a piece («de 12 cm», «of 20 seconds»), or the name of one of the `options` of an ask («from behind»), goes to the nearest step
  that asks for it, and only that one is made again. What a piece's own steps ask for is in its `offers` (`{arg, label, options?, value}`): the page
  shows them under «Not like that», and `values` (`{"view": "top"}`) chooses among them without words.
* **Cut short.** Each piece is made of conversions of the materials facet, whose state is on disk: a closed Hub goes on where it was.

Events: `order.started`, `order.piece.started`, `order.piece.ready {order, piece, title, type, uri, ok}`, `order.piece.stopped`, `order.done {ready, stopped}`, `order.changed`.
Tools: `hub_order_start`, `hub_order_plan`, `hub_orders`, `hub_order`, `hub_order_decide`, `hub_order_undo`, `hub_order_answer`, `hub_order_pause`.
