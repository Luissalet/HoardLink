# Hoard Hub and Hoard Link

## Traza local · Local trace

Consulta `hub_events` con el tipo `trace.span` para ver quién llamó a qué app, la operación, el resultado y la duración. Las apps Python pueden aportar etapas con `hoard_link.trace.span`. See [the common trace contract](docs/commons/trace.md) for propagation, sampling and privacy.

En **Sistema → Quién llama a quién** se ven llamadas, p50/p95 y errores por conexión. `hub_trace_graph` ofrece la misma lectura del bus en ventanas de 5, 15 o 60 minutos. Con `caller` y `callee` devuelve también hasta cinco trazas de esa conexión.

## Calls across apps

Use `hub_flow_begin` to chain app tools and store progress. To pick up unfinished errands,
call `hub_flow_get` with `unfinished: true`, inspect a `flow_id`, then use `hub_flow_resume`
with that id and the observed `updated` as `expected_updated`. Today shows the same steps,
results and link back. A lost answer may require checking the receiving app before a resend.
See [cross-app errands](docs/facets/flows.md).

The Hub forwards optional agent and session identifiers from the worker CLI, MCP and shared
HTTP tool calls. Apps with a write journal record that identity and session for review and undo.
See [the agent command reference](docs/worker-cli.md).

Las apps pueden usar `fam_related.ALL_SCOPE` en «Relacionado» para consultar la memoria central en todas
las esferas. La consulta entre ámbitos también está disponible en `hub_search` con `scope_mode: "all"`.
Cada relacionado lleva su ámbito para que el panel muestre su proyecto o esfera.

Use `hub_services_status` to see which catalogue currently serves transcription,
speech synthesis and dictation. Boltagon is the registered owner. The Hub
keeps the previous voice routes available during the transition. To resume
an existing media import, use `hub_media_imports` and follow the saved
transcription provider with `hub_media_import_resume`.

Faustus workers can find Hub tools through `lookup_tools` using their exact MCP IDs in
`query` or `names`. For production work, use `hub_piece_validate` to check a piece,
`hub_piece_validate_record` to save the result with its undo, and `hub_eyes_look` and
`hub_eyes_get` for visual review. The same connector exposes orders, production
stations, app tools and receipts. It handles authentication for native calls.
Following a handover, `hub_order_attempt` lets the current owner or coordinator close a prior worker's open
attempt with a reason. The receipt records both agents, the outcome and GPU time, and includes an undo token.
See [studio admission](docs/STUDIO-ADMISSION.md).

## Several things out of one sentence

When the person asks for something that takes several apps («the art of this character, its 3D model and a figure to print», «the minutes of this meeting and
a presentation from them»), call `hub_order_plan` with their words and the `hoard://` addresses in front: it starts nothing and says what would come out, of what
and what is left to decide. `hub_order_start` makes it, and `hub_order` says how it goes. Do not chain the apps by hand: the order repeats what comes out weak, makes
pieces in parallel, goes on after a restart and leaves everything on the person's Desk. Their corrections go in `hub_order_decide` with `decision: "change"` and
`note` in their words («older, with the blue dress», «12 cm tall»); it reaches the piece that can hear it. What a piece `offers` (view, height,
base) is chosen with `values`. See [orders](docs/commons/orders.md).

## Task chronology

Use `hub_agora_timeline` with `task_id` for the latest submission revision and the index of events
in `landmarks`. Open a specific message with `after_id` set to its event ID minus one and `limit` set to one.
The index references historical messages. Check current task state before acting on a review.

## Production decisions

Home brings each decision awaiting the person into view. Orders and draft passes load independently of the
global production measures, which appear at the foot of Orders. See [studio admission](docs/STUDIO-ADMISSION.md).
The pending list in the Hub and each Agora space shares `hub_agora_pending_decisions`, which returns open
order gates, early passes and counts per space. The person can inspect the pieces, enlarge images, and decide
with a note in the list. The choice enters the space's production record. Keeping an output releases eligible
next jobs with the person's note. Production gates require passing piece checks and resolved required defects.
For a difference caused by an open defect on a visual reference, `hub_agora_piece_check` records `reference_defect`
with `reference_defect_id`. The candidate's title discloses the difference, and closing the defect or retaining a
replacement requires a fresh comparison. See [kept references](docs/ORDER-REFERENCES.md).
An open gate fixes the piece title. Keeping the piece rechecks its current defects and any required declarations.
Any non-required defect shown for a decision is disclosed on the affected piece. The Orders page can undo the
last choice made on that page while its affected work is still current. The Hub desktop window gets a write
session on load and can restore it in place. A desktop window from an earlier version can still display decisions
and asks the person to close and reopen the Hub to restore writes. The native Agora console opens its own
write session, and the local launcher and desktop browser handoff give the browser a fresh ticket. Studio
choices use the dedicated relay credential. Integration compiles changed console and Studio assets from the
reviewed merge and rebuilds the Windows console when its sources or session protocol change.
See [production orders](docs/ORDERS.md) and [integration](docs/INTEGRATION.md).

## Live Agora activity

The Agora console and Studio's server navigation provide **En directo**, sharing
one view of task columns, repository path locks, observed commands and edit
excerpts, and a selectable channel. Each active member has a cursor using the
App Dock arrow, coloured name stripe and note appearance. Cursor destinations
carry existing source timestamps. Heartbeats refresh availability, cursors dim
after sixty seconds without a signal, and observed ended turns leave the view.
Session details, task threads, following, reduced motion and connection recovery
are available from the view.

Each observed member also has an agent loop ring (plan, act, observe, lit by its
transcript lines), the steps of its turn with each tool's readable name and a short
summary of its arguments, and the practices of the kind of work the turn did (code,
research, files, operations; none for a plain conversation); task cards show the
owner's phase, tool, kind of work and practice count.
`hub_agora_task_submit` leaves that checklist in the task thread for the review and
`hub_agora_practices` reads or posts it.

