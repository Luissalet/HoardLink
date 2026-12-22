# Today, the agenda, the digest and the family calendar

Facet `today` (`hoard_link/hub/today.py`, page script `hub/ui/today.js`, section "Hoy" / "Today" above the family
panel). It answers one question: *what needs me today, across every app?*

## The agenda contract (what an app answers)

```
GET <app>/api/family/agenda?from=<YYYY-MM-DD>&to=<YYYY-MM-DD>&sphere=<id>      Authorization: Bearer <the app's own token>
→ {"ok": true, "items": [
     {"id": "kafka:deadline:41", "title": "Renew the lease",
      "start": "2026-10-05" | "2026-10-05T09:30:00+02:00", "end": optional, "all_day": bool,
      "kind": "deadline|delivery|birthday|followup|maintenance|release|review|cards|incident|publish|renewal|exam|other",
      "priority": "low|normal|high|urgent", "url": "http://127.0.0.1:5200/#/...", "detail": "short", "sphere": "personal"}]}
```

* `id` is stable (`<app>:<kind>:<n>`); `start`/`end` are ISO. A bare date is an all-day item (its `end` is inclusive);
  a date-time with an offset is a moment, one without is the viewer's local time. `sphere` is optional: an item
  without one belongs to the sphere the request asked for (or to the first sphere that allows the app).
* `sphere` in the query is `personal`, `work`… or absent when the hub wants everything. The hub filters by sphere
  itself, so an app may ignore it.
* Answer only what you know; default window when `from`/`to` are missing: today-7 … today+60.
* A wrong or missing token → 401. A provider error → `{"ok": false, "error": "...", "items": []}` (never a 500).

### Adding it to an app

Python (FastAPI) — `hoard_link/fam_agenda.py`:

```python
from . import family, fam_agenda          # vendored hoard_link/

def provider(date_from, date_to, sphere):  # date, date, str ("" = everything); sync or async
    return [{"id": "kafka:deadline:41", "title": "...", "start": "2026-10-05", "kind": "deadline"}]

family.install_fastapi(app, "kafka", DATA_DIR)      # configures the token file
fam_agenda.install_fastapi(app, provider)           # adds GET /api/family/agenda (moved ahead of any SPA catch-all)
```

Node (Express) — `js/parts/agenda.js`, merged into `server/hoard-link.js`:

```js
family.configure({ app: "kafka", dataDir: DATA_DIR });
family.installAgenda(app, async (from, to, sphere) => [{ id: "kafka:deadline:41", title: "...", start: "2026-10-05", kind: "deadline" }]);
```
(register it before the SPA catch-all; `from`/`to` are `YYYY-MM-DD` strings.)

Then add `"x-family": {"agenda": true}` to the app's `faustus-plugin.json`. The flag is only a hint: the hub also
probes running apps that do not carry it (one request; a 404 or an HTML page is remembered for an hour), and
`"agenda": false` opts an app out.

Both helpers drop items without a title or a usable start, fold unknown kinds to `other` and unknown priorities to
`normal`, keep only `http(s)://` and `hoard://` URLs, cap titles/details and answer at most 500 items.

## What the hub does with it

* Asks every **running** app (health check first) in parallel, 5 s timeout each, answers cached 60 s per
  `(app, from, to, sphere)`. An app that is stopped is skipped silently; an app that fails is listed under `errors`.
  When a sphere is requested, only apps the sphere allows (`spheres.app_allowed`) are asked.
* `agenda(date_from, date_to, sphere=None) -> {items, errors, apps}`; items are sorted by day, all-day first, then
  time, priority, title, and carry `app` and `app_name`.
* `today(sphere=None)` → `{date, sphere, agenda: {overdue, today, tomorrow, week}, attention: {mail, chats},
  news, system: {incidents, jobs}, notifications, last_digest, errors?}`.
  * *overdue*: items that ended before today, except history kinds (birthday, exam, release, incident); looks back 30 days.
  * *today*: starts today or spans today (a timed item earlier today stays); *tomorrow*; *week*: days 2…7 ahead.
  * *attention*: `mailgate.attention(sphere)` for mail, and for chats `chats.attention(sphere)` when that facet
    offers it, else `mailgate.attention(sphere, kind="chat")`.
  * *news*: `digest.item` events since the last digest of that sphere (24 h when there has been none). An item whose
    `data.sphere` is set belongs to that sphere; without it → personal.
  * *system*: `cassandra.incident.opened` events (last 7 days) without a later `cassandra.incident.closed` for the
    same `incident_id`, and `worktrack.active()`; both filtered by `app_allowed`.
  * *notifications*: today's `notify.sent` / `notify.held` events.

## The digest

