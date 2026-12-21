# Central memory status (`knowledge_status`)

The family moves its knowledge reads to Mopple's Hoard (the central memory) one app at a time. Each app has a setting
`knowledge.backend`: `local` (only its own search), `shadow` (the local answer is returned and the same question is
also asked to the central memory, only to compare) and `mopple` (the central memory answers; the local search is the
fallback). Each app reports how that goes in a block of its status. This facet gathers those blocks in one place, with
the central memory's periodic refresh and its vector coverage. It only reads: it never writes and never changes an
app's settings.

Module `hoard_link/hub/knowledge_status.py`, UI page **Sistema → Memoria central** / **System → Central memory**
(`ui/knowledge_status.js`, `ui/knowledge_status.css`). It keeps no data of its own.

## What is read

For each running app (state `running`, `foreign` or `starting` in the hub's snapshot), every app at the same time (one
worker per app, up to 48: the report costs its slowest app, not one budget per wave of apps), each within a 3 s budget
(an attempt may use what is left of it):

1. the status tool the manifest names in `x-family.status_tool`, called with `{}` through the agent contract;
2. every path the manifest names in `x-family.status_path`: a path (`"/api/knowledge"`), a list of paths, or
   `{lane: path}` (`{"design": "/design/api/health", "docs": "/babel/api/health"}`), each path on the app's own address.
   With names, each path is one lane by that name, and a path that fails or has no block is still listed, as
   `unavailable` with the reason (a module host answers 409 for a module that is off), without raising attention. A
   declared path may answer the block itself, without the `knowledge` key around it;
3. when nothing was declared or found: the known status paths, `GET /api/health` then `GET /api/status`, up to the
   first block. When one of them answers as a module host (`modules: [{module, state}]`, each module served under
   `/<module>/`), each module that is `on` is read the same way under `/<module>/` as a lane named after it; modules
   that are off are only named (`modules_off`), never woken.

A block is the value of `knowledge`, `knowledgeBackend` or `mopple_lanes` (several lanes by name, an object or a
list), at the top of the answer or one level down. A value only counts when it looks like a block (a stage name, or an
object with at least one known field), so other `knowledge`-like keys are not mistaken for one.

Not read:

* `mopple` itself, which has its own section;
* apps absorbed by another (`x-family.absorbed_by: {id}` with `standalone` not true, the same rule as the Apps page):
  they live inside their host and answer through it (their own address answers 409). They are listed under `hosted`
  with their host and never raise attention;
* apps that are not running, listed by name under `stopped`.

## The common shape

Keys are folded to snake_case (`meanOverlap` → `mean_overlap`, `reachable` → `mopple_reachable`, `effectiveBackend` → `effective`). Counters nested in
an object (`read: {...}`, `publish: {...}`) are lifted into the lane. Every lane has:

| field | meaning |
|---|---|
| `lane` | the lane name (`mopple_lanes`), or null |
| `stage` | `local`, `shadow` or `mopple`: `effective` when the app reports it, else `backend` |
| `backend`, `effective`, `match` | the setting, what it behaves as, the match mode |
| `comparisons`, `mean_overlap`, `mean_local_recall`, `dropped` | shadow comparisons and what they found |
| `verdict` | what those figures mean: `unused` (set up, never asked), `few` (under 20 comparisons), `low` (it finds under 40 % of what the app finds: do not switch), `partial`, `ready` (75 % or more: it can take over), or `null` |
| `served_by_mopple`, `fallbacks`, `last_fallback_reason`, `local_only`, `last_mopple_ms` | reads answered by the central memory and falls back to local |
| `errors`, `last_error`, `mopple_reachable` | failures asking the central memory |
| `publish`, `published`, `pending`, `refused` | an app that publishes into the central memory |
| `kind` | `read`; `publish` when the lane has none of the read fields and only publishes (it is not drawn as a read and not counted in the stages); `unavailable` for a declared lane that gave nothing (`unavailable` holds why) |
| `attention` | `errors` (errors > 0), `mopple_unreachable` (`mopple_reachable` false), `refused` (refused > 0) |

A field the app does not report is null. Each app row is `{id, name, url, app_state, state, via, key, lanes, attention,
ms, modules_off, error?}` with `state`:

