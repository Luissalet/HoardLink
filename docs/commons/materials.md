# Materials: what each app accepts and delivers

Each app says in its manifest which things it holds, which materials it accepts and which it delivers. The Hub reads the manifests, including those of stopped apps, and works out the way from one app to another. Nobody writes code for a pair of apps.

[En español](materials.es.md)

## What each app does

1. Put the `x-family.materials` block in `faustus-plugin.json`.
2. Write three short functions (`things`, `preview`, `material`) and install them with one line.
3. Run the checker: `python -m hoard_link.fam_materials check faustus-plugin.json` and, with the app running, `python -m hoard_link.fam_materials probe http://127.0.0.1:PORT --token data/mcp-token`. Inside an app the package is its own (`python -m cicero_hoard.hoard_link.fam_materials …`). In a Node app: `node server/hoard-commons/materials.js check faustus-plugin.json` and `… probe URL --token …`.

The shared helper is copied to each app from this repository:

```
python scripts/sync_vendored.py --apps <app> --files fam_materials.py
```

A Python app gets `hoard_link/fam_materials.py`; a Node app gets `server/hoard-commons/materials.js` and `family-materials.json`.

Two adoptions to copy from: Cicero (`cicero_hoard/family_materials.py`) and Links (`server/family-materials.js`).

## 1. Types

The vocabulary is closed. A material is written `type` or `type/format` (`mesh`, `mesh/stl`).

| type | what it is | usual formats |
|---|---|---|
| `text` | text | `plain`, `markdown`, `html`, `srt` |
| `quote` | passage with its source | `json`: `{uri, title, text, locator?}` |
| `document` | document | `pdf`, `docx`, `odt`, `epub`, `html`, `pptx` |
| `deck` | presentation | `pptx`, `pdf`, `html`, `json` |
| `table` | table, sheet, data series | `csv`, `tsv`, `xlsx`, `json`, `parquet` |
| `image` | picture | `png`, `jpeg`, `webp`, `svg`, `gif`, `avif` |
| `audio` | sound or recorded speech | `wav`, `mp3`, `ogg`, `m4a`, `flac`, `opus` |
| `video` | video or animation | `mp4`, `webm`, `mov`, `mkv`, `gif` |
| `voice` | a voice to speak with | `json`, `wav` |
| `mesh` | 3D mesh or part | `stl`, `3mf`, `glb`, `gltf`, `obj`, `ply`, `step`, `blend`, `vox` |
| `print` | job ready for the printer | `gcode`, `3mf` |
| `page` | web page or read article | `html`, `markdown` |
| `link` | web address | `url` |
| `code` | code or project | `text`, `zip`, `json` |
| `design` | screen, canvas or interface | `html`, `json`, `svg`, `png` |
| `miniapp` | a small app made in Faustus | `html` |
| `style` | palette, typography, style | `json`, `css` |
| `character` | character | `json` |
| `place` | place, map, route | `geojson`, `json`, `gpx` |
| `task` | task or commitment | `json` |
| `deadline` | due date, appointment, date | `json`, `ics` |
| `contact` | person or organisation | `json`, `vcf` |
| `expense` | expense, invoice, income | `json`, `csv` |
| `product` | product, order, shipment | `json` |
| `item` | physical object, part, stock | `json` |
| `recipe` | recipe or menu | `json`, `markdown` |
| `game` | game, match, encounter | `json` |
| `card` | study card | `json`, `csv` |
| `miniapp` | small app of one page | `html` |
| `model` | AI model, training run, evaluation | `json`, `safetensors`, `gguf` |
| `data` | loose data that is none of the above | `json`, `zip` |

The Hub already knows these kinships, so they are not declared: a `quote`, a `code` or a `page/markdown` is good where `text` is asked for; a `deck/pdf` counts as `document/pdf` and a `deck/pptx` as `document/pptx`; a `print/3mf` as `mesh/3mf`; a `voice/wav` as `audio/wav`; `text/markdown` is good where `text/plain` is asked for.

`data` and the types from `task` to `card` are delivered and received, but the Hub does not use them as a stop on the way.

## 2. The manifest

