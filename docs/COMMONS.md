# The commons (HoardLink 0.8.2)

The Hoard apps grew by copying each other: a page fetcher here, an ffmpeg finder there, a money parser in
four flavours. Since 0.8 that code lives once, in this repository, and every app vendors it with the rest of
`hoard_link/` (`scripts/sync_vendored.py`). Node apps get the same functions from `js/hoard-commons/`,
vendored as `server/hoard-commons/`.

Two shapes:

* **Library** — pure code an app runs in its own process (`hoard_link.web.urls`, `hoard_link.money`,
  `hoard_link.media.ffmpeg` …). Use it directly.
* **Family service** — a capability with state that should exist once per machine (one throttle per web
  host, one yt-dlp and its updater, one Whisper model in memory, one OCR engine, one embedding model). One
  owner runs it; the others call it through the hub with a `fam_*` client that never raises and says
  `{"ok": false, "error": "hub unreachable"}` when nobody answers, so the app can fall back to the library.

| Capability | Library | Service (owner) | Client |
|---|---|---|---|
| Fetch pages, robots, throttle, block cooldown, cache | `hoard_link.web.fetch` | hub facet `web` | `fam_web` |
| Web search | `hoard_link.web.search` (parsers, fusion) | hub facet `web` | `fam_web.search` |
| Browser (Playwright, one family profile) | `hoard_link.web.browser` | hub facet `web` | `fam_web.fetch(tier="browser")` |
| Download media from a link (yt-dlp, gallery-dl) | `hoard_link.media.bins` | Links Hoard | `fam_media.download` |
| Speech to text | `hoard_link.media.stt` | Funes's Hoard | `fam_media.transcribe` |
| Natural dictation and structured fields | — | Boltagon's Hoard | Python and JS clients in the owner |
| Text to speech | — | Prospero's Hoard | `fam_media.speak` |
| PDF operations, document extraction, OCR | `hoard_link.docs.*` (light readers) | Kafka's Hoard | `fam_docs` |
| Text embeddings | `hoard_link.docs.vecmath` | Mopple's Hoard | `fam_embed` |
| Mail, notifications, agenda, references | — | hub facets | `fam_mail`, `fam_notify`, `fam_agenda`, `fam_refs` |

## Rules for code in the commons

0.8.2 adds [accountable agents](commons/accountable-agents.md): who called (agent and session), a mandatory `reason` on writes, a
write journal, undo of a whole agent session and per-agent tokens with permission profiles, all opt-in in `agentkit.make_agent_router`; the
Hub's **Sesiones de agente** tab shows and undoes them ([facet](facets/agent-sessions.md)).

