# Hoard Hub reference

## Server controls

In Applications, «…» has **Restart Hub** and **Stop Hub**; both ask first. A stopped Hub is gone from the phone too and only starts
from the PC. Only the headless server offers these controls.
The Hub session or its own bearer token can read `GET /api/hub-lifecycle` and post
`{"action":"restart"}` or `{"action":"stop"}` there. Busy servers refuse the request.
An acknowledgement means the request was accepted. Check for a new `generation`
after a restart, or inspect `last_error` if new work prevented shutdown.
Restart keeps the port, data directory and app roots. Normal startup settings still apply.

The local stdio MCP tool `hub_lifecycle` accepts the same actions. Its `status` action never
launches the server. Use `start` with local autostart enabled or open the Hub manually after
a stop. The watchdog respects a voluntary stop until the next boot or explicit launch.
An unreachable server cannot accept HTTP calls.

The overview lives in the [README](../README.md#what-hoard-hub-does)
([español](../README.es.md#qué-hace-hoard-hub)). This page
is the reference for the parts that need more than a paragraph.

## Project-first navigation

The [Hub navigation guide](hub-navigation.md) describes the project directory, scoped Agora links, grouped shared tools and full-page task/conversation flow. The native Faustus Agora remains the main project workspace. Existing CLI, HTTP and MCP interfaces continue to use the same spaces and data.

**Your pending decisions** is a section of its own, with one count for everything that waits: the proposed changes of every app, the other questions, and the deliveries of the projects. Each gate opens in **Orders**, where the keep-or-cancel controls, the order composer, plans, pieces and decisions live. See [ORDERS.md](ORDERS.md).
Every order carries a [production dossier](order-dossier.md) with its audience, constraints, material receipts and any native source context.

## Command line

Agents can call app tools, check app state and plan production chains with
[`hub.cmd`](worker-cli.md). The guide covers the named HTTP tool routes,
`GET /api/apps/<id>/status` and the **Local programs** registry under
**System → Capabilities**.

```
python -m hoard_link.hub [--port N] [--roots "A;B"] [--data-dir DIR]
                         [--no-window | --browser | --native] [--stay] [--profile NAME] [-v]
python -m hoard_link.hub --install-autostart [--profile NAME] [--no-window | --window] [--port/--data-dir/--roots]
python -m hoard_link.hub --uninstall-autostart
python -m hoard_link.hub --autostart-status
python -m hoard_link.hub --install-watchdog [--port/--data-dir/--roots]
python -m hoard_link.hub --uninstall-watchdog
python -m hoard_link.hub --watchdog-status
```

* `--profile NAME` starts that profile once the hub listens (in the
  background: the window opens right away). When a hub is already running,
  the new launch asks it to start the profile, opens a window on it and
  exits.
* `--install-autostart` (Windows) writes
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Hoard Hub.cmd`:

  ```bat
  @echo off
  rem hoard-hub autostart (python -m hoard_link.hub --uninstall-autostart removes it)
  cd /d "<this repository>"
  start "" "<venv>\Scripts\pythonw.exe" -m hoard_link.hub --no-window --profile video
  ```

  `pythonw` is taken from next to the interpreter that ran the command
  (falls back to that interpreter). Without a window is the default (`--no-window`):
  only what works outside it starts too, next to the clock ([outside](facets/outside.md)).
  `--window` launches `--stay` instead, which opens the hub's window at
  login and keeps serving after it is closed. Under `pythonw` the hub logs
  to `data/logs/hub.log`, rotated by size (10 MB x 5 backups); the HTTP
  clients log from WARNING up (no line per outgoing request). An oversized
  log found at start is moved aside as `hub.log.1` and compacted in the
  background (the per-request lines dropped, the newest 20 MB kept). An
  app's `data/logs/<app>.log` rolls (10 MB x 2 backups) just before the Hub
  starts it again (`hoard_link/hub/hub_logging.py`). Exit code 0 on success, 1 when nothing was
  installed.
* `--uninstall-autostart` removes that file, only if it carries the
  `rem hoard-hub autostart` marker. `--autostart-status` prints whether it
  is installed, headless or with a window, the profile, and the command.
* Linux/macOS: the three commands only print a message (install exits 1
  and prints the command line to put in a systemd user unit or a launchd
  agent). Nothing is written.

### When the Hub itself falls

`--install-watchdog` (Windows; also `hub_watchdog` and `POST /api/hub-watchdog` with `action`) creates the scheduled
task `Hoard Hub Watchdog`, or replaces it when it is there. At logon and every 2 minutes it runs `pythonw -m
hoard_link.hub.watchdog`, which has no console: it asks `GET /api/health`, and when nothing listens on the port it
starts the Hub headless and waits for it. A Hub that holds its port without answering is left alone, and a start that
has not been seen to work is given 2 minutes before another try. Closing the Hub's own window (`exit_with_window`)
counts as the person's decision until the next logon or manual start. The last look and the last starts are in
`data/watchdog.json`; each start adds a line to `data/logs/watchdog.log`. Elsewhere use a systemd user unit with
`Restart=always`.

### Disks

The Hub looks at the fixed drives every 10 minutes (`hub_disks`, `GET /api/disks`). A drive is `low` under 25 GB or
10 % of its size, whichever is smaller, and `critical` under 6 GB or 3 %. Each step down is notified once
(`hub.disk.low`), and the drive shows among what needs attention on the home page while it lasts.

### Calls that keep failing

Three failed calls in a row to an app that is not there, from any caller and to any tool, hold the calls to it. Each
one that arrives checks whether the app's port answers and otherwise gets `code: app_away` without being sent. The
app's start event, or its port answering, lifts it. The same call (caller, app, tool and arguments, moments and request
ids aside) that fails three times with the same error is held for 1, 5, 15, 30, 60 and 120 minutes, one real attempt in
between; success lifts it. The Hub's page (`ui`) and agents using `hub_call_app` are never held for their own errors. A
held rule step is recorded as `skipped`. Events: `hub.calls.stopped` and `hub.calls.resumed` (with `avoided`); the calls
not sent leave no event. `GET /api/stalled-calls`, `POST /api/stalled-calls/retry {id | app}`.

### Recovery during an application identity change

Before stopping an app or the Hub, save the original launch settings,
repository revisions, running states and the Hub configuration files that
the migration can change. Record files that were absent. Prepare and verify
the original-ID manual-stop state for a rollback boot, including the apps
being taken down for maintenance. Have the original restart command
available at this point.

If a partial stop leaves the original Hub running, use that Hub to restore
the affected apps. An explicit start also clears the manual stop recorded
by a stop request that returned an error. Boot the original Hub only when
its process is down. Confirm the identity of a replacement process before
stopping it, and verify the rollback inputs before changing the running
services or restoring a repository.

Load the PowerShell recovery functions before beginning the inventory.
The first rollback check can then tell whether maintenance started, even
if inventory failed before writing a snapshot. Run
`scripts/verify_migration_runbook.ps1 -Path <runbook.md>` to parse the
document and verify that its functions are all available in block 0.

When an installation has already advanced part of the stack, record the
actual checkout revisions, launch overrides and active Python package
versions before stopping services. Rebuild the active environment at its
new absolute path. Keep any earlier environment backups and existing
application caches intact. Restore the recorded revisions, environment and
overrides on rollback. Check readiness with the PID of the actual launch
and allow bounded warm-up for resident services.

## App windows

Use `hoard_link.proc` for background commands that need the common UTF-8, process-tree and timeout behavior. Use `hoard_link._process` when a caller needs the standard `subprocess` arguments and streams. Both apply `CREATE_NO_WINDOW` on Windows, including when the installed Hub runs under `pythonw`. Opening a browser or folder on request uses the system's normal application.

A process launch hint may declare `opens_window: true` when a source launcher
opens the app's native window itself.

Apps started by the Hub receive its active URL in `HOARD_HUB_URL`. Launch
environments omit `HOARD_HUB_TOKEN_FILE` and `HOARD_HUB_TOKEN`. Apps authenticate
with their own family credentials. Writer also receives `HOARD_HUB_DATA_DIR`
and the same URL in `WRITER_HUB_URL` for its publishing bridge.

`POST /api/apps/<id>/open` (`hub_open_app`, the **Open window** button)
opens the app's UI as a desktop window through one of two routes, picked by
`window_engine` in `data/hub.json` (`HOARD_HUB_WINDOW_ENGINE`):

| `window_engine` | Route |
|---|---|
| `auto` (default) | the Hoard Window shell when `shell/node_modules/electron` exists, else Chromium |
| `shell` | Hoard Window (falls back to Chromium when it is not installed) |
| `chromium` | an Edge/Chrome/Brave `--app` window |

Both carry `--user-data-dir=<data>/profiles/<id>`, which is how
`list_windows` finds them again (processes named msedge/chrome/chromium/
brave/electron with that flag; children are folded into their root) and
how **Close windows** closes them. The result of an open says which route
ran: `{"mode": "app-window", "engine": "shell" | "chromium", "pid": …}`;
`/api/apps` (`hub.window_engine`) and `/api/config` (`window_engine_used`) report the route as resolved now.

The shell writes `hoard-window.json` (bounds, maximised, zoom) and
`hoard-window.log` (start, page loads, failed loads, crashed child
processes) into the app's profile folder. It turns off Chromium's native
occlusion tracking: a window launched by a background process is not given
the foreground, and with occlusion tracking on it was treated as hidden and
never painted (a blank window with only the caption buttons).

The window of the Hub opens before the Hub answers, starts it and says so. Closed, it
goes on next to the clock. It also draws the palette that works in any program, the tray
at the edge of the screen and the list of what waits: [outside](facets/outside.md).

An older Hub window can still read conversations and show pending decisions.
The notice above the page title scrolls with the page. Close that window and
reopen the Hub to restore writes.

## Profiles

`POST /api/profiles/<name>/patch` and MCP `hub_profile_patch` update only the
membership flags supplied by the caller. For example,
`{"apps":{"writer":true},"desktop":{"writer":false}}` adds Writer without
opening its window. Omitted app flags, command definitions, other profiles and
extra profile fields remain intact. The editor sends changed flags rather than
a stale copy of the whole profile. Profile writes read the current configuration
under a process/file lock and replace the JSON file atomically, including when
two Hub processes share a data folder.

The Hub display name can be edited in **Help and settings**. The top-level
`person` settings in `data/hub.json` hold the installation's stable person id and
display name. See [the Ágora identity contract](AGORA.md#the-persons-identity).

`data/hub.json` → `profiles`: `{ "<name>": { "apps": [...], "commands": [...], "desktop": [...] } }`.

| Key | Meaning |
|---|---|
| `apps` | app ids (as `hub_list_apps` lists them) to start |
| `desktop` | app ids to open as desktop windows (started first when needed) |
| `commands` | external processes: `name`, `cmd` (a command line or a list of arguments), `cwd`, `health` (URL; any answer below 500 means running), `env` (extra environment) |

Starting a profile starts its apps and commands in parallel without
waiting for each, then opens the `desktop` apps (which waits for each of
them to be ready). Stopping it stops the commands the hub started and
every app of the profile (an app shared with another profile is stopped
too: a profile is a shortcut, not an owner). A profile's state is
`running` (every member up), `partial`, `stopped` or `empty`; an id that
matches no app is reported as `unknown` and makes a start fail without
stopping the rest.

Commands: the hub records the pid and creation time of what it started in
`data/commands.json`, so a restarted hub still reports and can stop them;
a command that answers its `health` URL but was started elsewhere is shown
as running and never stopped. Output: `data/logs/cmd-<profile>--<name>.log`.

No profile ships in the default configuration. Two examples to adapt
(paths and ports are placeholders):

```json
{
  "profiles": {
    "writing": {
      "apps": ["borges", "funes"],
      "desktop": ["hypatia"]
    },
    "video": {
      "apps": ["daguerre", "funes"],
      "commands": [
        {
          "name": "comfy gpu1",
          "cmd": "D:/ComfyUI/venv/Scripts/python.exe main.py --listen 127.0.0.1 --port 8189",
          "cwd": "D:/ComfyUI",
          "env": {"CUDA_VISIBLE_DEVICES": "1"},
          "health": "http://127.0.0.1:8189/system_stats"
        },
        {
          "name": "comfy gpu2",
          "cmd": "D:/ComfyUI/venv/Scripts/python.exe main.py --listen 127.0.0.1 --port 8190",
          "cwd": "D:/ComfyUI",
          "env": {"CUDA_VISIBLE_DEVICES": "2"},
          "health": "http://127.0.0.1:8190/system_stats"
        }
      ],
      "desktop": ["daguerre"]
    }
  }
}
```

HTTP: `GET /api/profiles` (every profile with each member's state),
`GET /api/profiles/<name>`, `POST /api/profiles/<name>/start`,
`POST /api/profiles/<name>/stop`. `POST /api/profiles/export` returns a
portable JSON package; `/api/profiles/import/preview` resolves app-ID
dependencies and machine-specific command fields; `/api/profiles/import` saves
the reviewed configuration and never starts it. Agent tools include
`hub_profile_export`, `hub_profile_import_preview` and `hub_profile_import`,
as well as `hub_profile_list` (read-only), `hub_profile_start {name}` and
`hub_profile_stop {name}`. See [PROFILE-PORTABILITY.md](PROFILE-PORTABILITY.md)
for the format, redaction and import options.

## GPU memory leases

One queue for every program on the machine that wants VRAM. The library
side is `hoard_link.lease()` (see the README); this is the hub side.

### Accounting

For every GPU `nvidia-smi` reports, with the inventory cached for 2 s:

```
reserved   = sum of vram_mb of the granted leases on that GPU
base       = memory used on that GPU the last time it had no lease
used_eff   = max(used, base + reserved)
available  = total - used_eff - lease_headroom_mb
```

`max` is what lets the arbiter count a reservation *before* its model is
loaded (then `base + reserved` is the larger term) without counting it a
second time once it is loaded (then `used` already contains it). Memory a
program without a lease takes later (a llama-server, a manual Ollama load)
shows up in `used` and is respected too. The cost is that memory freed by
a lease-less program while leases are held on that GPU is only seen once
the GPU has no lease again (the estimate errs on the safe side).

### Scheduling

* Order: `priority` (higher first), then arrival.
* A `gpu` index pins the request to that GPU; a list (`[2, 3]` or `"2,3"`)
  means "any of these" and places it on the listed GPU with the most room;
  `"any"` (or omitted) places it on the eligible GPU with the most room.
  Every index is validated against the inventory, and the lease shows what
  was requested (`gpu_request`).
* `lease.protected_gpus` in `data/hub.json` (a list of GPU indices, empty
  by default) keeps GPUs out of every `"any"` request: only a request that
  names them, as an index or in a list, gets them. `"any"` with every GPU
  protected is refused (HTTP 400). `GET /api/lease` and `hub_lease_status`
  show `protected_gpus`, and each GPU carries `protected`.
* A queued request that does not fit **blocks the GPUs it could use** for
  every request behind it. A request pinned to another GPU still goes
  ahead; a stream of small loads cannot starve a large render.
* A request larger than the biggest eligible GPU (minus the headroom; for a
  list, the biggest GPU in the list) is refused at once (HTTP 400): it
  could never be granted.
* With no inventory (no NVIDIA GPU or no `nvidia-smi`) every request is
  granted with `gpu: null` and a note, so callers never wait on a machine
  with nothing to arbitrate.

### Lifetimes

| What | Default | Ends when |
|---|---|---|
| granted lease | `ttl_s` = 1800 s | released, not renewed within `ttl_s`, or its `pid` is gone |
| queued request | 90 s keep-alive | released, not polled for 90 s, or its `pid` is gone |

Polling means any of `POST /api/lease/request {lease_id, wait}`,
`POST /api/lease/renew`, `GET /api/lease/<id>`. The pid check uses psutil
and the process creation time, so a recycled pid does not keep a dead
app's lease alive. Reaping happens on every call (there is no background
thread); the last reaps are listed in `GET /api/lease` under `reaped`.

Leases and the per-GPU `base` are written to `data/leases.json` after
every change and read back on start; anything expired or orphaned while
the hub was down is reaped on load.

### HTTP

No bearer token (like the UI routes: loopback only, cross-site browser
calls refused).

| Route | Body | Answer |
|---|---|---|
| `POST /api/lease/request` | `owner, purpose, vram_mb, gpu (index \| [indices] \| "2,3" \| "any"), priority, ttl_s, wait, wait_s, pid` | `lease_id, state (granted\|queued), gpu, expires_at, position, lease` |
| `POST /api/lease/request` | `lease_id, wait, wait_s` | the same, for a request already queued (keeps its place) |
| `POST /api/lease/renew` | `lease_id, ttl_s` | the same; 404 when unknown or expired |
| `POST /api/lease/release` | `lease_id` | `released: true\|false` (idempotent) |
| `GET /api/lease` | — | `gpus[] (total, used, free, reserved, base_used, available, protected, leases)`, `leases[]`, `queue[]`, `inventory`, `headroom_mb`, `protected_gpus`, `reaped[]` |
| `GET /api/lease/<id>` | — | one lease; 404 when unknown or expired |

`wait: true` long-polls up to 25 s (`wait_s` shortens it) and returns the
current state; clients loop with `{lease_id, wait: true}`. The Python
client's first request never waits, so it always learns its `lease_id`
and can withdraw on timeout or cancellation.

### Agent tools

`hub_dojo` calls the Dojo of the active installation on the PC or the Spark.
The bridge forwards the agent identity from the normal Hub tool connection
(`HOARD_AGENT_ID` for the terminal or stdio client) and uses the Hub's service
credential. Use `list` for exams and models, `launch` for an attempt, `mark`
for a review, `round_import` for sourced history and `undo` with the returned
token. The arguments follow the corresponding `dojo_<operation>` schemas.
Use `compare` with `exam_id` and two `attempt_ids` from that revision to read
checks, marks and the answer diff. Use `exam_key` with `exam_id` to read the
teacher's answer key and deliberately missing input when recorded.

Clients that allow only read-only tools can call `hub_dojo_read`. It accepts
`list`, `attempt`, `compare`, `exam_key` and `summary`. `summary` returns
`{"exams": N}` for the active installation, with no model lookup. Other
operations are rejected with `code: "dojo_read_only"`.

Los clientes con permiso de solo lectura pueden llamar a `hub_dojo_read`.
Admite `list`, `attempt`, `compare`, `exam_key` y `summary`. La operación
`summary` devuelve `{"exams": N}` para la instalación activa sin consultar
modelos. Las demás operaciones devuelven `code: "dojo_read_only"`.

Station grade proposals can be submitted through the bridge. Applying one
is done from Studio.

`hub_lease_status` (read-only), `hub_lease_request`, `hub_lease_release`,
in the same catalogue as the other hub tools (`/api/agent/*` and the stdio
MCP bridge).

### Configuration

`lease_headroom_mb` in `data/hub.json` (default 256): memory kept free on
every GPU when granting.

## Browser lanes

The lease arbiter keeps two apps from loading into the same VRAM; the **lane arbiter** (`hoard_link/hub/browser_lanes.py`)
keeps two apps from driving a browser against the same site, or from sharing one browser profile, at the same moment.
Tantalus' headless and visible reads, Faustus' browser tools and any other app that opens a browser take a lane first
(`from hoard_link import lane`, see the README).

* **Key.** The registrable root domain of the URL or host (`shop.example.co.uk` → `example.co.uk`; internationalised
  names are normalised to punycode; hosting and private suffixes such as `myshopify.com`, `uk.com` or `eu.org` keep the
  customer label). IPs (bare `::1` included), `localhost` and single labels are used as they are, **with their port**
  (`localhost:3000` and `localhost:8080` are two lanes; default ports are dropped). The suffix
  list is a small built-in table in `hoard_link/browser_lane.py`: no new dependency. An optional `profile` (a browser
  profile folder, compared case-folded and without a trailing separator) is a second key; a request for both takes both
  keys or neither.
* **Wait.** `acquire` waits up to `wait_s` (capped at 30 s per call; the client asks again for longer waits and keeps
  its place with the `ticket` the hub gave it) and then answers `busy` with `held_by`, `since`, `purpose` and
  `expires_in_s`. Waiters are served in arrival order and never overtake an earlier waiter for the same key; a waiter
  between two polls keeps its place for a short grace period (20 s). The ticket is issued by the hub and bound to the
  owner, holder and keys of the request: one made up by a client is ignored.
* **Lifetime.** A lane lasts `ttl_s` (default 300 s, 1 s to 6 h) and is kept by `renew`. A holder whose `pid` is gone loses
  it at once (psutil); otherwise it ends at the ttl. Only the holder can renew or release a lane;
  `force` is the hub window's override and exists nowhere else. Granted lanes are written to `data/browser-lanes.json`, so a restarted hub still
  knows who holds what.

* **Who may.** `acquire`, `renew` and `release` need a family token (an app's own, or the hub's). The lease belongs to
  the **owner of the token**: an app's `holder` is its app id whatever it sends, the hub's own token (Faustus, agents)
  keeps the holder it declares, and only the same owner and holder can renew or release. The hub page (same-origin, no
  token) can only release, and always forced. `force` from anyone else is a 403. `GET /api/lane` shows lease ids only
  to authenticated callers. Clients look the token up in `token_file`, the family descriptor, `HOARD_TOKEN_FILE` or
  `HOARD_HUB_TOKEN_FILE` and, if the hub answers 401/403, carry on without a lane (like with no hub). A release that
  fails is retried (3 tries); the renewer treats 401/403/404 as a lost lane and stops.
* **MCP.** `hub_lane_acquire` holds for the owner `mcp`, with the lease capped at 10 minutes (renew it with
  `hub_lane_renew`); a pid-less lease can no longer outlive its caller for hours. `hub_lane_release` cannot force.

| Route | Body | Answer |
|---|---|---|
| `POST /api/lane/acquire` | `domain` (or `url`), `holder`, `purpose`, `ttl_s`, `wait_s`, `profile`, `pid`, `ticket` | `granted: true, lease_id, expires_at, lane` or `granted: false, busy: true, held_by, since, purpose, expires_in_s, waiting, ticket`; 400 without a domain or profile; 401 without a token |
| `POST /api/lane/renew` | `lease_id`, `holder`, `ttl_s` | the lane; 404 when unknown or expired, 403 for another holder |
| `POST /api/lane/release` | `lease_id`, `holder` (`force` from the hub page only) | `released: true\|false` (idempotent); 403 for another owner |
| `GET /api/lane` | — | `lanes[] (domain, profile, holder, purpose, since, expires_in_s, held_for_s, lease_id)`, `waiting[]`, `reaped[]` |

Tools: `hub_lane_status` (read-only), `hub_lane_acquire`, `hub_lane_renew`, `hub_lane_release`. Events: `hub.lane.acquired`,
`hub.lane.released`, `hub.lane.expired`. The hub window lists the active lanes (and who waits) in its **Browser lanes**
panel, with a Release button per lane.

## Models for every app

`POST /api/link/chat` and `GET /api/link/status` serve the hub's own Hoard
Link (chat and vision, plus the availability of `llm`, `vision`, `embed` and
`tts`) to every family app, so Node apps and standard-library-only apps get
the same model resolution, GPU lease and reasoning effort as the Python apps
that vendor `hoard_link.Link`. The request, the answers and the status codes
are the contract in [FAMILY.md](FAMILY.md#10-models-for-every-app); this is
the hub side.

| Setting | Where | Default |
|---|---|---|
| `link_chat_concurrency` | `data/hub.json`, or `HOARD_HUB_LINK_CHAT_CONCURRENCY` | 2 (1 to 16, read at start) |
| model resolution | `data/backend.json` (same schema as an app's) and `HOARD_*` variables | only resident models |

* **Auth.** Any family bearer token the bus accepts (an app's own, or the
  hub's), or the hub's own page. The token is checked before the body is
  read; a refused request closes the connection. Bodies up to 12 MB (images).
* **Queue.** At most `link_chat_concurrency` calls reach a model at once; the
  others wait in arrival order and their `timeout_s` (default 300, at most
  1800) counts the wait. `GET /api/link/status` shows `chat.active` and
  `chat.queued`.
* **Link per app.** The hub keeps one Link per calling app, so a GPU lease
  (see above) taken to load a model is owned by that app. The calls run on a
  private event loop thread and are cancelled when `timeout_s` runs out.
* **Events.** `hub.link.chat {app, capability, ok, ms, model, error?}` for
  every call; never the messages or the answer.
* **Tools.** `hub_link_status` (read-only) and `hub_link_chat` (for trying it
  from an assistant: `prompt` or `messages`, `capability`, `images`, `json`,
  `effort`, `max_tokens`, `temperature`, `timeout_s`; not read-only, not
  destructive). The stdio MCP bridge waits up to `timeout_s` + 15 s for it
  instead of its usual 90 s.
* **Credentials rejected.** When a model server answers `401`/`403` to the
  model catalogue check (`GET <server>/v1/models`), the Link stops asking it
  for 30 s, doubling up to 10 min, and answers the refusal itself meanwhile;
  any other answer ends the pause. Each episode is logged once
  ("credentials rejected by ...") and listed in `hub_link_status` /
  `GET /api/link/status` as `credentials_rejected: [{url, status, failures,
  first_at, last_at, retry_in_s, suppressed, state}]`
  (`hoard_link/hub/link_backoff.py`).
* **Without a model.** `503 no_model` with the reasons; nothing is invented.
  Put the servers' addresses or models in `data/backend.json` (for example
  `{"capabilities": {"llm": {"url": "http://127.0.0.1:8081/v1/chat/completions", "model": "..."}}}`)
  when the automatic search does not find them.

The Node client is `js/hoard-link.js` (`chat`, `linkStatus`), vendored by the
apps as `server/hoard-link.js`; the standard-library Python client is
`hoard_link.family.chat` / `link_status`.

## Repos

The **Repos** tab (and the `hub_repos*` tools) show the state of every git
repository of the family in one table: what was never pushed, what has
uncommitted work, which vendored copies drifted, which branches should not be
there. It exists because those things pile up quietly across thirty-odd
repositories, and the repositories are what gets looked at from outside.

**Repository monitoring is read-only.** Every scan command is run as
`git --no-optional-locks -c core.quotepath=off -C <repo> …` with
`GIT_OPTIONAL_LOCKS=0`, `GIT_TERMINAL_PROMPT=0`, `LC_ALL=C`, a 10 s timeout
and no console window on Windows, so a scan never takes `index.lock` (a
test watches the `.git` folder during scans) and never rewrites the index.
The one network call is `fetch` (`git fetch --quiet --prune`, 60 s), only
when asked for by name, and it only updates remote-tracking refs. Pushing is
text: the hub gives the command and you run it. The separate
[integration station](INTEGRATION.md) checks and merges approved deliveries.

### What is scanned

Every direct child folder with a `.git` of each root the hub scans
(`roots`, and the parent folder of every app it lists), plus the entries in
`repos.roots`, `repos.extra` and Faustus. Names with spaces and apostrophes
(`Phileas's Hoard`) work everywhere, including in routes
(`/api/repos/Phileas%27s%20Hoard`) and tools, which also accept a unique
fragment (`phileas`). `data/hub.json`:

```json
"repos": {
  "roots": [],                 // more folders whose children are repositories
  "extra": [],                 // repositories anywhere else
  "exclude": ["scratch"],      // folder names or absolute paths to leave out
  "faustus_dir": "C:/Faustus",   // default: the hub's faustus_dir
  "portfolio_dir": "…/portfolio-react",
  "stray_prefixes": ["claude/"],
  "default_branches": ["main", "master"],
  "ci": true,
  "expected_emails": ["luissalet@users.noreply.github.com"]
}
```

Per repository: current branch (or detached) and HEAD; remotes with
credentials stripped and the GitHub `owner/repo` (https, `ssh://` and the
`git@Alias:owner/repo.git` form); upstream and ahead/behind from local refs
(nothing is fetched); `unpushed` = commits on HEAD that are in no remote ref
(`rev-list --count HEAD --not --remotes`, also without an upstream);
`never_pushed` when no remote branch exists at all; staged / modified /
untracked counts and the first 50 paths; stashes; an unfinished rebase,
merge, cherry-pick or revert; an `index.lock` older than 10 minutes; local
branches other than the default, flagged `stray` when the name starts with a
`stray_prefixes` entry or the branch is fully merged into the default; the
last 10 commits with a pushed flag; the authors of unpushed commits; whether
README.md, README.es.md, LICENSE, `.github/workflows/*.yml`,
`faustus-plugin.json` and `app-icon.png` exist; and tracked files that look
like secrets (`.env`, `.env.*` except `.env.example`/`.sample`/`.template`,
`*.pem`, `*.key`, `id_rsa*`, `mcp-token`, anything under the root `data/`
except `.gitkeep`).

### Drift

The checks reuse `hoard_link/hub/drift.py`, the same code
`scripts/sync_vendored.py` and `scripts/sync_theme.py` use to fix what is
reported, so the two cannot disagree:

* **vendored library**: every `hoard_link/` folder (with an `__init__.py` or
  a `VENDORED.txt`) up to five levels deep, plus `server/hoard-link.js`. The search skips directory symlinks,
  junctions, and folders such as `build`, `node_modules`, `venv`, and `dist`. On Windows, excluded folder names
  are matched case-insensitively. Repos lists files that changed, are missing, or have been removed upstream.
* **theme**: copies of `hoard-theme.css` that differ from
  `hoard_link/ui/hoard-theme.css`.
* **manifest**: `faustus-plugin.json` against
  `<faustus_dir>/plugins/<id>/plugin.json`, compared as JSON (key order and
  layout do not matter). States: `ok`, `differs` (with the keys),
  `missing_in_faustus`, `invalid`, `unchecked` (no Faustus folder),
  `n/a` (no manifest).

### CI and the portfolio

With `repos.ci` on, `gh` on the PATH and a GitHub remote, the latest run is
read with `gh run list -R owner/repo --limit 1 --json …` (15 s timeout,
cached 10 minutes per repository) and shown as passing / failing / running /
none. It is filled in after the snapshot is published, never in front of it.
Without `gh`, or without being logged in, the state is `unknown` and nothing
is reported. With `portfolio_dir`, the text files of its `src` are searched
once per scan for each repository's name or GitHub slug (case-insensitive);
`in_portfolio` is true/false, and `null` when no portfolio is configured.

### Issues

Each repository carries a list of issues with a `kind`, a severity and a
text in Spanish and English:

| severity | kinds |
|---|---|
| error | `in_progress` (rebase/merge/cherry-pick/revert), `stale_lock`, `ci_failing`, `tracked_secret` |
| warn | `unpushed`, `never_pushed`, `stray_branch`, `detached_head`, `vendored_drift`, `manifest_drift`, `scan_error` |
| info | `dirty`, `behind`, `theme_drift`, `manifest_missing`, `no_readme`, `no_readme_es`, `no_license`, `unexpected_author`, `not_in_portfolio` |

`unexpected_author` is a hint, not an error: an unpushed commit whose author
email is not in `expected_emails`.

### Snapshot and refresh

The last snapshot is kept in memory and in `data/repos.json` (the first paint
after a restart). Reading never waits for git: `GET /api/repos` returns the
cache with `age_s` and starts a background refresh when it is older than
5 minutes (or when there is none). One refresh runs at a time, repositories
are scanned in parallel (6 at once). Nothing is scanned when the hub starts;
the "Scan the git repositories" job template (`every: 30m`) keeps it fresh
without the page open.

### HTTP

| Route | Answer |
|---|---|
| `GET /api/repos` | summary + one compact row per repository, `age_s`, `refreshing`, `ci_pending` |
| `GET /api/repos/<name>` | the full record: issues, dirty paths, branches, commits, remotes, drift, CI |
| `GET /api/repos/<name>/push-command` | `{command}`, text only (`git -C "<path>" push`, or `push -u origin <branch>` when the branch has no upstream); 409 when there is no remote or HEAD is detached |
| `POST /api/repos/refresh` | `{wait: false}` by default (returns at once; poll `GET`); `{wait: true}` waits for the git phase |
| `POST /api/repos/<name>/fetch` | `git fetch --prune` there, then rescans that repository |
| `POST /api/repos/<name>/folder` | opens its folder in the file manager |

Same guard as every hub route (cross-site requests refused). Actions are
recorded as events (`hub.repos.fetch`, `hub.repos.push_command`).

### Tools

`hub_repos` (`filter`: all, issues, unpushed, dirty, drift, ci_failing; `text`),
`hub_repo` (`name`), `hub_repos_refresh`, `hub_repo_fetch` (`name`; marked
`openWorldHint`) and `hub_repo_push_command` (`name`). `hub_repos` waits for
the very first scan only.

### Events and the rule

After each full refresh the hub emits `hub.repos.scan`
`{repos, with_issues, unpushed_total, errors, scan_errors}` (`errors` counts
error-level issues). When a repository gains an error-level issue it did not
have in the previous snapshot it emits `hub.repos.issue`
`{repo, kind, severity, text, url}` (`text` in the hub's language, Spanish
unless `language` is `en`); the very first scan, with no previous snapshot,
emits none. The recommended rule *Repo problem → digest note*
(`rule-repo-issue-digest`) turns each of those into a `digest.item` event.

## Custom groups and Windows login

The Apps view's **Groups** row can create, edit, start and stop named selections
such as `Creative` or `On start`. Select registered apps and optionally open their
windows. The selections persist in `hub.json` as profiles; existing configured
commands are preserved when editing. Stop a group before deleting it so running
commands remain controllable.

**Start with Windows** selects one group for login. It writes the current user's
`Startup/Hoard Hub.cmd`, with this Hub's data folder, port and exact profile name.
Disable login startup before removing that group. An existing file not created
by the Hub is left untouched. No group or login startup is selected automatically.

The UI uses `POST /api/profiles/<name>/save` (`apps`, `desktop`, `create`),
`POST /api/profiles/<name>/remove`, and `GET/POST /api/autostart`. The latter POST
takes `{enabled: true, profile: name}` or `{enabled: false}`. Existing profile
start/stop routes perform group actions. Cross-site mutation requests are refused.

## Ports and service identity

The Hub never resolves a collision by stopping its occupant. A launch hint can
opt in to port adaptation with `app.launch_hint.port_argument: "--port"` (or
another explicitly supported long option). DiskHoard declares this option. Before
launching, the Hub avoids listeners, its own port and the preferred/current ports
of other registered apps, passes the selected port explicitly, and persists the
assignment in `app-ports.json`. Repeated starts and Hub rescans reuse it.

An app may declare `app.x-url-file` for its runtime URL sidecar. The Hub accepts
only a small file inside that app's data folder, a loopback HTTP URL and a live
health response matching the manifest's service identity. Redirects are refused.
DiskHoard's sidecar lets the Hub discover an instance already using another port.
Readiness also checks service identity; if a foreign process wins the final bind
race, cleanup targets only the child just launched, with its process creation time.

Apps without an explicit port option fail safely on a busy port. The allocator
coordinates Hub launches; programs started elsewhere still need to bind exclusively
and may race with the Hub. No unsupported command-line option is guessed.

## Facets (0.7)

Spheres, notifications, mail, chats, Today, references, search, work, purchases and agent sessions are *facets*: one module
each under `hoard_link/hub/`, with its own routes, `hub_*` tools and tab (loaded by `ui/facets.js` from
`GET /api/facets`). A facet that fails to load is logged and skipped; the rest of the hub runs.
Their settings live next to the others in the hub's data folder:

| File | Facet | Edited from |
|---|---|---|
| `spheres.json` | spheres | the sphere chip → "Configurar esferas…" |
| `notify.json`, `notify.db` | notifications | Notifications tab (channels, test buttons) |
| `notice-rules.json` | summaries | Inbox → Summary → What interrupts |
| `modes.json` | modes | the mode selector → Edit modes… |
| `screens.json` | screens | System → Screens |
| `mail.json`, `mail.db`, `mail/attachments/` | mail gateway | Mail tab (off by default; turn it on there) |
| `chats.json` | chat sources | Chats tab (add Slack / Microsoft 365, device-code login) |
| `today.json`, `digests/` | Today | Calendar → Take to the phone → File, port and old link; the digest is sent from Inbox → Summary |
| `agenda.db` | calendar | Calendar (appointments, calendars from outside, subscriptions, hours, how long things take) |
| `refs.db`, `purchases.db`, `work.json` | references, purchases, work | their tabs |
| `rules_meta.json` | recommended rules | removing a recommended rule records it as dismissed; `{"auto_install": false}` stops the automatic install (`HOARD_HUB_AUTO_RULES=0` too) |

`mail.db` holds mail text for `retention_days` (60): add `mail.db` to `backup.exclude` if mail should not be
copied by backups. The references for every route and tool are in [docs/facets/](facets/). The **Sesiones de agente** facet
([agent-sessions.md](facets/agent-sessions.md)) has no file of its own: it reads the write journals of the apps.

### Family data routes

| Route | Reference |
|---|---|
| `GET /api/open/recall`, `GET /api/open/describe` | [URI search and labels](facets/open-uri.md) |
| `POST /api/today/home/history/clear` | [Home history](facets/today.md) |
| `POST /api/app-restore/settings` | [Route permissions](facets/route-auth.md) |
| `GET /api/knowledge/status` | [Central memory status](facets/knowledge-status.md) |
| `GET /api/manifests`, `POST /api/manifests/reload` | [Manifest refresh](facets/manifests.md) |
| `GET /api/search`, `POST /api/search` | [Family search](facets/search.md) |

See [route permissions](facets/route-auth.md) for all these endpoints.

## Production stations

A Hoard records its production handoffs in `x-family.production.handoffs` in
`faustus-plugin.json`. Each handoff has one input type (`accepts`), one or more
output types (`produces`), a skill slug (`skill`), and a verification instruction
in `check.en` and `check.es`. Piece types are stable identifiers shared between
manifests. For example, a station that produces `editable-report` can feed one
that accepts `editable-report`.

- `hub_station_catalog` lists declared handoffs. Pass `from_type` and `to_type`
  for compatible chains, shortest first. Each step includes the Hoard, skill
  and verification instructions. An empty `chains` list means no declared route.
  The planner reads declarations and leaves execution and piece transfer to agents.
  Handoffs can declare bilingual input requirements. Orders trace those requirements back to upstream jobs and can
  pin a detail to a region, view, palette or measure of a registered revision. See [Destination requirements](order-destinations.md).
- `hub_piece_validate` measures supported pieces without inference. The catalogue
  links checks to declared input and output piece types. Checked visual reviews
  and Orders gates show technical verdicts, including defects and pending
  measurements. See [production piece checks](piece-checks.md).
- `hub_proxy_check` checks catalogue reachability for the installed Hoards through
  the same adapter as `GET /api/apps/<id>/tools`. It reports the HTTP status,
  tool count and any failure per Hoard. The check leaves stopped apps stopped
  and does not invoke their tools.
  For catalogue regression tests, compare the published tool names with the
  registry or shipped manifest. Compare sorted lists to catch duplicates as well
  as missing or unexpected entries. When a guide documents the catalogue, check
  its names or its generated count against the same source.
- `hub_modules` reads native module state. A Hoard declares its module groups in
  `x-family.module_controls` with native `list` and `set` tool names and an
  optional `name_field` (the default is `module`). A list tool returns a
  `modules` array. A switch tool takes `module`, `enabled` and, when supported,
  `automatic`. Set `automatic: false` on the **declaration** if the native
  switch has no such argument.
- `hub_module_set` changes one declared module using its native switch.
  Supply the app, module, desired state and a reason. Pass the group if a name
  appears twice. The response from a change includes an `undo` tool request that
  restores the previous state if the enabled flag still matches the change.
  The switch passes the current automatic setting to the native app. If the app
  resets that setting when it stops a module, the undo request restores it.
- A restart waits up to 15 s for what is left of the old server to let go of its port, then starts the new one. A
  child that dies late no longer leaves the app off.
- A restart of an app that declares `module_controls` (`hub_restart_app`, the Restart
  button, an automation or a watchdog) reads its modules first and, once the app
  answers again, switches on those that were on, with their automatic setting. Modules
  that were off stay off. The result carries `modules`: `before`, `after`, `restored`
  (each with an `undo` request), `failed` (the module and why, in `error` and
  `error_es`) and a `message` in Spanish and English. A restart that fails to read or
  restore a module still completes, and the screen shows the failure. An app that was
  not running, or whose automatic restart is held back by work in progress, reports no
  `modules`.

Websites published by Mercator's publication station come back with the Hub
through Mercator's keep-alive setting: see [website-publisher.md](website-publisher.md).

Stations look at what they produce with the eyes facet (`hub_eyes_look`): views of any image, video, model,
web page, document or playable scene, repeatable on the next revision; see [eyes.md](eyes.md).

## Family MCP relay

The relay checks admission during `initialize`. It first tries to make room
among registered sessions for the same app, bearer credential and declared
client name (`HOARD_MCP_RELAY_MAX_PER_CLIENT`, default 2). The app-wide pass
then tries to make room among all registered sessions for that app
(`HOARD_MCP_RELAY_MAX_PER_APP`, default 8). Both passes skip sessions with a
request in flight. They choose sessions with no open event stream first, then
sessions with only a stream open, using oldest activity first within each
group. If the app-wide pass cannot make enough room, it returns HTTP 503.
The relay starts the bridge and registers the session after the admission
checks.

For a local app, `initialize` tries to sample the checked-out Git revision
before starting the bridge. It waits up to 250 ms for the read when a reader
is available. The reference stays unknown if the relay cannot obtain it in
time. Subsequent local starts through the Hub update the reference
asynchronously. A changed or unknown revision can yield a
`notifications/tools/list_changed` event. The relay groups these notices in
two-second windows per session. A pending change can produce a follow-up when
the window ends or a write finishes. The client can then request the catalogue
again.

The expiry sweep closes sessions with no request in flight or open event
stream after 300 s of inactivity, or after 60 s if an event stream was
previously open (`HOARD_MCP_RELAY_IDLE_S`, `HOARD_MCP_RELAY_DETACHED_S`).
End of output from the bridge also initiates session cleanup. When closing
a session, the relay removes it from the registry and closes the bridge's
input. Once input is closed, cleanup waits up to 3 s for the bridge to exit
before running process-tree cleanup. This gives a remote bridge a chance to
exit on its own machine after receiving end of input.

## Shared copilot

The Hub serves the shared Faustus launcher at `/api/copilot/launcher.js`, its panel
at `/api/copilot/panel.js`, host metadata at `/api/copilot/info`, and the streaming
relay at `/api/copilot/proxy`. The transport is `hoard_link.copilot_stdlib.CopilotRelay`;
the existing `/api/link/copilot` family route remains available. Origin `app_id` is
`hoardhub`, and `data_space_id` is stable for the Hub's data folder. Backend credentials
remain in the backend. Before a destination has been published, the Hub's metadata
offers `/api/copilot/settings` as the settings URL. Navigating to it resolves the
destination and redirects to its settings page. Reading the metadata remains local.
`HOARD_HUB_COPILOT_TOOL_SERVER_ID` optionally identifies a
separately registered MCP instance; its default is `hoardhub`.

`window.hoardCopilot.context()` contributes the active app/profile, family tab, Agora
task/thread or rule/job editor, using IDs read from the Hub API. New forms have no
invented object ID. Pending fields live in the top-level `editor.forms`; environment
values and credentials are omitted. The active modal takes priority over background
forms; closing the sphere editor returns to the underlying work surface. Calendar
settings remain selectable outside the family panel. UI intent and pending fields
are captured before asynchronous API validation, while other open forms stay available.
`onTurnEnd()` refreshes the domain views while
keeping dirty profile fields and the Agora reply's text, caret and review revision.
JSON rule/job editors save only changed top-level fields for an existing object.
Mail settings, chat sources, notification channels, sphere editors and Today calendar
settings also supply their native pending fields and preserve their input nodes on
refresh. Passwords, tokens, environment values and credential fields are omitted.
These editors send only changed fields. Sphere JSON/list edits use
`POST /api/spheres {patches:[{id,...fields}],removed:[id]}` or MCP
`hub_spheres_patch`: the backend merges against the current list and validates the
whole batch before one write, preserving other spheres and nested fields.
Faustus owns the panel, sessions, history, model configuration and execution loop.

The adapter is tested through the Hub API, native stdio MCP and Chromium. The shared
launcher keeps the same panel interactive inside native modal editors, preserving
its session and draft when the editor opens or closes. Escape in the chat retains
the editor. This uses the common native-dialog lifecycle in HoardLink and Faustus;
the Hub has no separate launcher implementation.

## Instances

A copy of an app started on another data folder (a QA instance, a demo, a branch) writes its own `mcp-token`
there, and the hub only knew the token of the app's registered folder: every family call of the copy came back
`the hub refused this app's token`. List the copy and its token counts as that app: `POST /api/instances/add`
`{app, data_dir | token_file, label?}`, `POST /api/instances/remove` `{app?, data_dir? | token_file?}` (hub page or
hub token), `GET /api/instances` (any family caller; each row says whether its token file has a token and whether
the app is registered). Tools: `hub_instance_list`, `hub_instance_add`, `hub_instance_remove`. The list is kept in
`data/instance-tokens.json`; a rotated token is read again like the app's own.

The check sits in `Hub.token_owner`: the registered apps first, then the `instances` facet (`hoard_link/hub/instances.py`). A row whose app is no longer registered is listed but never matches.

## Node test data

Keep files created by a Node test under the launching Python test's temporary
folder. Pass paths under `tmp_path` to the child so pytest can clean up those
files even when the child fails. See [the shared server tests](../tests/commons/test_server_js.py).
