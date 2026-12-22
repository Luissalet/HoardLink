# Resumable errands (facet `flows`)

`hub_flow_begin`, `hub_flow_get` and `hub_flow_resume` run an errand («encargo»): steps across apps, in order,
through the Hub (the same path as `hub_call_app`), with every step's state on disk (`data/flows.json`, up to 200,
evicting completed errands first and skipping those currently executing).

```json
{"flow_id": "ensayo-reunion", "scope": {"sphere": "work", "project": "demo"},
 "origin": {"view": "search", "hash": "#hub/search?q=acta", "label": "acta"},
 "steps": [
  {"id": "minutes", "app": "talos", "tool": "minutes_from_segments", "arguments": {"language": "es"}},
  {"id": "deadline", "app": "kafka", "tool": "deadline_from_agreement",
   "arguments": {"payload": {"key": "acuerdo-a", "agreement": {"source": {"$result": "minutes"}}}}}]}
```

* `{"$result": "<step id>"}` anywhere in the arguments is replaced by that step's confirmed result: its `Ref`
  (`{uri, revision, locator?}`) when the receiver answers one, else the whole result. A step that uses another
  needs it (`needs` is filled in); only earlier steps can be needed.
* Each step's `request_id` is fixed, using the supplied string or `<flow_id>.<step id>`. The Hub adds `v: 1`, `flow_id`, `request_id`, `scope`
  and `project` to the arguments unless they are there, so a receiver on the family delivery contract
  (SIGUIENTE-HUB «Contrato común») recognises a repeated delivery.
* States: `waiting`, `running` (sent, no answer kept), `done` (`result`), `pending` (`job_id`), `failed` (`error`,
  `retryable`), `needs_confirm`, `blocked`. «Sent» is written before the call.
* `hub_flow_resume`: a `running` or `pending` step is asked back with `family_delivery_get({request_id})` first
  (`done` takes that result, `pending` waits, `missing` sends it). A receiver without that tool is not written to
  twice on a guess: the step stops at `needs_confirm` until the resume lists it in `confirm`. A call that never
  reached the receiver (down, refused, unknown tool, HTTP 4xx, `{ok: false}`) is `failed` and retryable; a timeout
  or cut connection counts as possibly delivered.
* The answer: `{ok, flow_id, state, steps, next?, last_done?, origin?, return_url?}`; `hub_flow_get` without
  `flow_id` lists the latest errands. `GET /api/flows[?flow_id=]` is the same for the Hub page or a family token.

## Today and recovery

Today shows up to three unfinished errands first. Show all includes completed errands. Expand an errand
to inspect its steps, open a result with its locator, or return to its saved Hub page. Reading progress
does not start any apps. An app that needs starting asks before opening. If the destination cannot open
the exact item and the Hub has a memory page, the result opens there.

`hub_flow_get({unfinished: true, limit: 20})` and `GET /api/flows?unfinished=1&limit=20` filter before
limiting (1–200, default 20). Summaries have `apps`, `completed`, `total`, `updated` and optional `busy`.
The outer `total` counts matching errands. Omit the filter to include completed work.

`POST /api/flows/resume` (Hub page or Hub token) and `hub_flow_resume` take
`{flow_id, expected_updated?, confirm?}`. Pass the last observed `updated` value to avoid replaying a stale
action. A changed version returns `changed: true` and an active execution returns `busy: true`, both without
sending anything. Retrying a begin with a different project, scope, step or dependency returns `flow_mismatch`.

A server error or mismatched receipt leaves the step unconfirmed. When the original tool accepted no
request id, a missing receipt cannot establish that the call failed. Check the destination before confirming
an individual resend. Receivers implement their own receipt storage and deduplication.

`POST /api/flows` (Hub page or Hub token) starts an errand with the arguments of `hub_flow_begin`; "Send to..." in
Search and Home uses it with one step. An errand may carry a `title` (up to 200 characters), shown instead of its id.
`POST /api/flows/discard {flow_id}` and `hub_flow_discard` take an errand off the list, finished or not: what its steps
did in the apps stays done, and one that is running answers `busy`. Automate → Under way (`#hub/work`) shows them on top of the
work of each app, and `#hub/flows` lists every errand on its own; `#hub/flows?flow_id=…` opens one.

## Receivers

A step resumes without asking for confirmation when its receiver answers `family_delivery_get`. On 13-12-2026 the
running apps that take a `request_id` and answer it were: atlas, cicero, coase, cookhoard, daguerre, dantzig, darwin,
galton, gamerhoard, hermes, homehoard, hyde, hypatia, jobhunter, kafka, ledger, links, maxwell, mercator, mopple,
nightingale, nikias, people, phidias, pygmalion and talos. Dantzig's tools reach the proxy through its shared route
(`/api/agent/tools`, `/api/agent/call`); Mopple answers for `mopple_link_revision` and
`mopple_record_procedure_example`. Tools that take a `request_id` without a receipt lookup yet: heron's CAD tools (also
through vulcan) and the timeline edits of prospero and lumiere; their steps stop at `needs_confirm` after a lost answer.

Checked live on the running Hub: three two-step errands (dantzig then mopple, mopple then dantzig, and hermes running
on a Spark then mopple), each cut after the first write with the Hub's record left as `running` and no answer kept.
`hub_flow_resume` asked `family_delivery_get`, took the first step as done (attempts 1), sent the second once, and a
second resume sent nothing; each receiver held one receipt and one record. The test data was removed afterwards.
