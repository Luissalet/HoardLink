# Open by URI (`open_uri`)

Every item the family publishes to the central memory has a URI, `hoard://<app>/<type>/<id>`. Open by URI turns that
URI (and, for a passage, its locator) into the address of the item inside the app that owns it, so a search result can
open the exact place instead of the app's home page. Module `hoard_link/hub/open_uri.py`, page client
`ui/open_uri.js`, used by the command palette (`ui/palette.js`).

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

`GET /api/open/recall?q=&limit=8&passages=1` asks the central memory (`mopple_recall`, 4 s, passages by default) and
returns each hit already resolved: `{ok, q, memory: up|down|error, passages, hits: [{uri, title, snippet, app, kind,
locator, date, score?, open: {ok, url, exact, app, app_name, state, action, locator_used, hosted_in?, guest_name?,
module?, reason, note}}]}`. The memory not installed or not running is `memory: "down"` and nothing is asked; it is
never started from here. `date` is the hit's own date when the memory sends one (`valid_from`, `recorded_at`, ... or
`source.added_at`); the current recall does not always send one.

Tool `hub_open_uri {uri, locator?}` (read only): the same answer as `GET /api/open`. It opens nothing.

## Command palette

Ctrl+K / ⌘K, or the search field in the header. In «Ir a», typing two characters or more asks
`/api/open/recall` after 250 ms; each new keystroke cancels the previous request. Memory hits form their own group with
the document, the origin app (a hosted app is named with its host), the locator, the date when there is one, and a badge
«exacto» or «portada». Enter opens the exact place through `POST /api/open`; a hit whose app has no deep link opens the
app's home and the toast says so; a stopped app asks inside the palette before starting it. While the memory is loading,
empty, down or failing, a note says so and apps, tabs and actions keep working. Stopping or restarting an app, stopping
everything and stopping Faustus ask first; Esc goes back from a question to the list. Tab and Shift+Tab jump between
groups; `>` switches to actions and Backspace on an empty box goes back. Recent commands and memory hits are kept for
the browser session (`sessionStorage`). Roles: `dialog`, `combobox` driving a `listbox` of `option`s, and a polite
status line for the memory's state. Below 600 px the palette takes the whole screen.

## Patterns proposed for the apps that publish to the memory

Read from each app's interface routes (read-only, 09-12-2026). Nothing has been applied: each block goes into that
app's `faustus-plugin.json` → `x-family.open`. URIs without a deep link are listed so the app can add one.

| App | Manifest | `x-family.open` to add | URIs without a deep link (work for the app) |
|---|---|---|---|
| Kafka | `Kafka's Hoard/faustus-plugin.json` | `[{"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/#/documentos/{id}?p={page}"}, {"uri": "hoard://kafka/document/{id}", "path": "/#/documentos/{id}"}]` | `series/{id}` (no series page; dossiers are a different table) |
| Links | `Links Hoard/faustus-plugin.json` | `[{"uri": "hoard://links/link/{id}", "path": "/#/link/{id}"}, {"uri": "hoard://links/document/article-{id}", "path": "/#/link/{id}"}, {"uri": "hoard://links/document/digest-{id}", "path": "/#/link/{id}"}, {"uri": "hoard://links/digest/{id}", "path": "/#/link/{id}"}]` | `highlight/{id}` (the URI does not carry its link); passages: the reader needs `paragraph` and the full `version`, the locator `p-<16 hex>-<n>` only has 16 characters of it |
| Darwin | `Darwin's Hoard/faustus-plugin.json` | `[{"uri": "hoard://darwin/source/{id}", "path": "/?open={id}#history"}]` | `capture`, `document/capture-*`, `idea`, `proposal`, `delivery`, `entity`, `gap`, `suit`... (only discoveries open by id; non-numeric ids are digests the page cannot open) |
| Hypatia | `Hypatia's Hoard/faustus-plugin.json` | none possible yet | `document/{source id}`, `question/{id}`, `citation/*`: routes exist per subject (`/#/subject/{subjectId}`), not per source or question |
| Cicero | `Cicero's Hoard/faustus-plugin.json` | `[{"uri": "hoard://cicero/deck/{id}", "path": "/#/deck/{id}"}]` | `source/{id}` (the URI lacks its deck), `theme/{id}` |
| Coase | `Coase's Hoard/faustus-plugin.json` | `[{"uri": "hoard://coase/case/{id}", "path": "/?case={id}"}]` | `report/{id}` (needs its case: `/?case=&report=`), `source/{id}` |
| People | `People's Hoard/faustus-plugin.json` | `[{"uri": "hoard://people/person/{id}", "path": "/#/personas/{id}"}, {"uri": "hoard://people/context/{id}", "path": "/#/contextos/{id}"}]` | `commitment/{id}` (list only, `#/compromisos`), `context-item`, `gift`, `alias`, `fact` (the URI lacks the person) |
| Talos | `Talos's Hoard/faustus-plugin.json` | `[{"uri": "hoard://talos/digest/meeting-{id}", "path": "/audio/#/sesiones/{id}"}]` | `digest/session-*` (work sessions), `procedure/*` |
| Vitruvius | `Vitruvius's Hoard/faustus-plugin.json` | none possible yet | every `vitruvius/*` and `babel/*` URI: their ids are digests of the source identity that the pages cannot look up |
| Nightingale | `Nightingale's Hoard/faustus-plugin.json` | `[{"uri": "hoard://nightingale/dataset/{name}", "path": "/#/datasets/{name}"}]` | `chart/{id}` (the charts page takes no id) |
| Mopple (Library) | `Mopple's Hoard/faustus-plugin.json` | none possible yet | `entity`, `skill`, `refresh`, `chunk`: the Library has no address for one item (`/library` takes no query or URI) |