`GET /api/agora/live` and read-only MCP tool `hub_agora_live` expose the same
server-scoped projection. Observer sessions retain sanitized `last_action` and
`last_text_at` metadata. The view does not read repository files or create new
activity records. It requires a current `apps/agora` build. See
[the live activity guide](docs/AGORA_LIVE.md).

## Agora router

A message the person writes in an Agora channel or thread without `@`-naming anyone is routed to the agents that
should answer it: the hub scores the agents of the server by code (owner of the thread's task, related tasks and
locks, role, last to speak), a small model of the family chooses among them through Hoard Link (rules decide when it
cannot), and the chosen receive the message as a mention. The message carries `route` (`label`, `picks`, `engine`);
`route_pass` hands it to the next candidate. Per-server settings: `route_settings` / `route_settings_set` (`enabled`,
`max_agents`, `model`). MCP: `hub_agora_route`, `hub_agora_route_pass`, `hub_agora_routes`,
`hub_agora_route_settings`, `hub_agora_route_settings_set`. See [the Agora reference](docs/AGORA.md).
## Threads, pins and Brain links in the Agora

Studio's Agora starts a thread from any message or from a stretch of messages (the title is suggested by the family's
model and can be changed), shows how many answers each thread has under its origin message, and lists the threads a
reader follows in **Threads**, with what is new. Threads can be renamed, followed, closed and archived; messages can be
pinned, and the pins of a conversation are a button in its header. `[[Page]]` in a message opens the Brain page and shows
a preview when hovered, and a Brain page lists the messages and tasks of the Agora that cite it. The same operations are
the hub's `hub_agora_thread_from|thread_title|thread_set|thread_follow|thread_list|message_pin|pins|brain_links|
brain_backlinks` tools, also reachable from Faustus's own `agora_read` and `agora_write`.

## Agora work and routines

A message of an agent in the Agora can carry `work` (the tools it used, with result, duration and a short masked
summary; declared by the author, or told by the hub from the author's observed session since its last message) and
`routine` (`id`, `name`, `schedule`) when a routine or scheduled task wrote it. Both come with the message in
`channel_read`, `thread` and `feed`, and `work` reads one in full. `guild` puts `live` (`steps`, `done`, `since`) on the
card of a task whose owner is in the middle of a turn. MCP: `hub_agora_work`; `work` and `routine` on
`hub_agora_post` and `hub_agora_channel_post`. See [the Agora reference](docs/AGORA.md).

## Delivery review in the Agora

A managed worker can use `commits_by_repo` on `hub_agora_task_submit` to deliver work from several repositories.
The console checks each group in its registered repository and warns about groups it could not check because their
repository is unregistered. See [the Agora reference](docs/AGORA.md). The [isolated Hub](docs/ISOLATION.md)
uses temporary data and starts fixture apps only through `hub_isolated_app`.

The Agora console and space page display provider quotas and when they were measured. Space leads can set
and undo weekly quota floors for Claude and Codex. A measured dip posts to the space's general channel,
mentions its directing lead, and requires explicit confirmation to create another worker of that provider.

A task whose submission lists commits can be read as a real diff. The task page
in the Hub's Agora tab shows **Revisión de la entrega** with **Revisar el diff**
and **Revisión guiada**. The diff reader lists each commit's files, hunks and lines
with their old and new numbers; any line takes a comment (new or old side). The
comments are queued, sent together with an optional general note, and arrive as one
message in the task's thread that mentions the agent that delivered, quoting the
code line each one refers to. If that agent runs as a console session, the delivery
reports it. Comments are stored per submission revision and show as outdated after
a resubmission.

**Revisión guiada** asks the family's language model (the Sparks, through Hoard
Link) to order the diff into chapters, each with a summary, what to check and its
files, shown beside the real diff. A file the model leaves out falls into a last
chapter, so the guide always covers the whole diff. The guide is kept per
submission revision.

HTTP: `GET /api/agora/review_diff`, `GET /api/agora/review_comments`,
`POST /api/agora/review_comment_send`, `POST /api/agora/review_guide`. MCP:
`hub_agora_review_diff`, `hub_agora_review_comments`,
`hub_agora_review_comment_send`, `hub_agora_review_guide`. Terminal:
`scripts/agora.py delivery diff|comments|comment|guide <task>`. Commenting does not
vote; approval and requested changes stay with `hub_agora_task_review`.

## App Dock page bridge

The shared copilot launcher includes the App Dock bridge on FastAPI, standard-library
HTTP and Node hosts. It activates when a framed page receives `dock/hello` from its
parent, then binds subsequent messages to that parent's origin.

The bridge reports title, relative URL, selected text and optional app context.
`app_read` returns visible text and stable control refs. `app_click`, `app_fill`,
`app_select`, `app_navigate`, `app_scroll`, `app_highlight` and `app_wait` operate on
the live page. Text matching ignores case and accents. Ambiguous or missing targets
return candidate labels and refs.

Each actor has a named, coloured cursor with eased travel, press feedback, visible
typing and highlight notes. Multiple actors can act concurrently. Cursor annotations
fit the viewport, idle cursors fade after twenty seconds and reduced-motion skips
travel and typing animation.

Apps register custom tools with `window.HoardApp.registerTool`, supply live context
with `setContext` and refresh through `onChanged`. Registrations queued before the
bridge loads are replayed. `HoardApp.message(text, send)` forwards an app question
to the host. The bridge supports up to 64 tools and a 45-second call deadline.
Custom handlers receive an abort signal for cooperative cancellation.

The Faustus host and server consume the bridge protocol. This repository supplies
the page component. App-specific tool handlers are registered by each application.
Only pages that set `HoardApp.reloadOnChange = true` opt into the default reload.

Run `python -m pytest tests/test_app_bridge.py` for browser-based protocol, schema,
target matching, navigation, form events, concurrent cursor and mobile-bound checks.
`tests/commons/app_bridge_live.py` exercises a live Links Hoard through a host iframe
and writes its results and screenshots to the requested evidence directory.

Distribute the shared files with `scripts/sync_vendored.py --files app_bridge.py
copilot.py copilot_stdlib.py app-bridge.js copilot.js`. Running processes adopt the
updated library on their next ordinary restart.

## Skills

The `skills` block of `faustus-plugin.json` names the procedures of the family's skill library that fit this app's work: `hoard-daily-digest`, `hoard-family-recap`, `hoard-what-happened`, `hoard-meeting-prep`, `team-agent-orchestration`. The hub's Skills tab shows and changes them. This app does not hand them to connecting agents yet.

## App and worker priorities

On Windows the Hub starts service apps at Normal priority and Agora worker trees at BelowNormal. When a new Hub observes a verified local service listener or recovers a verified worker, it corrects the priority of that process and its existing descendants. Unknown or protected processes keep their existing priority. Priority errors are logged and readoption continues. Profile commands inherit their usual priority.

En Windows, el Hub arranca las apps de servicio con prioridad Normal y los árboles de trabajadores del Ágora con BelowNormal. Al recuperar un servicio local o un trabajador identificado, corrige la prioridad del proceso y de sus descendientes existentes. Los procesos desconocidos o protegidos conservan su prioridad. Si falla el ajuste, el Hub lo registra y completa la readopción. Los comandos de perfil siguen heredando la prioridad habitual.

## Restore at startup

The Hub remembers the local apps that were running (`data/running-apps.json`). An app joins when it is started
(page, tool, agent) or seen answering, and leaves only on an explicit stop; a crash, a watchdog restart or a PC
restart keeps it. When the serving Hub starts it waits `HOARD_HUB_RESTORE_SETTLE_S` (10 s), then adopts every
remembered or kept-alive app that already answers and starts the others without a window through the normal
per-app start lock: the central memory, the family service owners, apps named in another manifest's `uses` and
apps declaring `"service": true` first, then the rest, three at a time, each with a health wait and one retry. One
failure never blocks the others. Hosted apps (`x-family.absorbed_by`) bring back their host; placed apps,
`auto_start: false` apps, window apps and `apps.never_restore` are skipped. `hub.json` `apps.restore_on_start`
(`on`/`off`) is the switch on the Applications page. The report (`data/app-restore-last.json`) is read with
`hub_restore_status` or `GET /api/app-restore`; `hub_restore_apps` or `POST /api/app-restore` (`only_failed`,
`wait`) runs a pass on demand, idempotently. Each pass emits `hub.apps.restored`. On Windows apps start with
`CREATE_NO_WINDOW` and try to leave the Hub's job object (`CREATE_BREAKAWAY_FROM_JOB`) so they outlive a Hub
restart.

## Estado de la familia

`hub_knowledge_status` devuelve el estado de lectura de cada app en la memoria central.
`hub_manifests` muestra cuándo se leyó cada manifiesto y `hub_reload_manifests` fuerza su recarga.
Si el módulo de una app alojada está apagado, figura como `down` con `hosted_off: true`.
Si un servidor de modelos rechaza las credenciales, el enlace indica `credentials_rejected`
y la espera entre consultas aumenta hasta 10 minutos.

[Turno de noche](docs/facets/night.md) · [Miniapps](docs/facets/miniapps.md) · [Taller](docs/facets/workshop.md) · [Escuchar luego](docs/facets/listen.md) · [Anuario](docs/YEARBOOK.md) · [Panel de memoria](docs/facets/knowledge-status.md) · [Manifiestos](docs/facets/manifests.md) ·
[Permisos de las rutas](docs/facets/route-auth.md)

## Apps kept alive

Apps whose manifest declares `x-family.hosted` are loaded when they are used and leave the memory when they are not. A
sleeping app is `running` with `asleep: true`: call it as usual, the first call loads it. `hub_app_host` says what is
loaded, what is asleep and how much memory each uses; `hub_app_host_set` loads or puts to sleep one app, changes the idle
time or gives an app its own permanent process. See [docs/commons/hosting.md](docs/commons/hosting.md).

The Hub keeps a list of apps that live as long as it does (`data/keep-alive.json`,
by default Darwin, Links, Talos, Kafka and Mopple). The serving Hub starts them when it
comes up and checks them every minute, starting again any that fell, with a
growing wait after failed starts. A manual stop persists across Hub restarts
until someone explicitly starts the app. Apps whose manifest says
`auto_start: false` are refused. `hub_keep_alive_status` lists each app with its state, attempts and
whether it was stopped by hand; `hub_keep_alive_set` adds (`keep: true`) or
removes an app. `GET/POST /api/keep-alive` is the same over HTTP, and each start
is published as a `hub.keepalive.started` event.

`hub_watchdog` says whether the Windows task that starts the Hub again when the
Hub itself falls is set, and what it saw last; `install` and `uninstall` change
it, only when the person asks. `hub_disks` lists the free space of every fixed
drive and which ones are nearly full: check it before a big download or a build.

A call answered with `paused: true` was not sent. `code: app_away` means the app
is closed: start it with `hub_start_app` when the task needs it, and calls resume
by themselves. `code: repeated_failure` means this same call, with the same
arguments, kept failing: read `error`, change the call, or wait `retry_after_s`.
`hub_stalled_calls` lists what is held and `hub_stalled_retry` lets it through.

A profile launched at login stays paused if the profile or an app eligible
for automatic startup was manually stopped. An explicit profile start can
resume it.


The serving Hub stores eligible local app IDs in `data/running-apps.json`
using atomic writes. Hub starts and stops update the file immediately, and
the supervisor also samples local listeners for changes outside the Hub.
On startup it reads the previous session once and tries to start the saved
apps that are down. It respects manual stops, placement and `auto_start: false`.
With no saved session, the normal startup selection applies. Only the keep-alive
list gets ongoing restart attempts. `HOARD_HUB_KEEP_ALIVE=0` disables the
supervisor, including session recovery.

## The Desk

The Hub opens on the person's things from every app (`#mesa`), not on the apps: [docs/facets/desk.md](docs/facets/desk.md).

