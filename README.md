# Hoard Hub

Hoard Hub is the centre of the Hoard family of local apps: it gathers your things from every app, finds them, converts them, opens them and shows what waits for your decision. It includes Hoard Link (`hoard_link`), the library the apps carry to talk to each other and use local AI models.

[Español](README.es.md)

![Hoard Hub](docs/hub.png)

## What it is

**Hoard Hub** runs on loopback and has a desktop window and a browser interface. It discovers apps by their `faustus-plugin.json`, opens and controls them, shares out the GPUs and offers search, a calendar, notices, mail, rules, backups and the Agora.

**Hoard Link** uses Python’s standard library and `httpx`. It resolves a server and model for a capability (`llm`, `vision`, `embeddings`, `tts`, `stt`, `image`, `video`, `music`), explains the choice and prefers models that are already loaded.

## What Hoard Hub does

**Home and what waits**
- Home shows the errands under way, what needs attention, where you left it and the apps, one press away.
- **Your pending decisions** gathers the changes proposed in every app: which thing and which app, what was there and what would be there, and why. Keep or discard them one by one or all together, change one before keeping it, undo what was decided and open the thing in its app. What would be created is shown whole first ([proposals](docs/commons/proposals.md)). Below, the questions, notices and pieces that wait for an answer ([what waits](docs/commons/waiting.md)).
- Inbox, Desk: the things of every app by project, by day or by what you are busy with; what each can become, now or tonight; what is out of date; and how they were on any earlier day, to bring one back without touching what is there ([the Desk](docs/facets/desk.md)).
- Since you left, at the end of Inbox, Summary: what arrived, what was done on its own and what is due, by matter, settled line by line ([coming back](docs/commons/coming-back.md)).
- Inbox, Changes: what agents have done in your things, by thing, by job or by agent, with the before and after. Undo one place, one change or everything since an hour, with a preview, do it again, and see any change in a window that compares it ([undo](docs/commons/undo.md)).
- What you keep and discard teaches the agents: concrete preferences, with their cases, that you can correct, pause or delete ([taste](docs/commons/taste.md)).
- Only what expires interrupts; the rest goes into two summaries a day, in Inbox, Summary, with rules you can edit ([summaries](docs/facets/summaries.md)).

**Find, convert and have it done**
- Find anything with some words, however they come out: dates, people, kinds and slips included. One index of words and of meaning; meaning needs a small model that runs on the processor ([find](docs/facets/find.md)). The Search page shows the things of your apps, also of a stopped one, and below them filters, facets and the central memory ([search](docs/facets/search.md)).
- Every app declares which materials it accepts and delivers, and the Hub works out how to go from one thing to another in one to three steps, starts what is needed, goes on after a cut and remembers the origin ([materials](docs/commons/materials.md)).
- Orders, Orders to the apps: a sentence becomes a plan of pieces that makes itself; “not like that: older”, or another view or height, makes again only what it touches ([orders](docs/commons/orders.md)).
- Automation, What can be done: write “I want to print the map of my novel” and see how, with your map already in place ([docs/commons/can.md](docs/commons/can.md)).
- One door for what arrives: drop, paste, share from the phone or say something, and the Hub proposes where it goes, with its details. One press takes it there and another brings it back. It is in Inbox, Capture, at `/capture` on the phone, and from any page with Ctrl+Alt+G, Ctrl K or by dropping something on it ([capture](docs/commons/capture.md)).
- Compare two things or two versions of one: texts, documents, tables, pictures, presentations, audio, video and 3D pieces ([compare](docs/commons/compare.md)).
- One world: a character, a place or an object of Writer is the same in every app, with its traits in each chapter, and the Hub says which portrait or voice has gone stale ([world](docs/commons/world.md)).
- Embed a table, a model or a passage of one app in a document of another, without copying it ([embeds](docs/commons/embeds.md)).

**Automate**
- Shortcuts: when something happens, at a time or with a button, do this with these things. Write one as a sentence or build it by touching its parts, and try it against the past ([shortcuts](docs/commons/shortcuts.md)). Rules and scheduled jobs are in the same list.
- Faustus's night turn leaves its questions and pieces among your pending decisions; there you also see what is left for tonight, take something out, start it now or let it rest ([night](docs/facets/night.md)).
- Errands across apps that go on after a crash without writing twice ([errands](docs/facets/flows.md)), and calls that stop by themselves when they cannot work ([stalled](docs/commons/stalled.md)).
- Modes (Everything, Writing, Workshop, Work and your own): which apps and models are ready and who may interrupt; also from Ctrl K ([modes](docs/facets/modes.md)).
- Texts and voices: points at what makes a text read as a machine's, rewrites it with the family's model and keeps the voice of whoever writes ([prose](docs/facets/prose.md)).

