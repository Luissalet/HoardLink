# Resumable errands (facet `flows`)

`hub_flow_begin`, `hub_flow_get` and `hub_flow_resume` run an errand («encargo»): steps across apps, in order,
through the Hub (the same path as `hub_call_app`), with every step's state on disk (`data/flows.json`, the last 200).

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
* Each step's `request_id` is fixed: `<flow_id>.<step id>`. The Hub adds `v: 1`, `flow_id`, `request_id`, `scope`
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

Tests: `tests/hub/test_flows.py` (an errand cut after the second of four steps goes on without sending twice; a
lost answer asked back; an unanswerable receiver stops at `needs_confirm`).

## Still to do

* Receivers: `family_delivery_get` and the idempotent `request_id` handling live in each app (E01–E45 of
  SIGUIENTE-HUB); until a receiver has them, a lost answer to it stops at `needs_confirm`.
* The Hub page has no errand view yet: Hoy and Buscar could list open errands (`hub_flow_get`) with «continuar»
  on the first step left and the `return_url`.
* Launchers receiving `{uri, locator, action, exact, memory_page}` (piece 4) is still per app.
