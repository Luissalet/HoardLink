# Proposals: the changes of a job, kept or discarded one by one

An agent works on a branch of an app's data. It reads the real thing, but what it changes is stored apart as
differences (`<data>/proposals.db`). Nothing is copied and nothing is applied until the person keeps a change.

Code: `hoard_link/fam_proposals.py` (Python), `js/hoard-commons/fam-proposals.js` (Node), the web element
`js/hoard-commons/proposals.js` (canonical text in `hoard_link/proposals_element.py`) and the Hub's
`hoard_link/hub/proposals.py`.

## In one minute

- A **proposal** groups the changes of one job about one thing (`hoard://app/type/id`).
- A **change** has a place (`path`), `before`, `after`, one sentence of reason and a status:

| Status | Meaning |
|---|---|
| `pending` | waits for the person |
| `kept` | written with the app's own function; can be undone |
| `discarded` | touched nothing; can be undone |
| `stale` | what was underneath changed and it no longer fits (`stale_reason`); goes back to `pending` by itself if it fits again |

- An app gives **two functions per type of thing**: `load` (the thing as a JSON document) and `apply` (put a value in a
  place). The shared code does the rest.
- Write tools are **not rewritten**: they are rehearsed inside a transaction that is always rolled back, and the
  difference between before and after becomes the changes.

## Shapes

A proposal (lists carry the same without `changes`):

```json
{"id": "01KD3Q8Z7M0V4T", "app": "cicero", "uri": "hoard://cicero/deck/01KA", "title": "Quarterly results",
 "revision": "9f2c41d07ab3", "request": "Bring it down to eight minutes", "summary": "I drop two slides",
 "agent": "faustus", "session": "run-42", "status": "ready",
 "counts": {"total": 10, "pending": 5, "kept": 3, "discarded": 1, "stale": 1},
 "created_at": "2026-12-21T23:10:00Z", "updated_at": "…", "ready_at": "…", "url": "/decks/01KA", "changes": []}
```

`status`: `open` (the agent is still adding), `ready` (shown to the person), `closed` (nothing pending), `withdrawn`.
An `open` proposal with changes that nobody touches for 15 minutes becomes `ready` by itself.

A change:

```json
{"id": "01KD3Q8Z7M0V4T-3", "n": 3, "uri": "hoard://cicero/deck/01KA", "op": "set", "path": "slides/01KB/notes",
 "label": "Slide 3, notes", "anchor": {"quote": "Sales grow 12 %.", "prefix": "…", "suffix": "…", "start": 118},
 "before": "Sales grow 12 %.", "after": "Sales grow 9 %.", "position": null, "reason": "Table 2 says 9 %",
 "depends_on": [], "status": "pending", "stale_reason": null, "current": null, "tool": null, "arguments": null,
 "decided_at": null, "decided_by": null, "undoable": true}
```

- `op`: `set`, `insert` (a new item), `delete` (an item out) or `call` (a whole tool call, run when it is kept).
- `path`: a place by ids, never by position. In a list of items with `id`, `<list>/<id>/@after` is the id of the item
  before it (`null`: first), which is how an order is proposed. A `/` inside an id is written `%2F`.
- `anchor`: only for a **passage** of a text. It is found by its content (quote and context), so it survives edits in
  the rest of the text. An empty `quote` is an insertion point.
- `insert`: `after` is the whole item, `position` is `{"after": "<id>" | null, "index": n}`.
- A file is `{"$blob": "<sha256>", "name", "bytes", "mime"}` with its content in `<data>/proposals/<sha256>`
  (`proposals.add_blob(data)`, `proposals.blob_path(value)`).
- `stale_reason`: `changed`, `gone`, `ambiguous` (several equal places), `already` (it is already so), `dependency`.
  `current` is the value there is now.
- **An app that stops while it keeps**: what it is about to write is noted first, so at the next start each change is either
  kept, with its undo and in its decision, or waiting. A stored call leaves nothing to compare: it is `stale` with `already`
  and is not run again unless it is kept by itself. Undoing again finishes an undo that was cut.

## Routes, the same in every app

