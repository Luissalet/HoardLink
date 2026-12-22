# What the agents did, and undoing it

An agent writes in an app; the person looks at what changed, with its before and after, and takes back any of it: one place,
one thing, one job, one agent, a stretch of time, or everything since an hour. Later edits are seen and left alone. An undo is
undone like any other change.

Code: `hoard_link/fam_undo.py` (the engine of an app), `hoard_link/agent_journal.py` (the file), `hoard_link/hub/changes.py`
(the Hub joins every app), `hoard_link/hub/ui/changes*.js` (the page). Node: `js/hoard-commons/fam-undo.js` (the record) and
`hoard_link/hub/changes_remote.py` (the engine for it). Tests: `tests/commons/test_fam_undo.py`, `tests/hub/test_changes.py`,
`tests/hub/test_changes_node.py`, `tests/hub/test_changes_browser.py`.

## The record

There is one: the write journal of [accountable agents](accountable-agents.md) (`<data>/agent_journal.jsonl`), plus the
proposals the person kept (`<data>/proposals.db`, [proposals](proposals.md)). In an app that keeps proposals, each write of an
agent is read twice with the app's own `load`, before and after, and its line also says

| field | |
|---|---|
| `changes` | the steps: `{uri, op, path, label, before?, after?, position?, anchor?, back?}`. A missing `before` or `after` is «nothing there». A text gives a step per passage, found from the old text (`anchor`) and from the new one (`back`). `op` is `set`, `insert`, `delete` or `order` (`<list>/@order`, with the ids before and after) |
| `changes_file`, `count` | steps over 96 KB live in `<data>/agent_changes/<name>.json.gz` and the line keeps how they begin |
| `titles` | the name of each thing |
| `seen` | `all`: the app listed the tool in `rehearse`, so `load` shows everything it writes; `part`: the steps are what could be seen; `none` |
| `outside` | the tool has `openWorldHint`: something may have left this computer |

An undo is a line too: `{"kind": "undo", "op", "links": [[line, step, [own steps]]], "changes": [...]}`. What a step of a line
means now is read from the newest line back, so undoing an undo is redoing. Before touching a thing the app writes
`{"kind": "undoing", "net": …}`; if it dies in between, the next reading compares every place with both values and writes down
what really happened, and the same `op` asked again finishes the rest.

## An app

With `proposals.kind(...)` there is nothing to write: `make_agent_router(proposals=…)` and `family.install_fastapi(proposals=…)`
record, list and undo. Worth adding:

- `proposals.tools(…, rehearse={…})`: tools that write nothing but what `load` shows are undone completely; the others say
  `partly`.
- `proposals.tools(…, creates={"deck_create": "deck"})`: tools that make a whole thing (otherwise a fresh ULID tells). To take
  it away the type needs `kind(…, whole=True)`. A tool that may find the thing already there gives a function of its answer
  and its arguments: the type when it made it, `""` when it wrote nothing, `None` when it changed one that was not read before (the line then says
  that there is no record, instead of offering to delete what was there).
- An app that only finds out what a call touches when it writes (a JSON file with everything) says how the thing was at that
  moment: `proposals.changes.was(uri, document)` in Node, `watch.docs[uri] = document` in Python. Cook and Home do.
- `kind(…, made=lambda ctx, id: seconds)` (Node: `made: (id) => seconds`): when a thing was made, for ids that do not carry a
  time. Then no tool has to be named in `creates`: what was made after the call began was made by it.
- `proposals.tools(…, near=lambda name, arguments: [uris])`: what a call may change without naming it, such as the trips that
  a pasted booking may fall into. It is read before the call, for the record only.
- `ann(open_world=True)` on what leaves this computer. It is said before it is used (`x-undo: no` in the catalogue, `why: sent`
  in the lists).
- `with proposals.changes.recording(tool=…, agent=…, session=…, reason=…, uris=[…]):` around the moment a background job writes.
- `undo` / `capture` / `track` hooks still work, and are used when the tool is not in `rehearse`. A tool that is rehearsed but
  also writes something `load` does not show keeps its own `undo` with `proposals.tools(…, own_undo={"doc_update"})`.

Routes, with the app's token: `GET /api/agent/changes`, `POST /api/agent/changes/plan {select, choices}`,
`POST /api/agent/changes/apply {op, select, choices, digest}`. The Hub is the one that calls them.

