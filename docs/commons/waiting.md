# What waits for the person

One list of everything that needs an answer: proposals, pieces of the night and its questions, notices that expire, conversions that lack a detail, pieces of an order, shortcuts, what is at the door without a place, results made again, production deliveries and the idea of the day. Code: `hoard_link/hub/waiting.py` (facet `waiting`).

Nothing is kept here. Each row belongs to its owner and is answered through the owner's own route, so whoever paints it does not need to know whose it is.

## Reading

`GET /api/waiting?kind=&app=&limit=` (several kinds or apps with commas). `GET /api/waiting/count` gives only the numbers. Inside the Hub: `hub.facet("waiting").rows(kind="", app="")`.

```json
{"ok": true, "counts": {"total": 6, "decisions": 14, "expiring": 1, "by_kind": {"proposal": 2}, "by_app": {"cicero": 1}},
 "sources": {"proposals": "ok", "night": "late"},
 "waiting": [
  {"id": "proposal:cicero/01KD3Q8Z7M0V4T", "kind": "proposal", "kind_name": {"es": "Propuesta", "en": "Proposal"}, "app": "cicero", "app_name": "Cicero's Hoard",
   "uri": "hoard://cicero/deck/01KA", "type": "deck", "title": "Resultados del trimestre", "text": {"es": "5 cambios: Quito dos diapositivas", "en": "5 changes: …"},
   "at": 1798070900.0, "expires": null, "n": 5, "image": "/api/things/thumb?uri=…", "open": "hoard://cicero/deck/01KA#proposal:01KD3Q8Z7M0V4T",
   "actions": [{"id": "keep", "label": {"es": "Conservar", "en": "Keep"}, "path": "/api/proposals/cicero/01KD3Q8Z7M0V4T/decide", "body": {"keep": "all"}},
               {"id": "discard", "label": {"es": "Descartar", "en": "Discard"}, "path": "…", "body": {"discard": "all"}}],
   "ref": {"app": "cicero", "id": "01KD3Q8Z7M0V4T"}}]}
```

- What expires in less than a day and a half goes first, by its hour. The rest, by kind and then the newest. The same changes told by the night and by the app they are in appear once.
- `id` is steady. `at` and `expires` are epochs. `n` is how many decisions the row holds. `open` is a `hoard://` address or a page of the Hub.
- `kind`: `question`, `conversion`, `notice`, `night`, `piece`, `proposal`, `shortcut`, `offer`, `gate`, `capture`, `suggestion`.
- A row with no `actions` is decided in its own page (`open`).
- On the Hub's page they are all under **Your pending decisions** (`#hub/pending_decisions`): the proposals with their changes, then the rest, then the Agora's
  deliveries.
- `sources` says how each part of the Hub answered: `ok`, `late` (still at it: its last word counts) or `error`.

## Answering

Send `body` to `path` with a POST. If the action has `ask`, the person has to write or choose something first: `{"arg": "instruction", "label": {…}, "options"?}`, and the answer goes in `body[arg]` (`args.voice` means `body["args"]["voice"]`).

When it can be taken back, the action says how: `"undo": {"path", "body"}`, another POST.

The same, in one route: `POST /api/waiting/act {"id": "proposal:cicero/01KD…", "action": "keep", "value"?}`. Tools: `hub_waiting` and `hub_waiting_act` (only what the person said).

Event `waiting.changed {total, expiring}`, once the list has another row or one less.

## Having something that waits

A facet of the Hub with something for the person adds a method and nothing else:

```python
from .waiting import action, row

def waiting(self):
    return [row(f"trip:{t.id}", "question", t.title, text={"es": "¿Te llevas Writer?", "en": "Take Writer with you?"}, at=t.asked, expires=t.leaves, app="hub",
                actions=[action("yes", {"es": "Sí", "en": "Yes"}, "/api/travel/answer", {"id": t.id, "take": True})]) for t in self.open()]
```

It is asked every few seconds while somebody looks, so it reads what it already keeps and calls no app.
