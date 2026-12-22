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
- Los patrones se aplican al identificador de la app, a sus alias y a los módulos alojados según las reglas siguientes.
- Invalid entries are ignored and reported (`declared_patterns(family)` returns them with one message each).
- A URI fragment (`hoard://x/doc/1#p3`) is used as the locator when no locator is given.

### Alias y módulos alojados

El identificador registrado tiene prioridad. Si falta, el Hub busca una app que declare ese alias en la lista
`x-family.aliases` o que use ese nombre como `module` en `x-family.absorbed_by`. En último lugar busca la anfitriona
que lo incluya en `x-family.absorbs`, donde admite nombres con el sufijo `_hoard`. Dos candidatas con la misma
prioridad dejan el alias sin resolver.

Una app alojada declara `absorbed_by: {id, module}` y funciona con el estado de su anfitriona. Sus patrones se
aplican bajo `/<module>`, que puede contener varios segmentos. La anfitriona también puede declarar patrones para
el identificador de la alojada desde su propia raíz. Si ninguno encaja, se prueban los patrones propios de la
anfitriona cuyo destino está bajo ese módulo. Si tampoco encajan, se ofrece la portada del módulo.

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

### Faustus

Faustus has no manifest on the Hub, yet its addresses resolve like any app's: the snapshot's Faustus status says
where it runs (this PC, or the Spark's published address while it runs there) and `FAUSTUS_OPEN` in `open_uri.py`
holds its pages. `hoard://faustus/chat/<id>` opens the conversation, `hoard://faustus/note/<id>` opens `/api/brain/family-note/<id>` (with `?locator=` when given) and
`hoard://faustus/example/<id>` opens `/library?type=family&example=<id>`, both exact. Any other kind (`memory`,
`document`, `concept`) opens Studio's home with `reason: no_match` and, when the central memory runs, its
`memory_page`. Faustus is never started from here (`launchable: false`): stopped, the answer is `unavailable`.
Tests: `tests/hub/test_open_uri_faustus.py`.

### Destinations for a selection (`hub_handoff_actions`)

`hub_handoff_actions({selection, check?})` reads the receivers each app declares in `x-family.handoffs`
(`{v, tool, accepts, result_kind}`; `accepts` holds `app/kind` or a bare `kind`) and answers, for a selection of
`hoard://` URIs or `{uri, locator?, revision?}` refs, one action per receiving tool: `{app, app_name, state, tool, v,
accepts, result_kind, items, hosted_in?}`, running receivers first. With `check: true` it also reads the live
catalogue of each running receiver (`available`, `input_schema`). Read only: the action runs with `hub_call_app`.
Tests: `tests/hub/test_handoff_actions.py`.

"Send to..." on the page asks `GET /api/family/handoffs?uri=` (`hub_handoff_form {uri}`, module `hub/handoffs.py`): the
same receivers, checked against their live catalogue, each with the fields of its `payload`
(`composer: {fields: [{name, type, required, example?, enum?, default?}], defaults}`), plus `unavailable` with the
reason. `type` is a scalar, `ref` / `refs` / `quote` / `quotes` (the item itself), `words` (a list of strings) or
`json`. Tests: `tests/hub/test_handoffs.py`, `tests/hub/test_search_handoffs_browser.py`.

### Ficha de la memoria

When the answer is not the exact place (`exact: false` with `reason: no_pattern | no_match | module_off`) and the
central memory is running, the answer also carries

```json
"memory_page": {"url": "http://127.0.0.1:5255/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7&locator=p.%202",
                "app": "mopple", "app_name": "Mopple's Hoard", "state": "running"}
```

Con una app de origen registrada, «Abrir» lleva a esa app y «Ver en la memoria» lleva a la ficha.
Si el origen carece de manifiesto y alias, el Hub consulta la ficha por su URI. Si existe, «Abrir» lleva directamente
a ella. En ese caso `reason` vale `memory_page`, `uri_app` identifica el origen y `url` coincide con
`memory_page.url`. Un resultado de búsqueda de la propia memoria ya acredita la existencia de la ficha.
Una URI sin app ni ficha conocida devuelve `404 unknown_app`.

- The path is the one the memory declares in its manifest, `x-family.item_page.path` (`/item?uri={uri}&locator={locator}`),
  used when it starts with `/`, stays inside the app and only has `{uri}` and `{locator}`; otherwise that default.
  `{uri}` is the URI without its fragment and `{locator}` the passage locator, both percent-encoded. Without a locator
  a query parameter that only carries `{locator}` is dropped.
- It is offered whatever the owning app's state (stopped, not startable): the memory can still show the item.
- Para una app registrada, el enlace adicional se ofrece cuando falta un destino exacto y la memoria está en marcha.
  Los patrones de la propia memoria ya identifican sus fichas.
- `POST /api/open {uri, locator?, target: "memory"}` opens it in the memory's own window (`opened_url`, `opened_app`,
  `opened_app_name`, `target: "memory"`); the owning app is neither started nor opened. `409 no_memory_page` when the
  resolution offers none.

