# Hoard Hub

The Applications page can restart or stop the headless server when idle. The local MCP tool
`hub_lifecycle` also provides `status`, `start`, `restart` and `stop`. See [server controls](docs/HUB.md#server-controls).

Hoard Hub is the desktop control centre for the Hoard family of local apps. It includes Hoard Link (`hoard_link`), a Python library that apps can vendor to find and call local AI models.

[Español](README.es.md)

![Hoard Hub](docs/hub.png)

## What it is

**Hoard Link** uses Python’s standard library and `httpx`. It resolves a server and model for a capability (`llm`, `vision`, `embeddings`, `tts`, `stt`, `image`, `video`, `music`), explains the choice and prefers models that are already loaded.

**Hoard Hub** runs on loopback and has a desktop window and a browser interface. It discovers apps from `faustus-plugin.json`, opens and controls them, coordinates GPU use and provides shared events, rules, jobs, backups, notifications, mail, agenda, search and Agora.

## What Hoard Link does

- Resolves a model server per capability in a fixed order: explicit configuration (`backend.json`, `HOARD_*` environment), the Faustus model registry (local and private-network entries only; cloud endpoints are ignored), then loopback probes for llama.cpp, Ollama, OpenAI-compatible servers and ComfyUI. If nothing resolves it returns `unavailable` with the reasons, fit for a Settings screen.
- Calls the server it found through `chat` (text and vision, with separate stream start, idle and total timeouts), `embed`, `tts` or `ComfyClient` for image and video graphs. Chat separates reasoning from the answer and maps `effort` (`off`, `low`, `medium`, `high`, `max`) to the backend’s supported controls.
- Uses only resident models by default (`only_resident`), checks that a model has the requested capability, and can wait for a busy llama-server (`wait_idle`) so background jobs yield to the foreground.
- Orders candidates by measured routes: a benchmarking app writes `~/.hoard/routes.json` with the best model per task, and `task="code"` picks accordingly. Routes only rank; they never load a model or override an explicit URL.
- Coordinates GPU memory (`lease(vram_mb=..., gpu=[2, 3])`) and browser use (`lane(url)`) through the Hub. Both have a local fallback when the Hub is unavailable.
- Provides an explicit backend launcher (`hoard_link.launch`) for ComfyUI, Ollama and custom commands.
- Serves live public data with a stale-while-failing cache (`hoard_link.livefeed`).
- Includes shared notification, mail, agenda, reference and web-fetch clients (`fam_*`), a related-items panel that can search all spheres and shows the scope of each match, the Faustus copilot installer (`install_spa`), the Spanish and English name map for Pokémon data, a differential parity test kit, a web fidelity scorer (normalised SSIM by checkpoint and scripted checks) and the shared theme.

Limits: no music generation through probing, no websocket progress for ComfyUI, `tts` needs Faustus or a configured command, and an explicit configuration is trusted as given (a stale address shows up as a `BackendError` on the first call).

## What Hoard Hub does

**Apps**
- App cards show the icon, name, purpose, port and state (running, starting, stopped, port busy), plus the process behind the port (pid, memory, uptime, children).
- The catalogue, command palette and other Hub views share a small cached icon. The original remains available at the same icon address without a `size` parameter.
- Actions include Open window, Browser, Start, Stop, Restart, Close windows, Folder, Log, and Start all / Stop all. The Hub checks the listener’s identity or its tracked launcher before stopping a process. It saves manual stops across restarts, with the keep-alive exception below. Who stopped an app matters: a stop from the Hub page (the person) holds until the person starts the app again and the app leaves the remembered set; any other stop (an agent's `hub_stop_app` / `hub_stop_all`, a script with the bearer token on `/api/apps/<id>/stop`, a rule, the stop half of a restart) keeps the app remembered, holds automatic starts for `HOARD_HUB_AGENT_STOP_HOLD_S` (30 min by default) and never outlives a Hub restart, so the app comes back by itself (`manual-stops.json` records `by: agent`; `hub.app.stopped` events carry `by`).
- Profiles: named sets of apps, external commands (a ComfyUI per GPU, a llama-server) and desktop windows started or stopped together, with JSON export and import.
- `launch_overrides` let a machine start an app differently from its manifest. Writer starts through its source checkout's desktop launcher.
- Autostart at Windows login without admin rights. Restore at startup: the Hub remembers the local apps you had running (`running-apps.json`; an app joins when it is started or seen answering and leaves only on an explicit stop, so a crash or a PC restart does not drop it). After a short settle it adopts the ones still up (a Hub-only restart) and starts the rest without a window: first the central memory, the family service owners and the apps another manifest `uses` or that declare `"service": true`, then the rest, three at a time, each with a health wait and one retry. Hosted apps bring back their host; apps on another machine, apps started only by hand, apps that open their own window and apps on `apps.never_restore` are skipped. `apps.restore_on_start` in `hub.json` (`on` by default, `off`) is the switch on the Applications page, which also shows the last restore and a Retry the failed ones button. `hub_restore_status` / `GET /api/app-restore` read the report (started, adopted, skipped, failed with the reason and times) and explain every app running now that is not remembered (`not_remembered: [{app, reason}]`, e.g. `manual_only` for `auto_start: false`, `hosted`, `not_seen_yet`); `hub_restore_apps` / `POST /api/app-restore` run it on demand (idempotent; `only_failed` retries the failures). The first start of this version adds every app answering at that moment to the remembered set. A manual stop persists until an explicit start. A login profile also respects manual stops on the profile and its eligible apps.
- Manifests stay fresh: an app's `faustus-plugin.json` edited while the Hub runs is noticed (cheap mtime/size check at most every 20 s, on restart from the Hub, and when Open by URI finds no pattern) and read again; a broken one never replaces the good reading. `hub_manifests` / `GET /api/manifests` show when each was read; `hub_reload_manifests` / `POST /api/manifests/reload` force it (docs/facets/manifests.md).
- An app hosted inside another whose module is switched off in the host is listed as `down` (`hosted_off: true`), not running, and Open by URI offers the host instead.
- Mopple supplies the shared embeddings for the family. The Hub also routes `embed_texts`, `embed_query` and `embed_status` sent to `borges` or `borges-embed` to Mopple without launching Writer. Library calls still go to Writer. Check the provider at `/api/services/status`.
- Data routes (`/api/open*`, `/api/search`, `/api/knowledge/status`, `/api/today/home*`, `/api/app-restore*`, `/api/manifests*`) answer only the Hub's page or a family token (docs/facets/route-auth.md).
- `hub.log` rotates by size and the HTTP clients no longer log every request; a model server that rejects the Hub's credentials is backed off (up to 10 min) and shown once as `credentials_rejected` in the Link status.
- The app host loads an app when it is opened or used and takes it out of memory after a while unused (10 minutes by default). The app keeps its port and its address, runs in a process of its own with the Hub's copy of the shared code, and comes back with the next request if it crashes. It applies to the apps whose manifest declares `x-family.hosted`; the tab App memory in System shows what each one uses and lets you load it, put it to sleep or keep it on its own process ([docs/commons/hosting.md](docs/commons/hosting.md)).
- Keep alive starts eligible apps on the list (`keep-alive.json` in the Hub data folder, with Darwin, Links, Talos, Kafka and the central memory, Mopple, by default), checks them every minute and backs off after failed starts. A manual stop holds, also across Hub restarts, until an explicit start. Apps marked `auto_start: false` are ineligible. Manage the list from an app’s menu, the command palette or `hub_keep_alive_set`. Set `HOARD_HUB_KEEP_ALIVE=0` to disable the watcher.
- The Hub itself comes back too: `python -m hoard_link.hub --install-watchdog` (or the tool `hub_watchdog`) sets a hidden Windows scheduled task that looks at the Hub at logon and every 2 minutes and starts it when nothing listens on its port. It opens no window, never stops anything, leaves a busy Hub alone and does not undo the person closing the Hub's window. `--watchdog-status` says what it saw last and `--uninstall-watchdog` removes it.
- Every fixed drive is checked every 10 minutes: one that is nearly full is notified once and shows in «Hoy» (`hub_disks`, `GET /api/disks`).
- Calls between apps that cannot work stop by themselves. After three failed calls to a closed app, the next ones are answered at once with `code: app_away` and resume the moment it starts. The same call failing with the same error waits longer each time. You are told once, and not at all about an app you closed. `hub_stalled_calls`, `hub_stalled_retry`, `GET /api/stalled-calls` (docs/commons/stalled.md).
- «Hoy», the front of the Home page: what needs attention (disks that are nearly full, central memory warnings, apps the restore could not bring back, keep-alive apps that are down), what the central memory recorded in the last 24 hours or 7 days by app (the memory's own counts; each item new or changed, how long ago, opening at its exact place or, without one, on the memory's own page), the freshness of the memory's refresh sources and the last write of each app, where you left off (items and apps opened from the Hub, kept in a small record that can be cleared or turned off), the apps running / stopped / on another machine, and the family activity of the last 24 h (what happened to your things first; tool calls, fetches and progress ticks counted apart in one line). Each card fails alone and keeps its last good answer for a day: when its source is slow or down the card still shows it, with a «Sin actualizar · dato de hace 12 minutos» line and the reason (the block keeps `state: "unavailable"` and carries `stale`, `updated_at`, `age_s` and the old answer under `last`). The memory panel's report is read in the background so no card waits for every app (not even just after the Hub starts); `GET /api/today/home`, `hub_today_home`. See `docs/facets/today.md`.
- The night turn: at night Faustus finishes up to three things left half done, apart from the person's data, and in the morning they are here to keep, discard or carry on; any thing of any app can be marked for tonight, and once a day it suggests joining two things (a recording and Friday's presentation). `GET /api/night`, `hub_night`, `hub_night_queue`, `hub_night_decide`: [docs/facets/night.md](docs/facets/night.md).
- The way back («volver al punto de partida»): opening a result from Search writes the row into the address with the query and the filters (`#hub/search?q=…&sel=<uri>`) and tells the Hub where it came from; coming back (the Hub window, a reload, «Seguir donde lo dejaste» in Hoy with its «Volver a la búsqueda» link) runs the same search and marks and focuses that row. `GET /api/today/return?uri=` and `hub_return_point {uri?}` give the Hub address that restores it, for apps and agents.
- Resumable errands across apps: `hub_flow_begin {flow_id, steps: [{id, app, tool, needs?, arguments}]}` runs the steps in order through the Hub, each with a fixed `request_id` (`<flow_id>.<step>`), a later step taking an earlier result with `{"$result": "<step>"}`; the state of every step is on disk (`data/flows.json`), so `hub_flow_resume` goes on after an app was down, a lost answer or a Hub restart, asking the receiver `family_delivery_get` before sending a step again and stopping at `needs_confirm` (never writing twice on a guess) when the receiver cannot say. `hub_flow_get` shows the steps, the next one and the way back to where it started. In Today, Cross-app errands shows progress, opens results and lets you check deliveries and resume. Confirm uncertain resends one step at a time. Back to origin restores the search and selection when saved with the errand.
- A status bar on every page with Faustus (running, port, open, start, stop), the number of running Hoards and one meter per GPU.

**The page**
- Mail, chats, run history, purchases, web and the central memory panel load when first visited. They stay available from navigation, the command palette and direct links.
- The sidebar groups work under Your space, Tools and Environment. Projects open a project overview and its Agora. Home and Your pending decisions show production gates across spaces, with previews and links to the order.
- Command palette (Ctrl+K / ⌘K, or the header's search field): go to any page, tab, app or project, search the central memory while typing (passages with their document, app, how long ago and the matched words marked; Enter opens the exact place in the owning app, or its home when the app has no deep link, and then Shift+Enter opens the memory's own page of the item), or search all content; in quick-actions mode (`>`) open, start, stop, restart or keep alive an app, start or stop everything, start or stop Faustus, open the central memory panel, and switch theme or language. Anything that stops something asks first. Tab jumps between groups; recent commands last for the browser session; full screen on a phone.
- Search tab: the family's search engine over the central memory and every app's own search. Searches while typing; documents or passages; match any word, all, exact phrase, inside a word or word start; relevance or newest first; origin-app and type chips with the memory's exact counts, several apps and types at once; the active sphere as scope; «load more» pages; what was searched and dropped; a warning when an app's imports are behind. Each result says how long ago it is from, marks the words it matched, opens at its exact place (or the app's home, starting a stopped app after asking; then it also offers the memory's own page of the item), copies its `hoard://` URI or searches related items. The search lives in the address (`#hub/search?q=…`), so it can be linked and undone with Back. Only `http(s)` and `hoard://` addresses are ever opened, at most four app searches run at a time, and on a phone the filters fold away so the first result shows under the search box. `hub_search` takes the same options (match, order, offset, filters, facets) and answers `total`, `has_more`, `terms`, `freshness` and where each hit opens: [docs/facets/search.md](docs/facets/search.md).
- One world: a character, a place or an object of Writer is the same in every app. Its traits change with the story, and each portrait, voice, figure or sprite remembers which ones it showed and of which chapter. The Hub says what has been left behind and why («the scar comes later»), makes it again beside the old one and lets the person keep one (`GET /api/world`). Tools: `hub_world`, `hub_world_redo`, `hub_world_decide`. Contract: `docs/commons/world.md`.
- Proposals: an agent works on an app's real data without touching it. What it changes is kept apart, as differences, until each change is kept or discarded in its place. The Hub joins the proposals of every app, also of stopped ones (`GET /api/proposals`, `/api/proposals/count`), and decides them, starting the app when needed. Tools: `hub_proposals`, `hub_proposal_get`, `hub_proposal_decide` and `hub_proposal_undo`; `hub_call_app` takes `mode: "propose"`, and an app without proposals refuses that write instead of applying it. Contract: `docs/commons/proposals.md`.
- Open by URI: an app declares in `x-family.open` how its `hoard://<app>/<type>/<id>` URIs map to its own pages; `GET /api/open?uri=&locator=` and the read-only tool `hub_open_uri` return the address and whether it is exact, `POST /api/open` opens it in the app's window (starting the app only when asked). Without an exact place, and with the central memory running, the answer also offers the memory's own page of the item (`memory_page`; `POST /api/open {target: "memory"}` opens it). `GET /api/open/describe?uri=` and `hub_describe_uri` say what a URI names (its title and app). The Hub's own pages turn the `hoard://` addresses written in the Agora, notifications, chats, mail and notes into links that open the item (family links: the script every app serves, also served here), and the shared launcher does the same in the assistant's panel of every app that serves it. Contract, examples and the patterns each app declares: [docs/facets/open-uri.md](docs/facets/open-uri.md). Faustus's own addresses (`hoard://faustus/note|example/...`) resolve the same way, here or on the Spark. The Hub's own spaces own their addresses too: `hoard://agora/decision/thread-<id>` (and `hoard://agora/thread/<id>`) opens that thread of the Ágora, and what has no page of its own (an agents' note `hoard://agents/...`, a production decision) opens the central memory's page of the item. A copied link to a memory item without an app is looked up in every scope, so it opens the same page as from a result. `hub_handoff_actions` lists the receivers (`x-family.handoffs`) that accept a selection of addresses (`{"uris": ["hoard://links/link/1"]}` or `{"selection": [...]}`). «Related» (`<hoard-related>`) opens through the Hub as well: it asks before starting a stopped app and lets the Hub open the window (`POST /api/family/related/open`). Tool calls and catalogues reach an app that runs on a Spark at its published address there.
- Preview a result in Search or the command palette to read its excerpt, location and dates without opening its app. Use Space on a focused Search result or Alt+Space on a memory result selected in the palette.
- Copy an item or passage link from its preview to cite it in another Hoard. Press C on a focused Search result to copy the same address. Home remembers each passage opened through the Hub and can reopen it at the same place.
- Open a saved search with its filters from Home under Pick up where you left off, or from the command palette. Saved searches are available with opening history turned off.
- Pin a family item or passage from its preview. Home and the command palette reopen it at the saved location. Unpin it from Home. Pins remain when opening history is cleared or disabled.
- Paste a `hoard://` address into the command palette to open it directly, including any passage locator. When the result offers a page in the central memory, the palette also gives access to it.
- If an exact destination is ready, open it in a separate browser tab from the preview or press Ctrl+Enter (⌘Enter) on a focused Search result. The original search stays open.
- “Send to…”: from a Search result, its preview, a pinned item or something opened lately on Home, choose the application that takes it. It lists the ones that declare in `x-family.handoffs` that they accept that kind of item, checked against their live catalogue; a stopped one can be started right there. The form comes from what the tool asks for, already filled in with what is known of the item (address, passage, revision, title and excerpt), and the shared project is optional. Every delivery is an errand: if the answer is lost it goes on without writing twice. Tools: `hub_handoff_actions`, `hub_handoff_form` and `hub_handoff_projects`.
- Cross-app errands has its own tab under Automation (`#hub/flows`) with every errand: steps, result, resume, back to origin and remove from the list (`hub_flow_discard`). Home shows the unfinished ones.
- Link Search results: choose one item in Related, find the other and use Link here. Both items show the same family link.
- Browse an item's recorded connections from its preview or from a pinned row on Home. Open either endpoint or publish the existing connection to the central memory from the same panel.
- In Related, paste a family address under Link by address to connect two items. The graph links the items themselves, and the connection appears from either end.
- Dark theme by default. Switch to light theme or between Spanish and English. The browser remembers both choices. On first use it selects Spanish for a Spanish browser locale and English otherwise.

**Hoard Window and shared theme**
- By default (`window_engine=auto`), the Hub prefers Hoard Window (`shell/`). Set `window_engine=chromium` to open web apps directly in a Chromium app window. The Hub falls back from the shell to Chromium and opens a browser tab if no Chromium browser is available. Managed desktop windows use per-app profiles. A native launcher can open its own window at startup.
- `hoard-theme.css` is the look of every app: surfaces, ink, one accent for what is on, a tone per app for its mark, and the `.h-*` components, dark and light, with its fonts packaged. `scripts/sync_theme.py` copies it to the apps.
- Three gestures, the same in every app. Space takes a large look at what is selected (a document, a table, a recording with its waveform, a model that turns) and the arrows go on to the next. Ctrl K does something with it: turn it into something else, the app's own actions, ask Faustus with it in front, have it done tonight, go to another app or find anything in the family. The tray at the bottom edge carries things, texts, links and files from one app to another: the Hub keeps it, so it is the same in every window. Things are also dragged from one app and dropped on another (`docs/commons/gestures.md`; `hub_tray`, `hub_tray_add`, `hub_tray_remove`, `hub_tray_undo`).

**GPU and browsers**
- A GPU panel with per-GPU used, reserved and available memory, granted and queued leases, protected GPUs and a Release button.
- A Browser lanes panel with one lane per site domain and per browser profile.

**Run on: this PC or a Spark**
- Faustus, Hermes and Prometheus can move to a DGX Spark and back, with incremental data copy, settings rewrite, health checks, a refusal to start them on the PC while they live on the Spark, and a one-click switch in the header. Remote state is polled in the background, and a reverse SSH tunnel keeps the Hub reachable from Faustus.
- Code updates on the Spark are staged before replacing the running installation’s code. Placement checks every data copy and compares SQLite databases and journals by content. If the Hub cannot confirm that the Spark has stopped, it leaves the PC apps stopped. If the data is already back on the PC and an app fails to start, selecting **PC** again retries the local starts.
- The selected node is stored in `placement.json` in the Hub data directory. For an installation that relied on the old implicit default and has no saved node, put its node in `placement-default.json` before starting the upgraded Hub. Use a JSON object with `name` (display name), `ssh` (SSH alias) and optionally `host` (network address). On startup, the Hub copies this node into `placement.json` only when a saved node is missing. With neither a saved node nor an installation default, choose an available node explicitly.
- The Hub exposes manifest-declared stdio MCP as Streamable HTTP at `/api/mcp/apps/<id>/mcp` using the Hub bearer token. An MCP session starts a bridge on the app’s current machine. Launch the app separately if it needs to be running. Discover relays with `GET /api/mcp/apps`, or read one app with `GET /api/mcp/apps/<id>?check=1` for optional health. `hub_mcp_apps` offers the same discovery. `POST /api/mcp/resolve` matches a legacy connector’s command and arguments to a manifest.
  After a local start through the Hub, a change or an unknown local Git revision can produce a `notifications/tools/list_changed` notice on the session’s event stream. Clients can list tools again after the notice. The relay description and `hub_mcp_apps` report the last known short SHA in `version` (or `null`) and `tools_generation`. This comparison uses committed local revisions.
  An unused session can close after 300 s with no request or open event stream, or after 60 s once a previously open stream disconnects (`HOARD_MCP_RELAY_IDLE_S` and `HOARD_MCP_RELAY_DETACHED_S`). If a session is gone, initialise a new one after HTTP 404. See the [MCP relay reference](docs/HUB.md#family-mcp-relay) for admission, catalogues and bridge cleanup.
- The shared Python and Node clients (`hoard_link/where.py`, `js/hoard-commons/placement.js`) read `GET /api/placement` and briefly cache the result. For Faustus, the Spark address follows any configured addresses. The copilot relays use this lookup, as do `LinkConfig.faustus_candidates()` and `faustus_origin()`.

**Family layer**
- Event bus, calls between apps, rules (when an event matches, run an action), scheduled jobs, deduplicated backups of app data with verify and restore, and a family audit.
- Passive family link checks with status and failure history, plus catalogue and proxy health checks for registered apps. See the [link checker](docs/link-check.md).
- Only what expires interrupts: a restock, a delivery or pick-up today, a deadline, a flight check-in, an outage of something you are using. Everything else waits for a summary in the morning and another in the evening, one line per thing with its last state, without what expired or is already settled. Each line opens its place and is settled there (done, put off, set aside, silence its type). The rules are sentences you can edit, reorder and test against the last week, and they adapt to what you open or set aside. Every notice stays archived and searchable ([summaries](docs/facets/summaries.md)).
- Modes gather what the front page shows, which apps are ready or asleep, the model servers on the GPUs, the sphere and who may interrupt: Everything, Write, Workshop, Work and your own. They are entered from the header, Ctrl K, MCP, a schedule or an app that opens, and leaving undoes only what the mode did ([modes](docs/facets/modes.md)).
- Shared services cover spheres with separate accounts, quiet hours and routing, notifications (Windows, ntfy, Telegram, mail), one mail gateway for the family, Slack and Microsoft 365 chats, Today (agenda, morning and evening digests and calendar subscription), record references, cross-app search, long jobs, purchases, web fetching, brain rules, agent sessions with undo, local executors for remote Faustus, Spanish and English names and parity testing.
- Repos shows unpushed commits, dirty trees, stray branches, vendored drift, missing README or LICENSE, CI failures and tracked secrets. Scans are read-only. You can explicitly fetch a repository’s remote refs or copy its push command.
- Apps can use the Hub’s model resolution, reasoning settings and GPU leases over HTTP with `POST /api/link/chat` for text or vision and `GET /api/link/status` for current backends.
- Instances: a second copy of an app on another data folder can speak as the app.
- The fleet report reconciles declared apps, jobs, rules and watchers into Today, Waiting for you, Blocked and Paused. System shows shared-service providers, local program availability and compiled interface status. The [knowledge scanner](docs/KNOWLEDGE.md) inventories declared local knowledge stores.
- The production station catalogue plans chains from manifest-declared piece types, skills and checks. The editorial chain links the dossier, manuscript, continuity review and PDF or EPUB export. Agents can check app catalogues, validate pieces, and list or switch native modules with undo.

**Agora**
- The shared workspace of the coding agents and the person: heartbeats, tasks (open, claimed, in progress, review, approved, done) with all-or-nothing locks, threads, debates with evidence, decision log, reviews bound to submission revisions (with the diff of the delivery, comments on its lines sent to whoever delivered, and a guided review that orders the diff into chapters with the family's model), checkpoints, timelines and an inbox with long poll. The timeline index opens a submission, vote, checkpoint or decision without losing the current page or draft.
- Spaces read as chat servers with channels, mentions, reactions, files, members and ranks.
- A page for each agent (header, activity, instructions, memory, routines, use per day), direct messages to one agent, and proposals by which an agent suggests changes to its own instructions for the person to accept or discard.
- A router that picks which agents answer what the person writes without naming anyone (candidates scored by code, a small model of the family deciding, simple rules as fallback), with a pass to the next candidate and per-server settings.
- Under an agent's message, the tools it used for it (declared, or read from its observed session) and the routine that wrote it; the cards of tasks being worked on show how far their owner is in the turn.
- Threads started from a message or a stretch of messages (with a suggested title, follow, close and archive), pinned messages, and `[[Page]]` links from messages and tasks to the Faustus Brain with the backlinks of each page.
- A live view with one cursor per active agent, an observer of Codex, Cursor and Claude Code transcripts, and a native Tauri console (also at `/agora/`) that launches worker sessions of each provider, including Faustus workers, with receipts, continue and stop.
- The integration station shows recorded test failures by repository. With a recorded baseline, new failures in the declared focal tests keep a delivery open. See [the integration station](docs/INTEGRATION.md).
- Production orders: what the person asks for, split into jobs (Agora tasks with station, inputs, kinds to deliver and check); pieces with revision, content print and provenance (made from or only looked at); checks detail by detail; defects sent back to the job that caused them; and gates on the Orders page where only the person keeps or cancels, with the preview each kind needs. A visual comparison can link a difference to an open defect on the reference and disclose it in the piece's title. An order can first go through its whole chain in draft (each station declares its draft mode and how long it takes) in two to four variants; the person keeps one at an early gate and the full pass starts from its blocking, depth, normals and key frames. Each job receives a dossier with the request, audience, constraints, details to keep and material fingerprints. The dossier can carry context compiled by the source station. Reference: `docs/ORDERS.md`, `docs/DRAFT-PASS.md`.
  The current task owner or coordinator can close a prior worker's attempt after a handover, with a reason and a reversible receipt.
- Reference: `docs/AGORA.md`.

## Run it

Hoard Link requires Python 3.11 or newer and `httpx`. Use the `[hub]` extra for Hub process control, workbook checks and icon thumbnails, `[desktop]` for the optional native window, or `[dev]` for test dependencies. The optional Hoard Window shell uses Node and dependencies from `shell/`.

```powershell
git clone https://github.com/Luissalet/HoardLink.git
cd HoardLink
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python examples/status.py            # what each capability resolves to, and why
```

The Hub:

```powershell
python -m hoard_link.hub                      # server on 127.0.0.1:8810 plus desktop window
python -m hoard_link.hub --no-window          # server only
python -m hoard_link.hub --profile NAME       # start a profile defined in hub.json
python -m hoard_link.hub --install-autostart  # start headless at Windows login
```

On Windows, double-click `Hoard Hub.cmd`. The default configuration file is `data/hub.json` (`roots`, `browser`, `window_engine`, `faustus_dir`, `profiles`, `launch_overrides`, `lease_headroom_mb`, `language`, `repos` and more). `HOARD_HUB_ROOTS`, `HOARD_HUB_BROWSER` and `HOARD_HUB_WINDOW_ENGINE` override the corresponding settings. `--browser` opens a tab. Closing the Hub window leaves the Hub in the notification area; right-click its icon and choose **Cerrar Hoard Hub** to stop it. Without the Hoard Window shell, closing the browser window stops the server. Use `--stay` or `exit_with_window: false` to keep it serving. Apps started by the Hub keep running independently.

Use `--uninstall-autostart` to remove login startup, `--autostart-status` to check it, and `--install-autostart --window` to start with a window. An [isolated Hub](docs/ISOLATION.md) uses its own `--port` and `--data-dir` (`HOARD_HUB_PORT` and `HOARD_HUB_DATA_DIR`) and runs headless. See the [Hub reference](docs/HUB.md) for other options. `GET /api/health` identifies the running service, `GET /api/config` shows its configuration, and `GET /api/apps` and `GET /api/apps/<id>/status` report app state.

To skip automatic local health requests for selected apps, set `"directory_health_excluded_apps": ["example-app"]` in `data/hub.json`. The Hub reads the list on startup. It is empty by default. Use app IDs from the directory. The apps stay visible, and their API rows show `health_check_excluded: true` with no health check timestamp. Local health appears as unknown. Explicit app actions and the family link check have their own settings.

Using Hoard Link in an app: copy the whole `hoard_link/` directory into the app (never edit the copy), and use

```python
import os

from hoard_link import Link, LinkConfig
link = Link(LinkConfig.load(path_to_backend_json, env=os.environ, app="argus"))
text = await link.chat([{"role": "user", "content": "..."}], task="code", effort="low")
```

Set a URL or command in `backend.json`, or a URL in `HOARD_<CAP>_URL`, to choose an explicit backend. `HOARD_<CAP>_MODEL` selects a configured model or supplies a discovery preference on its own. `HOARD_<CAP>_EFFORT` sets default reasoning effort. `HOARD_FAUSTUS_URL` and `HOARD_FAUSTUS_TOKEN` configure access to Faustus. `HOARD_COMFY_URL` sets the graph server, `HOARD_ROUTES_FILE` selects the measured-routes file, and `HOARD_ROUTES=0` or `HOARD_GPU_LEASE=0` disables the corresponding feature. See the [family reference](docs/FAMILY.md).

## Connection with Faustus

- Hoard Link tries `127.0.0.1:7000` and `:7001` by default, reads Faustus’s model registry and talks to the resolved servers. When Faustus requires authentication, configure a token scoped to `chat` under `faustus.token` in `backend.json` or in `HOARD_FAUSTUS_TOKEN`.
- The repository ships a `faustus-plugin.json`, so Faustus adopts the Hub like any other app. Its `skills` block names the procedures of the family skill library that fit the Hub. `hub_skills_library` with a query also lists, under `bank`, what the family's skill bank holds from other sources for the same words while that app is running.
- Discover Hub tools with MCP `tools/list` or authenticated `GET /api/agent/tools`. Invoke them with `POST /api/agent/call` or `POST /api/agent/tools/<name>`, and read a single schema with `GET /api/agent/tools/<name>`. An app tool named with its app's prefix (`darwin_find`, `coase_status`) can be called the same way: the Hub sends it to that app as `hub_call_app` would (pass `reason` in the arguments for writes). Tools without their app's prefix (`family_delivery_get`) still need `hub_call_app` with the app named. Use the Hub bearer token (`data/mcp-token` by default). For stdio, run `python -m hoard_link.hub.mcp`. Listing tools needs no running Hub. Calls can start a local headless Hub on demand unless `HOARD_HUB_AUTOSTART=0`. `HOARD_HUB_URL` sets the bridge’s target and `HOARD_HUB_TOKEN_FILE` points to the token file. See the [agent command reference](docs/worker-cli.md) for `hub.cmd` and HTTP examples, including app tool discovery at `GET /api/apps/<id>/tools` and invocation at `POST /api/apps/<id>/call`.
- MCP examples include app control and profiles (`hub_list_apps`, `hub_start_app`, `hub_stop_all`, `hub_profile_*`, `hub_keep_alive_status`, `hub_keep_alive_set`, `hub_app_host`, `hub_app_host_set`, `hub_watchdog`, `hub_disks`, `hub_stalled_calls`, `hub_stalled_retry`, `hub_restore_status`, `hub_restore_apps`), GPU and lanes (`hub_lease_*`, `hub_lane_*`), instances and family operations (`hub_instance_*`, `hub_events`, `hub_rule_*`, `hub_job_*`, `hub_backup_*`, `hub_family_audit`, `hub_app_tools`, `hub_call_app`), repos (`hub_repos`, `hub_repo_*`), models and placement (`hub_link_status`, `hub_link_chat`, `hub_placement_*`), discovery (`hub_fleet_status`, `hub_capability_find`, `hub_services_status`, `hub_programs`, `hub_link_check`, `hub_knowledge_scan`, `hub_knowledge_status`, `hub_today_home`, `hub_open_uri`, `hub_describe_uri`, `hub_compiled_ui_status`, `hub_mcp_apps`), mail (`hub_mail_accounts`, `hub_mail_compose`), production (`hub_station_catalog`, `hub_station_drafts`, `hub_proxy_check`, `hub_modules`, `hub_module_set`, `hub_piece_validate`) and Agora (`hub_agora_*`). `scripts/agora.py` is the Agora command-line client; its `remember`, `recall` and `forget` let any agent keep durable notes in the central memory (Mopple) by scope (see `docs/AGORA.md`).
- The Hub's own window carries Faustus's shared copilot panel.

## Layout

| Path | Contents |
|---|---|
| `hoard_link/` | The library: resolution, chat, embeddings, TTS, ComfyUI, leases, lanes, launch, livefeed, `fam_*` clients |
| `hoard_link/hub/` | The Hub server, facets, placement, Agora and the web UI |
| `apps/agora/` | The native Agora console (Tauri) |
| `shell/` | Hoard Window, the shared Electron shell |
| `js/` | Node counterparts (`hoard-link.js`, `hoard-commons`) |
| `docs/` | Reference: HUB, FAMILY, AGORA, facets, commons |
| `scripts/` | Theme and vendor sync, palettes, cohesion audit, `agora.py` |
| `examples/` | `status.py` |
| `tests/` | The pytest suite |
| `data/` | Hub configuration, tokens, logs, Agora database, backups (not tracked) |

## Tests

```powershell
pytest -q
```

The suite uses mock transports and local HTTP servers. It needs no GPU, external network or downloaded model. Some tests use optional Python packages, Node or a headless browser. See [Node test data](docs/HUB.md#node-test-data) for where to place test files.

## Licence

MIT, see [LICENSE](LICENSE).