**See and tell**
- System, What is going on: which app is working now, who has the model, how the machines are, who asks what of whom and what was happening at any hour ([live map](docs/facets/live-map.md)).
- Screens: what each monitor shows in each mode ([screens](docs/facets/screens.md)).
- Inbox, Agenda: the dates of every app in a list, by hours, a week, a month or as what is left to do. Drag one to another hour or day, write one as a sentence, find free time or bring a calendar in; moving a deadline changes it in its app, a phone can subscribe to it with a code ([calendar](docs/facets/agenda.md)).
- The yearbook: a year, a month or a project told with your things, on screen and in PDF, from the calendar ([yearbook](docs/YEARBOOK.md)).
- Mini apps Faustus makes from a sentence, in their own window ([mini apps](docs/facets/miniapps.md)), and one list to listen to ([listen](docs/facets/listen.md)).

**In every app**
- Space takes a look at what is selected, Ctrl K does something with it and the tray at the edge carries things from one app to another ([gestures](docs/commons/gestures.md)). Hold Ctrl K to talk ([talk](docs/commons/talk.md)).
- F8 points at something wrong and keeps what is needed to repeat it and mend it ([faults](docs/commons/faults.md)).
- “Back to…” returns the window, the page and the row something was opened from. `hoard://` addresses open the exact place of each thing ([open by URI](docs/facets/open-uri.md)).
- One theme, dark and light, in Spanish and English, with the same motion ([motion](docs/commons/motion.md)), and what was last read also without a connection ([offline](docs/commons/offline.md)).

**Outside its window**
- On Windows, `Ctrl+Alt+J` opens the palette over any program with what is chosen there, `Ctrl+Alt+G` captures, the tray comes out when something is dragged to the edge and the icon by the clock shows what waits ([outside its windows](docs/facets/outside.md)). The key and the edge are chosen in Help and settings.
- An extension for Chrome and Brave takes the same gestures to any web page, with highlights that are found again. Banks, mail and private windows are left out ([extension](docs/browser-extension.md)).
- An add-on puts the tray inside Blender, brings pieces at their real size and returns them as a new version or a proposal ([Blender](docs/facets/blender.md)).
- On the phone the Hub opens without a connection with what was seen last, and what you decide leaves when it is back ([offline](docs/commons/offline.md)). **Open to the phone** gives the Hub and the PC's apps an address in your Tailscale. **Travel mode** takes the Hub and the apps you choose to a Spark so the PC can be switched off, and brings them back ([travel](docs/travel.md)).

**The apps**
- Open, start, stop and restart apps, profiles that start several things at once, and the apps you had running back at startup. A stop of yours is respected.
- The host loads an app when it is used and takes it out of memory after a while without use ([hosting](docs/commons/hosting.md)). A watchdog brings the Hub back if it falls.
- System, Earlier version: a photo of every app before a big update, to go back to it with its data and undo that later ([yesterday](docs/facets/yesterday.md)).
- Deduplicated backups with verification and restore ([backups](docs/BACKUPS.md)), the state of the repositories and link checks ([links](docs/link-check.md)).
- Mail, chats, purchases, spheres with their accounts and quiet hours, and the shared services of the apps ([the family](docs/FAMILY.md)).
- The detail of starts, stops, permissions, moves and relays is in [operation](docs/OPERATIONS.md).

**The model and the Sparks**
- The model's queue: whoever waits for an answer goes first, and background work is paused and goes on without losing a word. It shows who has the model, who waits, what each app spends and what was asked and not attended ([queue](docs/commons/model-queue.md)).
- Memory per GPU, queued leases and browser lanes per domain ([GPU work](docs/gpu-work.md)).
- Faustus, Hermes and Prometheus can live on the PC or on a DGX Spark, with a one-click change ([placement](docs/placement.md)).
- Home shows each Spark: on or off, temperature, GPU, memory and what it carries. If the Spark of Faustus goes off and another one goes on with it, the Hub says which and opens it there ([the Sparks](docs/facets/sparks.md)).
- **Workshop**, in the menu: what each Spark is doing, the orders for agents and the jobs under way. It turns the Sparks into machines for agents and heavy jobs, closes them one by one and gives them back to the model, always saying before what stops and how long it takes ([workshop](docs/facets/workshop.md)).

**Agora**
- The space of the coding agents and the person: tasks, threads, debates with evidence, decisions, reviews tied to what was delivered, direct messages and a page per agent. A router chooses who answers when nobody is named.
- Production orders split into jobs, with pieces that have a revision and provenance, checks, defects and gates where only the person decides.
- A native console (also at `/agora/`) launches work sessions of each provider. Reference: [Agora](docs/AGORA.md), [orders](docs/ORDERS.md), [integration](docs/INTEGRATION.md).

Limits: no music generation through probing and no websocket progress for ComfyUI, and `tts` needs Faustus, Boltagon or a configured command. The extension and the add-on are installed by hand the first time. An app that declares no materials does not show among your things in Search.

## What Hoard Link does