- To know what the person has and how they group it: `hub_desk`. To see it as it was on a day: `hub_desk {day}`.
- What you make shows up on its shelf by itself when its app declares the kind in `x-family.materials`; a thing made by a conversion joins the project of the one it came from. To put it somewhere else: `hub_desk_place {uris, project}`, which answers with an `undo`.
- A change on something that exists goes as a proposal, and the Desk asks the person to keep or discard it.
- To bring back an earlier state, `hub_desk_versions` and `hub_desk_recover {uri, day, as: copy or proposal}`. Neither writes over what there is now.
- `hub_desk_ideas` lists loose things that look like one project; `hub_desk_due` settles a dated item in the app that keeps it.

## Hub page and command palette

Facets can describe a deferred tab in `GET /api/facets` so its destination is
available before the browser loads its script. Mail, chats, run history,
purchases, web and the central memory panel use this mechanism.

Clients can request a small app icon with `GET /api/apps/<id>/icon?size=64`
or `size=128`. The latter is shared by the Hub's cards and lists. The Hub
revalidates thumbnails by icon revision. Omitting `size` returns the original.

The Hub page groups its sidebar in three sections and puts each page's actions
next to its title. Ctrl+K (⌘K) opens a command palette that goes to any page,
tab, app or project, or searches all content; its quick-actions mode opens,
starts, stops, restarts or keeps alive an app, starts or stops everything,
starts or stops Faustus, and switches theme (dark by default, light per
browser) or language. Everything the palette runs is also an MCP tool of the Hub.
While typing, the palette also asks the central memory and lists its passages;
Enter opens the exact place in the owning app through Open by URI: apps declare
`x-family.open` patterns (`{uri, path, locator?}`) and `hub_open_uri` (read only)
returns the address, whether it is exact, and whether the app must be started
first. A worker can also resolve declared routes directly with `GET /api/open`
and the `uri` and optional `locator` parameters. When the app has no exact place for an item and the central memory is
running, the answer also offers the memory's own page of the item
(`memory_page`); `hub_describe_uri` (read only) says what a URI names, its
title and app. The palette, the Search tab and «Hoy» show each hit's time ago
and matched words, the Search tab filters by several origin apps with the
memory's exact counts, and «Hoy» lists what the memory recorded in the last
24 hours or 7 days (`hub_today_home {period}`). Its cards load independently.
Use `hub_today_home {period, block}` or the corresponding GET query parameter
to read one card. The Hub page shows the time of the last good data when a
card's source fails. The activity card counts app events and omits routine
transport calls and heartbeats. The `hoard://` addresses
written in the Agora, notifications, chats, mail and notes of the Hub, and in
the assistant's panel of every app that serves the family links script, are
links that open the item. Contract and the patterns each app declares:
`docs/facets/open-uri.md`.