```json
"x-family": {
  "materials": {
    "v": 1,
    "things": [
      {"kind": "deck", "type": "deck", "label": {"es": "Presentación", "en": "Presentation"},
       "formats": ["deck/pptx", "document/pdf", "text/markdown", "image/png"]}
    ],
    "accepts": [
      {"type": ["text/markdown", "text/plain"], "tool": "deck_from_markdown",
       "args": {"markdown": "$text", "title": "$title?"},
       "gives": {"kind": "deck", "id": "deck.id"},
       "does": {"es": "Crea una presentación con el texto", "en": "Creates a presentation from the text"},
       "time": "seconds"},
      {"type": ["image/png", "image/jpeg", "image/webp"], "into": "deck", "tool": "asset_import",
       "args": {"deck_id": "$into", "path": "$path"},
       "does": {"es": "Añade la imagen a la presentación", "en": "Adds the image to the presentation"},
       "time": "seconds"}
    ],
    "delivers": [
      {"kind": "deck", "tool": "deck_export_handout", "args": {"deck_id": "$id", "slides_per_page": 2},
       "gives": {"type": "document/pdf", "path": "path"},
       "does": {"es": "Prepara un PDF para imprimir con dos diapositivas por hoja", "en": "Prepares a two-per-page PDF to print"},
       "time": "seconds"}
    ]
  }
}
```

### `things`: what a person recognises as their own

A presentation, a chapter, an invoice, a 3D model, a meeting. Settings, queued jobs, sessions, fragments and caches are not things. An app usually has 1 to 6 kinds.

