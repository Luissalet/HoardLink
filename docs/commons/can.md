# What can I do

From a sentence, from a thing, and what is new. The Hub answers; no app writes code for it and no model is called. Facet
`can` (`hoard_link/hub/can.py`), with the search in `can_plans.py`, sentences said out loud in `can_say.py`, trials in
`can_trial.py` and news in `can_news.py`.

## Where the answers come from

Nothing is a list of answers. An **ability** is one thing that can be done, read from:

- the materials every app takes and gives (`x-family.materials`): its `does` sentence, its result and what goes in;
- the tools of its catalogue, kept on disk so a stopped app still counts: the short title and the synonyms every
  description of the family carries («… Guardar objeto nuevo. Sinónimos: apunta que tengo, guarda en»);
- the modes of the Hub, the procedures Faustus has compiled, and what other facets offer.

`does` is what the person reads and what the ability is found by: say what is obtained, in their words. A tool described in
one language only is found all the same, and shown as asking Faustus what the person said; «Read a quote / Leer una cita»
gives it both. Tools that six apps share, and `family_*`, are plumbing and are left out.

Words are enough. When the family's text encoder is installed (`python -m hoard_link.encoder install`), what an ability means
is one more hint (`can_meaning.py`), for sentences that share no word with it. A question («¿cuánto me queda de filamento?»)
goes to a tool that reads, through Faustus, and not to a conversion.

## The Hub

| | |
|---|---|
| `POST /api/can {q, uri?, limit?}` (also `GET /api/can?q=`) | the ways to do what a sentence says, best first, with the person's things already in them |
| `GET /api/can?uri=hoard://…` | everything that can be done with a thing, in groups by what one gets |
| `POST /api/can/start {id, uri?, into?, args?, text?, trial?}` | starts a plan; conversions answer as `/api/materials/convert` |
| `POST /api/can/chose {q, key}` | what was started after a sentence: said again, or said of another thing, it goes first. `{forget: n}` takes one back (`learned()` lists them) |
| `POST /api/can/settle {id, keep}` | keeps or discards the result of a trial |
| `GET /api/can/trials` | trials that wait for a decision |
| `GET /api/can/news?q=&all=&limit=`, `POST /api/can/news/seen {ids}`, `POST /api/can/news` | what is new, what has been looked at, and telling something new |
| `GET /api/can/all?goal=&q=`, `GET /api/can/one?id=` | everything there is, to look through |

```json
{"ok": true, "q": "quiero imprimir el mapa de mi novela", "plans": [
  {"id": "route:writer/map>image/png>vulcan:vulcan_silhouette_from_image", "key": "vulcan:vulcan_silhouette_from_image", "act": "convert",
   "does": {"es": "Recorta la silueta de la imagen y le da grosor para imprimirla", "en": "…"}, "goal": "print",
   "with": {"uri": "hoard://writer/map/8", "title": "Mapa de la costa", "type": "image", "kind": "map", "app": "writer", "app_name": "Writer's Hoard"},
   "others": [], "guessed": false, "into": null, "apps": [{"id": "vulcan", "name": "Vulcan's Hoard"}], "steps": [{"es": "…", "en": "…"}],
   "gives": "design", "gives_label": {"es": "Silueta", "en": "Silhouette"}, "time": "seconds", "needs": [], "starts": ["vulcan"], "asks": [],
   "trial": true, "safety": "safe", "sure": true, "used": 0, "score": 0.93}]}
```

- `act`: `convert` (the Hub does it), `ask` (Faustus, with `text`; `tool` is the one that fits), `mode`, `procedure`, `facet`, `open` (a page: `app` and
  `path`). A sentence that names several pieces («el arte de Inés, su modelo 3D y una figura») gives first an order, that opens
  whole in its page before anything starts.
- `guessed`: the thing was not named; it is the last one that fits. Ask which before starting (`with` and `others`).
- `sure`: good enough to put first. `safety`: `safe`, `asks` (something only the person knows, or a tool that writes), `outside`.
- With `uri` alone: `{ok, from, groups: [{id, name, plans}], total}`. What has been used comes first; what never was, behind it.
  A plan with `targets` adds the thing to one of them (`into`).

Inside the Hub: `hub.facet("can").plans(text, uri="", limit=6)`, `.with_thing(uri)`, `.begin({...})` and
`.rank(text, options) -> [0..1]`, for whoever has its own list of what can be done at a point (`{title, does, type, app}`).
A facet adds its own with `can_do() -> [{id, does: {es, en}, words?, goal?, url?, asks?}]` and `can_start(id, args)`. With
`can_hear(text) -> {id: args}` it says that a sentence is surely for it and what it already answers: the plan goes first, with `args` (`uri` in them is the thing it is about). What `can_start` answers in `said: {es, en}` is told to the person, and
`undo: {path, body}` is the way back it offers beside it. A row of `can_do` with `heard: true` is offered only when it is heard: without its thing it says nothing.

Tools: `hub_can`, `hub_can_start`, `hub_can_settle`, `hub_can_say`, `hub_news`, `hub_news_add`.

