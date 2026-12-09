# Open by URI (`open_uri`)

Every item the family publishes to the central memory has a URI, `hoard://<app>/<type>/<id>`. Open by URI turns that
URI (and, for a passage, its locator) into the address of the item inside the app that owns it, so a search result can
open the exact place instead of the app's home page. Module `hoard_link/hub/open_uri.py`, page client
`ui/open_uri.js`, used by the command palette (`ui/palette.js`), the Search tab (`ui/search.js`), «Hoy»
(`ui/today_home.js`) and the family links of the Hub's own pages (below).

## The contract: `x-family.open`

Opt-in. An app lists, in its manifest (`faustus-plugin.json`), how its URIs map to its own pages:

```json
"x-family": {
  "open": [
    {"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/#/documentos/{id}?p={page}"},
    {"uri": "hoard://kafka/document/{id}", "path": "/#/documentos/{id}"},
    {"uri": "hoard://links/document/article-{id}", "path": "/#/link/{id}"},
    {"uri": "hoard://talos/{kind}/{rest*}", "path": "/memory?uri={uri}"}
  ]
}
```

| Key | Required | Meaning |
|---|---|---|
| `uri` | yes | Pattern over the URI, without its `#fragment`. Literal text matches exactly. `{name}` matches one path segment (no `/`); `{name*}` matches the rest of the URI and must end the pattern. Names are `[a-z_][a-z0-9_]*`; `uri` and `locator` are reserved. Literal text may share a segment with a placeholder (`article-{id}`). |
| `path` | yes | Where the item lives, relative to the app's address. Starts with `/`, `#` or `?`. It cannot name another host (`//`, `://`), use backslashes or spaces. Placeholders are filled with the decoded value, percent-encoded again; `{name*}` keeps its `/`. `{uri}` is the whole URI and `{locator}` the passage locator, both encoded. |
| `locator` | no | Pattern over the passage locator (`page:{page}`, `section-{n}`). The entry is used only when a locator is given and matches it; its placeholders can be used in `path`. |

Rules:

- The first entry that matches wins. List the entry that uses the locator before the same entry without it.
- An entry whose `path` uses `{locator}`, or that has `locator`, is skipped when there is no locator.
- A value that decodes to `/`, `.` or `..` in a one-segment placeholder, or an empty, `.` or `..` segment in a
  `{name*}` placeholder, does not match: no climbing out of the app.
- An app may only declare patterns for its own URIs (`hoard://<its id>/...`); patterns for another app are ignored.
- Invalid entries are ignored and reported (`declared_patterns(family)` returns them with one message each).
- A URI fragment (`hoard://x/doc/1#p3`) is used as the locator when no locator is given.

### Apps hosted inside another

An app with `x-family.absorbed_by: {id, module}` that is not standalone resolves under its host: its own patterns are
relative to `/<module>` on the host's address (`module` may be a nested path such as `legacy/funes`). The host may also
declare patterns for the guest's URIs, relative to its own root. Without a pattern, the guest's module page on the host
opens. The host's state decides whether it must be started.

When the host runs but answers that the guest's module is switched off (`409`, or an error naming `module_disabled` /
"module is off"), the Hub lists the guest as `down` with `hosted_off: true` (see `hub_list_apps`), and resolving one of
its URIs offers the host instead of a module page that only refuses: `reason: "module_off"`, `module_off: true`,
`exact: false`, `url` = the host's home (where the module is switched on), `app` = the host and `action` from the
host's state (`open`, `start`, `unavailable`); the note says the module is off.

### Without a pattern

An app that declares nothing, or whose patterns do not fit the URI, opens on its home page, and the answer says so
(`exact: false`, `reason: no_pattern | no_match`, `note`). Before answering that, the Hub compares the manifests of
the URI's app and of its host with the disk and, when one changed, resolves again with the new reading (a pattern
declared after the Hub started is used at once; see [manifests.md](manifests.md)).

### The fallback destination: the memory's own page

When the answer is not the exact place (`exact: false` with `reason: no_pattern | no_match | module_off`) and the
central memory is running, the answer also carries

```json
"memory_page": {"url": "http://127.0.0.1:5255/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7&locator=p.%202",
                "app": "mopple", "app_name": "Mopple's Hoard", "state": "running"}
```

the memory's page for that item (title, app, dates, fragments, links). It is an alternative, never a replacement:
`url`, `app` and `action` still describe the owning app, and the pages show both («Abrir» and «Ver en la memoria»).

- The path is the one the memory declares in its manifest, `x-family.item_page.path` (`/item?uri={uri}&locator={locator}`),
  used when it starts with `/`, stays inside the app and only has `{uri}` and `{locator}`; otherwise that default.
  `{uri}` is the URI without its fragment and `{locator}` the passage locator, both percent-encoded. Without a locator
  a query parameter that only carries `{locator}` is dropped.