- Resolves a model server per capability in a fixed order: explicit configuration (`backend.json`, `HOARD_*` variables), Faustus's model registry (local or private-network entries only) and loopback probes of llama.cpp, Ollama, OpenAI-compatible servers and ComfyUI. If nothing resolves it returns `unavailable` with the reasons.
- Calls the server it found through `chat` (text and vision), `embed`, `tts` or `ComfyClient`. Chat separates the reasoning from the answer and adapts `effort` (`off`, `low`, `medium`, `high`, `max`) to the server's controls.
- Uses only resident models by default (`only_resident`), checks that a model has the requested capability and orders candidates by measured routes (`~/.hoard/routes.json`).
- Coordinates GPU memory (`lease`) and browser use (`lane`) with the Hub, with a local mode when the Hub is not there.
- Carries what the apps share, in Python and Node: materials, proposals, undo, gestures, theme, notices, mail, calendar, books, comparison and the Faustus panel ([common pieces](docs/COMMONS.md)).

Explicit configuration is trusted: a stale address shows up as a `BackendError` on the first call.

## Run it

Hoard Link requires Python 3.11 or newer and `httpx`. Use the `[hub]` extra for Hub process control, workbook checks, icon thumbnails and the pictures of embedded pieces, charts and pages, `[desktop]` for the optional native window, or `[dev]` for test dependencies. The optional Hoard Window shell uses Node and dependencies from `shell/`.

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
python -m hoard_link.hub --no-window          # no window open: on Windows its icon, its key and the edge tray work
python -m hoard_link.hub --profile NAME       # start a profile defined in hub.json
python -m hoard_link.hub --install-autostart  # start headless at Windows login
```

On Windows, double-click `Hoard Hub.cmd`. The default configuration file is `data/hub.json` (`roots`, `browser`, `window_engine`, `faustus_dir`, `profiles`, `launch_overrides`, `lease_headroom_mb`, `language`, `repos` and more). `HOARD_HUB_ROOTS`, `HOARD_HUB_BROWSER` and `HOARD_HUB_WINDOW_ENGINE` override the corresponding settings. `--browser` opens a tab. Closing the Hub window leaves the Hub in the notification area; right-click its icon and choose **Cerrar Hoard Hub** to stop it. Without the Hoard Window shell, closing the browser window stops the server. Use `--stay` or `exit_with_window: false` to keep it serving. Apps started by the Hub keep running independently.

Use `--uninstall-autostart` to remove login startup, `--autostart-status` to check it, and `--install-autostart --window` to start with a window. An [isolated Hub](docs/ISOLATION.md) uses its own `--port` and `--data-dir` (`HOARD_HUB_PORT` and `HOARD_HUB_DATA_DIR`) and runs headless. See the [Hub reference](docs/HUB.md) for other options. `GET /api/health` identifies the running service, `GET /api/config` shows its configuration, and `GET /api/apps` and `GET /api/apps/<id>/status` report app state.

Using Hoard Link in an app: copy the whole `hoard_link/` directory into the app (never edit the copy), and use

```python
import os

from hoard_link import Link, LinkConfig
link = Link(LinkConfig.load(path_to_backend_json, env=os.environ, app="argus"))
text = await link.chat([{"role": "user", "content": "..."}], task="code", effort="low")
```

Set a URL or command in `backend.json`, or a URL in `HOARD_<CAP>_URL`, to choose an explicit backend. `HOARD_<CAP>_MODEL` selects a configured model or supplies a discovery preference on its own. `HOARD_<CAP>_EFFORT` sets default reasoning effort. `HOARD_FAUSTUS_URL` and `HOARD_FAUSTUS_TOKEN` configure access to Faustus. `HOARD_COMFY_URL` sets the graph server, `HOARD_ROUTES_FILE` selects the measured-routes file, and `HOARD_ROUTES=0` or `HOARD_GPU_LEASE=0` disables the corresponding feature. See the [family reference](docs/FAMILY.md).

## Connection with Faustus

- Hoard Link tries `127.0.0.1:7000` and `:7001` by default, reads Faustus’s model registry and talks to the servers it resolves. If Faustus requires sign-in, set a token with `chat` scope in `faustus.token` of `backend.json` or in `HOARD_FAUSTUS_TOKEN`.
- The repository ships a `faustus-plugin.json`, so Faustus adopts the Hub like any other app. The Hub's window carries the Faustus panel.
- An agent with an errand starts with one sentence: `hub_tool_find {q}` says which tool does something, in Spanish or English, in every app, also in the stopped ones. `hub_app_tools` lists, searches or explains the tools of an app, `hub_call_app` starts it when needed and says what a badly made call expected, and `hub_call_many` makes several calls in one. See [the toolbox](docs/facets/toolbox.md) and [agent calls](docs/commons/agent-calls.md).
- Tools are reached with MCP (`python -m hoard_link.hub.mcp` for stdio), or over HTTP with `GET /api/agent/tools` and `POST /api/agent/call` and the Hub's bearer token (`data/mcp-token`). `HOARD_HUB_URL` sets the target, `HOARD_HUB_TOKEN_FILE` the token file and `HOARD_HUB_AUTOSTART=0` stops a call from starting a local Hub. `hub.cmd` and the HTTP examples are in the [agent command reference](docs/worker-cli.md), and `scripts/agora.py` is the command line of the Agora.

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