## A sentence said out loud

`POST /api/can/say {text, selected?, rows?}` (`hub.facet("can").say(text, selected=(), rows=())`, tool `hub_can_say`) takes a
sentence with one or several orders and answers what each one is. It only understands: nothing is started.

```json
{"ok": true, "sure": true, "steps": [
  {"do": "discard", "does": {"es": "Descartar Carcasa del sensor", "en": "Discard Carcasa del sensor"}, "with": {"id": "night:p_3f0c", "title": "Carcasa del sensor", "uri": "hoard://vulcan/model/9"},
   "others": [], "sure": true, "changes_data": true, "reason": "es demasiado gruesa", "start": {"path": "/api/night/deliveries/p_3f0c/decide", "body": {"decision": "discard", "reason": "es demasiado gruesa"}}}]}
```

- `do`: `keep`, `discard`, `continue` (what waits, from `/api/waiting`; with `changes: [1, 2]` or `rest: true` for some of them), `undo`, `convert` (`to`, `plan`), `night`, `tray`,
  `tray_clear`, `look`, `open`, `mode`, `note`, `remind` (`at`, or `before` when it is counted from the date of a thing), `shopping` (`items`), `answer` (`about`: due, agenda, pending, working,
  night, parcels, changes, tray, when, help; `when: {from, to, name, part?}`), `ask` (Faustus, with `text`), `row` (one of `rows`, what the page offers) and `missing` (`name`: nothing that waits is called that).
- `start` is what does it. Without it, whoever asked shows it or asks which. `sure: false` means ask first: `others` are the ones it could also be.
- «esto», «lo» are `selected` (addresses, or things with their `uri`). What was said after the first order without a verb of its own takes the one before.
- Names are compared as they sound (`say_words.py`), so «Fidias» and «la cacasa» are found. When the one to be left out («todo menos…») is not found, nothing is kept or discarded.

## Telling something new

What an app declares today and did not a day ago is new by itself, told with its `does`. What deserves a person's sentence
goes in the manifest, one to three per app:

```json
"x-family": {"news": [
  {"id": "map-to-print", "since": "2026-12-22",
   "says": {"es": "El mapa de tu novela ya se puede imprimir en relieve", "en": "The map of your novel can be printed in relief"},
   "try": {"tool": "vulcan_silhouette_from_image", "with": "writer/map"}, "words": "maqueta fantasia"}]}
```

- `says`: up to 120 characters, from one person to another. No technical names.
- `try`: `{tool, app?, with?, args?}` (a tool of `accepts` or `delivers`; `with` is a type or `app/kind` to try it on), `{open: "/#/route"}`
  (a page of the app, `#hub/…`, or a family address such as `hoard://writer/project/$id#engine/play`; with `with`, `$id` and `$uri` in it are the last thing of his of that kind) or `{ask: {es, en}, with?}`. A note whose
  tool is not installed is not told. `apps`: others that have to be there. `image`: an address. `does`: the same in the words of something to do («Abre el cuaderno del viaje»), for the lists of what can be done. `makes`: the names of what comes out (“gancho tapa caja”): a sentence that begins with one of them is for that page, however much else it says. `goal`: what one gets with it (`print`, `play`, `write`…), when the sentence does not say it.
- The Hub's own go in `hoard_link/_data/news.json`, in the same shape with `app`.
- A note that opens a page (`open`) or asks for something (`ask`) is also an answer to a sentence, and one of the things to do with a thing of the kind in `with`, new or not:
  «jugar mi novela» opens Writer where it is played, with the novel in it. So write it as what the page is for, and put in `words` how a person would ask for it.
  `$said` in the address is what he wrote (`/heron/piezas/?pide=$said` designs the part he asks for); without a sentence that argument is left out.
  When several of his things fit, `places` says where each one opens.

Five or six are shown, the ones that touch what the person has and uses, and only those that can be tried with something of his. What has been looked at makes way; it is found by
searching for fourteen days.

## Trials

`trial: true` runs the plan for real and keeps its result apart: it does not count as used nor enter the lineage until it is
kept. Discarding asks each app to undo the session, deletes what is left with the tool the app declares, and checks that it is
gone. What was there before the trial is never touched. A plan says `trial: false` when its result could not be taken away.
The Hub finds `<kind>_delete` by itself; an app that deletes in another way says how in its manifest:

```json
"things": [{"kind": "trainer", "type": "character", "label": {}, "formats": [], "discard": {"tool": "trash", "args": {"kind": "trainer", "ids": ["$id"]}}}]
```

## On screen

- **Ctrl K**, in every app (`gestures.js`): what the sentence asks for comes first and Enter starts it (words that only name something ask for it:
  the thing goes first and what can be done with it after); with something
  selected, what can be done with it in groups by what one gets.
- **What I can do** (`#hub/can`, in Apps): the same with a sentence, what is new to try where it is told, and everything there is.
- **The Desk**: one line while there is something new that has not been looked at. Block for the modes: `news`.
