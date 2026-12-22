# Requests a machine repeats: who asks, and what happens when they do not work

Two places stop work that keeps failing the same way: Faustus for its turns, the Hub for calls between apps. An app
needs no back-off of its own for either; it needs to read the answer.

## Asking Faustus

Whoever asks without a person typing names itself with `origin` in `POST /api/hoard-copilot/conversations` (JSON),
`POST /api/session` (form) or the turn, `POST /api/chat_stream`:

```json
{"origin": {"kind": "app", "name": "hermes", "key": "list:12", "label": "Look at a list"}}
```

- `kind`: `app`, `schedule`, `job`, `background` or `workflow`. The text `"app:hermes"` works too; `"person"` says that
  a person wrote it.
- `key`: what repeats, equal on every call: no dates, no counters. When the earlier conversation for the same key found
  nothing, it comes back empty (`"reused": true`) instead of a new one.
- An app's copilot panel sends nothing new: its turns carry `hoard_context` and count as the person's.
- An app that says nothing is recognised only by guesswork: it takes nine equal failures instead of three, and its
  conversations stay among the person's, because a button may be behind them. An app that asks on its own sends `origin`.

The same request failing the same way three times in a row is answered at once, with no model run, as a normal turn
(HTTP 200):

```
data: {"type": "request_paused", "code": "repeated_failure", "stalled_id": "…", "cause": {"kind": "extension"},
       "reason": "…", "fix": "…", "failures": 3, "checks_itself": true, "retry_at": 1797891394.8, "retry_after_s": 60}
data: {"delta": "…the same in words…"}
data: [DONE]
```

with the headers `Retry-After` and `X-Faustus-Paused`. With `checks_itself` Faustus looks at the cause every minute and
lifts it alone. An unattended `POST /api/dispatch` answers 429 with the same object.

`cause.kind` is one of `extension`, `app_closed`, `connector`, `login`, `limit`, `disabled`, `unreachable`, `model`,
`approval` (nobody answered a permission) or `error` (the request itself).

## Calling another app through the Hub

| Answer | Meaning | What to do |
| --- | --- | --- |
| `ok: false`, `status: null`, `code: app_away`, `paused: true` | The app is closed. The call was not sent. | Nothing, or start it (`fix`). Calls resume when it starts. |
| `ok: false`, `status: null`, `code: repeated_failure`, `paused: true` | This same call kept failing with `error`. | Change it, or ask again after `retry_after_s`. It also goes through as soon as the app is another run of itself. |

A rule step that is held is recorded as `skipped` with its `reason`.

While something of an app is held, the Hub looks at it once a minute: its tools (`GET /api/agent/tools`) and when it started
and from which commit (`GET /api/family/faults/version`). When either changes, or the app was away and answers again,
everything held against it goes through and its line leaves the faults, on this PC or on another machine, whoever updated or
restarted it.