- It is offered whatever the owning app's state (stopped, not startable): the memory can still show the item.
- It is not offered for an exact place, for the memory's own URIs (its patterns already open them), or while the
  memory is not installed or not running. The Hub does not ask the memory whether it holds the item: a hit of the
  search, the palette or «Hoy» came from it; for any other URI the memory's page says so itself (it shows nothing
  across scopes).
- `POST /api/open {uri, locator?, target: "memory"}` opens it in the memory's own window (`opened_url`, `opened_app`,
  `opened_app_name`, `target: "memory"`); the owning app is neither started nor opened. `409 no_memory_page` when the
  resolution offers none.

## HTTP and tool

Every route answers the Hub's page or a family token only; anything else gets `401` and no data (see
[route-auth.md](route-auth.md)).

`GET /api/open?uri=&locator=` resolves without opening anything:

```json
{"ok": true, "uri": "hoard://kafka/document/7", "locator": "page:3", "uri_app": "kafka", "app": "kafka",
 "app_name": "Kafka's Hoard", "state": "running", "launchable": true, "action": "open",
 "url": "http://127.0.0.1:5200/#/documentos/7?p=3", "exact": true, "locator_used": true,
 "pattern": {"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/#/documentos/{id}?p={page}"},
 "reason": "pattern", "note": {"es": "...", "en": "..."}}
```

- `app` is the app whose window opens (the host for a hosted app; then `hosted_in`, `module` and `guest_name` are set).
- `action`: `open` (running or starting), `start` (stopped and the Hub can start it), `unavailable` (stopped and it
  cannot).
- Errors: `400 bad_uri` (not a family URI, spaces, too long) and `404 unknown_app`.