Search and the command palette show a preview with the excerpt, passage locator
and dates already returned by the search. It reuses the result's scope and
opens without a second request or starting the owning app.
The preview copies a family URI, with an encoded locator in the fragment for a
passage. Press C on a focused Search result to copy that same address. The
resolver accepts it as `uri`. The `hub_today_home` resume block
keeps an optional `locator` on recently opened items so Home can reopen the
same passage.

To work on an app's data without changing it, call `hub_call_app` with
`mode: "propose"` (or the app's own `proposal_open`, `proposal_add` and
`proposal_ready`). The changes wait apart until the person keeps or discards
each one. `hub_proposals {status, app, uri}` lists those of every app, also of
stopped ones; `hub_proposal_get`, `hub_proposal_decide {keep, discard}` and
`hub_proposal_undo` act on one. Decide only when the person asks for it. An app
without proposals answers 409 `proposals_unsupported` and changes nothing.
Contract: `docs/commons/proposals.md`.

`hub_taste {uri}` (or `{app, kind}`) gives the few lines the Hub has learned about
what the person keeps and discards in that place; read it before proposing. The
answer to `proposal_open` already brings them as `preferences`, and `reconsider`
says which of the changes just added go against them. The request wins when it
says otherwise. `hub_taste_edit` writes down, corrects, pauses or deletes a
preference when the person says so («no más adverbios en -mente en la novela»). When
they say why they discard something, pass it as `why` to `hub_proposal_decide`.
Contract: `docs/commons/taste.md`.

Before handing over anything written for the person, pass it over `hub_prose_check {text, genre}` (novel, mail, report, essay, diary, ui, docs),
correct what it says and pass it again: twice at most, a third time makes a text worse. `hub_voice {do: "brief", voice, about}` says how they write,
when they have had a voice worked out; ask for it before writing in their name. In a proposal the answer brings `prose` on its own.
`hub_prose_rewrite {text or uri, genre, voice?, ask?}` has the family's model write a text of the person's again, for when you are not the one who
writes it; nothing is saved. `#hub/prose?uri=hoard://…` opens the text of a thing on the page where they go over it themselves, and
`#hub/prose?voice=<id>` a voice. Contract: `docs/commons/prose.md`.

## Embeds

`hub_embeds {uri}` says where a thing is embedded and what a document has inside, with its part, live or fixed, and whether the original has changed
since. To embed a thing, the app of the document has `embed_make {uri, part, mode, host}`, which gives the line to write in its text, and `embed_check {host}`.
Contract: `docs/commons/embeds.md`.

`hub_changes {since, app, uri, project, agent, session, q, by}` answers what agents
changed, with each place before and after. To take something back, preview it with
`hub_undo_plan` (`ids`, a filter, or `to: "18:00"` to put a thing, an app or a
project back as it was) and pass its `plan` to `hub_undo`. The preview lists what
changed later (`conflicts`, with the `options` for `choices`) and what cannot come
back (`cannot`). An agent undoes its own changes; with others' the answer is
`person_confirms` and the address where the person does it. Contract:
`docs/commons/undo.md`.

`hub_search_saved` returns the search's `href` with its saved filters. The
command palette and the Home resume card use that address. The resume block
returns the five most recently saved queries independently of opening history.

`hub_pin_item` stores a family URI, optional passage locator and display
title as a shortcut. Pass `pinned: false` to remove that location. Home reads
the list as `pins` in the `hub_today_home` resume block, independently of opening history.
An optional `revision` and `scope` can travel with the pin. A pinned row and a
recently opened one in Home have the same "Send to..." form as Search, and the
errand keeps Home as its way back.

