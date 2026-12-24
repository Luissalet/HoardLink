# The night turn, in the Hub

Facet `night` (`hoard_link/hub/night.py`). At night Faustus finishes up to three things the person left half done, apart
from their data; in the morning each one is kept, discarded or carried on. The Hub forwards it, so its page and any
agent use one address wherever Faustus runs.

In the Hub's page, the pieces, the questions and the idea of the day are among **Your pending decisions**. At its end, **Tonight** (`ui/night_section.js`)
says when it works, starts it now or lets it rest, lists what was left for it, each to take out, what was not delivered and what was decided, to undo.

| Route | What it does |
|---|---|
| `GET /api/night` (`?night=YYYY-MM-DD`) | pieces, questions and the day's suggestion; the last ones seen, with `saved: true`, while Faustus is down |
| `GET /api/night/deliveries/<id>` | one piece whole: every change with its before and after, the brief, the checks and the text |
| `GET /api/night/deliveries/<id>/preview`, `/preview.png` | a page for a sandboxed frame, and its picture |
| `POST /api/night/deliveries/<id>/decide` | `{decision: keep, discard, continue or undo, reason?, changes?: [numbers]}` |
| `POST /api/night/suggestion/<id>/decide` | `{decision: order or dismiss, when?: now or tonight}` |
| `GET` / `POST /api/night/queue`, `POST /api/night/queue/<id>/remove` | what is marked for tonight; mark any thing by its `uri`, with `convert: {to, route?, args?}` to have it turned into something else |
| `GET /api/night/plan`, `GET /api/night/pick` | hours and progress; what it would choose now and what it leaves out, with why |
| `POST /api/night/tonight` | `{action: start, stop, skip or resume, minutes?, max_pieces?}` |
| `POST /api/night/settings` | `{enabled?, start?, end?, max_pieces?, max_tokens?, suggestions?}` |

`GET /api/night` gives the `state` of the turn as it is: `skipped` when the person let it rest even if Faustus has not closed it
yet, and `waits: person` while it waits for them to finish with the machine.

A piece has `state` (`ready`, `kept`, `discarded`, `continued`), `title`, `summary`, `kind` and `kind_label`, `why` it was chosen,
the `thing` it belongs to, `changes_text` and `changes`, `preview` (`text`, `url`, `image`), `checks`, `actions` and, once
decided, `result` (`url` inside Faustus or `uri` / `open` of an app). Texts for the person come as `{es, en}`; dates are
seconds since 1970. A piece about a thing of an app carries `proposal: {app, id, uri}` (see `docs/commons/proposals.md`).

Events: `night.ready` `{night, count, pieces, questions}` once a night when there is something to look at;
`night.piece.ready` `{piece, title, kind}` when something ordered for now is finished.

Tools: `hub_night` (reads), `hub_night_queue`, `hub_night_decide`.