`compose_digest(sphere)` writes markdown with the sections **Hoy / Atención / Novedades / Sistema** (Spanish when
the hub language is `es`, or `auto` and the OS locale is not English; English otherwise). When the sphere's
`digest.summarize` is true and a language model is **already loaded** (`Link` with `only_resident`, no GPU lease,
90 s timeout) it prepends up to five lines under "Lo que necesita tu atención", written from the items only (the
prompt forbids inventing; "NADA" means none). On any error or when no model is resident, the template alone is used.

`send_digest(sphere)` stores `<data>/digests/<YYYY-MM-DD>-<sphere>.json`, sends it through `notify.send(...,
group="digest", priority="normal", channels_override=<the sphere's digest.channels>, url="<hub>/#today")` (clicking it
opens the hub with the «Hoy» box unfolded and in view; on a Windows toast the markdown shows as plain lines, «Hoy: Nada pendiente.», through `notify_channels.toast_text`) and emits
`hub.today.digest {sphere, items, date, summary}`. A notify facet without `channels_override` still gets it (priority
`high` when the sphere routes "normal" to the digest only, otherwise it would never be pushed).

**Two a day.** `digest.at` is the morning one and `digest.evening` (19:00, empty for none) the evening one, a second job
`Resumen de la tarde — <name>` with `part: "evening"`: what is left of today, tomorrow and the notices since the morning. The
notices are the lines of the [summaries](summaries.md) facet. With nothing to tell it is stored and not pushed.

**Jobs.** When the hub runs its scheduler (`jobs_enabled`, the default), at start and every 30 s the facet makes sure each sphere with `digest.enabled` has a job
`Resumen — <name>` in `hub.jobs` (`at`/`days` from the sphere, action `{"kind": "hub", "tool": "hub_today_digest",
"args": {"sphere": "<id>"}}`). `<data>/today.json` remembers which jobs it created: a job the person deleted is
**not** recreated; a changed time, days or name of the sphere is applied once (a time edited by hand in the Jobs tab
is left alone until the sphere changes); a sphere that turns its digest off disables *its* job, and turning it on
re-enables it (a job the person disabled is never re-enabled). An existing job with the same name is adopted.

The legacy `digest.wanted` event (the example job "Morning digest event") also works: every sphere with a digest
that has not had one today gets it.

## The family calendar

`GET /calendar.ics?token=<ics token>&sphere=<id|all>` — RFC 5545: CRLF, lines folded at 75 octets, `, ; \` and
newlines escaped; one `VEVENT` per item (all-day as `VALUE=DATE` with the exclusive end, moments in UTC when they
carry an offset, floating when they do not), `UID = <item id>@hoard`, `SUMMARY = "<title> (<app name>)"`, `URL`,
`DESCRIPTION`, `CATEGORIES`, `PRIORITY`. Window: -14 … +120 days. The token lives in `<data>/today.json`
(`ics_token`); `POST /api/today/ics/rotate` makes a new one (the old link stops working).

* `ics.export_path` (a folder, e.g. a synced cloud folder): every hour the hub writes `hoard-all.ics` and
  `hoard-<sphere>.ics` there (atomic; the files carry no token).
* `ics.lan_port` (default 0 = off): a second tiny server on `0.0.0.0:<port>` that serves **only** `/calendar.ics`
  and only with the token. Anyone on the network who has the link can read the calendar: share it with your own devices.
* Set both with `POST /api/today/ics/config {export_path?, lan_port?}`.

## HTTP

| route | who | what |
|---|---|---|
| `GET /api/today?sphere=&refresh=` | family token / the page | the Today payload |
| `GET /api/today/agenda?from=&to=&sphere=&refresh=` | family token / the page | agenda only (`from`/`to`: ISO, `today`, `tomorrow`, `+7d`; default today … +14) |
| `GET /api/today/digest?sphere=&summary=0\|1` | family token / the page | the digest text, nothing sent |
| `POST /api/today/digest {sphere, send=true, summarize?}` | hub token / the page | compose + send (`send: false` = only compose) |
| `GET /api/today/ics` | family token / the page | `{url, lan_url, urls, lan_urls, export_path, lan_port, lan_error, token_set}` |
| `POST /api/today/ics/rotate` · `/config` · `/export` | hub token / the page | rotate the token · set folder/port · write the folder now |
| `GET /calendar.ics?token=&sphere=` | the token | the calendar |

## Tools

`hub_today {sphere}` (read) · `hub_agenda {from, to, sphere}` (read) · `hub_today_digest {sphere, send=true,
summarize?}` · `hub_ics_link` (read).

## Data

`<data>/today.json`: `ics_token`, `ics: {export_path, lan_port}`, `jobs: {sphere: {id, sig, disabled_by_us?}}`,
`last_digest: {sphere: {ts, date, title, file, sent, summary}}`. `<data>/digests/`: one file per sent digest.

## The front page «Hoy» (facet `today_home`)

System opens on how the machine is (`#hub/home`), and its first part is five cards about the machine. The sixth block, `resume`, is drawn in Search while nothing is asked and, short, in the
panel of the Desk (`HubTodayHome.mount(container, ["resume"])`). `GET /api/today/home[?fresh=1][&period=24h|7d]` and the
read-only tool `hub_today_home {fresh?, period?}` answer them (module `hoard_link/hub/today_home.py`, page
`ui/today_home.js` + `ui/today_home.css`). The blocks are composed in parallel; each has a short deadline (4.5 s from
the start of the build) and fails alone with `{state: "unavailable", reason}`, so a slow or broken source never takes
the page down. The answer is cached for 5 s per period (`fresh=1` reads the memory panel again too) and carries
`period` and `periods`. The page refreshes quietly every 60 s while it is visible.