| Route | Does |
|---|---|
| `GET /api/family/proposals?uri=&status=&limit=` | list with `counts`; without `status`, those `ready` and `open` |
| `POST /api/family/proposals` `{uri, request, title?, agent?, session?, changes?}` | open one |
| `GET /api/family/proposals/<id>` | whole, its changes checked against the data now |
| `POST …/<id>/changes` `{changes}` · `/ready` `{summary?}` · `/withdraw` | add, hand over, withdraw |
| `POST …/<id>/decide` `{keep?, discard?}` | each a list of ids or numbers, or `"all"` |
| `POST …/<id>/undo` `{changes?}` | without `changes`, the last decision; `"all"`, everything kept or discarded |
| `GET /api/family/proposals/document?uri=&whole=1` | the thing as the app reads it (`load`), without a proposal |
| `POST /api/family/proposals/document` `{uri, document, request, title?, agent?}` | propose what turns the thing into that document (the same thing read at another moment, as in a backup): one change per difference, ready to decide; `{empty: true}` when nothing differs |
| `GET /api/family/proposals/blob/<sha256>?mime=` | the content of a proposed file |
| `GET /api/family/proposals.js` | the web element |

To keep only some of a change, `POST …/<id>/changes` with the same `path` (and `anchor`, for a passage), the mixed value in `after` and
`"split": false`: it takes the place of the waiting one, and then it is kept like any other. `<hoard-proposal>` does it from its «Compare»
(`compare.md`).

A decision answers `{"ok", "kept", "also_kept", "discarded", "also_discarded", "stale", "failed", "proposal"}`. What a
kept change depends on is kept too; what depends on a discarded one is discarded too; undoing brings them back together.
Besides the ones given in `depends_on`, a change depends on a new item of the same proposal when it lives inside it, moves
something behind it or names its id (8 characters or more) in its new value.
After writing, the place is read again: when the value is not there or what was there still is, the change goes in `failed` with
`not_kept` and waits as before. Something emptied may be kept as nothing, and a value may be kept the app's own way (spaces, capitals).

A change that no longer fits touches nothing and is listed in `stale`. Undoing a kept change that was edited afterwards
answers 409 `conflict` and leaves the edit alone. Passages of one text kept together are written in one go.

## Adopting it (Python)

```python
from .hoard_link import fam_proposals

def load(svc, deck_id):                     # dicts, lists of items with "id", values; None when it does not exist
    deck = store.deck_view(svc, deck_id)    # leave out what changes by itself (revision, dates, counters)
    return {"title": deck["title"], "slides": [{"id": s["id"], "title": s["title"], "notes": s["notes"]} for s in deck["slides"]]}

def apply(svc, ref, value):                 # ref.id, ref.path, ref.parts, ref.op, ref.after; value is MISSING when deleting
    if ref.parts == ("title",):
        store.update_deck(svc, ref.id, {"title": value}); return
    slide_id = ref.parts[1]
    if len(ref.parts) == 2:
        if value is fam_proposals.MISSING: store.delete_slide(svc, ref.id, slide_id); return
        return "slides/" + store.reinsert_slide(svc, ref.id, value, after=ref.after)["id"]     # the path, if the id changed
    store.patch_slide(svc, ref.id, slide_id, {ref.parts[2]: value})

proposals = fam_proposals.Proposals(data_dir, app="cicero", ctx=lambda: app.state.services, sandbox=lambda svc: svc.db.tx())
proposals.kind("deck", load=load, apply=apply, title=…, label=lambda doc, path: …, url=lambda id, path: f"/decks/{id}")
proposals.tools(TOOLS, call=lambda svc, name, args: call_tool(TOOLS, svc, name, args, cap=False),
                rehearse={"slide_update", "slide_add", "deck_get"}, covers={"decks", "slides", "revisions"})
fam_proposals.install_fastapi(app, proposals)
router = make_agent_router(..., proposals=proposals)
```

`apply` should call the functions the interface already uses, so that revisions and checks stay the app's. `read(ctx, ref)`
(optional) reads one place when loading the whole thing is expensive; it returns `MISSING` when there is nothing.
`whole=True` says that `apply` also creates and deletes the thing itself (empty path); a tool that makes a new thing then
opens a proposal about it, and `apply` returns its id.

- An `apply` that adds an item should give it the id it was proposed with. When it cannot, it returns the new path, and the
  waiting changes that depend on the item follow it; a later tool call that names the old id does not find it.
- An app that edits one JSON document and stores it whole has `apply` in one line with
  `fam_proposals.place_in(doc, ref.parts, value, ref.after)` (`placeIn` in Node).
- `proposals.within(proposal_id, lambda ctx: …)` runs a read with the waiting changes in place and keeps nothing: a preview
  of how the thing would look, with the app's own renderer.
