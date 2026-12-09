# Manifest freshness (`manifests`)

The Hub reads every app's `faustus-plugin.json` when it scans its roots. Since this facet it also notices a manifest
edited while it runs: a new `x-family.open` pattern, `status_path`, `status_tool`, `absorbed_by`, a launch hint... no
longer waits for a Hub restart. Module `hoard_link/hub/manifest_watch.py`; the Hub side is `Hub._reload_manifest`,
`Hub.check_manifests` and `Hub._manifests_changed` in `core.py`.

## When a manifest is compared with the disk

For every app the Hub keeps the manifest's path and its modification time and size at the last read. Comparing is one
`stat` per app; nothing is read unless they changed.

| When | Which manifests |
|---|---|
| At most every 20 s (`CHECK_INTERVAL_S`), lazily, when someone asks the Hub for its apps (`snapshot`, `get`) | all |
| The Hub restarts an app (`hub_restart_app`, the page) | that app, before it starts again |
| `hub_open_uri` / `GET /api/open` finds no pattern (`no_pattern` / `no_match`) | the URI's app and its host, then it resolves again |
| `hub_reload_manifests` / `POST /api/manifests/reload` | all (`full: true` also scans every root again: new and removed apps) |

There is no thread of its own: a Hub nobody asks does not stat anything.

## What a reload does

* Only the changed manifest is read again, with the same rules as a full scan (launch overrides from `hub.json`,
  exclusions, port assignments). A changed `id`, or Writer (which picks among several folders), triggers a full scan.
* The new reading replaces the old one atomically: the app map is published as a whole, like a rescan.
* A manifest that cannot be used never replaces the good reading: missing file, broken or half-written JSON, not an
  object, no `id` or no `app` block. The last good reading stays, the error is kept in the status and logged once per
  version of the file (`manifest of <app> not reloaded: ...`). Fixing the file is picked up by the next comparison.
* Afterwards the Hub drops what it derived from the old manifest: the snapshot (`hub_list_apps`, the URI resolver, the
  palette), the central memory panel's cached report (`knowledge_status`), the search facet's tool catalogue for that
  app, and what `GET /api/open/describe` keeps about each URI (an app's name, the memory's item page). A facet joins by defining `manifests_changed(app_ids)`.
* It is announced: log line `manifest of <app> reloaded (<reason>)` and event `hub.manifest.reloaded {apps}`.

## HTTP and tools

| Route / tool | Who | Answer |
|---|---|---|
| `GET /api/manifests` | the Hub's page or any family token | `{ok, enabled, interval_s, checks, errors, manifests: [{app, manifest, read_at, mtime, size, checked_at, reloads, error?, error_at?}]}` |
| `POST /api/manifests/reload {full?}` | the Hub's page or the Hub's token | `{ok, full, reloaded: [ids], added?, removed?, errors: [{app, error}]}` |
| `hub_manifests` (read only) | agent | as `GET /api/manifests` |
| `hub_reload_manifests {full?}` (idempotent) | agent | as `POST /api/manifests/reload` |

An isolated Hub does not watch manifests (`enabled: false`).

## Tests

`tests/hub/test_manifest_watch.py`: an edit noticed when the check is due (and not before), `hub_open_uri` reading a
newly declared pattern, a half-written and an app-less manifest keeping the good reading (logged once), full reload
finding a new app, restart re-reading, derived views dropped, the routes' callers.