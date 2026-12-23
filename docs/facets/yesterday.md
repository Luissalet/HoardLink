# Yesterday's version of an app (facet `yesterday`)

Before many apps change at once, one photo of all of them: the commit each folder was at, what had been built and installed, and
its data. Any app can then go back to it, code and data, from its card, from the phone or by itself when the new version does
not start. It is not a backup system ([backup](backup.md)): there is one photo, taken on purpose, and it deletes itself after 21 days.

`hub/rollback.py` (the photo and the change), `rollback_files.py` (copies and renames), `rollback_apps.py` (versions, packages,
stopping and starting), `rollback_lost.py` (what is on one side only), `rollback_remote.py` (apps of a Spark), `yesterday.py`
(the Hub's part), `ui/yesterday_page.js` (System, **Earlier version**).

## Taking it

    python -m hoard_link.hub.rollback photo --to D:/photo --roots D:/apps --cut "2026-05-04 22:30" --dry    # what it will take
    python -m hoard_link.hub.rollback photo --to D:/photo --roots D:/apps --cut "2026-05-04 22:30"
    python -m hoard_link.hub.rollback photo --to D:/photo --roots D:/apps --second                          # only what changed since

- The version is the commit the folder was at at `--cut` (its reflog says it), or the present one.
- Databases are copied with SQLite's own backup, so the app can be open. The files of a browser store go together. Small files are
  copied; of the big ones (video, images, meshes, models) the name, size, date and a fingerprint are kept, and a hard link when
  the photo is on the same volume. Logs, caches, environments and browser profiles are left out and never touched.
- It says its size first, always leaves 5 GB free, and an app that does not fit is left out and named. Cut half way, the same order
  does what is missing.
- What runs on a Spark has its photo there. A Spark that is off is said, and the others have theirs.
- The photo carries the program (`run.py`), so it works when the Hub is what has to go back.

## The first time with a newer version

Tomorrow or in ten days, before the Hub opens an app whose code is newer than the photo, the photo gets what the app did since and
is closed. An app that stays on its version keeps its photo open. Before new code is sent to a Spark the same is done there; if
its photo is missing and cannot be taken, the code is not sent and the job says why.

## Going back

The present data is moved aside, the present code stays in its branch, uncommitted changes are kept under `refs/rollback/`, packages
whose version changed are put back, and the app is started. It is over when the older version answers and keeps answering;
otherwise everything returns to how it was. Every step is written down first, so after a power cut the app is put right before it is
opened again (on a Spark, by a line in its unit while the change lasts). Returning to the new version brings its data as it left it,
and sets aside what was done on yesterday's.

`--only code` or `--only data` takes one of the two. Big files made since stay where they are.

## An app that does not start

Three failures in a row with a version newer than the photo put it back, once, and the page says it with the error. Only the
code goes back when the tables have the shape they had. An app that already worked for ten minutes with its new version is not
put back without asking: the page offers it. A Spark's service that keeps falling after a deployment goes back the same way, and the
Hub itself does it from its watchdog.

## Routes and tools

| Route | Tool | |
|---|---|---|
| `GET /api/yesterday` | `hub_yesterday` | The photo, each app then and now, and what went back by itself |
| `GET /api/yesterday/app?id=&wait=` | `hub_yesterday_lost` | What was done since, by app: `lost.lines.es`, `lost.fits` false when the older code would not know the data |
| `POST /api/yesterday/back {app, parts?}` | `hub_yesterday_back` | `parts`: `code`, `data`; both by default. Answers `job` |
| `POST /api/yesterday/undo {app}` | `hub_yesterday_undo` | To the newer version |
| `GET /api/yesterday/job?id=` | | `phase`: `stopping`, `preparing`, `moving`, `starting`, `returning`, `done`, `failed`, `cut` |
| `POST /api/yesterday/check {apps?, restart?}` | `hub_yesterday_check` | Opens every updated app once with its data and leaves it as it was. One running since before the update is `older` and stays, unless it is named or `restart` is true |
| `POST /api/yesterday/delete {confirm: true}` | `hub_yesterday_delete` | An app on yesterday's version keeps its part |

`#hub/apps?version=<app>` opens the dialog of an app. An app that stopped working and could go back is also a row of `/api/waiting`. Event: `hub.app.version_failed {app, what, cause}`.

## What it does not do

- Data an app keeps outside its folders and the ones its manifest names, or that is in another app or service.
- Big files on another volume are only listed: if the app deletes one, it does not come back.
- Packages are installed again from the cache or the network; without either, the app may not start and the change is undone.
- An app moved to another machine after the photo.

`python -m hoard_link.hub.rollback selftest` tries it all with an invented app in a temporary folder.