### Apps con ventana propia

La app declara en su manifiesto `"x-family": {"open_route": "/api/family/open"}`. La ruta es relativa a la dirección
de la app, empieza por `/` y tiene hasta 200 caracteres. Admite letras ASCII, cifras y `._~/-`. El Hub descarta
rutas con `//`, segmentos `..`, espacios, barras invertidas, consulta o fragmento.

Al abrir un elemento, el Hub hace un `POST` a esa ruta con la credencial habitual de la app y un plazo de cinco
segundos. Envía, por ejemplo, `{"uri":"hoard://archivo/documento/7","locator":"pagina/3"}`. Separa el fragmento
de la URI y usa `null` si falta el localizador. Para un módulo alojado, el puente es el de la anfitriona. El botón
«Abrir» de una app de escritorio que ya está en marcha envía `{}` para traer su ventana al frente.

La app responde con HTTP 200 y `{"ok":true,"opened":true,"exact":true}`. Puede devolver `exact: false` si solo
ha abierto la portada. El Hub devuelve `mode: "app"`, también cuando se solicitó `mode: "browser"`. Una respuesta
inválida, un error del puente o la falta de respuesta se comunican como `502 open_failed` en la apertura por URI.
En un Hub aislado, la apertura por URI devuelve `opened: false` y `mode: "headless"` sin contactar con el puente.

## HTTP y herramientas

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
- Errors: `400 bad_uri` (not a family URI, spaces, too long), `404 unknown_app`, and `404 not_found` for an address of the Hub's own
  spaces that names nothing: an Ágora thread or task that does not exist, or an agents' note the memory does not have. A
  memory that is slow or stopped never makes an item missing.

`POST /api/open {uri, locator?, start?, mode?}` abre el elemento. Las apps con `open_route` reciben la URI en su
puente. Las demás usan su ventana habitual o una pestaña si se solicita `mode: "browser"`; con `mode: "page"` no se
abre nada aquí y la página que lo pide va a `url` ella misma, como en un teléfono. Si la app requiere arranque,
`start: true` lo autoriza. En su ausencia la respuesta es `409 not_running` con el destino resuelto. Una ventana que
ya está abierta va al sitio pedido; si se pide la dirección de la app sin más, solo pasa delante.

Desde una página no hace falta llamar a la ruta: `hoardGestures.openThing({uri, title?, locator?})` abre una cosa y
`hoardGestures.openApp(id)` una app, y las dos saben dónde está la persona. En el ordenador del Hub sale la ventana. En un
teléfono, o en un navegador que mira el Hub desde otro equipo, piden `mode: "page"` y va la propia página. De viaje la
respuesta es `mode: "url"` y se abre dentro del Hub. Quien llame a la ruta por su cuenta pasa la respuesta a
`hoardGestures.arrive(respuesta)`. Una app de escritorio no tiene página para un teléfono: se abre su ficha de la memoria
y, si la memoria está parada, la respuesta es `409 only_here` y la cosa se enseña en el vistazo. Sin conexión, `openApp` va a
la app si su manifiesto dice `"x-family": {"offline": true}` (su página funciona sin red) y este dispositivo ya la había abierto.

