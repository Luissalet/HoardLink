# Modes (facet `modes`)

A mode is one name for which apps are ready or asleep, which model servers run on the GPUs,
the sphere and who may interrupt. The Hub brings four, all editable: **Todo** (none), **Escribir** (Writer alone),
**Taller** (the workshop apps and ComfyUI) and **Trabajo** (the work sphere). Module `hoard_link/hub/modes.py`, page
Automation, **Modes** (`#hub/modes`, `ui/modes_page.js`), and Ctrl K on any page, store `<data>/modes.json`.

`home` is kept with the mode and Home does not change with it. `home.blocks` were the pieces of the [Desk](desk.md): `back` (since you left), `resume` (where you left it), `news`
(what can be done now), `night`, `suggestion` and `time` (the timeline); an empty list is everything. System → State does not
change with the mode.

The editor has the apps, the launch groups, the sphere and who may interrupt, and folded: when it goes in by itself, what the Desk shows with it, and the
models and servers. **What it would do now** says it before entering.

## Entering

The page and the notices change at once; apps and models follow on a worker (`applying: true`).

1. The sphere of the mode.
2. `apps.open` (with their window), `apps.prepare` and the launch groups of `apps.groups` start if they are not running.
3. What the previous mode had started and this one does not want stops, unless it is in use.
4. `apps.sleep` stops; `"*"` is every other app. An app stays when it is in use, on the keep-alive list, on another machine,
   cannot be started from here or serves the others (memory, voice, embeddings; naming it does put it to sleep).
5. `models.services` start on their GPU with their lease; those in `models.free` stop unless their queue has work;
   `models.ollama` are loaded.

*In use*: an open window, a GPU lease, `busy` in its own health answer, or a call from an agent or another app in the last
ten minutes. When it cannot be known, it counts as in use.

While it sleeps, nothing automatic wakes an app (keep-alive, rules, restore); an explicit start does.

## Leaving

Choosing `todo` undoes only what the mode did: apps and servers it started stop if nobody uses them, the ones it put to
sleep or freed come back, the sphere returns unless the person chose another one meanwhile. What was already running is not
touched. From one mode to another nothing that both want is restarted. The session is written before each step, so a Hub
that restarts in the middle still knows what to undo.

## Who may interrupt

`interrupt.who`: `all`, `apps` (those in `apps`, plus the topics in `topics`, whoever sends them) or `none`. `urgent: true` lets
urgent notices through. What waits is held as `mode`; on leaving, what would have interrupted and still matters is told in a
single notice, and the summary carries it.

## Entering by itself

Off unless the person asks for it. `enter.hours` enters when a window begins and leaves when it ends; leaving by hand is
respected until the next one, and a mode chosen by hand is not left by the clock. `enter.apps` enters when one of those apps
opens and, with `leave_with_app`, leaves when it closes.

Routes and tools: [modes and summaries](../commons/modes-and-summaries.md).