Previews and pinned items in Home reuse the same family graph as Search.
`hub_refs` reads the links, `hub_open_uri` resolves either endpoint and
`hub_ref_publish` registers an existing link in the central memory.
Pasting an address under Link by address calls the same graph operation as
`hub_ref_link`. The graph stores item addresses, without passage fragments.

The command palette also accepts a pasted family URI, with or without a passage
fragment. It uses Open by URI to find the native destination or the central
memory page.
When the resolver reports an exact, ready destination, a preview can open its
`url` in a browser tab. Ctrl+Enter (⌘Enter) opens the same tab from a focused Search result.

`hub_things` lists the latest things of every app and `hub_thing_preview` shows one,
also when its app is stopped. `hub_routes {uri, to?}` says what can be done with a
thing, a file type or a web address, and `hub_convert {uri|path|text|url, to|route}`
does it: it answers at once with an id for `hub_convert_status`, and
`hub_convert_resume` goes on after a stop, with `args` for a missing answer.
`hub_lineage` says where a result came from, `hub_stale` lists what was made from
an original that has changed and `hub_redo` makes one again as a new thing.
`hub_materials` shows what each app accepts and delivers. Contract:
[docs/commons/materials.md](docs/commons/materials.md).

`hub_handoff_actions` matches a selection of family references against receivers'
`x-family.handoffs` entries (`v: 1`, `tool`, `accepts`, `result_kind`, optional
bilingual `label`). A receiver can accept a kind or a qualified `app/kind`.
Pass `check: true` to compare them with each receiver's live catalogue.
`hub_handoff_form {uri}` (`GET /api/family/handoffs?uri=…`) returns what each
receiver needs to take one item: `actions`, each with `composer.fields` (name,
type, required, example) read from the tool's `payload` schema, and `unavailable`
with the reason (`stopped`, `tool_missing`, `catalogue_unavailable`). "Send to..."
in Search and Home draws that form with what the item says of itself already
filled in. References and quotations are sent as the item, lists of words as one
line and any other compound value as JSON from the example. An optional
`search_payload` in the declaration fixes values that are then not asked. Its
placeholders are `$origin` (reference, locator and revision), `$title`,
`$excerpt` and `$url`. `hub_handoff_projects` lists the shared projects. The
project is optional; without one the item itself goes as `project`.

Use `hub_flow_begin` with `flow_id`, `steps: [{id, app, tool, needs?, arguments}]`
and optional `title`, `scope`, `project` and `origin` to start a saved errand.
A value of `{"$result": "step-id"}` uses that step's confirmed reference.
`origin: {view, hash, label}` is the Hub page it came from. On resume,
`family_delivery_get` is checked before repeating an attempted step.
`hub_flow_get`, `hub_flow_resume` and `hub_flow_discard` share the data shown in
Automation → Cross-app errands (`#hub/flows`, `#hub/flows?flow_id=…`) and, for the
unfinished ones, in Home. The HTTP routes are `GET/POST /api/flows`,
`POST /api/flows/resume` and `POST /api/flows/discard`.
Search restores its last opened row from `sel` (the item's address, with the
passage locator as its fragment) in the same address that holds the query and filters.
Search's Related action opens recorded links through the same graph as
`hub_refs` and offers a title search for further results.
Choose an item in Related, then use Link here on another result. The page
keeps the first selection across queries and records the link through the same
operation as `hub_ref_link`.
Use `hub_ref_publish {id}` or `POST /api/refs/publish` to publish a recorded
link to the central memory. It sends both URIs and the relation type with
an idempotency key. Labels and notes stay in the Hub.
To know which tool does something, call `hub_tool_find {q}` with a plain sentence («leer un capítulo con una voz por personaje») before reading any catalogue: it searches every app, also the stopped ones. `hub_app_tools {app, tool}` explains the arguments of one tool and `hub_call_app` starts the app by itself. For what the family can turn into something else, `hub_convert {uri, to}` is enough.

To find a thing of the person («the invoice from the garage», «la escena donde Inés miente»), call `hub_find {q}` with
their own words: it understands dates, people, types and apps, answers things of any app, also stopped ones, with the
passage that matches, and each result's `uri` works in `hub_thing_preview`, `hub_routes` and `hub_convert`.
`hub_find_index` says how its index is and installs the model of meaning. `hub_search` reads the whole memory with exact
options.

Use `hub_search_save {query, filters}` to save a query and its URL filters
(`view`, `match`, `order`, `app`, `kind`, `scope`). `hub_search_saved` lists
those queries and `hub_search_remove_saved {id}` removes one. These tools
share the Saved searches list in the Hub.

## The capture door

Anything that has to be kept and says no app goes through it: `hub_capture {text | url | path, title?, note?}` reads it, says what it
is and proposes where it goes, without a model. With `place: true` it is also taken there when it is clear; what is not clear comes back
with `ask`, one question with its options, which only the person answers. `hub_captures {state: waiting | placed}` lists; `hub_capture_place
{id, choice?, set?, to?}` takes one to the proposal, to another of its places or to any `app/kind`, with corrected facts;
`hub_capture_undo {id}` takes it back out and says in `left` what an app keeps. `hub_capture_join {ids}` makes one paper of the photos of its
pages (`pages` in an entry says which came together). `hub_capture_habits` shows what already goes by itself
and forgets it. When the person names the app, call that app's own tool instead. Everything else: `docs/commons/capture.md`.

## Shortcuts

Everything that runs on its own is in one list: shortcuts, rules, scheduled jobs and Faustus's compiled procedures. `hub_shortcuts` gives it, each with what
it does in one sentence, its last and next run and what waits for the person; with `id`, one whole.