- An app whose data opens after its routes are wired gives a function instead: `proposals=lambda: svc.proposals`, or
  `lambda request: …` in `make_agent_router`.
- An app wired with `family.install_fastapi` passes `proposals=` there: routes, tools and calls are done, and its
  `proposals.tools(rehearse=…, covers=…, things=…)` needs neither the list of tools nor `call`.

A long text is cut into one change per sentence. An app that knows better gives `split(path, before, after)`: it yields
`{"start", "end", "after", "label"?, "reason"?}` over `before`, in order and without overlaps (one change per element of a page,
per paragraph of a chapter), or `None` to leave it to the usual cut. `needs(change, waiting)` returns the ids of other waiting
changes that one cannot do without (the style a new element uses): keeping it keeps them too.

Node is the same with camelCase options: `createProposals`, `proposals.kind`, `proposals.tools`,
`installProposals(app, proposals)` and `makeAgentRoutes({ …, proposals })`. `load`, `read`, `apply` and `propose` may return
promises; `sandbox` is synchronous. The work of one app goes through one queue.

## A normal call, as a proposal

A write goes into a proposal when it carries `X-Hoard-Mode: propose` (the MCP bridge sends it with
`HOARD_AGENT_MODE=propose`), `"mode": "propose"` in the body of `/api/agent/call` or the reserved argument
`_mode: "propose"`; when it names one (`X-Hoard-Proposal`, `"proposal"`, `_proposal`); or when the same session
(`X-Agent-Session`, or `hoard/session` in the `_meta` of an MCP call) called `proposal_open` and has not handed it over with `proposal_ready`. Without an id it goes to the
open proposal of that session, or a new one is opened with the call's `reason`. `_mode: "apply"` runs it directly.

1. **Rehearsal**, for the tools listed in `rehearse`: a transaction is opened, the pending changes of the proposal are put
   in place, the tool runs, the document is compared and everything is rolled back. The agent gets the tool's normal
   answer plus `"proposal": {"id", "changes", "pending", "applied": false}`. Listed reads also see the branch.
2. **Stored call**, for everything else: the call is one `call` change and runs when it is kept. The agent gets
   `{"proposed": true, "proposal": {…}}` and no result. Its arguments are checked against the tool's schema when it is
   proposed. It can be undone when the tool has an `undo` hook.

An app that has not adopted proposals refuses such a write with 409 `proposals_unsupported`; it does not apply it.

What it cannot do:

- Only the app's **database** is rolled back. A tool that writes files, starts a thread, asks a model or another app, or is
  asynchronous must not be in `rehearse`. Inside a rehearsal `family.emit` is silent and `family.call`, `chat` and
  `stream_chat` stop it (the call is then stored whole); files and threads are not detected.
- With `covers` (Python), a rehearsal that writes to a table outside the list is stored whole instead of losing the
  write. A delete that cascades counts as a write to each child table: list those too. Without `covers`, and always in
  Node, the list of tools is the app's responsibility.
- The database is held while a rehearsal lasts: list quick tools only. `fam_proposals.rehearsing()` tells the app that it
  is in one, in case it keeps something in memory.
- An app without such a transaction (its data lives in a window, or behind promises) gives `propose(ctx, name, arguments)`
  (`propose(name, args, who)` in Node), which returns the changes a call means, in the shape of `proposal_add` or as
  `{"uri", "changes"}`, or `None` to store the call whole.
- A stored call shows no «after», only what it would run with, and later calls do not see its effect.
  `says(name, arguments)` in `proposals.tools` words it for the person instead of the tool's description.
- A proposal opened by a normal call is for what its `reason` says; without one, for what `says` says, and with neither it
  carries the names of the places it changes (`label`). The name of the tool is never shown.

## Common tools

`proposal_document` reads the thing as its changes address it: without `path`, its **tables** (every list whose rows have an
`id`, with its path, columns and number of rows) and, if it is short, the whole document; with the `path` of a table, a page
of its rows (`offset`, `limit` up to 1000). Also `GET /api/family/proposals/document?uri=&path=&offset=&limit=`. It is what
lets Nightingale open the table inside any thing of any app and send the edited cells back as a proposal: nothing to write
in the app beyond `load` and `apply`.

`proposal_open`, `proposal_add`, `proposal_ready`, `proposal_list`, `proposal_get`, `proposal_decide`, `proposal_undo`,
added by the shared router. Their catalogue entries carry `"x-common": "proposals"`, so whoever joins the catalogues of
several apps can show them once.