* `reading`: a block was found (`via` says where: `tool <name>`, `GET /api/health` or `GET /api/status`);
* `no_block`: the app answered without one; it does not read from the central memory (not an error);
* `unreachable`: no attempt answered (`error`: `timeout`, `HTTP 500`, `connection_failed`...); attention `unreachable`.

## The central memory

When `mopple` runs: `GET /api/refresh` and `GET /api/store/vectors`, in parallel.

* `refresh`: `{available, enabled, running, background, problems, sources, attention, error}`; each source
  `{name, every_hours, due, last_run_at, last_ok, ok, status, stage, seconds, error, age_s, attention}`. `status` is
  the importer's own (`conflict`, `partial`...) or `complete` / `failed` / `skipped`. Source attention:
  `refresh_conflict` (status `conflict` or `partial`), `refresh_failed` (last run not ok), `refresh_stale` (no good run,
  or the last good run is more than 2 days old). Refresh attention: `refresh_error` (the background refresher failed),
  `refresh_problems` (invalid plan entries).
* `vectors`: `{available, spaces: [{space, with_text, with_vector, percent, by_model}], filler, attention, error}`;
  `with_vector` counts the best-covered model of the space. Attention `vectors_error` when the filler failed.

`mopple` registered but not running: attention `mopple_down`. Running but answering neither route:
`mopple_unreachable_api`.

## HTTP and tool

* `GET /api/knowledge/status[?fresh=1]` → `{ok, generated_at, took_ms, cached, apps, stopped, mopple, summary,
  attention, stale_after_s, hosted}`; `summary` = `{running, stopped, reading, no_block, unreachable, stages: {local, shadow,
  mopple}, publish_only, hosted, attention}`; `attention` = `[{app, name, lane?, source?, code, detail?}]`, apps that need attention first in
  `apps`.
* The route answers the Hub's page or a family token only (`401` otherwise; see [route-auth.md](route-auth.md)).
* `hosted` = `[{id, name, host, state, module_off}]`: `module_off` is true when the host answers that this app's module
  is switched off (the app is then `down` in `hub_list_apps`).
* Tool `hub_knowledge_status {fresh?}` (read-only) answers the same report.

The report is cached for 5 s; `fresh` reads again. Concurrent callers share one read.

`KnowledgeStatusFacet.central(fresh=False)` answers the `mopple` section alone (its refresh sources and vector
coverage: two requests to the memory, no other app read), cached the same way. The front page «Hoy» reads the memory's
freshness from it, and reads the whole report in the background, so neither waits for every app
(see [today.md](today.md)).

## UI

A refresh button and the time of the reading; **Necesita atención** lists every attention item; the table of running
apps (one row per lane: stage, comparisons, mean overlap, local recall, served by the central memory with the last
latency, falls back to local with the last reason, errors with the last error); the stopped apps folded; then the
central memory: its refresh sources (last run, result, last good run with its age, interval) and its vector coverage
by space with the filler's state. App names link to each app. Below 760 px the tables turn into labelled records.
Loading, error (the last reading stays, the button becomes Retry) and empty states. Nothing on the page changes
anything.

## Tests

`tests/hub/test_knowledge_status.py`: each variant normalised, lookalike keys refused, the order of the reads, no
block, failing and too slow apps, the central memory's refresh and vectors, a hub over toy apps (including a stopped
one and a stopped central memory), the cache, the HTTP route, the tool and the page in a headless browser.
## Apps that need to declare where they report

Until an app puts its block in `/api/health` or `/api/status` (or in a module's), it has to declare where it is, with
`x-family.status_tool` or `x-family.status_path` in its `faustus-plugin.json`. A declared path must be cheap and must
not start anything: a route that wakes a stopped module is not a status route.

## Past errors

`errors` is a cumulative counter. A lane warns with `errors` only while its current reading is not known to work:
an app that reports `mopple_reachable: true` with no `last_error`, or a `last_ok` later than `last_error_at`, keeps
the count as history (`errors_past: true`, `read_ok: true`). The panel also remembers per app and lane the count it
saw and when it last grew (`errors_since`): a count that has not grown for 15 minutes (`ERRORS_RECENT_S`) is history
too. The table shows such a count without red and with «antiguos: la lectura actual funciona».