`POST /api/open {uri, locator?, start?, mode?}` (the Hub's page or a family token: apps relay with their own) opens the address in the
app's usual window, the same way the Hub opens an app (`mode: "browser"` for a browser tab). A stopped app is started
first only with `start: true`; otherwise the answer is `409 not_running` with the resolution. An isolated Hub opens
nothing and answers `mode: "headless"`.

`GET /api/open/recall?q=&limit=8&passages=1` asks the central memory (`mopple_recall`, 4 s, passages by default, with
`dates: true`, `matched_terms: true` and `facets: ["origin_app"]`) and returns each hit already resolved: `{ok, q,
memory: up|down|error, passages, total?, apps?: [{app, name, count}], hits: [{uri, title, snippet, app, kind, locator,
date, dates?: {valid_from, valid_to, recorded_from}, matched_terms?, matched_words?, score?, open: {ok, url, exact, app,
app_name, state, action, locator_used, hosted_in?, guest_name?, module?, reason, note, memory_page?}}]}`. `total` and
`apps` are the memory's exact counts of the whole result list. The memory not installed or not running is `memory:
"down"` and nothing is asked; it is never started from here. `date` is the hit's own date (`valid_from`,
`recorded_from`, ... or `source.added_at`). A memory too old for the three extras, or for passages, is asked once more
without what it refused.

`GET /api/open/describe?uri=` says what a URI names, for a link's label: `{ok, uri, app, kind, id, locator, title,
app_name, known, reason, item_kind?}` (the shape of `fam_open.describe`). `title` comes from the memory's short card
(`mopple_get {uris: [uri]}`, one call within 1.2 s, at most 8 at once), `app_name` from the Hub's own app list.
`known` says whether the memory holds the item; `reason` is `null`, `not_found`, `timeout`, `busy` or
`memory_unavailable` (the app and the type are still named). An answer is kept per URI for 300 s (a miss or a failure
15 s; `cached: true`), and forgotten when a manifest is read again. `400 bad_uri` for anything else.

Tools (read only): `hub_open_uri {uri, locator?}`, the same answer as `GET /api/open` (it opens nothing), and
`hub_describe_uri {uri}`, the same answer as `GET /api/open/describe`.

## Family links on the Hub's own pages

The Hub serves the browser script of «family links» at the address every app serves it,
`GET /api/family/uri-links.js` (`hoard_link/uri_links_element.py`; no data, so no credentials), and answers the routes
that script calls by default under the same names: `GET`/`POST /api/family/open` and `GET
/api/family/open/describe` are the Hub's own `/api/open` and `/api/open/describe` (same credentials).
`HubOpenUri.links(root)` in `ui/open_uri.js` imports the script once and calls `enhance(root, {endpoint: "/api/open",
lang})`: every `hoard://<app>/<type>/<id>` written under `root`, now or later, becomes a link «app · title» that opens
the exact place (see `docs/FAMILY.md` §19). It is on in:

| View | What is linked |
|---|---|
| Agora, a conversation (`ui/agora.js`) | messages (`<pre data-hoard-links="on">`), the resolution, prose blocks and the debate's question; code peeks, paths, steps and frozen files stay as they are |
| Notifications (`ui/notify.js`) | the text of a notification (not its one-line preview) |
| Chats (`ui/chats.js`) | each message |
| Mail, the reader (`ui/mail.js`) | the message's text |
| Second brain, a plan's note (`ui/brain.js`) | the note |
| The assistant's panel | through the shared launcher, as in every app: `/api/copilot/info` names the script (`family_links`) |

## Command palette

Ctrl+K / ⌘K, or the search field in the header. In «Ir a», typing two characters or more asks
`/api/open/recall` after 250 ms; each new keystroke cancels the previous request. Memory hits form their own group with
the document, the origin app (a hosted app is named with its host), the locator, how long ago it is from, the words it
matched marked (the memory's `matched_words`) and a badge «exacto» or «portada». Enter opens the exact place through
`POST /api/open`; a hit whose app has no deep link opens the app's home and the toast says so, and its row also offers
«Ver en la memoria» (the button, or Shift+Enter): the memory's own page of the item. A stopped app asks inside the
palette before starting it. «Buscar … en todo el contenido» shows the memory's exact total for the words typed and the
apps that hold the most. While the memory is loading,
empty, down or failing, a note says so and apps, tabs and actions keep working. Stopping or restarting an app, stopping
everything and stopping Faustus ask first; Esc goes back from a question to the list. Tab and Shift+Tab jump between
groups; `>` switches to actions and Backspace on an empty box goes back. Recent commands and memory hits are kept for
the browser session (`sessionStorage`). Roles: `dialog`, `combobox` driving a `listbox` of `option`s, and a polite
status line for the memory's state. Below 600 px the palette takes the whole screen.

## Patterns the apps declare

Read from each app's `faustus-plugin.json` → `x-family.open` on 09-12-2026 (read only; the manifests are the truth and
`hub_open_uri` reads them live). `{id}` stands for the one segment each pattern takes; «+ locator» marks the patterns
that also go to a passage. A URI of an app that is not listed for it opens the app's home page (`exact: false`), with
the memory's page beside it.

| App (manifest id) | URIs with an exact place → where |
|---|---|
| `atlas` | `project/{id}` → `/?project=`, `file/{id}` → `/?file=`, `anchor/{id}` → `/?anchor=` |
| `cicero` | `deck/{id}` → `/#/deck/{id}`; `source/{id}` → `/#/source/{id}` (+ locator `chars:{from}-{to}` → `?from=&to=`) |
| `coase` | `case/{id}` → `/dossiers/?case=`, `report/{id}` → `/dossiers/?report=`, `source/{id}` → `/dossiers/?source=` (+ locator `chars:{from}-{to}`) |
| `cookhoard` | `recipe/{id}` → `/#/recipes/{id}` |
| `daguerre` | `photo/{id}`, `album/{id}`, `place/{id}` → `/photos/?photo= \| album= \| place=` |
| `dantzig` | `plan/{id}`, `run/{id}` → `/#/record/{id}`; `catalog/{id}` → `/configurator#/catalog/{id}`; `export/{id}` → `/api/exports/{id}` |
| `darwin` | `source/{id}` → `/?open={id}#history`; `capture/{id}`, `document/capture-{id}`, `idea/{id}`, `proposal/{id}`, `delivery/{id}` → `/?item=<type>:{id}#history`; `gap/{id}` → `/?item=gap:{id}#gaps` |
| `dorian` | `claim/{id}` → `/#/claim/{id}`, `source/{id}` → `/#/source/{id}` |
| `drucker` | `engagement/{id}` → `/#/encargos/{id}`, `deliverable/{id}` → `/#/revision/{id}` |
| `gamerhoard` | `game/{id}` → `/open/game/{id}` |
| `hermes` | `shipment/{id}` → `/shipments/#/envio/{id}`, `trip/{id}` → `/shipments/#/viaje/{id}`, `watcher/{id}` → `/products/#/watchers/{id}`, `target/{id}` → `/products/#/target/{id}` |
| `homehoard` | `item/{id}`, `room/{id}`, `container/{id}` → `/item/{id}`, `/room/{id}`, `/container/{id}` |
| `hypatia` | `document/{id}` and `source/{id}` → `/#/open/source/{id}` (+ locators `ord:{ord}/chunk:{chunk}` and `…/page:{page}` → `?chunk=&page=`); `citation/{ref}` → `/#/open/citation/{ref}`; `question/{id}` → `/#/open/question/{id}` |
| `jobhunter` | `job/{id}` → `/#/job/{id}` |
| `kafka` | `document/{id}` → `/#/documentos/{id}` (+ locator `page:{page}` → `?p={page}`) |
| `ledger` | `tx/{id}` → `/#/movimientos?tx={id}` |
| `links` | `link/{id}`, `document/article-{id}`, `document/digest-{id}`, `digest/{id}` → `/#/link/{id}` (+ locators `p-{para}` and `translation:{lang}:p-{para}` → `?paragraph=p-{para}`; `s{segment}` → `?segment=`); `highlight/{id}` → `/#/highlight/{id}` |
| `maxwell`, `shannon` | `record/{id}` → `/?record={id}` |
| `mercator` | `post/{id}` → `/publicacion#post-{id}`; `crm/company/{id}`, `crm/deal/{id}` → `/?crm=company-{id} \| deal-{id}#crm` |
| `mopple` | every `hoard://mopple/{kind}/…` → `/item?uri={uri}` (+ any locator → `&locator=`); its `x-family.item_page.path` is the fallback page for every other app's items |
| `nightingale` | `chart/{id}` → `/data/#/charts/{id}`, `dashboard/{slug}` → `/data/#/dashboards-code/{slug}`, `dataset/{id}`, `term/{id}` → `/data/#/open?uri={uri}` |
| `nikias`, `phidias` | `project/{id}`, `export/{id}` → `/#/project/{id}` |
| `people` | `person/{id}` → `/#/personas/{id}`, `context/{id}` → `/#/contextos/{id}`; `commitment/{id}`, `gift/{id}`, `context-item/{id}`, `alias/{id}`, `fact/{id}` → `/#/abrir/<type>/{id}` |
| `prometheus` | `job/{id}` → `/#/modelos?s=jobs&job={id}`, `node/{id}` → `/#/spark/{id}`, `history/{id}` → `/#/historial/{id}` |
| `prospero` | `project/{id}` → `/generation/#/p/{id}`, `production/{slug}` → `/generation/#/productions/{slug}`; for its guest `lumiere`: `project/{id}` → `/editing/#/p/{id}`, `render/{id}` → `/editing/api/renders/{id}/file` |
| `pygmalion` | `job/{id}`, `model/{id}`, `artifact/{id}`, `dataset/{id}`, `capture/{id}` → `/training/#/trabajos \| modelos \| linaje \| datasets \| captura/{id}`; for its guest `galton`: `run`, `suite`, `matrix`, `brief-run`, `web-run`, `video-run`, `agent-campaign/{id}` → `/evaluation/#/ejecutar \| pruebas \| arneses \| encargos \| webs \| videos \| agentes/{id}` |
| `seurat` | `model/{id}`, `export/{id}` → `/#/model/{id}` |
| `silver` | `battle/{id}` → `/#/combate/{id}`, `trainer/{id}` → `/#/entrenador/{id}`, `gym/{id}` → `/#/gimnasio/{id}`, `league/{id}` → `/#/liga/{id}`, `cup/{id}` → `/#/copa/{id}` |
| `talos` | `digest/meeting-{id}` → `/audio/#/sesiones/{id}`; `digest/session-{id}` → `/static/knowledge.html?entry=project_session:{id}`; `procedure/procedure-{id}` → `/static/knowledge.html?entry=procedure:{id}` |
| `vitruvius` | `project/{id}` → `/design/#/projects/{id}`; `document/{id}` (+ locator `section:{section}`), `source/{id}`, `style/{id}`, `palette/{id}`, `font-pairing/{id}`, `rule/{id}` → `/design/#/open?uri={uri}`; for its guest `babel`: `document/{id}` (+ locator `symbol:{symbol}`), `library/{id}`, `docset/{id}` → `/babel/#/open?uri={uri}` |
| `vulcan` | `model/{id}` → `/library/#/modelo/{id}`; for its guests: `daedalus/job/{id}` → `/daedalus/?job=`, `gepetto/project/{id}` → `/gepetto/?project=`, `platos/document/{id}` → `/plato/?document=`, `heron/build/{id}` → `/heron/?build=`, `gulliver/model/{id}` → `/gulliver/#/m/{id}` |
| `writer` | `project/{id}` → `/#/open?uri={uri}`; for its guest `borges`: `document/{id}` → `/#/open?uri={uri}` (+ locators `unit/{unit}` and `unit/{unit}/chunk/{chunk}` → `&locator=`) |

No pattern yet (the home page opens, and the memory's page when it runs): `baird`, `cyrano`, `gargantua`, `hyde`,
`kinect-hoard`, and the Hub itself. Types the tables above do not list for an app (for instance `kafka/series/{id}`,
`darwin/entity/{id}` or `cicero/theme/{id}`) have no page of their own in that app.

A host's patterns for a guest's URIs are read only while the guest's manifest says it lives in that host
(`x-family.absorbed_by`, not standalone); they are relative to the host's root.