A Python app with its own server (neither the agent router nor FastAPI) does two things: it runs each call through
`proposals.changes.around(name, arguments, run, agent=…, session=…, reason=…, read_only=…)`, and answers
`fam_undo.serve(proposals.changes, method, path, query, raw)` after looking at its token. Without the routes the Hub lists what
its agents did and says that the app is too old to undo it.

An app whose `DATA_DIR` is not the folder with `agent_journal.jsonl` and `proposals.db` says where they are, from there, in
`x-family.record_dir` (Writer: `".."`).

**In Node** there is nothing to write either: `makeAgentRoutes({ ..., proposals })` keeps the same journal and adds the routes.
`creates` goes in `proposals.tools(TOOLS, { rehearse, creates })` and a job is wrapped in `proposals.changes.recording({ tool,
agent, session, reason, uris }, work)`; a route that runs tools on its own calls `proposals.changes.around(name, args, { agent,
session, reason }, annotations, run)`. The app does not work an undo out: `GET /api/agent/changes` answers `reckons: "hub"`, and
the Hub does it over the app's files with the same engine, through `GET …/thing?uri=` (a thing whole), `POST …/put` (one place,
only if it still holds what was read) and `POST …/note` (the lines of the undo). An app without proposals keeps who wrote and
why, and nothing to take back.

**What clashes.** Taking a step back needs its place to hold what the step left. If somebody changed it later the step waits:
`leave` (default), `merge` (word by word, only what the step did goes; offered when both did not touch the same words), `force`
(as before; what came later is lost, and can be brought back by redoing) and `also` (undo the later agent's change first). A
step whose place is gone, or hidden under a later agent's change, does nothing and keeps standing.

## The Hub

Times are seconds since 1970; ISO dates, `18:00`, `ayer 18:00`, `2h` and `3d` are read too. Reading and previews admit the Hub's
page or any family token; undoing, the Hub's page or its own token.

| | |
|---|---|
| `GET /api/changes?since=&until=&app=&uri=&project=&agent=&session=&q=&state=&limit=&before=` | what agents did, the newest first, also in stopped apps |
| `GET /api/changes/groups?by=thing\|job\|agent\|time&…` | the same, gathered; each group has the `select` that undoes it |
| `GET /api/changes/one?id=` | one change with its whole texts |
| `GET /api/changes/count?since=` | counts, for a badge |
| `GET /api/changes/last` | what Ctrl Z would undo now, and what came after it and cannot be |
| `POST /api/changes/plan` | the preview: `ids` (`<app>:<line>` or `<app>:<line>#<step>`), `uri`, `app`, `project`, `agent`, `session`, `since`, `until`, or `to` (leave it as it was then); `choices` by clash |
| `POST /api/changes/undo {plan, op, choices?}` | does it. Every app is looked at again first: if anything changed since the preview nothing is touched and the answer is 409 with the new one |
| `GET /api/changes/op?id=` · `POST /api/changes/op {id, action}` | how it went; `resume` one that was cut, `leave` it, or `redo` |

A line: `{id, app, app_name, at, agent, session, tool, reason, what: write|kept|undo, state: active|undone|partly, undo:
yes|partly|no, why, count, things: [{uri, title}], steps: [{n, uri, op, path, label, before, after, undone}]}`.
`why`: `sent`, `no_record`, `seen_only`, `cannot_delete`, `cannot_restore`, `too_large`.

A preview: `{plan, counts, things: [{uri, app, title, lines, result: [{op, path, label, now, then, context?}], conflicts:
[{id, label, before, after, now, merged?, by: {who, agent?, id?, at?}, options}], settled, gone}], cannot: [{id, why, tool, reason}],
yours}`. `settled` are the clashes that already have
a `choice`, so that it can be another. `yours`, with `to`, is what changed since that hour and no agent did: it stays; `copy` says there is a backup from
before, which the desk can bring back.

The undos asked here are kept in `<hub data>/undo.db`. An undo over several apps that is cut goes on by itself if the Hub comes
back within a quarter of an hour, and otherwise waits to be resumed or left.

Events: `changes.undone {op, title, things, undone, left}`, `changes.cut {op, title}`; each write still sends `agent.write`.
Tools: `hub_changes`, `hub_undo_plan`, `hub_undo`, `hub_undo_status`. An agent undoes what it did itself; what others did is left
ready and the person confirms it in the Hub.