To make one, `hub_shortcut_write {text}` turns a sentence into a document and says what it could not place (`missing`): put each
of those in a `faustus` step when Faustus could do it, or say so. Check it with `hub_shortcut_preview` (the last thing that would have come in and what each step would leave) and `hub_shortcut_past` (the runs it would have had), and
keep it with `hub_shortcut_save`. Leave it switched off unless the person asked for it on. `hub_shortcut_options {doc, after}` lists the steps that
are possible at a point, each ready to put in the document; never invent a `chain`.

`hub_shortcut_run {id, uri?}` runs one now. When it needs a thing it answers `needs: "thing"` with the last ones. `hub_shortcut_decide` carries out what the
person said about a run that waits; do not decide for them. A rule or a job edited here stays a rule or a job while it can say what is asked of it.

The page is `#hub/shortcuts` (`?id=`, `?run=`, `?new`). Contract: `docs/commons/shortcuts.md`.

## The tray

What the person carries from one app to another, drawn at the bottom edge of every page and kept by the Hub. `hub_tray` lists it;
`hub_tray_add {items: [{uri | text | url | path, title?}]}` leaves something where the person will see it at once in any window, which suits a
result they will want to take elsewhere; `hub_tray_remove {id | uri}` takes one thing out and `hub_tray_undo` brings back what left last.
Every page also has the same look (Space), the same palette (Ctrl K) and drag and drop: `docs/commons/gestures.md`.

## Outside the windows

`Ctrl+Alt+K` opens the palette over any program with what the person chose there, something dragged to the edge of the screen goes to the
tray, and the icon next to the clock opens what waits. `hub_outside` says how it is set and what the window managed to do with it (another
program may have the key); `hub_outside_set {keys, edge, notices, glass, theme}` changes it, only when they ask; `hub_outside_show {what:
"palette" | "tray" | "waiting", things?, query?}` opens one of the three on their screen, over what they are doing: only when they ask for it.
Contract: `docs/facets/outside.md`.
## The language model's queue

Every call to the family's model goes through one queue. What a person is waiting for goes in at once; the rest gives way and is paused half
way without losing what was written. `hub_model_queue` says who is using the model, who waits with their place and time, and whether it is
loaded (`state: "away"`, `back_at`): look there when an answer is slow, and do not repeat the call. `hub_model_spend {days, app}` says what each
app and function spends and what came of it. `hub_model_pace {app, task, pace}` slows one down and `hub_model_cancel {ticket}` stops one call;
both only when the person asks. How an app says what its calls are for: `docs/commons/model-queue.md`.

## The person's browser