**Why «attention» and «freshness» said `timeout` just after the Hub started, and what changed.** Both waited for the
whole report of the memory panel (`knowledge_status.report`), which reads every running app. Measured on a running
Hub with 15 apps up: 1.6 to 2.9 s per report (each app 0.1 to 1.4 s), because the apps were read in waves of 12.
Right after a start the Hub's first snapshot is cold too (a closed loopback port costs about a second on Windows)
and the apps that are still coming up use their whole 3 s budget, so the report passed the 4.5 s deadline and both
blocks failed whole; with a 5 s cache and a page that asks every 60 s, each visit read it cold again. Now:

- the panel reads every app at once (`knowledge_status.MAX_WORKERS`: one wave), so a report costs its slowest app;
- the report is read in the background and never holds the page: once shortly after the Hub starts
  (`TodayHomeFacet.start`, 4 s after, only in a Hub that runs its scheduler) and then whenever a page asks and it is
  older than the cache. A block waits 3.5 s for it at most (`KNOWLEDGE_WAIT_S`); the last report still counts for
  120 s while a new one is read (`attention.memory_age_s` says how old it is);
- with no report yet, «attention» answers with its other two sources and `partial: {memory: "warming"}` instead of
  failing: the page says the memory is still being checked, does not say «nothing pending», and asks again 4 s later
  by itself. Such an answer is not cached;
- «freshness» no longer needs the report: it reads the memory's own section alone (`knowledge_status.central`, two
  requests to the memory) and the memory's freshness by app.

| block | state values | source |
|---|---|---|
| `attention` | ok, empty, unavailable | the drives that are nearly full (`disks`), the central memory panel's warnings (`knowledge_status`), the apps the last restore could not bring back and that are still down (`app_restore`), the keep-alive apps that are down now (`keepalive` list against the Hub's cached snapshot; nothing is probed here) and what any other facet gives in `attention()`: the machines that do not answer (`live_map`), the calls that are held because they always fail (`stalled_calls`). A row is `{kind, code, app, name, text: {es, en}, reason_text?, href?, launchable?, act?: {label, path, body}}`; one app has one row. `partial: {memory: "warming"}` while the panel's first report is on its way; `memory_age_s` when the report shown is the previous one |
| `memory` | ok, empty, unsupported, unavailable | what the central memory recorded in the period (`period`: `24h`, the default, or `7d`), by app. Asked through the listing tool `mopple_recent {limit: 40, order_by: "recorded_from", since: <period>, group_by: "app"}`: `groups: [{app, name, count, items, more}]` are the memory's own groups with their exact counts for the whole window (most items first; `more` = `count` minus the items listed, at most 4 per app and 8 apps, then `more_groups`), `total` and `kinds: [{kind, count}]` come from its counts, and each item has `title`, `kind`, `when` (`recorded_from`), `change` (`new` or `changed`) and `open` (Open by URI: `exact`, `action`: open / start / unavailable, and `memory_page` when its app has no exact place for it). A listing from before windows and groups is asked the old way (`period: null`, `exact: false`). While the memory does not offer the tool the block is `unsupported` (`reason: no_listing`) and the Hub does not ask again for ten minutes |
| `freshness` | ok, empty, unavailable | `sources`: per refresh source of the central memory, last good refresh, period, late (no good refresh for two days) or failed, from the memory's refresh state (`knowledge_status.central`). `apps: [{app, name, last_recorded, stale, lag_s?, failing?}]`: the last write of each app, newest first, and whether its imports are behind, from `mopple_recent {limit: 0, counts: false, freshness: true}` (no query). `apps_late` counts the stale ones; `partial` names the half that could not be read |
| `resume` | ok, empty, off | the last items opened through `POST /api/open` (palette, Search, this page), one row per passage, and the apps opened through the Hub, each re-resolved |
| `apps` | ok, empty | running / stopped / on another machine (an app placed elsewhere), with shortcuts: most used first, then the keep-alive list |
| `activity` | ok, empty, unavailable | the family event bus of the last 24 h: `things`: the last five things an event names by its address (`data.uri`), each with where it opens; then counts of event types per app, never the rest of the event data |