The Windows follow-up in 0.8.1 adds per-tool result cap opt-out, explicit direct-route authentication,
http.server and WSGI guard adapters, agenda deduplication by owner, and Windows-safe test helpers.
The Hub's **Services** tab checks the owners' tool catalogues without loading their models.
An optional, initially disabled rule connects completed audio downloads to Funes and a transcript collection in Borges.
See [the service contract](commons/services.md#11-hub-service-discovery-and-media-imports).

The cohesion follow-up adds one Python/Node owner contract, `hub_cohesion`,
checkpointed media imports with explicit resume, provenance and deduplication,
paused work in the family jobs view, and authenticated text handoffs through the
Hub. See [responsibility boundaries and remaining gaps](commons/cohesion.md).

1. **Importing never needs more than the standard library.** Optional dependencies (`httpx`, `bs4`,
   `playwright`, `PIL`, `numpy`, `faster_whisper` …) are imported inside the functions that need them, and a
   missing one raises `hoard_link.errors.missing_dependency(package, feature)` (an `Unavailable`), never `ImportError` at import
   time. (`httpx` is the library's only declared dependency, but `family`, `fam_*` and the commons must work
   without it.)
2. **One behaviour, two languages.** When a Node app needs the same function, its twin goes in
   `js/hoard-commons/<module>.js` (ESM, Node 18+, no npm dependencies), and both are tested against the same
   vectors in `tests/vectors/<module>.json` (`tests/commons/jsrun.py` runs the Node side).
3. **Windows first.** Paths with spaces and accents, `CREATE_NO_WINDOW` for every subprocess, retries on
   `PermissionError` when replacing files, `.exe` lookup, no POSIX-only calls without a fallback.
4. **No surprises for callers.** Functions document what they return on failure; network code takes a
   timeout and a size cap; nothing logs secrets.
5. **English** in code, comments and docstrings. No product names of other companies' assistants in code or
   commit messages.

## Modules

Each area has its own page with the full API, the copies it replaces (with paths) and a migration note per app.

| Area | Python | Node (`js/hoard-commons/`) | Page |
|---|---|---|---|
| Web | `web.urls`, `web.safety`, `web.blocks`, `web.robots`, `web.htmltext`, `web.meta`, `web.feeds`, `web.watch`, `web.fetch`, `web.browser`, `web.search` | `web.js` | [commons/web.md](commons/web.md) |
| Web fidelity (rebuilt site against its reference: normalized SSIM per checkpoint, scripted cases with checks, zones that differ) | `webfidelity` | — | [commons/webfidelity.md](commons/webfidelity.md) |
| Media | `proc`, `media.bins`, `media.ffmpeg`, `media.subs`, `media.stt` | `media.js` | [commons/media.md](commons/media.md) |
| Documents and search | `docs.textsearch`, `docs.chunking`, `docs.sniff`, `docs.pageranges`, `docs.vecmath`, `docs.citations`, `docs.textclean`, `docs.readers_lite`, `docs.pdfium`, `docs.imaging`, `docs.archives` | `docs.js` | [commons/docs.md](commons/docs.md) |
| Money, dates and personal data | `text`, `money`, `dates`, `idcheck`, `tracking`, `merchants`, `ics`, `bizdays` | `text.js`, `money.js`, `dates.js`, `idcheck.js`, `tracking.js`, `merchants.js`, `ics.js` | [commons/commerce.md](commons/commerce.md) |
| Notifications and mail | `notify_channels`, `fam_notify.Router`, `mail_helper`, `fam_mail.FaustusHelper`, `fam_mail.MailRouter` | in `hoard-link.js` | [commons/notify-mail.md](commons/notify-mail.md) |
| One world (traits of a character by moment, what was left behind) | `fam_world`, `ui/world.js` | `world.js` | [commons/world.md](commons/world.md) |
| Proposals (an agent's changes, kept or discarded one by one) | `fam_proposals` | `fam-proposals.js`, `proposals.js` | [commons/proposals.md](commons/proposals.md) |
| What the person keeps and discards, for the agents that propose | `fam_taste` | `fam-taste.js` | [commons/taste.md](commons/taste.md) |
| Compare (two versions of anything: what changed, in one line and piece by piece) | `fam_compare`, `ui/compare*.js` | `compare*.js` | [commons/compare.md](commons/compare.md) |
| Light and movement (keys, what travels, deciding, progress, and when not to animate) | `ui/motion.js`, the theme | `motion.js` | [commons/motion.md](commons/motion.md) |
| The model's queue (who waits for each call, its place and time, and stopping it) | `modelq`, `ui/modelq.js` | `fam-modelq.js`, `modelq.js` | [commons/model-queue.md](commons/model-queue.md) |
| Embeds (a thing of one app alive inside a document of another) | `fam_inlays` | `fam-inlays.js`, `embed.js` | [commons/embeds.md](commons/embeds.md) |
| What each agent changed, and undoing any part of it | `fam_undo` | `fam-undo.js` | [commons/undo.md](commons/undo.md) |
| Prose (does a text read as if a machine had written it, and a writer's own voice) | `fam_prose`, `fam_voice` | `prose.js`, `prose-voice.js` | [commons/prose.md](commons/prose.md) |
| App plumbing | `atomic`, `tokens`, `ids`, `sqlkit`, `paths`, `net`, `appconfig`, `lanes`, `waiting`, `guard`, `agentkit` (+ `agent_journal`), `service`, `bridge` | `server.js`, `express.js` | [commons/plumbing.md](commons/plumbing.md) |
| Materials (what each app accepts and delivers, its things, their previews and exports) | `fam_materials` | `materials.js` | [commons/materials.md](commons/materials.md) |
| Printed codes and the phone | `codes` (QR, Data Matrix, short codes), `phone` (private network, home network) | — | [commons/codes.md](commons/codes.md) |

Family services (who owns what, the tools, arguments, results and polling rules): [commons/services.md](commons/services.md).
Atlas shared projects through the Hub: [commons/workspace.md](commons/workspace.md).
The web service in the hub: [commons/web.md](commons/web.md#family-service-hub-facet-web).

The shared test vectors are in `tests/vectors/`; `tests/commons/` runs every vector against the Python module and,
when `node` is installed, against its Node twin.

## Skills for the agents that connect

`hoard_link/skills.py`. Faustus keeps a library of procedures (`skills/library/<slug>/SKILL.md`). An app names the ones
its work needs in a `skills` block of its `faustus-plugin.json`:

```json
"skills": {"slugs": ["blender-asset-production"], "tags": ["3d", "mesh"], "categories": [], "limit": 8}
```

`slugs` are taken as they are; the rest of the room (`limit`, 12 by default) goes to the published skills that share
most `tags` (or a category). With that block and nothing else, `make_agent_router` gives the app a `Shelf`
(`skills.auto`): the skills are copied to `<data>/skills/` with their text reference files, named at the end of the
instructions an agent reads on connecting, listed and read with `skills_list` / `skill_read` / `skills_refresh`
(answered by the router), returned as `"skills"` by `GET /api/agent/tools`, and offered by the MCP bridge as prompts
called `skill-<slug>`. The copy is what is served, so they are there with Faustus closed; the library is looked at again
when the copy is older than fifteen minutes, and a skill that was improved, added or dropped there follows. The library
is found through `fam_mail.faustus_dir`. `skills.make_router(shelf)` adds `GET /api/skills`, `GET /api/skills/{slug}`
and `POST /api/skills/refresh` for the app's own page. `skills=False` turns the whole thing off.

The person chooses on the app's skills page (`/api/agent/skills/page`, mounted by `make_agent_router`): what is on the
shelf and why (asked by the manifest, added, by affinity), the whole library with search, add, take away, read, refresh
and a form that writes a new skill into the library. The choices are `<data>/skills/choices.json` (`add`, `remove`).
Agents have the same through `skills_library` and `skills_assign`. A shelf with nothing on it adds nothing to the
catalogue. The hub's Skills tab (System) lists every app with what it carries and opens that page for any of them,
running or not (`hub/skills.py`: `/api/skills/overview`, `/api/skills/page?app=`, `/api/skills/app/<id>/...`,
`POST /api/skills/refresh`; tools `hub_skills_overview`, `hub_skills_library`, `hub_skill_read`, `hub_skills_assign`).

An app that builds its own tool list instead of using `make_agent_router` hands the same skills out through its MCP
bridge. `CatalogBridge` reads the shelf beside the app's data (it never looks the library up: the hub or the app keeps
the copy) and, when the app's catalogue brings no skills, adds `skills_list`, `skill_read`, `skills_library` and
`skills_assign`, the instructions and the prompts, and answers them itself. The Node bridge
(`createBridge` in `express.js`) does it from `<data>/skills/`, the folder beside the token file: `skills_list`,
`skill_read` and the prompts (`skillsDir: false` turns it off). The hub's tab marks the apps whose bridge does not do
it yet (their own bridge, or a copy of the shared code from before).

An MCP server an app wrote by hand takes one line: `skills.attach(server, "myapp", root=__file__)` anywhere after the
server object exists (`mcp` 1.x `Server` / `FastMCP`, 2.x `Server` / `MCPServer`): the same tools, instructions and
prompts, answered from the copy. A bridge that answers MCP's JSON-RPC itself uses `shelf = skills.raw("myapp",
root=__file__)`: `shelf.answer(method, params)` before its own dispatch and `shelf.extend(method, result)` on what it
returns. Both do nothing under pytest, with `HOARD_SKILLS=0` or with an empty shelf, and never raise.

An app that absorbed others keeps their old names as identities (`compatibility/<id>/faustus-plugin.json`, each with its
own `skills` block and its own data folder). The server an identity starts is the owner's `compat_mcp` module, which calls
`skills.attach(server, "<id>", root=<the identity's folder>, data_dir=<its data folder>)` for the module it serves, so an
agent that still connects by the old name receives that identity's skills. The Skills tab reads the program the manifest
starts in the owner's folder, or the file a placeholder default of the manifest names (Writer's Node adapter), and marks the
identity as handing its skills out when that program does. Writer's adapter (`electron/aibridge/skills.ts`) reads the same
copy: `WH_SKILLS_DIR` (the manifests pass `{DATA_DIR}/skills`), else `backups/skills` beside the token's folder.

## In the workshop

An app that runs a worker on this computer's GPU can send that same worker to a Spark (`hoard_link/workshop.py`, standard library only):

    from .hoard_link import workshop
    if workshop.available(memory_gb=30):
        workshop.run(["{python}", "{code}/worker.py", "{in}/request.json"], code=[worker_folder], files=[request, picture], out=folder,
                     needs={"gpu": True, "memory_gb": 30, "env": "torch"}, title="Mesh of the case", tell=lambda share, text: ...)

Its code travels as a package with its files, `{python} {code} {in} {out} {models}` are its places over there, also inside a `.json` it is given, and
its lines `@@{"progress": 0.4, "es": "...", "en": "..."}` are its progress. Prometheus queues it and keeps the limits of the machines; the files end
in `out`. `workshop.choices()` gives the option for a menu, empty while there is no workshop. For a job Prometheus already knows (`mesh`, `image`,
`transcribe`, `video`, `render`, `slice`) nothing of the app travels: `workshop.run_kind("mesh", [picture], {"resolution": 1024}, out=folder, tell=...)`.
Vulcan's generation from a picture works so.

## Words

[glossary.md](commons/glossary.md) has the names every app uses for the same thing, in Spanish and in English, the words to avoid and
how to write a label, an empty list or an error. `python scripts/check_texts.py ../"Kafka's Hoard"` reads an app's interface without
running it and lists the texts that exist in one language only, keys that are missing, `{names}` that do not match, and words or labels the
glossary changes. `--review` adds what a person should look at, `--list` prints every text and `--json` serves another script. It exits
with 1 when something fails. A line with `texts: ignore` in a comment is left out.