In `proposal_add`, `path` and `after` are enough: the app fills in `before`, the anchor and the label. `quote` picks a
passage; a long text without `quote` is split into one change per sentence (`"split": false` keeps it whole).
A `path` that is not there answers with the ones that are, next to it: the ids of that list and how each item begins.
`uri` in `proposal_open` and `proposal_document` also takes the bare id that the app's own tools give.
`"op": "delete"` takes an item out; a `path` to an id that does not exist inside a list, with an object in `after`, is a
new item (`position: {"after": id}`).

## In the Hub

`hoard_link/hub/proposals.py` joins the proposals of every app. It reads the `proposals.db` of the apps on this
computer, also when they are stopped; an app that runs on another machine is asked in the background and its last
answer is kept.

| | |
|---|---|
| `GET /api/proposals?status=&app=&uri=&limit=` | `{ok, counts: {proposals, pending}, apps, proposals}`, the latest first; `ready` ones without `status` |
| `GET /api/proposals/count` | `{ok, proposals, pending, by_app}`, cheap, for a counter |
| `GET /api/proposals/<app>/<id>` | whole; `"checked": false` when the app is stopped and the statuses are the last ones it left |
| `POST /api/proposals/<app>/<id>/decide` · `/undo` · `/changes` | as in the app, which is started when it is stopped |
| `GET /api/proposals/<app>/blob/<sha256>?mime=` | a proposed file, also when the app is stopped |
| `GET /api/proposals.js` | the web element; `<hoard-proposal proposal="<id>" endpoint="/api/proposals/<app>">` works in the Hub's pages |

Each entry adds `app_name`, `app_state` (`running`, `stopped`, `remote`) and `open`, an address for `POST /api/open`.
Tools: `hub_proposals`, `hub_proposal_get`, `hub_proposal_decide`, `hub_proposal_undo`.

`POST /api/apps/<id>/call` and `hub_call_app` carry `mode` and `proposal` (and the headers) to the app. The Hub looks at
the app's catalogue first: one without `proposal_open` gets no write (`proposals_unsupported`), since an older copy of
the shared code would apply it.

## What is learned from the decisions

`decide` takes `why` (the person's words), and `POST …/<id>/why {why, changes?}` adds it afterwards: to those changes, or to the
whole last decision. Undoing a change takes its reason away. A change the person edits by hand
within three days of keeping it gets `corrected`, the value they left. The Hub learns from all of it what they usually keep: the
answers to `proposal_open` and `proposal_add` bring `preferences` and `reconsider` for the agent ([taste.md](taste.md)).

## Before the person sees it

When the text of a change reads as if a machine had written it, the answer to `proposal_add` (and to a write call kept as a proposal) brings
`prose`: `{"places": ["[1] «…»: Di lo que es."], "attempt": 1, "of": 2, "do": "…"}`, with the rules of [prose.md](prose.md) and the kind of
writing of the thing. The agent adds those changes again and the new ones take the place of the first. Twice at most for a proposal, only
about words that were not there before, and nothing is held back. An app that has no `fam_prose` / `prose.js` says nothing.

## Events

`proposal.ready` `{proposal, uri, title, request, agent, pending}`, `proposal.changed` `{proposal, uri, counts}` after each
decision and `proposal.closed` `{proposal, uri, status}`.

## Several things in one page

A proposal may change several things (`uri` on each change). In a list or a room, watch the page once and say what each row
is; the marks of one thing never show on another:

```html
<hoard-proposal uri="hoard://homehoard/room/r1" brief></hoard-proposal>
<li data-proposal-uri="hoard://homehoard/item/i1" data-proposal-path="*">Drill</li>
```

`data-proposal-path="*"` shows every change of that thing in one element. With `brief`, the panel lists only the changes that
no element of the page shows in its place, and its Next button (J) goes through the others; the changes of other things stay folded
under one line while the page has something of its own to show. Listen to `hoard-proposal-select` to open the thing of the change that
Next reached.

A new item is marked on the one it goes behind, or on its list. An app that already draws it before it is kept (a dashed highlight in
the text) puts the path of the new item there, and only that place is marked.

`hoardProposals.describe = (value, change) => string | Node | null` says how the app's own values read (a figure, a new item); where it
says nothing for both sides the change keeps its word by word comparison. The elements carry their styles as constructed sheets, so a page
with a strict `style-src 'self'` needs no exception.
