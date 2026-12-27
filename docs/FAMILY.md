# The family contract (Hoard Link 0.7)

Twenty local apps, one assistant, one machine. This page is the contract
every app of the family follows so the hub can list, start, back up, call
and listen to all of them with one piece of code — and so a new app is on
the bus the day it ships. Everything here is loopback-only.

## 1. The manifest: `faustus-plugin.json`

One file at the repository root. Faustus reads it to adopt the app; the
hub reads the same file to list, start and back it up. Keys Faustus does
not know are refused **unless they start with `x-`** (or `x_`): that is
the extension namespace — `x-tools`, `x-desktop`, `x-launch_hint_linux` —
skipped by Faustus, free for every other reader.

The hub takes from it: `id`, `name`, `purpose`, `capabilities`,
`app.url_default`, `app.health` (`path` + `expect.service`),
`app.launch_hint`, and from `defaults`: `TOKEN_FILE` (where the app keeps
its bearer token; default `<folder>/data/mcp-token`) and `DATA_DIR`
(what backups copy; default the token file's folder). In the launch hint a
`{X_DIR}` placeholder with a value in `defaults` (typically `DATA_DIR`) takes
that value, any other `{X_DIR}` is the app's folder, and `%VAR%` is expanded
in `cwd`, `argv` and `env`, so the hub starts the app on the same data folder
that Faustus's MCP bridge uses.

## 2. The agent contract

```
GET  /api/health                → {"service": "<id>-hoard", ..., "hoard_link": {version, family, events, app, hub}}
GET  /api/agent/tools           → {"instructions": "...", "tools": [{name, description, inputSchema, annotations}]}
POST /api/agent/call            → Authorization: Bearer <data/mcp-token>
                                  {"name": "<tool>", "arguments": {...}, "caller": "<who asks>"}
```

The token is written by the app into its own `data/mcp-token` (Node apps
rotate it at every start; that is fine — the hub reads it at call time).
The `hoard_link` block in `/api/health` is how the hub's audit knows the
app is on the contract and emits events.

The six oldest apps (Babel, Laplace, Funes, Daguerre, Prospero,
Scheherazade) expose one `POST /api/agent/<tool>` per tool. They keep
those routes and gain the shared two through
`hoard_link.family.install_fastapi(app, "<id>", data_dir,
mcp_source="mcp_server.py")`, which builds the catalogue from their
FastMCP adapter's docstrings (no `mcp` import) and dispatches `call` to
the existing endpoints behind a token it writes itself.

**Tool descriptions**: the first line ≤ 110 characters, with the words an
English *or* Spanish request would use; read-only tools carry
`readOnlyHint`. `hub_family_audit` flags the ones that exceed it.

## 3. The bus: events

`POST <hub>/api/events` with the app's own bearer token:
`{"type": "links.watch.new", "data": {"watch": 12}}` — the hub
records `source` from the token, so an app can only speak for itself.
Types are dotted lower-case; `data` carries ids and short titles, never
contents (16 KB cap). Conventions:

| type | who | data |
|---|---|---|
| `agent.call` | every app, one per `/api/agent/call` | `tool, ok, ms, caller, error?` |
| `<app>.<thing>.<verb>` | the app | ids: `links.watch.new {watch, title, url, link_id}` |
| `hub.app.started` / `stopped` | hub | `app, pid` |
| `hub.call` | hub, one per proxied call | `app, tool, ok, ms, caller` |
| `hub.backup.done` / `failed` / `restored` | hub | `snapshot, apps, files, new_bytes` |
| `hub.rule.ran` / `hub.job.ran` | hub | `rule|job, ok, ms, results` |
| `hub.lease.granted` / `released` | hub | `lease_id, owner, gpu, vram_mb` |
| `hub.lane.acquired` / `released` / `expired` | hub | `lease_id, holder, purpose, domain, profile, reason (expired: ttl / owner process gone), waited_s, held_s` |
| `hub.repos.scan` | hub, after each repository scan | `repos, with_issues, unpushed_total, errors, scan_errors` |
| `hub.repos.issue` | hub, a repository gained an error-level issue | `repo, kind, severity, text, url` |
| `hub.repos.fetch` / `push_command` | hub | `repo, ok, error, ms` / `repo, command` |
| `tantalus.alert` | Tantalus | `event_id, type, severity, title, summary, url, price, currency, confidence, watcher_name` |
| `phileas.update` | Phileas | `event_id, type, severity, title, summary, url, shipment_id, status, eta_likely, label, carrier, tracking_number` |
| `phileas.status` | Phileas | `shipment_id, from, to, label, source` |
| `cassandra.incident.opened` / `closed` | Cassandra | `incident_id, app, service_kind (app\|external\|user), to_state, probable_cause` |
| `phileas.trip.new` / `phileas.trip.changed` | Phileas (travel) | `trip_id, title, start, end` |
| `phileas.checkin.open` / `phileas.trip.update` | Phileas (travel) | `trip_id, segment_id, title, opens_at|kind` |
| `cookhoard.pantry.expiring` | CookHoard (daily) | `count, items` (names, at most 10) |
| `cookhoard.recipe.imported` / `cookhoard.menu.planned` | CookHoard | `recipe_id, title, source` / `week` |
| `homehoard.item.added` / `homehoard.maintenance.done` | HomeHoard | `item_id, name` / `task_id, title, next_due` |
| `homehoard.maintenance.due` | HomeHoard (daily) | tasks due within 7 days: ids and titles |
| `funes.minutes.ready` | Funes | `session_id, title, action_items, started_at` (People ingests it) |
| `people.commitment.added` / `done` / `overdue` | People | `commitment_id, direction, person_id, due` |
| `hub.link.chat` | hub, one per model call served to an app | `app, capability, ok, ms, model` |

Reading: `GET /api/events?since_id=&type=links.*&source=&since=&until=&text=&limit=`
(newest first; `order=asc` with `since_id` to tail), `GET /api/events/stream`
(Server-Sent Events, `since_id`), `GET /api/events/stats`. The hub keeps
the last 20 000 rows of what the apps say (`events_keep`) and, apart, the last
5 000 of its own machinery (calls, page reads, usage reports), so those never
push out the rest; Cassandra mirrors them for good.

From an app: `hoard_link.family.emit(type, data)` (Python, fire-and-forget)
or `family.emit(type, data)` from `server/hoard-link.js` (Node).
`HOARD_EVENTS=0` silences an app.

## 4. Calls between apps: the proxy

`POST <hub>/api/apps/<id>/call` `{"tool": ..., "arguments": {...}}` with
*any* family token (the caller's own). The hub calls the target with the
target's token and answers `{ok, app, tool, status, result|error, contract, ms}`.
No app needs another app's port or token file any more (Funes's federated
`recall` uses it as its fallback). From code: `family.call("hypatia",
"cards_suggest", {...})`. `GET /api/apps/<id>/tools` lists what an app
offers.

For voice NDJSON and dictation audio uploads over the same Hub origin, see
the [app stream gateway](commons/app-stream.md).

## 5. Rules and jobs

A **rule** is `when` (an event pattern) → `then` (actions); a **job** is a
clock (`every: "6h"` or `at: "04:00"` + `days`) → `then`. Both live in
`data/rules.json` / `data/jobs.json`, both are edited from the hub's UI or
the `hub_rule_*` / `hub_job_*` tools, both record every run as an event
and in their `last` field.

Six **recommended rules** ship with the hub and are installed together by
the "Install the recommended rules" button (Rules tab) or
`hub_rule_install_defaults` (`POST /api/rules/install-defaults`, idempotent
by rule id; `refresh: true` brings an installed rule's `when`/`then` back to
the current template without touching what you set — enabled, cooldown):
`hub.app.stopped` → backup of that app; `links.watch.new` → a `digest.item`
event (what the daily-recap skill reads); `tantalus.alert` (a confirmed restock,
price drop, pre-order or new product from Tantalus's Hoard) → a `digest.item`
with `title, url, watch, kind`; `phileas.update` (any notification of Phileas's Hoard,
the shipment tracker) → a `digest.item` with `title, url, watch` (the parcel) and `kind`; `cassandra.incident.opened` with
`to_state: down` and `service_kind: app` → start the app again (cooldown 5 min);
`hub.repos.issue` (a repository gained an unfinished rebase, a stale `index.lock`, a
tracked secret or failing CI) → a `digest.item` with `title, url, watch` (the repository)
and `kind`.

Actions: `{kind: tool, app, tool, args}`, `{kind: hub, tool, args}`,
`{kind: event, type, data}`, `{kind: start_app|stop_app|restart_app, app}`,
`{kind: profile_start|profile_stop, name}`. Strings may use
`${event.data.x}`, `${event.type}`, `${event.source}`, `${today}`,
`${now}`, `${results.0.result.id}`. Rules run on one worker thread, in
order; never fire on `hub.rule.*`, never on an event one of their own
actions emitted, and respect `cooldown_s` (5 s default). A job missed while
the hub was down runs at the next tick (`catch_up`), once per day for
`at` jobs.

## 6. Backups

`POST /api/backups/run` (`hub_backup_run`) snapshots every app's
`DATA_DIR` plus the hub's own data into `data/backups/` (or `backup.dir`
in `hub.json`): files stored once by SHA-256 under `objects/`, one
manifest per snapshot under `snapshots/`. SQLite files are copied through
the online backup API (consistent while the app writes); `logs/`,
`profiles/`, caches, `*-wal/-shm`, files over `max_file_mb` (512) and
`backup.exclude` globs are skipped and listed — as is a file the app holds
exclusively (a DuckDB database while Nightingale runs): it is reported as
"locked by the app", and the rule template "Backup when an app stops"
catches it the next time that app is stopped. `restore` writes one app's
files to a side folder (`data.restored-<stamp>`) or in place when the app
is stopped (the live folder is moved aside first); `verify` re-hashes;
`prune` keeps the last N snapshots and drops unreferenced objects. The
example job "Nightly backup" at 04:00 is one click away in the Jobs tab.

## 7. Vendoring the library

Python apps vendor `hoard_link/` (minus `hub/`) next to their package and
import it relatively (`from .hoard_link import family`). Node apps copy
`js/hoard-link.js` to `server/hoard-link.js`. **`python
scripts/sync_vendored.py`** in this repository refreshes every copy in the
sibling folders (`--install <ids>` vendors it where missing, `--dry-run`
shows what would change); `VENDORED.txt` records the version.
**`python scripts/rollout_vendored.py`** does it for the whole family in one
order: an app whose copy has uncommitted changes is skipped, the new copy is
imported with the app's own interpreter, only the copied paths are committed,
and `--restart` brings back the apps that were running and reverts the ones
that do not come back. `--dry-run` shows the plan, `--undo [ID]` takes a
roll-out back with one revert per app (receipts in `data/rollouts/`).
`hub_family_audit` reports which app lags. The vendored `hoard-link.js` is
the Node client for everything on this page, including the models (section
10): `chat()` and `linkStatus()` arrived in 0.6, so a Node app that wants
them refreshes its `server/hoard-link.js` with the script.

## 8. The audit

`GET /api/audit` (`hub_family_audit`): per app — running, which contract
shape it answers (`shared` / `per-tool` / unknown), token file present,
`hoard_link` block and `events` in its health, vendored version vs the
hub's, data folder present and git-ignored, size, tool names whose first
line is too long — and a summary with recommendations. Cassandra's
`secrets_audit` is the other half (what git tracks).

## 9. References between apps

An artifact keeps its own app as the source of truth. A receiving app records
`source_ref` (`hoard://<app>/<kind>/<encoded-id>`) and `source_revision`
(`sha256:<hex>` of the exact exported bytes) beside its local record. It also
records its own local revision when imported. Repeating the same import with the
same source revision returns the existing record. When the source revision has
changed, a receiver offers a comparison or a new proposed version; it must not
overwrite local edits. References contain no token, file path or private text.
`hoard_link.artifacts` creates and parses these references and computes the
revision. For example, a chapter exported from Scheherazade can be linked to a
Writer manuscript item, then a Prospero asset can point to that item.

`python scripts/story_to_writer.py --world <id> --session <id> --project <id>`
is a concrete chapter handoff. It pages through the entire Scheherazade export
and calls Writer's `wh_import_story_session` once. Set `WH_BRIDGE_TOKEN` in
the process environment and keep both local apps running. Repeating the command
returns the same writing; a changed source is reported without replacing local
work. `--refresh` applies a changed source only when Writer's imported text is
still untouched. The script sends its token only to Writer's loopback API.

## 10. Models for every app

Python apps reach the local models through the vendored `hoard_link.Link`.
The Hub's Link service checks its recorded Faustus placement on a Spark
before its configured fallback addresses. Adjacent loopback health checks
run concurrently in configured order with a 250 ms TCP connection budget and
the original deadline for a connected service. At Hub startup the Link chat
service begins fetching the placed Faustus registry in the background. The
first lookup can share that read and still verifies the chosen model provider
in registry order.
Node apps cannot (Link is Python) and a small standard-library-only app may
not want `httpx`. The hub is Python, always running and already has Link, so
it serves the same thing over HTTP: the same model resolution, the same GPU
lease when a model has to be loaded, the same reasoning effort, the same
wait for an idle server. Loopback only, like the rest of the hub.

```
POST /api/link/chat      Authorization: Bearer <the app's own token | the hub's data/mcp-token>
body: {"capability": "llm" | "vision",               default "llm"
       "model": "<registered model ID>",            optional exact selection for this capability
       "messages": [{"role": "system"|"user"|"assistant", "content": "..."}],
       "images": ["<base64 png/jpg>", ...],          vision only; attached to the last user message
       "json": true | {<JSON Schema>},               ask for JSON; the hub parses it
       "effort": "off"|"low"|"medium"|"high"|"max",  how hard the model reasons; omitted = the server's default
       "max_tokens": 2048, "temperature": 0.2,
       "timeout_s": 300}                             default 300, at most 1800; covers the queue and the call
200 -> {"ok": true, "text": "...", "json": <parsed or null>, "model": "...", "provider": "...",
        "ms": 1234, "queued_ms": 0, "usage": {...}, "effort": "low"}
```

| Status | `error` | Meaning |
|---|---|---|
| 400 | `bad_request` | The body is not what the contract says (`detail` names the field). |
| 400 | `invalid_model` | The named model is outside the capability's registered choices. |
| 401 | — | No family token, or one the hub does not know. |
| 413 | `too_large` | Over 12 MB (messages and base64 images together). Refused before the body is read. |
| 503 | `no_model` | Nothing can serve that capability right now; `detail` has the reasons the resolution collected. |
| 503 | `gpu_busy` | A model had to be loaded and no GPU memory was granted in time. |
| 504 | `timeout` | `timeout_s` ran out, waiting in the queue or in the model. |
| 502 | `backend_error` | The server answered with an error (`backend_status`, `provider`, `detail`). |

Never a made-up answer: with no model the answer is `503 no_model`, and an
app must show that state (or use its deterministic fallback), not pretend.

With `model`, the Hub accepts the model pinned for the explicitly configured
capability, or an exact model ID from a compatible local registry entry. The
normal checks for residency and vision still apply. Selection never switches
to a different model. The JSON receipt or terminal SSE event includes
`requested_model` and `resolved_model`. The resolved model is null when selection
was unavailable to the receipt. With the field omitted,
the response keeps the usual model selection and receipt.

Con `model` se puede pedir un identificador exacto del catálogo local
compatible con la capacidad o el modelo fijado en su configuración explícita.
Se mantienen las comprobaciones de residencia y visión. El recibo JSON o el
evento final SSE incluye `requested_model` y `resolved_model`. Al omitir
el campo se conserva la selección habitual.

The JSON receipt and terminal SSE event include `resolved_endpoint` when
known. It identifies the endpoint used for that call as `host:port`
without URL credentials, paths or parameters.

El recibo JSON y el evento final SSE incluyen `resolved_endpoint` cuando
se conoce. Identifica el endpoint usado en esa llamada como `host:puerto`
y omite credenciales, rutas y parámetros de la URL.

**JSON.** `"json": true` asks for one JSON object. A schema object is passed
to the server as its response format when it supports one (a server that
rejects the field is asked again without it), and in both cases a system
instruction says the same in words, so servers that ignore the field still
comply. The hub reads the answer leniently: a bare document, a fenced block,
or the first balanced object/array inside prose. `json` is the parsed value;
`text` is always the model's raw answer, so what the model produced stays
next to what was extracted from it. When nothing parses, `json` is `null`,
the call is still `ok`, and `json_error` says so.

**Concurrency.** At most `link_chat_concurrency` model calls run at once
(`data/hub.json`, default 2, 1 to 16; `HOARD_HUB_LINK_CHAT_CONCURRENCY`);
the rest wait in arrival order, inside their own `timeout_s`. A call that
gives up while queued never reaches the model.
The remaining budget is passed through Link to the backend HTTP call, including
any reasoning/format negotiation. An explicit long timeout is not shortened by
Link's default backend read timeout. Native Python callers can also use
`await link.chat(messages, timeout=900)`; omitting `timeout` retains the existing
timeout selected for the reasoning effort.

The Hub shares its backend connection pools across family callers while keeping
the caller as the model lease owner. Certificate authorities load only when a
backend uses HTTPS, which keeps normal certificate verification. A verified chat
route is keyed by capability and requested model. After 15 seconds the Hub
can still serve it while one background lookup refreshes it. Backend
configuration, placement and routing-file changes invalidate the selection.
A failed model request can invalidate the route and trigger a foreground
lookup on the next call. If a fresh registry or provider catalogue confirms
that the route's model was removed, the Hub also discards that route. A
temporary verification outage leaves the route available. Generation is
never replayed because of a connection or routing failure.

When Faustus is placed on the local network, the Hub can reuse the last
verified, resident OpenAI-compatible endpoint that served a successful default
chat, including a fallback when a higher-priority provider could not be
verified. The first JSON or SSE call after a restart can use that endpoint while
a background lookup checks the registry in preference order. Later calls return
to the preferred endpoint once it passes verification. The Hub data directory
records the endpoint and model in
`link-chat-route.json` for up to two minutes, without credentials or chat
content. The snapshot must match the current configuration and placement.
Without a matching snapshot, discovery verifies a route before generation.

The Hub verifies providers in catalogue preference order within the LAN
and local groups. A slow successful verification keeps its priority.
An HTTP 401 or no response to `/v1/models` sets a two-minute backoff
for that provider. After the backoff, background verification can restore
the preferred route. The Hub returns `no_model` when it cannot find a
usable route.

Set `HOARD_LINK_CHAT_TIMINGS=1` in the Hub process to include timing in the JSON
receipt or final SSE event and log the final write. No request text, models'
output, credentials or backend addresses are logged by the timing hook.
`backend_first_response` ends when HTTP response headers have been read.
SSE also measures time to the first model activity. The sub-stages within
resolution and transport overlap their parent stage and are not additive.

**What it resolves with.** The hub's own Link, configured from
`<hub data>/backend.json` (the same schema as an app's, see the README) plus
the `HOARD_*` variables, with the hub's Faustus URLs and the hub itself as
the lease arbiter. As for any app, only an already-resident model is used
unless that file says `only_resident: false` or `allow_load` for the
capability. There is one Link per calling app, so a GPU lease taken to load a
model is owned by the app that asked for it.

**Events.** Every call (also the refused ones that got past the token) emits
`hub.link.chat {app, capability, ok, ms, model, error?}`. Contents are never
logged or stored.

```
GET /api/link/status      -> {"ok": true,
                              "llm": {"available": true, "model": "...", "provider": "...", "reason": "..."},
                              "vision": {...}, "embed": {...}, "tts": {...},
                              "chat": {"concurrency": 2, "active": 0, "queued": 0}, "checked_at": ...}
```

`reason` says why a capability is unavailable (or how the available one was
chosen). The answer is cached for a few seconds; `?force=1` probes again.
Same guard as the other read routes: no token needed, loopback only.

**Clients.**

```js
// Node: server/hoard-link.js (vendored). Never throws.
import * as family from "./hoard-link.js";
const r = await family.chat({ messages: [{ role: "user", content: "..." }], json: { type: "object" }, effort: "low" });
if (r.ok) use(r.json ?? r.text); else show(r.error, r.detail);   // no_model | timeout | hub_down | http_<code>
const s = await family.linkStatus();                             // { llm: {available, model, ...}, ... }
```

```python
# Python without Link (standard library only): hoard_link.family. Never raises.
from hoard_link import family
r = family.chat([{"role": "user", "content": "..."}], json=True, effort="low")
s = family.link_status()
```

Both return `{ok, text, json, model, provider, ms, error, detail}`; on
failure `error` is `no_model`, `timeout`, `hub_down` (the hub is not
running) or `http_<code>`, and `code` repeats the hub's own word (`gpu_busy`,
`bad_request`, `backend_error`). They use the app's own token like `call()`.
Python apps that vendor `hoard_link.Link` should keep calling it directly.

### Incremental generation

The blocking calls above keep their existing behavior. When the provider supplies
it, their result also includes `finish_reason` and `completed`: `length` means
`completed: false`, even though the HTTP exchange succeeded. A missing reason
from an older provider remains unknown. Do not execute or publish a truncated
answer as a completed result.

For incremental delivery, send the same authenticated `POST /api/link/chat`
with `"stream": true`. Optional `idle_timeout_s` defaults to 120 seconds;
`timeout_s` still defaults to 300 and covers queue, resolution and generation,
up to the existing 1800-second maximum. Set the total explicitly for long
reasoning tasks. Reasoning and tool-argument chunks count as upstream activity;
the lack of visible answer text is not an inactivity timeout. The first real
provider data may wait for prefill within the total budget; the inactivity clock
starts only then. Role-only and empty frames do not start or renew that clock.
Hub heartbeats
neither claim upstream activity nor extend the total deadline.
Empty JSON deltas, empty usage objects and provider keepalive comments do not
renew inactivity. Nonempty usage and finish fields remain valid provider events.
A request whose total deadline has expired cannot start generation after leaving
the queue or after a paused consumer resumes reading its starting status.

After validation the response is `text/event-stream`, with one JSON object per
SSE event. Every event has `type`, `request_id`, monotonic `seq`, and
`elapsed_ms`; the SSE `id` is `<request_id>:<seq>` (identity, not a replay API).

| `type` | Contents |
|---|---|
| `status` | `state`: `queued`, `starting`, `resolving`, or `waiting_backend`; queue counts/timing when known. |
| `heartbeat` | Current waiting/generating state; `upstream_activity: false` when no provider event has arrived. This is not token progress. |
| `text` | `delta`: actual content supplied by the provider. |
| `reasoning` | `delta`: actual out-of-band reasoning supplied by the provider. |
| `tool_call` | `delta`: provider tool-call index/id/name/argument fragment; concatenate arguments by index, do not parse individual fragments. |
| `usage` | `usage`: provider token counts, including usage-only chunks after the last content delta. |
| `finish` | Aggregate `text`, `reasoning`, `tool_calls`, `usage`, `model`, `provider`, `finish_reason`, `completed`, timing, and optional parsed `json`. |
| `error` | `ok: false`, typed `error`, `detail`, and partial text/reasoning/tool deltas when available. `timeout_kind` distinguishes `total` and upstream `inactivity`. |

`finish.ok` describes successful transport, not satisfaction of the requested
task: check `completed`. A `length` finish is incomplete. EOF without a provider
finish reason becomes an error, never a synthetic successful finish. Errors
after SSE headers have HTTP status 200 and arrive as `error` events; auth/body
validation errors still use their ordinary HTTP statuses before SSE starts.

Streaming sends one upstream request. It does not retry unsupported reasoning,
format or tool options, or retry after any partial response. JSON mode adds the
same instruction as blocking mode and parses the final text; it does not silently
restart a stream when the server refuses `response_format`. `tools` and
`tool_choice` are optional streaming request fields forwarded to the provider.
SSE events are delivered only to the caller, not stored on the family event bus.

```python
from contextlib import closing
from hoard_link import family

# Set an optional threading.Event through cancel=... to interrupt a pending read.
with closing(family.stream_chat(messages, timeout=900, idle_timeout=120)) as events:
    for event in events:
        if event["type"] == "text":
            append_text(event["delta"])
        elif event["type"] == "reasoning":
            append_reasoning(event["delta"])
        elif event["type"] == "finish":
            show_result(event, incomplete=not event["completed"])
        elif event["type"] == "error":
            show_error(event)
```

```js
const ctl = new AbortController();
// ctl.abort() cancels while reading/queued; break also closes the stream.
for await (const event of family.streamChat({ messages, timeoutMs: 900000,
    idleTimeoutMs: 120000, signal: ctl.signal })) {
  if (event.type === "text") appendText(event.delta);
  if (event.type === "reasoning") appendReasoning(event.delta);
  if (event.type === "finish") showResult(event, { incomplete: !event.completed });
  if (event.type === "error") showError(event);
}
```

Native async Python apps can use `Link.stream_chat(..., timeout=900,
idle_timeout=120)` with `contextlib.aclosing` and `async for`. It supports the
same capability/images/effort/format options as `Link.chat`, plus optional
`tools`/`tool_choice`. OpenAI-compatible SSE and Ollama NDJSON both stream
incrementally. The normalized reasoning event uses the provider's
`reasoning_content`, `reasoning`, or `thinking` field; inline `<think>` content
remains provider text. Native Link raises backend/timeout exceptions after any
already-yielded events; family clients yield terminal error objects instead.
Pausing a native async iterator does not cancel the consumer's unrelated work;
its next read checks the elapsed total deadline. The Hub enforces its deadline
independently and releases the model slot once upstream cleanup finishes, even
when terminal delivery is waiting for a slow client.

### Model-specific reasoning controls

The client verifies GLM-5.3-Flash checkpoint identity against the selected
server's `/v1/models` and checks that the actual chat request in `/openapi.json`
advertises an integer `thinking_token_budget` and object `chat_template_kwargs`,
including nullable schema variants. Names alone do not verify support. It caches this
read-only check for 30 seconds with shared in-flight probes. A registry label
such as `provider: unknown` neither grants nor prevents native support; no host
or deployed model is hard-coded. An unavailable or incompatible schema leaves
the existing generic/Ollama path unchanged.

For this verified model, generic efforts map as follows:

| Requested | Native effort | Existing profile budget |
|---|---|---|
| omitted / auto without configured effort | server default | omitted |
| off | low | omitted; never a forced zero |
| low | low | 1024 |
| medium | low | 4096 |
| high | high | 8192 |
| max | max | 16384 |

These budgets preserve the SDK's existing explicit effort profiles; they are
not a new default cap. Its existing output widening by profile budget also
remains. Native requests send `thinking_token_budget`, without llama-server's
`thinking_budget_tokens`/`reasoning_budget` aliases. GLM-5.3-Flash always reasons:
off selects its faster Low mode and does not claim to disable thought.
The official model contract has Low/High/Max and recommends `clear_thinking=true`
for chat. [Model card](https://huggingface.co/zai-org/GLM-5.3-Flash),
[vLLM recipe](https://recipes.vllm.ai/zai-org/GLM-5.3-Flash),
[native budget semantics](https://docs.vllm.ai/en/latest/features/reasoning_outputs/#thinking-budget-control).

`chat_template_kwargs` is optional on `Link.chat`, `Link.stream_chat`, both Python
family helpers, `POST /api/link/chat` and MCP `hub_link_chat`; Node helpers use
`chatTemplateKwargs`. For example, `{"clear_thinking": false}` stays false.
Verified GLM defaults that option to true, enables thinking, and puts the chosen
effort only at top level. An explicit template `enable_thinking:false` also maps
to Low rather than forcing an empty thinking block. Other template options are
preserved. No new argument is needed by existing callers.

Verified responses add `reasoning_controls` with advertised levels, source,
`requested_effort`, `effective_effort`, actual budget/clear option, and
`thinking_off_behavior: low_effort` / `thinking_can_disable: false`. The same
capability is visible in native status details and Hub `/api/link/status`.
Unverified models do not gain this metadata. Capability means advertised HTTP
support, not demonstrated semantic quality or correctness of a forced budget.

Blocking calls retain the existing reasoning-error fallback. A refusal strips
native and legacy budgets plus template thinking/effort/clear options before
retrying at server defaults, preserving unrelated template kwargs; metadata
then says `applied:false`, `effective_effort:server_default`. Streaming keeps its
one-request contract and never replays a rejected or partial generation.

Close the iterator when abandoning a request. Python's `closing`/`aclosing`,
JavaScript `return`/`break`, cancellation, or an HTTP disconnect closes the
upstream response, releases its GPU lease, and removes the FIFO ticket or
releases the active Hub slot. SDK total timers include a 15-second transport
grace so the Hub's own deadline error can arrive; that grace does not extend
the generation budget.

For an assistant, the same call is the hub tool `hub_link_chat` (not
read-only: it can make the server load a model; never destructive) and the
state is `hub_link_status` (read-only).

Every LLM-based feature of an app keeps the evidence (the source text) next
to what the model produced, and has either a deterministic fallback or an
explicit "no model" state.


## 11. Ports in use

Every app keeps one fixed loopback port (`PORT_STRICT=1` in its launch hint), so
the hub, Cassandra and the assistant always find it. Before giving a new app a
port, check this list and the manifests under the roots the hub scans
(`hub_apps`): two apps on one port is the first thing that breaks.

| Port | App | Port | App |
|---|---|---|---|
| 5000 | Plato's | 5192 | Midas's |
| 5178 | JobHunter's | 5193 | Atlas's (archived) |
| 5180 | Ledger's | 5194 | Cicero's |
| 5181 | Links | 5195 | Mercator's |
| 5182 | People's | 5196 | HomeHoard |
| 5183 | Argus's | 5197 | Tantalus's |
| 5184 | Borges's | 5198 | Lumiere's |
| 5186 | Vulcan's | 5199 | Phileas's |
| 5187 | Hypatia's | 5200 | Kafka's |
| 5188 | Echo's | 5201 | Galton's |
| 5189 | Nightingale's | 5202 | Pygmalion's |
| 5190 | Cassandra's | 5210 | CookHoard |
| 5191 | Vitruvius's | 8741 | Dorian's |
| 5204 | Heron's | 5205 | Prometheus's |
| 5206 | Gulliver's | 5207 | GamerHoard |
| 5218 | Gutenberg's | 5219 | Coase's |
| 5222 | Dürer's | 5230 | Silver's |
| 5232 | Baird's | 5233 | Darwin's |
| 5241 | Dantzig's | 5243 | Maxwell's |
| 5245 | Shannon's | 5246 | Drucker's |
| 5253 | Boltagon's | 5260 | Tesla's |
| 8766 | Writer's (desktop) | 8767 | Gepetto's |
| 8810 | Hoard Hub | 8811–8817 | Babel, Laplace, Funes, Daguerre, Prospero, Scheherazade, DiskHoard |

## 12. Spheres

The person's lives — `personal`, `work`, and any other (a freelance one) — live in the hub's
`data/spheres.json`. An app never decides a sphere: the hub does, from the mail account or chat source a
message came from, and from each sphere's `apps` list (which apps may see that sphere's mail and receive its
notifications). Read the active one with `GET /api/spheres`; switch it with `POST /api/spheres/active {id}`
(any family token, so Faustus can switch it too; the hub emits `hub.sphere.changed {from, to}`).
Details: [facets/spheres.md](facets/spheres.md).

## 13. Notifications and long jobs

**Tell the person through the hub.** `POST <hub>/api/notify {title, body, priority: low|normal|high|urgent,
url, group, dedupe_key, sphere?}` with the app's token (Python `hoard_link.fam_notify.notify(...)`, Node
`notify(...)`). The hub routes it by the sphere's rules, holds it in quiet hours, drops duplicates of the
same `dedupe_key` for six hours, and rate-limits a chatty app. An app keeps its own channels only as the
fallback for `{ok: false, error: "hub unreachable"}`, behind a setting `notify.via = auto | hub | own`.
Details: [facets/notify.md](facets/notify.md).

**Long work** is announced with canonical events, so the hub's Work tab, Today and Cassandra follow it:

| type | data |
|---|---|
| `<app>.job.queued` / `started` / `progress` / `done` / `failed` / `cancelled` | `job_id, title, kind, progress (0..1), gpu, eta_s, url, error, ref` |

Older names are renamed on arrival (the original stays in `data._orig_type`, and rules written for the old
name still fire): `pygmalion.job_queued|job_done`, `hypatia.teacher_job.done|no_model`, `galton.run.done`,
`lumiere.render.done|failed`, `links.media.done|failed`, `midas.backtest.finished`,
`vitruvius.render.done`, `vitruvius.assay.done`. Details: [facets/work.md](facets/work.md).

## 14. The mail gateway

The hub reads the Faustus mail accounts (through Faustus's own Python, so passwords stay in Faustus) once for
everybody, when the person turns the gateway on. An app registers what it is interested in —
`POST /api/mail/interests {spec: {subject_terms, from_domains, from_addresses, text_terms, regex,
has_attachment}}` — reads its share with `GET /api/mail/messages?since_id=&full=1` (only spheres its
`apps` membership allows; the records carry the same keys as the Faustus mail helper's output) and claims what
it turned into a record: `POST /api/mail/claim {ids, kind, ref: "hoard://<app>/<kind>/<id>"}`. A mail nobody
claims shows in the hub's "nobody's" tray. Apps keep their own mail helper as the fallback, behind
`mail.source = auto | hub | faustus`. Python: `hoard_link.fam_mail`; Node: `mail*` in `hoard-link.js`.
Details: [facets/mail.md](facets/mail.md), chat sources in [facets/chats.md](facets/chats.md).

## 15. The agenda

Every app that knows dated things answers

```
GET /api/family/agenda?from=YYYY-MM-DD&to=YYYY-MM-DD&sphere=<id>     Authorization: Bearer <its token>
→ {"ok": true, "items": [{"id", "title", "start", "end"?, "all_day", "kind", "priority", "url", "detail", "sphere", …}]}
```

`kind` is one of `deadline, delivery, birthday, followup, maintenance, release, review, cards, incident, publish, renewal, exam,
appointment, task, block, trip, travel, stay, play, meal, print, other`. Declare it in the manifest with `"x-family": {"agenda": true}`.
Python: `hoard_link.fam_agenda.install_fastapi(app, provider, change=…)`; Node: `installAgenda(app, provider, {change})`.

Optional keys, and what the calendar does with them:

| key | |
|---|---|
| `uri`, `same`, `origin` | the `hoard://` address, other addresses or keys of the same thing, and `{uri, key, revision}` when the date is a copy of another app's: the Hub shows one line with its sources |
| `tz`, `end_tz` | the zone (`Asia/Tokyo`) whose clock `start` and `end` are read on, when it is not the person's: a flight leaves and lands on two |
| `place`, `person` | |
| `busy` | whether it takes the person's time; a timed item does unless it says no (a print, a dinner of the menu) |
| `minutes` | how long the work behind it takes |
| `can` | what may be done from the calendar: `move`, `time` (give an hour to a whole day), `resize`, `done`, `remove`, `rename` |
| `fixed` | `{es, en}`: who sets a date that cannot be moved (`"La hora la pone la aerolínea"`) |

`can` needs the function that does it:

```python
def change(c):                       # fam_agenda.Change: action, id, kind, ref ("41"), start, end, all_day, title, minutes, person, place, rule…
    row = store.deadline(c.ref)
    if row is None:
        raise fam_agenda.ChangeError("gone", "Ese plazo ya no existe", "That deadline is gone")
    store.update(c.ref, date=c.start)
    return {"undo": {"action": "move", "start": row["date"]}}        # what puts it back
```

It is served at `POST /api/family/agenda/change {id, action, start?, end?, all_day?, title?}` with `action` `move`, `done`, `reopen`,
`remove`, `rename` or `add`. In Node: `change: (c) => …`, `c.allDay` and `throw family.agendaError(code, es, en)`.

An app that takes new dates says which in its manifest; the Hub sends there what is written with those words
(`x-family.agenda_add`, regular expressions over accent-free lowercase text) and calls `change` with `action: "add"`, no `id`, and the
fields that were understood. It answers the new `id` and `undo`. `limit: true` marks the app that keeps limits (`antes del viernes`).

```json
"agenda_add": [{"kind": "deadline", "label": {"es": "Plazo en Kafka", "en": "Deadline in Kafka"}, "limit": true, "words": ["pagar", "renovar", "multa"]}]
```

The Hub joins them all into the calendar, Today, the two summaries and the subscriptions of the phone.
Details: [facets/today.md](facets/today.md) and [facets/agenda.md](facets/agenda.md).

## 16. References, search and purchases

`POST /api/refs {from, to, rel, from_label, to_label}` records a link between two records of different apps
(the caller must own one end); `GET /api/refs?uri=` returns both directions (`hoard_link.fam_refs`, Node
`refs*`). The hub's search fans one query out to every running app's read-only `*_search` tools
(`GET /api/search?q=`). The purchases facet follows one purchase through `ledger.mail.recorded`,
`phileas.shipment.new|delivered`, `kafka.document.archived`, `kafka.warranty.created`,
`homehoard.item.created` and `tantalus.watcher.bought`, matched by order number, mail, or merchant + amount +
date. Details: [facets/refs.md](facets/refs.md), [facets/search.md](facets/search.md),
[facets/purchases.md](facets/purchases.md).

## 17. Cross-app tools the rules call

The recommended rules (section 5) call these tools by name; an app that is not installed is skipped, not an
error:

| app | tools |
|---|---|
| Kafka | `deadline_add`, `deadlines_from_minutes`, `tax_pack`, `document_link_tx` |
| Ledger | `tx_find`, `tx_attach_doc`, `forecast_month`, `split_add`, `splits_balance`, `split_settle`, `income_from_sales`, `budget_status`, `report_year` |
| Tantalus | `watchers_match_purchase`, `watcher_mark_bought`, `watcher_add` |
| HomeHoard | `item_add_from_purchase` |
| People | `people_from_minutes`, `gift_idea_add`, `gift_ideas`, `gift_watch`, `contacts_sync_mail` |
| Funes | `minutes_get` |
| Links | `highlights_to_cards`, `resurface` |
| Vulcan | `model_import_file`, `listings_export_catalog` |
| Mercator | `post_draft_from_media`, `sales_batch_get`, `catalog_from_vulcan`, `posts_*` |
| Lumiere | `project_from_timeline` |
| Prospero | `production_export_lumiere`, `cast_import_character`, `production_from_storyboard`, `voice_tts` |
| Scheherazade | `world_export`, `world_import`, `scene_narrate` |
| Cicero | `theme_from_tokens` |
| Galton | `galton_run` |
| Writer's | `wh_character_to_prospero`, `wh_storyboard_to_prospero`, `wh_world_to_scheherazade`, `wh_world_from_scheherazade` |

## 18. Related across the family

A detail view shows what the *other* apps know about the thing on screen (a saved link, meeting minutes, a
study note, a discovery...). The central memory (`fam_know.recall`) answers; the shared component asks it and
draws the answer.

An app that searches the memory itself calls `fam_know.recall` / `knowRecall` directly (contract:
`docs/commons/services.md`, "Knowledge"). Besides `match: "any" | "all" | "text"` it takes `"phrase"` and
`"substring"`, and the named filters `prefix`, `with_title` (`withTitle`), `meta`, `locator_prefix`
(`locatorPrefix`), `locator_prefix_not` (`locatorPrefixNot`), `order_by` (`orderBy`) and `freshness`, checked
locally as the memory checks them (`limit` 0-100, up to 500 with a paged option); `options` still carries them
as before. Three more dress the answer: `dates` (each hit's `valid_from`, `valid_to`, `recorded_from`), `facets`
(`["origin_app", "kind"]`: exact counts of the whole result list, in the same call) and `matched_terms`
(`matchedTerms`: the words each hit matched, to highlight); `source_app` (`sourceApp`) also takes a list of apps.
`fam_know.recent(...)` / `knowRecent({...})` list what the memory recorded last without a query (a window, groups by
app, kind or day with their counts, new or changed, the freshness by app) and `fam_know.get(uris)` / `knowGet(uris)`
read the short cards of up to 100 URIs in one call. While the memory builds its substring index, a `substring` search answers `{ok: false, kind:
"not_available", reason: "substring_index_building", retry_after_s: 5}`: ask again later.

Python (FastAPI/Starlette), one line next to the other family routes, before the SPA catch-all
(`install_fastapi` moves its routes first anyway):

```python
from .hoard_link import fam_related
fam_related.install_fastapi(app)              # optional: scope=lambda request: {"sphere": ...}, exclude_app=...
```

Node (Express), before `installSpa`:

```js
import { installRelated } from "./hoard-commons/fam-related.js";
installRelated(app);
```

Page (any framework; the element has no dependencies and uses the `--hoard-*` theme variables):

```html
<script type="module" src="/api/family/related.js"></script>
<hoard-related uri="hoard://kafka/document/41" item-title="Lease renewal 2026" text-from="#doc-body"></hoard-related>
```

Routes: `GET /api/family/related?uri=&title=&text=&scope=&limit=` →
`{ok, items: [{uri, title, app, kind, snippet, when, locator, score, scope}], apps: [{app, name, url, icon?, count}],
terms, took_ms, reason}`; `GET /api/family/related/open?uri=&locator=` → `{ok, url, app, state, exact}` (the
app relays the hub's `GET /api/open` with its own token, because the hub refuses browser calls from other
origins; without that route it falls back to the app's address from `GET /api/apps`, `exact: false`);
`GET /api/family/related.js` → the element. `reason`: `null`, `no_query`, `memory_unavailable`, `timeout`,
`auth`, `memory_error`, `bad_scope`, `busy`, `declined`, `error`. A session guard must let `/api/family/related.js` through
(`fam_related.RELATED_PUBLIC_PATHS`).

What is sent: the title plus up to 8 distinctive words of the text, at most 200 characters (the page itself
sends at most 1500 characters of `text-from` to its own server; nothing else leaves the app). The answer leaves
out the calling app and the item itself, keeps one entry per document and at most half of `limit` (minimum 2) per app, grouped by app.
The memory gets 1.5 s; down or slow
gives `{ok: false, reason}` within that time. Answers are kept 20 s (failures 5 s), per item *and* its title and
excerpt (a hash of both is part of the key even when `uri` is given, so a renamed item or a new excerpt asks again).

El valor de `scope` puede ser una esfera, un objeto `{sphere, project, world}` o el modo «todos»
(`ALL_SCOPE = "all"` en Python y Node, `scope=all` o `scope=todos` por HTTP). Si se pide un ámbito
concreto, se conservan solo las coincidencias de ese ámbito exacto. Si se omite, se usa el personal por
defecto. El servidor de la app puede fijar el valor al instalar las rutas. En el modo «todos», la memoria
recibe `scope_mode: "all"`, sin ámbito fijo, y el cliente conserva las coincidencias de cualquier esfera
o proyecto. Cada resultado incluye su `scope` y el panel muestra su proyecto o, si no tiene proyecto,
su esfera. Si la memoria no incluye ese dato, el valor de `scope` es nulo. Si una app debe seguir
funcionando con una copia anterior del paquete, puede detectar la
constante `ALL_SCOPE` y usar su ámbito anterior cuando la constante no exista.

A memory that goes down is not seen at once: `fam_know.recall` itself keeps each good answer 30 s and, while the
hub or the memory does not answer, hands that kept answer back (`cached: true`, `offline_kind`); `related` passes
it on as an ordinary answer (with `cached: true`). So for up to 30 s after the memory stops, an item asked
before still shows its list, and only an item never asked shows `memory_unavailable`. `fam_know.recall` has no
option to skip that fallback, so `related` does not try to.

Refusing an item on purpose (a private record, one that is not final yet): `scope(request)` of `install_fastapi`
(Node: `scope(req)` of `installRelated`) returns `fam_related.DECLINE` or raises `fam_related.Declined("draft")`
(Node: `DECLINE`, `new Declined("draft")`). The route then answers HTTP 200 `{ok: false, items: [], apps: [], terms:
[], took_ms: 0, reason: "declined"}` (+ `detail` with the reason given), never asks the memory, and the element
goes to the `declined` state: it draws nothing (or its `private-label`) and offers no Retry. Raising
`HTTPException(403 | 404 | 409 | 410 | 451)` from `scope` still works and the element reads those statuses as
`declined` too; any other failure (500, a broken answer) stays `unavailable`, with Retry.

Element attributes: `uri`, `item-title`, `text-from` (selector), `scope` ("all", "todos", sphere name or JSON), `endpoint`
(default `/api/family/related`), `limit` (1-20, default 6), `lang` (`es` | `en`, default the page's). `title` is
still read as the older spelling of `item-title` (used only when `item-title` is absent), but it is also HTML's
global tooltip attribute, so new pages use `item-title`. `private-label` replaces the text shown on a private
page. It asks only once it is on screen and cancels a question when its attributes change. Pages that redraw
with `replaceChildren` are safe: attributes changed while the element is out of the document, or a question cut
short by taking it out, make it ask again once it is back (a reconnection with nothing changed asks nothing). It
asks nothing when the page, an ancestor or itself carries `data-private`, and that is watched (one
`MutationObserver` filtered to `data-private`): adding it later hides the list at once, removing it asks again,
without remounting. Public method: `refresh()` asks again now (when on screen), re-reading `data-private`.
A slow memory is not a stopped one. The app goes on with a question for 12 seconds after its caller stopped waiting,
whoever asks the same meanwhile waits for that answer, and the element asks again by itself (`slow`) before it says
that the memory takes too long. When it cannot answer, the text says which: the Hub does not answer, the memory is
stopped (`reason: memory_unavailable` with `detail`), it is not installed, or it gave an error.

Events: `hoard-related-state` (`loading | slow | ready | empty | unavailable | private | declined | idle`, with `reason`) and the
cancelable `hoard-related-open` (`{url, exact, item}`; if not cancelled, the element opens `url` in a new tab). Each
app group shows the app's monogram; an image only when the server sends an `icon`. The panel is redrawn on every
change of state; the keyboard focus stays on the same control (the header, Retry, the same entry) or moves to the
header when that control is gone (Retry while it loads), and a redraw never takes the focus from the page.

Server options (`fam_related.related` / `install_fastapi`, Node `related` / `installRelated`): `icons` (default
off: app rows carry no `icon`, because it lives on the hub's origin and pages with `img-src 'self'` block it; an app
whose pages allow it passes `icons=True`), `overfetch` (1-4, default 2: the memory is asked for
`min(40, limit * overfetch + 2)` passages, one per document, since the answer keeps one entry per document and drops
the item itself and the calling app; `limit=6` asks 14; `ask_size` / `askSize`). In Python each question runs in a
daemon thread of its own, at most `MAX_INFLIGHT` (8) at once, each freed by its own HTTP timeout; past that a new
question answers `{ok: false, reason: "busy"}` at once (not kept), so a hung memory never queues later questions.

An item's `when` is the first ISO date (or epoch number) among the memory hit's own `valid_from`, `created_at`
and `recorded_from`, then the dates of its `source` (`saved_at`, `created_at`, `date`, ...); `null` when there is
none, and the element then draws no date at all (no empty slot).

### What is already known

`<hoard-related>` shows on top of its list what the central memory already knows about the thing (`<hoard-known>`), with no
code in the app: `fam_related.install_fastapi` / `installRelated` add its routes with the same `scope`. It draws nothing while
there is nothing to say, and `known="off"` leaves it out. The element is the whole margin of a thing: the changes proposed for
it, what it comes from and where it is embedded join it by themselves (`docs/commons/margin.md`). On its own, or with other parts:

```html
<script type="module" src="/api/family/known.js"></script>
<hoard-known uri="hoard://cicero/deck/7" item-title="Consejo de enero" text-from="#slide-text"></hoard-known>
```

- **No cuadra**: figures of the text on screen that another place gives differently (a budget, a rent, a deadline, a telephone, a
  number of pages), with both values, where and when. «Vale» says which one holds: from then on every app where one of those things
  is open shows it.
- **Datos**: dated facts of the thing, with the value they had before. **Nombra**: the people, places and things it names.
- **Por delante**, **De dónde sale y qué salió**, **Apuntado** (a note written here shows in every app where the thing is open).
- In the element of `text-from` the names the memory knows are underlined where they are, also while someone writes. The page's nodes
  are not touched (CSS highlights), so any framework or editor may own them; pointing at one opens its card. `marks="off"` turns it off.

Routes: `POST /api/family/known {uri, title, text, scope?, parts?, lang?}`, `POST /api/family/known/note {uri, text, about?}`,
`POST /api/family/known/settle {label, value, uris, source?}`, `GET /api/family/known.js`. The text on screen goes to the memory of this
computer (up to 40,000 characters) and is not stored. In code: `fam_known.known(...)`, `note(...)`, `settle(...)`; Node
`fam-known.js`. Answers are those of `mopple_known` (its `docs/KNOWN.md`), kept 15 s. Events: `hoard-known-state`,
`hoard-known-open` (`{uri, title, locator}`, cancelable), `hoard-known-noted`, `hoard-known-settled`. Its size and colours come from
the `--hoard-*` variables.

### Files

Canonical text: `hoard_link/related_element.py` (`RELATED_JS`); `js/hoard-commons/related.js` is its
byte-identical copy (`tests/commons/test_fam_related.py` checks it). `scripts/sync_vendored.py` regenerates
`related.js` from `RELATED_JS` (like `copilot-launcher.js`, its `GENERATED_JS` list) before it copies the Node
commons, and `--check` reports a stale copy; `--files fam-related.js` (or `related.js`, `related_element.py`,
`fam_related.py`) refreshes the element, the Node twin and `fam-services.js` together (`JS_COMPANIONS`).

Apps that show related items:

| App | View | Server |
|---|---|---|
| Kafka | Document detail | `kafka_hoard/family_related.py` |
| Links | Link reader | `server/app.js` (`installRelated`) |
| Cicero | Deck sources | `cicero_hoard/main.py` |
| People | Person card | `server/related.js` sets the scope |
| Atlas | Project and file cards | `atlas_hoard/family_related.py` |
| Talos | Meeting minutes and published procedures | `talos_hoard/runtime.py` |
| Hypatia | Notebook source (`hoard://hypatia/document/<id>`) | `hypatia/family_related.py` |
| Darwin | Discovery detail | `darwin_hoard/main.py` |

## 19. Family links

Every item the central memory keeps has a URI, `hoard://<app>/<type>/<id>` (a passage adds `#<locator>`). They show
up as dead text in assistant answers, notes, minutes, descriptions and the Agora. «Family links» turns each one into a
compact link «app · title» that opens the exact place in the app that owns it (the hub's `GET`/`POST /api/open`, see
`docs/facets/open-uri.md`). The hub refuses browser calls from other origins, so the page asks its own server, which
relays with the app's token (as «Related across the family» already does).

Python (FastAPI/Starlette), one line next to the other family routes (`install_fastapi` moves its routes ahead of any
catch-all; they stay behind the app's guard middleware):

```python
from .hoard_link import fam_open
fam_open.install_fastapi(app)           # GET/POST /api/family/open, GET /api/family/open/describe, GET /api/family/uri-links.js
```

Node (Express), before `installSpa`:

```js
import { installOpen } from "./hoard-commons/fam-open.js";
installOpen(app);
```

Page (any framework, no dependencies, `--hoard-*` theme variables):

```html
<script type="module" src="/api/family/uri-links.js"></script>
<hoard-links>…any text, Markdown output or a whole conversation…</hoard-links>
<!-- or, from code (also window.hoardLinks): -->
<script type="module">
  import { enhance } from "/api/family/uri-links.js";
  enhance(document.querySelector("#answer"));      // an element or an open shadow root
</script>
```

A session guard must let `/api/family/uri-links.js` through (`fam_open.OPEN_PUBLIC_PATHS`).

**The assistant's panel gets them by itself.** Once an app has these routes, the hoard:// addresses the assistant
writes in its panel are links too, with nothing to add to the page: `/api/copilot/info` then names the script
(`family_links: "/api/family/uri-links.js"`, from `fam_open.installed_script()` / Node `installedScript()`), and the
shared launcher (`hoard_link/copilot_launcher.py`, `buildPanel`, right after it sets the session) imports it once per
page and calls `enhance(element.shadowRoot, {lang})`. The launcher never asks an app whose info does not name the
script, so an app without the routes sees no failed request, no console message and no retry; a script that fails to
load is not asked again. `install_fastapi(script=False)` or a `path` other than the default leaves the panel as it
was; an app that serves the script by its own means (no FastAPI) says so with `fam_open.declare_script()`.

Server API (`hoard_link/fam_open.py`; the Node twin `js/hoard-commons/fam-open.js` exports the same in camelCase).
None of them raises, and each answers within its deadline:

| Python | Node | Answer |
|---|---|---|
| `parse(uri)` | `parse(uri)` | `{uri, app, kind, id, locator}` (the hub's grammar, at most 2048 characters) or `None` |
| `find_uris(text)` | `findUris(text)` | `[{uri, locator, start, end}]`: the URIs written in a text (trailing `.,;:!?…*~` is not part of one; needs `<app>/<type>/<id>`; the browser script finds exactly the same ones) |
| `open_target(uri, locator=None, *, timeout_s=1.5, full=False)` | `openTarget(uri, locator, {timeoutS, full})` | `{ok, url, app, state, exact, via}` (`via: "hub"`, or `"app"`: the app's home from `GET /api/apps` when the hub cannot say); `full` adds `uri, locator, app_name, action (open\|start\|unavailable), note {es, en}, reason`. Only `http(s)` URLs. `fam_related.open_target` runs this one |
| `open_in_app(uri, locator=None, *, start=False, mode="window", timeout_s=None)` | `openInApp(uri, locator, {start, mode, timeoutS})` | The hub's `POST /api/open` answer plus `status` (its HTTP status: 409 `code: not_running` without `start`). `reason: bad_uri` before asking anyone; `hub_unavailable` when the hub does not answer |
| `describe(uri, *, timeout_s=1.2)` | `describe(uri, {timeoutS})` | `{ok, uri, app, kind, id, locator, title, app_name, known, reason}`: the title from the memory (`fam_know.where`, one call by URI, in a thread of its own: at most 8 at once, then `reason: busy`), cached 300 s (a miss or failure 15 s). Without the memory it still names app and type (`known: false`, `reason: not_found \| timeout \| memory_unavailable`) |
| `apps()`, `forget()` | `apps()`, `forget()` | The hub's app list (cached 60 s); drop the caches |
| `installed_script()`, `declare_script(path)` | `installedScript()` | The address of the script this process serves (set by `install_fastapi` / `installOpen`), or `None`: what `/api/copilot/info` names as `family_links` |

Routes (every answer JSON with `Cache-Control: no-store`; a malformed URI is `400 {ok: false, reason: "bad_uri"}`):
`GET /api/family/open?uri=&locator=` → `open_target(full=True)`; `POST /api/family/open {uri, locator?, start?, mode?}` →
`open_in_app` with the hub's status code (only a JSON `true` in `start` starts an app); `GET /api/family/open/describe?uri=`
→ `describe`; `GET /api/family/uri-links.js` → the script (`script=False` leaves it out).

What the page does:

- Links every URI in the text under the root and keeps doing it for what is added later (a `MutationObserver`; a text
  that is still growing waits `settleMs`, 400 ms by default, before its last URI is linked, so a streamed answer never
  links half a URI; the text after a link stays in the original text node, so a renderer that keeps appending to it
  can go on). Never inside `code`, `pre`, `kbd`, `samp`, editable fields (`input`, `textarea`, `select`,
  `contenteditable`), other links, buttons or `[data-hoard-links="off"]`; `data-hoard-links="on"` opts a `<pre>` that
  holds prose back in. `<a href="hoard://…">` anchors get the same behaviour. Calling `enhance` again on the same root
  returns the same handle (`refresh()`, `disconnect()`).
- A link shows «app · type id» at once and asks `describe` only when it comes on screen (once per URI for the whole
  page, at most 4 at a time), then shows «App · title» (`· locator` when there is one). Only text is ever inserted.
- Click or Enter: `GET` resolves, the cancelable event `hoard-link-open` (`detail: {uri, locator, url, exact, app,
  appName, action, note}`) fires, then `POST` opens it in the app's usual window. No exact link: the app's home opens
  and a polite notice says so. A stopped app: a small `alertdialog` asks before starting it (Escape cancels and gives
  the focus back). An app that cannot start: a notice, nothing else. When the hub cannot show a window (`opened:
  false`), the address opens in a tab (`fallback: "none"` turns that off). Ctrl/Cmd+click or middle click: a tab.
  Only `http(s)` addresses on this machine (or this page's host) are ever opened.
- Right click, the menu key or Shift+F10: a menu (Open, Copy link; arrow keys, Escape). Copying a selection gives
  the original URIs (with `#locator`), not the labels. `hoard-link-copy` reports a copy from the menu.
- Options (also attributes of `<hoard-links>`): `endpoint` (default `/api/family/open`), `lang` (`es` | `en`, default
  the closest `lang`), `describe` (`false`: no titles), `settleMs` / `settle-ms`, `fallback` (`tab` | `none`).

React views: rendering a URI string that this script has already split can confuse React's own text updates. Either
remount the container when its text changes (`key` = the item's version) and call `enhance` on it, or render the
links in React (`hoardLinks.find(text)` gives the spans) as `<a className="hoard-uri" href={uri} data-hoard-uri={uri}
data-hoard-locator={locator}>…</a>` and call `enhance(container, {describe: false})` only for opening, the menu and
copying (anchors that already carry `hoard-uri` are left as React drew them). `dangerouslySetInnerHTML` and
non-React re-renders are safe as they are.

Canonical text: `hoard_link/uri_links_element.py` (`URI_LINKS_JS`); `js/hoard-commons/uri-links.js` is its
byte-identical copy (`tests/commons/test_fam_open.py` checks it). `scripts/sync_vendored.py` regenerates it
(`GENERATED_JS`), and `--files fam-open.js` (or `uri-links.js`, `uri_links_element.py`, `fam_open.py`) brings the
others along (`JS_COMPANIONS`); `fam_related.py` now needs `fam_open.py` beside it. Tests:
`tests/commons/test_fam_open.py` (Python, Node twin, routes) and `tests/commons/test_uri_links_browser.py` (headless
browser: detection, streaming, shadow roots, opening, start confirmation, copy, keyboard, 500 URIs).

Family links are used in these views:

| View | Integration |
|---|---|
| App assistant panels | The shared Copilot launcher reads `family_links` from `/api/copilot/info` and enhances the panel when the app serves the routes. |
| Faustus Studio chat | `rich.tsx` renders family URIs through `FamilyLink`; Studio uses `GET /api/family/open/describe` for the label. |
| Hub Agora, notifications, chats, mail and notes | The Hub serves the shared script and resolves links with its own `/api/open` routes. See [Open by URI](facets/open-uri.md). |
| Talos meeting minutes | `Minutes.jsx` wraps the summary, decisions, open questions and action items in `FamilyLinks`. |
| Hypatia notebook notes and chat | `CitedMarkdown.tsx` calls `enhanceFamilyLinks` after rendering Markdown. |
| Mopple Library | `Library.tsx` uses `FamilyLink` for result and cross-reference URIs, with the title already available for results. |

## 20. Materials

An app declares in `x-family.materials` which things it holds, which materials it accepts and
which it delivers, and serves `GET /api/family/things`, `/api/family/things/preview` and
`/api/family/material` through the shared helper (`fam_materials.py`, `materials.js`). From the
manifests alone the Hub works out routes of one to three steps between any two apps, runs them as
errands, starts the apps it needs and remembers what came from what. No app names another.
The contract, the closed list of types and the Hub's routes are in
[commons/materials.md](commons/materials.md) ([Spanish](commons/materials.es.md)).

## Copilot shared with Faustus

`POST /api/link/copilot` transports `{path, method, body?, raw_body?, content_type?, headers?}`
to the configured Faustus service. JSON, native status/error codes, run IDs and SSE
pass through; the Hub stores no chat and runs no model or tools. Python hosts use
`CopilotClient`; Node hosts use `createCopilotFetch` from `js/hoard-copilot.js`.
FastAPI hosts mount `make_copilot_router(app_id, data_dir, ...)` from
`hoard_link.copilot` for a same-origin panel/info/proxy. It creates one stable data
space ID, discovers the service and transports responses. The shared panel,
conversation, prompts, tools execution and memory remain in Faustus.
`hub_copilot_request` exposes the same operations to MCP; SSE admission returns
the detached run identity and status is read with the normal native route.

### Every Hoard gets the copilot from `install_spa` / `installSpa`

An app that called `family.configure(...)` and serves its UI with `install_spa` (Python) or `installSpa` (Node) has the
Faustus copilot with no code of its own:

* `/api/copilot/info`, `/api/copilot/panel.js`, `/api/copilot/proxy` (the relay above; the Faustus token stays on the
  server and the proxy forces `origin.app_id` / `data_space_id`), and `/api/copilot/launcher.js`;
* the launcher tag is added to the app's HTML: a round 48 px button with the **Faustus mark** opens a side panel with `<faustus-chat>`.
  Each turn carries the context Faustus needs: origin, the view (route, title, main heading, locale), the objects the
  route names (`/notes/42` → `{kind: "note", object_id: "42"}`) and the selected text; an app can add real ids with
  `window.hoardCopilot = { context() { return {...}; }, onTurnEnd(detail) {...} }` and listen to the
  `hoard:copilot-turn-end` event to refresh after an agent changed its data. `context()` returning
  `active_objects: []` drops the guesses from the URL (a route like `/trabajos/j_123abcde` would otherwise be guessed
  as an object). The button sits bottom right; an app whose own controls live there moves it with
  `--hoard-copilot-bottom` / `--hoard-copilot-right` (or `<html data-hoard-copilot-position="left">` plus
  `--hoard-copilot-left`). Every HTML page the app serves gets the launcher, including a second SPA under a sub-path. One conversation per data space, kept
  across reloads, and one per project when the app's context names one (`project.external_project_id` / `id`):
  moving to another project shows that project's conversation or a fresh one, never two projects in one thread. The
  launcher checks on every navigation, when the panel opens, when the page dispatches `hoard:copilot-context-changed`
  (a project picked without changing the URL) and right before each turn. A view without a project omits `project`
  (never `null`). A conversation the current Faustus no longer has is dropped and a new one starts. Keys typed in the
  panel never reach the app's shortcuts. A turn queued behind another agent on the shared model lane keeps its place
  for up to 10 minutes (`initial_response_timeout_s`) instead of failing at the endpoint's short default.
  The panel opens under the app's own top bar (a bar pinned to the top of the window, or a `header`/`nav`/`role=banner`
  starting in the first 64 px) so the app's header buttons stay clickable; `--hoard-copilot-top` on `:root` overrides
  it. Escape closes the panel (inside an app dialog it is left to the dialog).
* Strict apps need no exceptions of their own: the launcher's styles and the panel's are constructed stylesheets
  (a `style-src 'self'` policy allows them), the launcher sends `X-Hoard-Request: 1` and the page cookies with
  `/api/copilot/info` and `/proxy` (`COPILOT_REQUEST_HEADER`), and an app with a session guard lets
  `COPILOT_PUBLIC_PATHS` (the launcher script, which the page loads before its cookie exists) through. Both
  constants exist in `hoard_link.copilot` and `hoard-commons/copilot.js`.
* Faustus is found through `<APP>_FAUSTUS_URL`, `HOARD_FAUSTUS_URL` (+ `HOARD_FAUSTUS_TOKEN`) or the link config,
  falling back to `127.0.0.1:7000` / `7001`.

Off switches: `install_spa(..., copilot=False)` / `installSpa(app, dist, { express, copilot: false })` or
`HOARD_COPILOT=0`. Apps that mount their own relay first (`make_copilot_router`, their own `/api/copilot/info`) are
detected and left alone. Apps without `install_spa` call `install_copilot(app, app_id, data_dir, app_name=...)`
(`hoard_link.copilot`) or `installCopilot(app, { appId, appName, dataDir })` (`hoard-commons/copilot.js`) themselves.
The browser launcher is written once in `hoard_link/copilot_launcher.py`; `scripts/sync_vendored.py` mirrors it to
`js/hoard-commons/copilot-launcher.js` (a test fails when the two differ; the script's `GENERATED_JS` list holds it
next to `related.js`).

What an app tunes without editing the vendored package:

* Every relay (FastAPI, standard library, Node, and the Hub's own host) answers a plain `GET /api/copilot/info` from
  memory (no network) and probes only when `recheck` is `1`, `true`, `yes` or `on` (any letter case; the last of
  repeated values decides). Any other value, empty or unknown included, is a plain read with 200, never a 422;
  `/api/copilot/settings` redirects to the settings of whichever Faustus answers now, and the Node relay hands that path
  as `settings_url` before any check. `installCopilot({ legacyDataDir })` keeps a `copilot-space-id` an earlier version
  stored elsewhere (`installSpa` passes the token file's folder).
* `install_copilot(..., stream_hook=, probe_head_start=, header_timeout=, panel_timeout=, launcher_js=)`:
  `stream_hook(chunks, turn)` observes or filters every streamed answer (`turn` carries the request, route, method,
  resume/replay flags, session and the project the run started for; a hook that raises when called is logged and the
  answer is relayed without it); `probe_head_start` probes the endpoints in
  parallel with a head start for the last good one (default: one after the other); the timeouts answer 504 (default:
  no bound); `launcher_js` serves the app's own launcher (the page bridge is still appended). The FastAPI relay names
  the endpoint in `X-Hoard-Copilot-Destination` (`pc`, `spark:3`, `remote`, `unavailable`, `connection_lost`) and
  sends a run's resume and stop to the Faustus that started it. The `destination` of `/api/copilot/info` uses the same
  names in the three relays (FastAPI, standard library, Node): `pc` on loopback, `spark:N` / `spark` for the address the
  Hub placed Faustus on or a `spark-N` host, else `remote`; `unknown` before any check.
* Page hooks on `window.hoardCopilot`: `context()`, `onTurn(fields)` (right before a turn is sent; the turn waits for it
  at most 2 s, and a hook that hangs or fails never stops it), `onDestination(value)`,
  `onChange()`, `onTurnEnd()`; the opt-in extension points are described under "Page extension points" below.
* The page bridge reads `<meta name="hoard-bridge-namespace">` and `<meta name="hoard-bridge-source-attribute">` to name
  its preview hooks (`<ns>-preview-session`, `<ns>-preview-revision`, `<ns>:canvas-changed`, `<ns>:preview-updated`);
  defaults `hoard` and `data-hoard-src`. An agent cursor that expires is removed with its state, not left faded;
  `HoardApp.pointTo(element, actor, {presence: true})` under reduced motion only scrolls the element into view and
  draws no cursor. On `<ns>:preview-updated` (and resize or scroll) a cursor whose element was replaced finds it again
  by `id`, then by the source attribute, and is retired when neither finds it.
* `atomic.write_bytes_atomic(..., mode=0o600)` on Windows creates the temporary file with a protected ACL (the
  process account, SYSTEM and Administrators) before writing, and refuses a volume that cannot keep ACLs (the target is
  left untouched). With `private_fallback=True` it logs a warning and writes as before instead; `tokens` (an app's
  token at startup) and the `fam_know` outbox use that, so they never start failing where they used to work.

#### Page extension points (opt-in)

A page that needs more than the hooks above (its own place for the panel, its own controls inside it, the whole chat,
its own transport rules) sets more members on `window.hoardCopilot`. A page that sets none of them gets exactly the
panel, the DOM and the requests described above. Every hook below is isolated: notification hooks are called without
being awaited (what they throw or reject stays with the page), and the launcher never waits on a page hook for more
than `HOOK_MS` (2 s).

* `mount: { container, placement }`: the button opens the panel inside `container` (an element, a CSS selector or a
  function returning one) while the page shows it, otherwise floating as usual; `placement: 'start'` puts it first in
  the container (default: last). The inline panel (`data-inline` on `aside.hoard-copilot`) follows the page's layout
  (`--hoard-copilot-inline-height`, default `clamp(250px,46dvh,435px)`) and is moved, never rebuilt. Inline, the
  `aside` carries `tabindex="-1"` so a page can focus it from a script (`api.root.focus()`) without adding a tab stop
  (a `tabindex` the page set itself is kept; floating again, the launcher takes its own away). Events:
  `hoard:copilot-open` with `detail.container` (same forms), `detail.trigger` (gets the focus back when the panel is
  closed) and `detail.placement` opens it there (no detail: floating, as before); `hoard:copilot-release` with
  `detail.container` hides it and returns it to the floating layer; the launcher sends `hoard:copilot-visibility`
  (`detail.container`, `detail.visible`) whenever an inline panel shows, hides or leaves its container.
* `slots: ['top', 'bottom']` (or `true`): empty `div.hoard-copilot-slot[data-slot]` above and below the chat, for the
  page to fill through `api.slots.top` / `api.slots.bottom`; a slot with nothing visible takes no room. Keys typed in
  them stay in the panel like the chat's.
* `onState(state, api)`: the panel's life. `state` is a snapshot `{ status, stage, destination, error, session, busy,
  visible, inline, change }`: `status` is `idle`, `searching` (from reading `/api/copilot/info`, on every open and
  retry, until the panel is ready), `ready` or `unavailable` (`error` holds the reason, `destination` the relay's
  `X-Hoard-Copilot-Destination` or `unavailable`). `stage` is finer and adds the step between the two: `idle`,
  `searching` (reading `/info`), `mounting` (`/info` read, the panel title written, the first destination announced;
  the chat is loading), `ready` or `unavailable`. The `mounting` step arrives as its own notification
  (`change: 'mounting'`, `stage: 'mounting'`, `status` still `searching` so pages written before it see the same
  status sequence). The destination `/api/copilot/info` names is always announced as `change: 'destination'` before
  `mounting` (once per value: a retry that reads the same destination again does not repeat it), then it follows
  every relay answer (`onDestination` keeps its earlier behaviour, changes only); `change` names what changed:
  `status`, `destination`, `mounting`, `session`, `panel` (a project switch put another conversation on screen),
  `visibility` or `busy`.
* `renderUnavailable(box, state, api)`: when Faustus cannot be reached the launcher builds its notice
  (`div.hoard-copilot-unavailable`, `role="alert"`: a sentence, a «Try again» button and the reason) and then hands
  `box` to this hook, with `state` as `onState` will see it (`status: 'unavailable'`). The page appends, replaces or
  clears the children of `box` (its class and role stay); `api.retry()` mounts the panel again (from a click, not
  from inside the hook). Called once per notice and never awaited; if it throws, the launcher's own content is put
  back. A page without it gets the notice as before.
* `onTurnStart(detail, api)`, `onEvent(detail, api)` (every `faustus:event`, not only `tool_output`) and
  `onError(detail, api)` (`faustus:error`). `onChange` / `onTurnEnd` and the window events are unchanged.
* `fetch(request, next, api)`: sees every request of the panel (a `Request`) and returns its `Response`; `next()`
  relays it, `next(request, init)` relays another request or the same one with other options (a deadline signal, say).
  An `AbortError` thrown by the wrapper refuses the request; any other error, an answer that is not a `Response`, or
  neither calling `next` nor answering within `HOOK_MS` makes the launcher relay the request as is. While a `next` runs
  there is no limit; once it has answered, the wrapper has `HOOK_MS` more before that answer is used.
* `api`, the last argument of these hooks (one object for the life of the page): `api.panel` (the `<faustus-chat>` on
  screen), `api.root` (the panel's `aside`), `api.slots`, `api.state()`, `api.session()`, `api.run()` (the turn in
  flight: `{ runId, stopRequested, ended, session }` or `null`), `api.stop()` (asks Faustus to stop that run through
  the panel's own transport, so the `fetch` wrapper sees it; resolves `{ stopped, status, reason? }` and never
  rejects), `api.rename(name)` (resolves `{ ok: true, name }` or `{ ok: false, reason }` with `empty`, `no_session`,
  `stale`, `unsupported` or `failed`; the panel's list is refreshed), `api.endStream(message)` (ends the turn on screen
  now with an error frame, without claiming Faustus stopped; a resume of that run gets the same end; `false` when no
  turn runs), `api.errorStream(message)` (such an answer, for a `fetch` wrapper to return), `api.recheck()` (reads
  `/api/copilot/info?recheck=1` again and takes its destination and `settings_url`; a new destination is announced
  like a relay's: `change: 'destination'`, `hoard:copilot-destination`, `onDestination`; resolves `{ ok: true,
  destination, settings_url }` or `{ ok: false, status, reason }` and never rejects) and `api.retry()` (mounts the
  panel again after it was unavailable, like the notice's button; nothing when the panel is on screen).

The launcher also guards conversations that change under it, with or without these hooks: a panel replaced on screen
(a project switch) can no longer save its session id over the new one, mark a turn running, send, or move the new
panel through its context request (that request fails with an `AbortError`); a navigation while the panel mounts, or
while a project switch reads the context, makes that read stale and the newest route wins; no project switch happens
while a send is still reading its context, however long it takes; and a saved conversation found gone is forgotten
only if it is still the saved one.

`FAUSTUS_MARK_SVG` and `FAUSTUS_BRAND` (`#e06c75`) in `hoard_link/copilot_launcher.py` supply the same
mark and colour to apps with their own button. The icon button has an accessible
Faustus label, with no visible text. FastAPI inserts the launcher before response
compression regardless of middleware registration order. Multipart transport
matches complete MIME delimiter lines and preserves file bytes, even when an
upload contains boundary substrings or a filename named `context`. The Node relay
adds no arbitrary attachment-size cap; the normal upstream transport remains in use.

The same launcher remains available inside native `dialog.showModal()` editors,
including nested dialogs and containers with clipping or transforms. It moves the
existing panel into the active dialog using a manual popover; it keeps the same
conversation, draft and active turn. Closing an editor returns that panel to the
page. Escape typed inside the chat does not close the app's editor. Hosts can open
it through `window.dispatchEvent(new Event('hoard:copilot-open'))` without creating
another launcher. Faustus's component supports both state-preserving `moveBefore`
and synchronous append-based moves; only genuine removal detaches its local stream
observer, and remote work continues.