Every action is a link or a button. An item opens at its exact place through `POST /api/open` (with its `title`);
an item or an app whose app is stopped asks first, inline (Escape cancels). An item whose app has no exact place for it
also offers «Ver en la memoria»: the memory's own page of the item. The memory card has a switch «24 h / 7 días» (kept
in this browser, `localStorage` `hub.today.period`), says how many items the window holds and of which types, marks
each item «nuevo» or «cambiado» and says how long ago it was recorded; the freshness card lists the last write of each
app under the refresh sources. An app that cannot be started here
links to the Applications page.

**The record.** `<data>/today_home.json` keeps `history` (the setting, on by default), `opened` (at most 50:
`uri`, `title` up to 160 characters, `app`, `ts`; never any text of the item) and `apps` (`{id: {count, last_ts}}`,
at most 40). `POST /api/open` notes an item when it opened; `POST /api/apps/<id>/open` notes the app.

| route | who | what |
|---|---|---|
| `GET /api/today/home?fresh=&period=` | family token / the page | the six blocks, `settings`, `period`, `periods`, `generated_ts`, `took_ms`, `cached` |
| `POST /api/today/home/history/clear` | hub token / the page | empty the record |
| `POST /api/today/home/settings {history: bool}` | hub token / the page | turn the record on or off (off also empties it) |

## Last good answer of each card

Every block that answers (`ok` / `empty`) carries `updated_at` (epoch seconds) and is remembered for
`LAST_GOOD_KEEP_S` (a day; the memory block per period). When its source is slow or down the block keeps its own
`state: "unavailable"` and `reason` (the truth about the source now) and adds `stale: true`, `updated_at`, `age_s`
and the remembered answer under `last`. The page draws `last` under a «Sin actualizar · dato de hace 12 minutos ·
<reason>» line (`.ht-stale`, the card marked `data-stale="true"`); with nothing remembered the card says only why
it is unavailable. When the page itself cannot reach the Hub the header says «El Hub no ha contestado · datos de
hace…». Tests: `test_each_card_keeps_its_last_good_answer_with_its_age` and the browser test of `test_today_home.py`.

## Activity: facts first

`activity` counts the whole 24 h window from the bus itself (`EventLog.counts`, no 2000-event cap). Plumbing
(`agent.call`, `hub.call`, `web.fetch`, `hub.link.chat`, `*.progress`, `*.queued`, `*.usage.reported`, locks…) is
left out of the rows and counted apart in `internal: {total, apps, types}`; the rows hold what happened to the
person's things (`facts`). The card shows the rows and one line «Además, N llamadas internas entre aplicaciones».

## The way back

`POST /api/open` accepts `origin: {view, hash, label}` (only the Hub's own `#hub/...` addresses are kept). The
record of «Seguir donde lo dejaste» keeps it, the card links back («Volver a la búsqueda «…»»), and
`GET /api/today/return?uri=` answers `{found, origin, url}`: the Hub address that runs the same search with the same
filters and marks the row opened last (`sel=` in the search address). From any window to any other, see
[The way back](open-uri.md#the-way-back); `hub_return_point` answers for both.

### Avisos de operación en la portada

La tarjeta **Averías** (las primeras; todas, en `#hub/faults`) indica si una unidad de datos o de copias tiene menos de 50 GB libres o menos del 10 %, si el almacén comparte unidad con los datos, si han pasado más de 30 horas desde la última copia completa o si el último intento de copiar todo el inventario omitió alguna base SQLite. De las copias no dice nada cuando las reglas y programaciones que las hacen están todas apagadas: eso lo dice la página Copias (`automatic_off` en `GET /api/backups`). También avisa si un refresco lleva más de dos horas en marcha o se retrasa más de dos horas respecto al intervalo de su fuente.

El Hub comprueba el disco y las copias en segundo plano cada diez minutos. Con el planificador activo, registra una notificación en el centro de avisos del Hub la primera vez que detecta cada incidencia durante la sesión. Los avisos también se consultan por `GET /api/today/home` y `hub_today_home`, dentro de `blocks.attention.items`. Consulta [Copias de seguridad](backup.md).