| field | |
|---|---|
| `kind` | the kind, as in its `hoard://<app>/<kind>/<id>` addresses and in `x-family.open` |
| `type` | which material it is (table above) |
| `label` | `{es, en}`, singular |
| `gathered` | optional, `true`: a robot collects them to read (a crawler's finds). They go after everything of the person's |
| `formats` | what `GET /api/family/material` can export of it, best first. Only formats that take seconds and no model. When one particular thing does not come in all of them, give `formats=[…]` in its row |

### `accepts`: what the app takes

| field | |
|---|---|
| `type` | one material or a list: `mesh` takes any mesh, `mesh/stl` only STL |
| `kinds` | instead of `type`, or as well: particular things of another app, `["vulcan/model"]`. Only when nothing else will do |
| `tool` | the app's tool |
| `args` | its arguments, with `$…` marks where the material goes (below) |
| `gives` | what comes out and where in the answer (below) |
| `into` | the kind of own thing that receives it, when it is added to something that exists. `$into` is its id. Without `gives`, the result is that same thing |
| `does` | `{es, en}`: a sentence with a verb that says what happens, without the app's name |
| `time` | `seconds`, `minutes` or `hours` |
| `needs` | optional: `["model"]` if it uses the language model, `["gpu"]`, `["internet"]` |
| `quality` | optional: `exact` (nothing is lost; the default), `good` (some formatting is lost), `guess` (a model interprets it) |
| `uses` | optional: ids of other apps the tool needs by itself (`["prospero"]`). Unless they are installed, the Hub does not offer the route |
| `asks` | optional: what only the person knows: `[{"arg": "voice", "label": {"es": "Voz", "en": "Voice"}, "required": false}]`. With `required: true` the route is offered, and asks before it starts |
| `wait` | when the tool answers with a queued job (below) |
| `outside` | `true` if it publishes, sends or pays something outside this computer. The Hub never puts it in a route by itself |
| `id` | optional: a fixed name for the entry; the tool's name by default |

**Marks in `args`.** A mark fills the whole value (`"$path"`) or goes inside a text (`"Summary of ${title}"`). With a final `?`, the argument is left out when unknown (`"$title?"`). They work inside objects and lists.

| mark | |
|---|---|
| `$path` | absolute local path of the file |
| `$text` | the content, when it is text |
| `$url` | the web address |
| `$json` | the content already parsed, when it is JSON |
| `$uri` | the `hoard://` address of the thing it comes from. If `args` only has `$uri` or `$origin`, the app reads the thing by itself and the route only starts from a thing |
| `$origin` | `{uri, revision, locator?}` of that thing |
| `$id`, `$revision`, `$title`, `$name` | id, revision, title and file name |
| `$type`, `$format` | `document/pdf` and `pdf` |
| `$into` | id of the receiving thing |
| `$project` | shared project, if any |
| `$lang` | `es` or `en` |
| `$folder` | a folder of that conversion's own, where the tool can leave what it makes. Pass it when the tool writes next to the source by default |

**`gives`.** An object, or a list when several things come out; the first is the main one:

- A thing of the app: `{"kind": "deck", "id": "deck.id"}` or `{"kind": "deck", "uri": "uri"}`. When what that tool makes does not come in all the formats of its kind, say so: `"formats": ["text/markdown"]` (a paper filed from a text has no PDF).
- A material: `{"type": "audio/wav", "path": "file.path"}`; `text`, `url` or `json` can take the place of `path`.

The value is the path inside the tool's answer (`a.b.0.c`; a list of paths means the first that exists). `title` and `revision` can be added the same way.

**`wait`.** `{"job": "job.id", "tool": "job_get", "args": {"job_id": "$job"}, "state": "status", "done": ["done"], "failed": ["failed", "cancelled"], "every_s": 3}`. The Hub asks until it ends, and reads `gives` in the last answer of `tool`; a thing that answer does not name is the one the first answer named (a production, which exists before its render ends).

### `delivers`: what the app makes from its things with a tool

The same as `accepts`, starting from an own thing: `kind` (one or a list) instead of `type`. It is for what takes time, uses a model or needs its own tool (reading a chapter aloud, slicing a model). A plain export belongs in `formats`.

An app that turns one loose material into another (text to speech, image to mesh) declares it in `accepts` with `gives: {"type": …}`.

### How the Hub chooses

Each step costs one. `time`, `needs`, `quality`, earlier failures and having to start the app add to the cost, so those fields have to be true. Besides:

- What counts is what the thing **is**, rather than every format it can be saved in. The cover of a presentation is a picture of it: it is used only when a picture is asked for, and never halfway.
- Getting words out of a sound, a video, a picture or a mesh (or the reverse) in `seconds` and without `needs` is taken as filing it, and goes behind whatever really transcribes or reads it.
- Reading out of any text something that only some texts hold (a recipe, an expense, a due date, a contact) is offered behind what works for all of them. The Hub sees this from `type` and `gives`.
- An expense, a task or a contact goes to the app that keeps it before it is saved as a file.
- When what was made does not come out in the format asked for, the Hub goes on by the next route (unless one was chosen with `route`), says so in `left`, and starts next time with the one that works.
- No type is repeated, there are never two `guess` steps in a row, and an app does not deliver to itself.
- Without a destination, ways back to the app one starts from and a second way to make the same thing by its address are left out; with `to`, they are there.

### What is not declared

- Searching, listing, settings, deleting, or anything that changes something other than the result.
- Two tools that do the same: only the better one.
- Tools that have not been tried with a real material.

`x-family.handoffs` is still read: the Hub turns it into `accepts` with `kinds`. If the same tool is declared in `accepts`, `accepts` wins.

## 3. The app's three routes

They sit behind the same protection as the rest of its API; the Hub comes in with the app's token.

### `GET /api/family/things?since=&q=&limit=&type=&kind=&uri=`

The latest things first. `since` is an ISO date, `limit` goes from 1 to 500 (100 by default) and `uri` asks for that one only.

```json
{"ok": true, "v": 1, "app": "cicero", "things": [
  {"uri": "hoard://cicero/deck/7", "kind": "deck", "type": "deck", "title": "January board",
   "updated": "2026-12-21T20:01:00Z", "created": "2026-12-18T09:12:00Z",
   "revision": "r-1f0c…", "summary": "14 slides, 3 approved",
   "project": {"uri": "hoard://atlas/project/3", "title": "Board"}, "formats": ["deck/pptx", "document/pdf"]}
], "more": false}
```

- `revision` changes if, and only if, the content changes. It is how the Hub knows what has become outdated. Without one, the helper takes it from the date.
- `touched` (optional): when somebody last did something with it. Send it if your app rewrites its things by itself (reads them again, migrates them) and dates them with that moment; without it the Hub works it out.
- `summary`: one useful fact, up to 160 characters.
- `type` and `formats` in the row win over those of the manifest: they are for a thing unlike the others of its kind, and also count in `?type=` and in `material`.
- `project` is `null` when there is none.
- When ids contain slashes (`hoard://app/kind/a/b`), pass `uri=` in the row: the helper and the Hub take both spellings (`a/b` and `a%2Fb`) as the same thing.
- It has to answer in under 200 ms: one database query, no files opened.

### `GET /api/family/things/preview?uri=`

A view of the real content, not an icon. `blocks` is an ordered list; the first one is what is drawn small.

```json
{"ok": true, "v": 1, "uri": "hoard://cicero/deck/7", "title": "January board", "type": "deck", "revision": "r-1f0c…",
 "blocks": [
   {"as": "gallery", "images": [{"src": "/api/family/things/asset?uri=…&n=0.0", "alt": "Cover", "width": 960, "height": 540}], "total": 14},
   {"as": "text", "text": "…", "format": "markdown", "truncated": true}
 ]}
```

| `as` | fields |
|---|---|
| `image` | `src`, `alt`, `width?`, `height?` |
| `gallery` | `images: [{src, alt, width?, height?}]` (up to 24), `total` |
| `text` | `text` (up to 6,000 characters), `format`: `plain` or `markdown`, `truncated` |
| `code` | `text`, `language`, `truncated` |
| `table` | `columns: ["…"]`, `rows: [[…]]` (up to 50), `total` |
| `audio` | `src`, `seconds`, `peaks`: up to 400 numbers from 0 to 1; optional `chapters: [{at, title}]` and `lines: [{at, to, who, text}]` (seconds) |
| `video` | `src`, `poster?`, `seconds?`; optional `chapters` and `lines`, as in `audio` |
| `mesh` | `src` (`glb` or `stl`, better under 8 MB), `format`, `size_mm?: [x, y, z]`, `image?` (a picture for the small view) |
| `document` | `src` (PDF), `pages`, `image?` (the first page) |
| `colors` | `items: [{"name", "value": "#rrggbb"}]` |
| `facts` | `items: [{"label": {es, en}, "value": "…"}]` (up to 12): amount, date, state… |
| `link` | `url`, `title`, `site?`, `image?` |
| `place` | `lat`, `lon`, `label?`, `image?` |

Nobody writes the `src` values: the helper is given the file's path and serves it, with seeking inside audio and video.

### `GET /api/family/material?uri=&type=`

The thing, exported. `type` can list several in order of preference (`mesh/3mf,mesh/stl`); without it, the first of `formats`.

```json
{"ok": true, "v": 1, "uri": "hoard://cicero/deck/7", "revision": "r-1f0c…", "type": "document/pdf",
 "title": "January board", "name": "January board.pdf", "bytes": 482113,
 "path": "…/exports/January board.pdf", "src": "/api/family/material?uri=…&type=document%2Fpdf&raw=1"}
```

Texts come in `text`, addresses in `url` and structured data in `json`, instead of `path`. With `raw=1` it answers the bytes. A format it cannot export: 406 and `{"ok": false, "reason": "no_format", "formats": […]}`. A thing that does not exist: 404 and `reason: "not_found"`.

## 4. The shared helper

Python (FastAPI):

```python
# cicero_hoard/family_materials.py
from .hoard_link import fam_materials as fm

def things(q):                       # q.text, q.since (datetime or None), q.limit, q.kinds, q.id
    return [fm.thing("deck", r["id"], r["title"], updated=r["updated_at"], revision=r["rev"],
                     summary=f"{r['slides']} slides") for r in recent_decks(q.text, q.since, q.limit)]

def preview(ref):                    # ref.kind, ref.id, ref.locator, ref.uri; None if it does not exist
    deck = get_deck(ref.id)
    return deck and [fm.gallery([fm.image(p, alt=t) for p, t in thumbs(deck)], total=len(deck.slides)), fm.text(as_markdown(deck))]

def material(ref, type):             # type: one of your `formats`; None if it does not exist
    if type == "text/markdown":
        return fm.content(as_markdown(get_deck(ref.id)))
    return fm.file(export(ref.id, type))        # also fm.url(…) and fm.data(object)

def install(app):
    fm.install_fastapi(app, "cicero", things=things, preview=preview, material=material)
```

and in `main.py`, next to the other family routes: `family_materials.install(app)`.

Node (Express), before `installSpa`:

```js
import { installMaterials, thing, image, gallery, text, table, file, content } from "./hoard-commons/materials.js";
installMaterials(app, {
  app: "links",
  things: (q) => recentLinks(q).map((r) => thing("link", r.id, r.title, { updated: r.updated_at, summary: r.site })),
  preview: (ref) => [image(coverPath(ref.id)), text(articleMarkdown(ref.id))],
  material: (ref, type) => type === "link/url" ? { url: urlOf(ref.id) } : content(articleMarkdown(ref.id)),
});
```

- The type and formats of each `kind` are read from the manifest: they are not repeated.
- The functions can be synchronous or asynchronous. The helper filters, sorts, trims and sets the headers. With `q.text` it looks for the words in the title and the summary; if your function finds something by another field, mark the row with `matched=True`.
- When `q.id` comes, return only that thing, however old.
- `fm.audio(path)` works out the waveform and the length (WAV by itself; the rest with ffmpeg when it is there), and `fm.mesh(path)` the size of an STL (in Python with numpy it also serves a light copy of a heavy one). `fm.table_file(path)` reads a CSV.
- An error in one of your functions answers `{"ok": false, "reason": "error"}` with 500; the Hub uses the last thing it kept.

## 5. The Hub

Everything takes the Hub's own page or the token of any app of the family. Dates are ISO in UTC.

### Things

`GET /api/things?type=&app=&q=&since=&project=&limit=60&offset=0` answers from what the Hub keeps, also with the apps stopped, and refreshes behind. `limit` goes up to 5000. `version` changes only when something that is shown changes; it is also the `ETag` (with `If-None-Match`, 304).

```json
{"ok": true, "version": "7efd0c32fb230489", "total": 1, "took_ms": 15.4, "things": [
  {"uri": "hoard://links/link/0b57dd87-a224-4d6c-aca1-b98502821fa5", "app": "links", "app_name": "Links Hoard",
   "kind": "link", "type": "page", "type_label": {"es": "Página guardada", "en": "Saved page"},
   "title": "El tueste del café", "summary": "127.0.0.1 · 80 palabras",
   "updated": "2026-12-21T22:26:32Z", "created": "2026-12-21T22:26:09Z", "revision": "434900170af4a367",
   "project": null, "formats": ["text/markdown", "link/url"], "running": true, "can_start": true,
   "seen": "2026-12-21T22:37:21Z", "aspect": null, "stale": 1,
   "made_from": {"uri": null, "path": null, "title": "http://127.0.0.1:20010/cafe.html", "outdated": false}}
 ],
 "apps": [{"app": "links", "name": "Links Hoard", "running": true, "can_start": true, "seen": "2026-12-21T22:37:21Z", "things": 1}],
 "types": [{"type": "page", "label": {"es": "Página web", "en": "Web page"}, "things": 1}]}
```

`apart` is there when a thing is not the person's own work: `found` (gathered by a robot: its kind says `gathered`, or its title is an address) or `log` (a machine writes the same few titles over and over). `stale` is how many results made with that thing have become outdated; `made_from` is what it came from; `aspect` is the width over the height of its picture, or `null` until somebody has looked at it.

- `GET /api/things/thumb?uri=` the first picture of its preview, for a card (404 when there is none).
- `GET /api/things/one?uri=` one thing, with `made_from`, `made` (what has come out of it) and whether it is up to date.
- `GET /api/things/preview?uri=` what the app answers, with the `src` values ready for the Hub's page. With the app stopped, the last preview kept (`"saved": true`).
- `GET /api/things/material?uri=&type=` like the app's route; `raw=1`, the bytes.
- `POST /api/things/refresh {app?}` asks again now.
- Inside the Hub, `hub.facet("materials").on_change(fn)` calls `fn([{uri, app, kind, type, title, summary, project, updated, revision, gone}])` with what is new, changed or gone; `all_rows()` gives everything kept.

### Routes

`GET /api/materials/routes?uri=hoard://links/link/12` gives everything that can be done with that thing, best first. `to=deck` (or `to=document/pdf`, `to=cicero`) keeps that destination and gives several alternatives. Instead of `uri`, `from=audio/wav` starts from a loose material. `into=hoard://cicero/deck/7` offers what can be added to that thing.

`asks` also carries what a tool of `x-family.handoffs` needs and the thing does not say of itself. `adds` are the things of other apps this one can be added to: `[{app, app_name, kind, label, tool, does, time, needs}]`; choose one and convert with `into`. When the app asked for only adds to what it already has, `convert` answers 400 with `reason: "needs_into"` and that same list.

```json
{"ok": true,
 "from": {"uri": "hoard://links/link/0b57dd87-…", "type": "page", "title": "El tueste del café", "formats": ["text/markdown", "link/url"]},
 "routes": [
  {"id": "links/link>text/markdown>cicero:deck_from_markdown", "to": "deck", "to_type": "deck",
   "to_label": {"es": "Presentación", "en": "Presentation"}, "app": "cicero", "app_name": "Cicero's Hoard",
   "does": {"es": "Crea una presentación editable con el texto", "en": "Creates an editable presentation from the text"},
   "steps": [{"app": "cicero", "app_name": "Cicero's Hoard", "tool": "deck_from_markdown", "takes": "text/markdown",
              "gives": "cicero/deck", "gives_label": {"es": "Presentación", "en": "Presentation"},
              "does": {"es": "…", "en": "…"}, "time": "seconds", "needs": [], "quality": "exact"}],
   "time": "seconds", "needs": [], "ready": true, "starts": [], "asks": [], "handoff": false, "score": 0.96}
 ], "unavailable": [],
 "adds": [{"app": "people", "app_name": "People's Hoard", "kind": "person", "label": {"es": "Persona", "en": "Person"},
           "tool": "person_things", "does": {"es": "…", "en": "…"}, "time": "seconds", "needs": []}]}
```

### Converting

- `POST /api/materials/convert {"uri", "to"}` takes the best route; with `"route": "<id>"`, that one. Optional: `into`, `title`, `args` (answers to `asks`), `project`, `lang`. A loose material can take the place of `uri`: `{"path": "…"}`, `{"text": "…"}`, `{"url": "…"}` or `{"json": …, "type": "expense/json"}`; `origin: {uri, title?}` says which thing it came from. It answers at once.
- `GET /api/materials/convert?id=` the state; without `id`, the latest ones.
- `POST /api/materials/convert/resume {"id"}` goes on from where it stopped. It is an ordinary errand and also shows under Cross-app errands.

```json
{"ok": true, "id": "mat-20261221-qhtzvbne", "state": "done", "title": "El tueste del café → Presentación",
 "to": "deck", "route": "links/link>text/markdown>cicero:deck_from_markdown",
 "from": {"uri": "hoard://links/link/0b57dd87-…", "type": "page", "title": "El tueste del café", "revision": "434900170af4a367"},
 "done": 1, "total": 1, "time": "seconds",
 "steps": [{"id": "s1", "app": "cicero", "app_name": "Cicero's Hoard", "tool": "deck_from_markdown", "state": "done",
            "does": {"es": "…", "en": "…"}, "started": "2026-12-21T22:38:21Z", "finished": "2026-12-21T22:38:21Z"}],
 "result": {"uri": "hoard://cicero/deck/01MADC2Z53ADQMA3CRPKXWE5HC", "type": "deck", "title": "El tueste del café",
            "revision": "eee57f9ac85f392d", "app": "cicero", "kind": "deck",
            "open": "http://127.0.0.1:20001/#/deck/01MADC2Z53ADQMA3CRPKXWE5HC?family=1"},
 "created": "2026-12-21T22:38:21Z", "updated": "2026-12-21T22:38:21Z"}
```

`state`: `waiting` (it has not gone on yet), `running`, `done`, `failed` (with `error`), `needs_confirm` (the answer was lost: `resume` with `"confirm": true` asks for it again) and `needs_input` (something is missing: `asks`; `resume` with `args`). When it ends, `result` has `uri` (if it is a thing), `type`, `title`, `path`, `text` or `url`, and `open` (the address that opens it). `left`: `[{uri, title, app}]`, what a route that did not reach the end left made.

### Where each thing came from

- `GET /api/materials/stale` what was made from a revision that has changed since. `edited: true` if the person has touched the result afterwards.
- `POST /api/materials/redo {"uri"}` makes it again by the same route from the present revision. It comes out as a new thing; the earlier one is not touched.
- `GET /api/materials/lineage?uri=` the tree upwards and downwards.
- `GET /api/materials` the whole registry: types, what each app accepts and delivers, and the errors of the manifests.

An answer of `stale`; `lineage` gives the same rows, with `from` and `made` nested:

```json
{"ok": true, "total": 1, "items": [
  {"id": 5, "result": {"uri": null, "path": "…/el-tueste-del-cafe.pdf", "type": "document/pdf", "app": "cicero",
                       "app_name": "Cicero's Hoard", "title": "El tueste del café", "gone": false},
   "source": {"uri": "hoard://links/link/0b57dd87-…", "path": null, "title": "El tueste del café"},
   "made_with": "6f192ef8aac2377e", "now": "434900170af4a367", "outdated": true, "edited": false,
   "route": "links/link>text/markdown>cicero:deck_from_markdown>document/pdf", "into": null, "can_redo": true,
   "made_at": "2026-12-21T22:26:32Z"}]}
```

Events: `materials.converted`, `materials.failed`, `materials.stale`.

MCP tools: `hub_things`, `hub_thing_preview`, `hub_routes`, `hub_convert`, `hub_convert_status`, `hub_convert_resume`, `hub_stale`, `hub_redo`, `hub_lineage`, `hub_materials`.