### The way back

`POST /api/open` also takes `title` and `origin: {page, title?, uri?, row?, scroll?, view?}`: where the person was. `page` is a
path of the app that sends it (the app is the one that asks with its token, or the Hub's own page), `row` the thing that was
pressed and `scroll` the boxes that were scrolled, `[[selector, top]]`. The shared code sends it on its own
(`window.hoardGestures.here()`): the common gestures, `<hoard-related>`, `<hoard-known>` and the family links. An app that
opens with its own code passes the same object to `fam_open.open_in_app(..., origin=)` / `openInApp(…, { origin })`; without
one, the page named by `Referer`, and at least the app's window, are still a way back. Facet `arrivals`
(`hoard_link/hub/arrivals.py`):

| | |
|---|---|
| `GET /api/arrival?app=&page=` | `{found, exact, id, uri, title, ts, origin: {app, app_name, page, title, uri, view}}`: whether that page was opened from somewhere. An app that rewrites its address as it loads is still recognised for two minutes; an arrival counts for twelve hours. `returned: {id, row, scroll}` on the page somebody has just come back to |
| `POST /api/arrival/back {id? \| uri? \| app?, mode?}` | brings that window forward on its page (`opened`, `url`); with `mode: "page"`, only says where and the page goes there |
| `hub_return_point {uri?, app?, go?}` | the same for an agent: where it is, or, with `go: true`, there |

Tests: `tests/hub/test_arrivals.py` (three windows, a closed one, a phone).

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

Los patrones declarados por la anfitriona se interpretan desde su raíz. La relación entre los identificadores
actuales, los antiguos y los módulos se describe en «Alias y módulos alojados».

### The Hub's own spaces (`agora`, `agents`)

Like Faustus, two spaces with no app of their own own addresses (`HUB_SPACES` in `open_uri.py`), served by the Hub:
`hoard://agora/decision/thread-<id>`, `hoard://agora/thread/<id>`, `hoard://agora/thread-<id>` and `hoard://agora/task/<id>`, in whatever space it is, open the Ágora
thread (`<hub>/#agora-<id>`, `reason: pattern`, exact). What a space cannot open exactly (an agents' note
`hoard://agents/note/<sha>`, a production decision `hoard://agora/decision/production-<n>`) opens the central
memory's page of the item (`reason: memory_page`, `exact: true`, `space`), and the Ágora (`/#hub/agora`) when the
memory is not running. A real app with the same id keeps its addresses. Tests: `tests/hub/test_open_uri_spaces.py`.

A copied link to a memory item with no owner (no app, no space) is described with `mopple_get {uris, scope_mode:
"all"}`: an item filed under a work project is found too, so the link opens the same memory page as from a result
(before, only the personal scope was asked and the link failed with `unknown_app`).

`hub_handoff_actions` takes `selection` or `uris` (a list, one string, or a JSON list in a string), e.g.
`{"uris": ["hoard://links/link/1"]}`; a selection no receiver accepts is `{ok: true, actions: []}`, an empty one is
`bad_selection` with an example in the error.

### «Related» opens through the Hub

`<hoard-related>` asks `GET <endpoint>/open` (now with the Hub's `action`), lets the page take over
(`hoard-related-open`, detail `{url, exact, action, item}`), asks inline before starting a stopped app, says when
the app cannot be started, and has the Hub open it with `POST <endpoint>/open {uri, locator?, start}` (Python
`fam_related.install_fastapi`, Node `installRelated`): the app's window or its bridge, like Buscar and the palette.
Only when an older app has no POST route does a running destination open in a browser tab.