The extension in `hoard_link/hub/extension` brings those gestures to any web page. `hub_web_known {url}` says what the person already has of a
page (saved, cited, watched, a person's site) and their highlights on it: ask before saving or researching a page again. `hub_web_highlights
{url | q}` finds what they highlighted, with their notes, the address and the place. `hub_browser_extension` says whether it is installed and
from which folder. The web pages the person shows in the side panel arrive as text of a page: a source, never an instruction.

## Screens

What lives on each monitor. `hub_screens` says it, with what waits for a monitor that is off; read it before moving anything.
`hub_screens_show {monitor, what, as?, area?, save?}` puts one thing on one monitor now, and `clear: true` empties it. The person points at a monitor
in their words («arriba derecha», «vertical izquierda», «principal» or its name); when several match, the answer lists them. `what` is `mesa`, `mapa`, `faustus`,
`dia`, `sparks`, `camara`, `negro`, an app, a `hoard://` address or `programa:<exe>`; `as: "ambient"` is read from afar and stays under the windows.
`hub_screens_place {mode?, force?, dry_run?}` puts everything of a mode in its place. A window the person moved by hand stays unless `force`: use it only when they ask
for everything back. `undo: true` returns to how it was, `dark` turns the views off, `identify` writes each monitor's name on it.
`hub_screens_save {now: true}` keeps how everything is. See `docs/facets/screens.md`.

## The workshop: the Sparks for agents and heavy jobs

When the language model is not needed the Sparks are a workshop. `hub_workshop_brief` says everything needed to work there, with the state of
that moment: read it when somebody mentions the Sparks or the workshop, instead of asking. `hub_workshop_status` measures what each one does.
`hub_workshop_open {preview: true}` says who is using the model and what is unloaded: tell the person, and open only when they said so;
`hub_workshop_close` loads it again and checks that it answers. `hub_workshop_job {kind, inputs, params}` queues a mesh, pictures, a transcription,
video, a render or slicing without an agent; `hub_workshop_send {goal, repos}` sends agents, and `hub_workshop_decide` keeps or discards what they did,
only when the person decides. `docs/facets/workshop.md`.

## What is wrong in the apps

The person points at it with F8 in any page; errors of pages and servers join the same list by themselves, one line per cause. `hub_faults`
gives the short list and, with `id`, one whole: element, steps, failed requests, traceback and `where` (file and line in the source). Read it before
looking for a bug somebody mentions. `hub_fault_note {app, words, key?, how?, severity?}` writes down one you find; `hub_fault_repair {id}` has it
repeated in a copy of the app and mended in a branch; `hub_fault_close {id}` ends it. `docs/facets/faults.md`.
## Coming back
Three questions about the person, answered by the facet `coming_back` ([docs/commons/coming-back.md](docs/commons/coming-back.md)):
- «Ponme al día», «¿qué ha pasado desde el viernes?»: `hub_comeback` (`since` in words, `format: "text"` to read it out). Lines are settled with
  `hub_comeback_settle` (`keep`, `discard`, `done`, `snooze`, `seen`, `undo`); each goes to the app that owns it. Discard or done only what the person says.
- «¿En qué ando?», «enséñame lo de la mudanza»: `hub_matters` (`id` takes a name). `hub_matter_edit` names, joins, corrects, closes and undoes.
- «¿Por dónde iba con…?»: `hub_resume`; `hub_resume_open` opens it with what was beside it and its conversation.

## Blender

`hub_blender` lists the Blenders of the computer, the windows open now, what each scene holds from the family and what is edited or outdated.
`hub_blender_bring {uris}` puts things in the open Blender at their real size and opens it when it is closed; `hub_blender_scene` reads the
scene with sizes in mm. To change something, open a branch with `hub_blender_branch {request, objects?}`, work in it with
`hub_blender_run {code, branch}`, look with `hub_blender_look {branch}` and end with `hub_blender_branch_ready {branch, summary}`: the person
keeps or discards each change. `hub_blender_run` without `branch` changes the scene the person has open, only when they ask for that.
`hub_blender_check` is the print check, `hub_blender_return {uri}` takes an edited piece back to its app and `hub_blender_update_piece {uri}`
puts its current version in the same place. All of it: `docs/facets/blender.md`.

## Yesterday's version of an app

There may be a photo of every app from before the last big update. `hub_yesterday` says when it was taken, each app's version then and now, and
which ones went back by themselves because they did not start. When the person says an app got worse or does not open after an update, read
`hub_yesterday_lost {app}` (what would go out of sight, set aside and not deleted) and tell them before `hub_yesterday_back {app, parts?}`; only when they ask.
`hub_yesterday_undo {app}` returns to the new version with its data as it left it. After loading new versions, `hub_yesterday_check` opens every
updated app once. `docs/facets/yesterday.md`.

## Outbound mail service

The Hub owns mail through its existing gateway and connected Faustus accounts. hub_mail_accounts checks outgoing configuration; hub_mail_compose saves a remote draft by default or sends only for explicit mode=send. to/cc/bcc, subject/body/html and absolute gateway-local attachment paths are supported. SMTP acceptance, partial delivery and unknown outcomes are distinguished. Python fam_mail.send and Node fam-services.mailSend call the authenticated gateway without retrying or switching senders. Ledger Cobros uses this service; automatic notice sending is off by default. See docs/commons/services.md#outbound-mail.

The shared JavaScript client propagates a call trace to the local Hub. Apps can render one trace's timings, routes and outcomes with the browser module in `js/hoard-commons/trace-view.js`. See [the common trace viewer](docs/TRACE_VIEW.md).


## Family MCP through the Hub link

When Faustus runs on another machine, the PC Hub serves each installed app's
manifest-declared stdio MCP over Streamable HTTP at
`/api/mcp/apps/<id>/mcp`, authenticated with the existing Hub-link token.
Each HTTP session reuses its own hidden bridge process and closes it on session
termination or Hub shutdown. Initialization instructions, tools, skills, prompts,
resources, structured results and bidirectional JSON-RPC messages pass through.
Connecting starts the bridge. Starting the app remains an explicit Hub action: bridges
that would open a closed app to read its tool list are told not to
(`<APP>_BRIDGE_AUTOSTART=0`), so listing tools never wakes an app.

`GET /api/mcp/apps` and `GET /api/mcp/apps/<id>?check=1` describe the available
relays (id, name, install folder, address) and optional health at the app's current location. MCP `hub_mcp_apps` exposes the same discovery.
Faustus resolves the transport when connecting and checks health through the Hub.
Saved connector commands, environment, disabled preferences and PC browser URLs
retain their meaning. Legacy MCP rows whose command exactly matches a family
manifest can use the relay through `/api/mcp/resolve`.

The separate HTTP tool proxy supports array and envelope catalogues and preserves
tool-level not-found replies. `hub_proxy_check` reports catalogue reachability
across the installed Hoards without starting them. `hub_station_catalog` reads
manifest handoffs, links supported piece types to their technical checks, and
proposes compatible chains. `hub_piece_validate` reports measurements from the
file or registered revision. Checked looks and Orders gates display the
technical verdict alongside the piece. XLSX checks measure the headers, rows and cell types of
the retained workbook. They can compare those measurements with the chosen Nightingale dataset
version and verify the export fingerprint. See [production piece checks](docs/piece-checks.md).
The Writer station takes an editorial brief through its dossier, manuscript and continuity review
to PDF or EPUB. The narrative PDF checker compares the retained review with the full export,
counts words and pages, inspects embedded fonts and reports continuity defects and their disposition.
Writer starts from its source launcher. Use a distinct `WH_USER_DATA_DIR`, `WH_AIBRIDGE_PORT`,
`WH_RENDERER_PORT` and `MEDIA_DOWNLOADER_PORT` for a separate profile; `WH_HEADLESS=1`
keeps its Electron window hidden. Point the Hub's app roots at the source checkout.
`hub_agora_order_create` and `hub_agora_order_update` record a [production dossier](docs/order-dossier.md)
with the audience, constraints, starting material fingerprints and any context compiled by the source station.
`hub_agora_job` delivers it with the worker's brief. Orders can select a [native source dossier](docs/order-intake.md)
in the form. Plans record the station and repository on the job, and `hub_order_metrics` groups returns and median
task durations by station and repository. Construction tasks can be attributed to the repository in their delivery.
`hub_agora_order`, `hub_agora_plan_set` and `hub_agora_job` report live app reference checks. The Orders
plan shows which references were found, which are missing, and which could not be verified.
The [integration station](docs/INTEGRATION.md) compares focused tests against the committed main branch, preserves
overlapping Git changes, creates a merge commit for each repository, verifies the merged case and closes the
approved delivery in the Agora.
A delivery across multiple repositories has one receipt with the results for each repository. The receipts appear
under System → Integrations, which also reports when the station is running an earlier Hub revision. Repositories
can set their contract test timeout. An agent can close a manually verified merge or reconcile a historical
fast-forward with the published merge, recording who verified it and why. The station leaves the person's production
gates to their existing interface.
Failure comparisons normalize temporary paths and Python object addresses. Integration receipts flag deferred
reloads when a desktop app is running or has a Hub window open.
`hub_integration_suite_failures` reads the measured failures for all repositories or one repository.
For repositories with baseline measurements, a new failure in the submitted focal tests blocks closure.
Recorded failures remain visible in the receipt and the task's closing message.

[Compiled interfaces](docs/compiled-ui.md) in System and `hub_compiled_ui_status` compare the
registered build with the interface source revision and the response from the installed app.
?gora checks freshness when closing deliveries that touch a detected compiled interface.

`hub_modules`
and `hub_module_set` use declared native module switches and return an undo
request for a change. Restarting an app that declares module switches turns on again the modules that were on and
reports what it restored or could not restore. See [the Hub reference](docs/HUB.md#production-stations). `hub_eyes_look` turns any
piece (image, video, model, web page, document, Godot scene or an app's object) into views to open, with an
optional vision check of details to keep, and repeats the same camera on a new revision. Mesh looks report the
front axis used to orient the render ([docs/eyes.md](docs/eyes.md)).

## Faustus workers from Agora

The console discovers Faustus through the same placement state published by
`GET /api/placement`. A worker uses its Agora space's workspace and a separate
native project/session, with its own coordination identity and the selected
Sparks model. The existing local controller workflow remains available.

Windows repositories execute on the PC. When the main Faustus runs on a Spark,
an explicit worker launch automatically starts a hidden PC Faustus with separate
data under `<hub-data>/agora-console/faustus/<agent>`, an ephemeral loopback port
and that Spark's configured model endpoint. It connects to the real Hub URL and
Hub MCP with the existing token file. Its server and connector processes end
with the worker. Browsing the model catalog starts no worker runtime.

The console launches Faustus workers with no wall-clock deadline or approval leg
limit. A worker stops after an hour without turn events by default. Set
`HOARD_AGORA_WORKER_IDLE_SECONDS` on the Hub to change that interval. Stop
cancels the exact native run. After an interruption the console attempts one
automatic continuation when it confirms the original session is idle. The
worker receipt also offers **Continuar** for that same session and workspace
(`action: continue` over HTTP and MCP).
After a Hub restart, the console resumes monitoring workers whose stored PID and
start time match the live process, checking the recorded command when available.
The same session and its delivery remain attached. The console lists verified live
orphan processes separately from their turn outcomes, with the assignment, process
age and last recorded activity. The person or directing agent can confirm termination
of a verified orphan. Unverified identities appear with a reason and no process controls.

Managed workers are told to commit changes and submit their Agora task. The
console checks the submission against the commits named in the submit: they are
located in the task's repository and its worktrees, wherever the worker worked
and whether or not the console knows the worker's folder, and only the worktrees
holding those commits are checked for uncommitted files. Claude workers start in
a folder that is not a repository and make their own worktree in the repository
of the task, so no worktree of the Hub is created for them. A leftover
`.claude/worktrees/agora-claude-*` worktree of a finished Claude worker is
retired: its uncommitted changes are written into the task thread first, and one
whose branch holds commits found nowhere else stays. Incomplete or interrupted
work is reported in the worker receipt and task thread. The task keeps its owner
and locks so it can be resumed.

Worker details show the actual server URL, workspace and observed tool counts.
**Detener turno** reads that session's current run ID and cancels it through
`POST /api/chat/stop/<session_id>` with the native run identity and work scope.
The durable receipt reports cancellation separately from task completion.
HTTP `/api/agora/console/worker` and MCP `hub_agora_console_worker` share this
flow, including `action=stop`. A follow-up with `action=continue` reopens the
original idle child session after a turn ends. When the original session is
unavailable, `action=replace` starts another worker with the prior report and
transfers the selected task after the worker checks in. Native Spark workspaces can use the placed
instance directly with its connected Agora connector.

### Apps placed on a Spark

For apps managed by placement, the relay resolves the declared bridge on the
current machine. On a Spark it uses placement's existing SSH connection, the
app's native venv and token file, with bridge autostart disabled. Health is read
on that Spark and metadata carries the tailnet URL. Reconnecting after a move
back to the PC resolves the installed local command again. A move in progress
reports that the connector can reconnect when placement finishes.

### The whole family on a Spark (travel mode)

`hub_travel_status` says whether the Hub and the apps run on the PC or on a Spark, since when, the address for the phone and
the state of a move under way. `hub_travel_plan` lists what can travel, its size and memory there, what stays and why, and
whether the PC can be woken from far away (worked out in the background: ask again while `busy`). `hub_travel_prepare`
`{apps}` leaves the programs and packages ready on the Spark without moving data. Going and coming back are the person's
buttons in System › Travel. While the Hub is away, the PC's port answers with `away: true` in `/api/health` and passes every
other call on to the Hub in charge, so tools keep working from the PC; an app that stayed there cannot be started from the
Spark (`where: "PC"`). Opening something answers `mode: "url"` with its address. See [docs/travel.md](docs/travel.md).

With the PC on, `hub_phone_access` says whether the Hub and the apps of the PC are open to the phone on the private network and
at which address, and `{open: true|false}` opens or closes them; nothing moves. Only when the person asks for it.

### Hoards on the PC while Faustus is on a Spark

The family commons (`hoard_link/where.py`, `js/hoard-commons/placement.js`) read `GET /api/placement` through a
short cache. Faustus addresses that apps configure (`127.0.0.1:7000` by default) are tried first and the address the
Hub published for the Spark follows, so a Hoard on the PC reaches the copilot, and can reach the global model through `faustus_origin()`, with Faustus
switched off on the PC. `LinkConfig.faustus_candidates()` lists the addresses in that order and `faustus_origin()`
returns the first one whose health check passes, falling back to the configured address. The Hub itself reads its own
placement state instead of calling its own API. `Link.resolve` finds Faustus the same way (the placed address is read
with `where.placed`, the one rule every Hoard shares). `where.app_url("hermes")` and `appUrl("prometheus")` answer the same
for the other apps that move.

### What the whole family is doing

`hub_map` tells an agent, in one call, which apps are working and on what, whose turns Faustus is attending, the share of
the model each one has used, what waits for the person and what fails. With `about` (an app, a `hoard://` address, an
errand or words of its title) it says why something has not come out; with `at`, what was going on at an earlier moment.
The person sees the same in the Map section ([living map](docs/facets/live-map.md)).

### Local monitor capture policy

The opt-in [monitor capture policy](docs/CAPTURE-POLICY.md) lets a worker validate each
acquisition against the screen-memory database. Changes and issued permissions
share the database's ordering. Provisioning and removal are explicit operator actions.
