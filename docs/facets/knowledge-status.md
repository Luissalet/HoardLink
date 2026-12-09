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

For each running app (state `running`, `foreign` or `starting` in the hub's snapshot; `mopple` itself has its own
section), all apps in parallel, each within a 3 s budget (2 s per attempt), in this order until an answer carries a
block:

1. the status tool the manifest names in `x-family.status_tool`, called with `{}` through the agent contract;
2. `GET /api/health`;
3. `GET /api/status`.

A block is the value of `knowledge`, `knowledgeBackend` or `mopple_lanes` (several lanes by name, an object or a
list), at the top of the answer or one level down. A value only counts when it looks like a block (a stage name, or an
object with at least one known field), so other `knowledge`-like keys are not mistaken for one.

Apps that are not running are listed by name and not read.

## The common shape

Keys are folded to snake_case (`meanOverlap` → `mean_overlap`, `reachable` → `mopple_reachable`). Counters nested in
an object (`read: {...}`, `publish: {...}`) are lifted into the lane. Every lane has:

| field | meaning |
|---|---|
| `lane` | the lane name (`mopple_lanes`), or null |
| `stage` | `local`, `shadow` or `mopple`: `effective` when the app reports it, else `backend` |
| `backend`, `effective`, `match` | the setting, what it behaves as, the match mode |
| `comparisons`, `mean_overlap`, `mean_local_recall`, `dropped` | shadow comparisons and what they found |
| `served_by_mopple`, `fallbacks`, `last_fallback_reason`, `local_only`, `last_mopple_ms` | reads answered by the central memory and falls back to local |
| `errors`, `last_error`, `mopple_reachable` | failures asking the central memory |
| `publish`, `published`, `pending`, `refused` | an app that publishes into the central memory |
| `attention` | `errors` (errors > 0), `mopple_unreachable` (`mopple_reachable` false), `refused` (refused > 0) |

A field the app does not report is null. Each app row is `{id, name, url, app_state, state, via, key, lanes, attention,
ms, error?}` with `state`:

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
  attention, stale_after_s}`; `summary` = `{running, stopped, reading, no_block, unreachable, stages: {local, shadow,
  mopple}, attention}`; `attention` = `[{app, name, lane?, source?, code, detail?}]`, apps that need attention first in
  `apps`.
* Tool `hub_knowledge_status {fresh?}` (read-only) answers the same report.

The report is cached for 5 s; `fresh` reads again. Concurrent callers share one read.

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