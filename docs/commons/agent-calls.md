# Calls of an agent to the apps

An agent reaches every app through two tools of the Hub: `hub_call_app` makes one call and `hub_call_many` makes several in one.
Code: `hoard_link/hub/call_many.py`, `hoard_link/hub/call_check.py`. Tests: `tests/hub/test_call_many.py`.

## Several calls in one

```json
{"reason": "Put the order away", "calls": [
  {"id": "order", "app": "cook", "tool": "receipt_read", "arguments": {"text": "…"}, "keep": ["id", "lines"]},
  {"app": "cook", "tool": "pantry_set", "each": "$order.lines", "arguments": {"item": "$each.name", "qty": "$each.qty"}},
  {"app": "ledger", "tool": "expense_add", "arguments": {"amount": "$order.total", "note": "Order ${order.id}"}},
  {"tool": "hub_agenda", "arguments": {"to": "+30d"}}
]}
```

- They run in order. Without `app` the tool is one of the Hub.
- **Using an earlier answer.** `"$1.id"` is what call 1 answered at `id`; `$last` is the previous call and `$order` the one with `id: "order"`.
  A number goes into a list (`$1.items.0.id`) and `*` goes through all of it (`$1.items.*.id` is a list). Inside a longer text,
  `${order.id}`. For an app, the path starts in its result. `$5.99` in a text stays a price.
- **Repeating.** `each` is a list, or a reference to one. Each element goes on top of the arguments, or where `"$each"` and `"$each.field"` say.
- **When one fails** the rest go on. What needed it is left undone and says so (`skipped`). The outer `ok` means the list was worked
  through; `done`, `failed` and `skipped` count, and only what does not say `ok` is to be repeated. `stop: true` ends at the first failure.
- **Short answers.** All the answers share some 16,000 characters: empty fields go, and long texts and lists are cut with `…`. `keep` picks fields of
  one answer and `full: true` gives everything.
- `reason`, `mode: "propose"` and `proposal` hold for every call. Each one is made as if it were alone: same permissions, its own line in the
  journal of the app, its own undo.
- Up to 40 calls, 200 with their repetitions, and `timeout_s` for all of them (300 by default, 900 at most). `hub_call_many` and
  `hub_lifecycle` cannot go inside.

## What is checked around a call

Both tools look at the same three things. The calls between apps, the rules and the Hub's own calls are not touched.

- **The arguments exist.** An app that ignores what it does not know answers ok to `{"item": "eggs", "quantity": 12}` and keeps one egg, because
  the argument is `qty`. A call that changes something is not sent when a name is not in the schema of the tool:
  `{"ok": false, "code": "unknown_arguments", "unknown": ["quantity"], "did_you_mean": {"quantity": "qty"}, "takes": […]}`. A read goes on and says it in
  `notes`. The catalogue of the app is read again before refusing, a schema with `additionalProperties: true` takes anything, and
  `"_as_is": true` inside the arguments sends them as they are.
- **The tool exists.** `list_deadlines` where the app says `deadline_list` comes back with the near names in `did_you_mean`.
- **ok is ok.** When an app answers 200 and its result says `ok: false`, or `status: "failed"` with its error or its code in a call that changes
  something, the answer is `ok: false` with that reason. Asking for a job that failed is still ok.

For an app: declare every argument in the schema, also the aliases it takes, and answer what went wrong with `ok: false`, a `code` and an `error`
that says what to do.
