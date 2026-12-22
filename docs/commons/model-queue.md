# The model's queue

Everything in the family that uses the language model goes through one queue, the door [Prometheus](https://github.com/Luissalet/PrometheusHoard) puts in front of the server (`docs/QUEUE.md` there). It is OpenAI-compatible, so a client that knows nothing about it works. This is what an app says to be served well, and what it is told while it waits.

## Saying what a call is for

Nothing has to be said: `link.chat`, `family.chat` and the Node `chat` send what is known from around the call.

| Where the call is made | Served as |
|---|---|
| in a request the page made within 8 seconds of a click or a key | `person`: goes in now |
| in a request the page made on its own | `sight`: goes in when there is room, never behind the background |
| in a job, a schedule, or for an agent with nobody in front | `back`: gives way, and is paused when a person arrives |

A job (`LaneScheduler`, `JobRunner`) keeps who asked for it for three minutes; after that it is `back`. A call from one app to another takes the same with it, so what Argus asks the model while it attends a person's turn in Faustus is that person's.

Say it when you know better:

```python
from .hoard_link import modelq

await link.chat(messages, task="chapter-summary")                         # the name of the function
with modelq.task("beta-reader", need="night", work="p_3f0c1a"):            # for every call inside, with any client
    ...
httpx.post(url, json=body, headers=modelq.headers(task="ocr-fix"))         # a client of one's own
with modelq.person_turn("voice"):                                         # a person, where there is no page
    ...
with modelq.nobody():                                                     # what goes on after they have been answered
    ...
```

```js
import { task, modelHeaders, personTurn, nobody } from "./hoard-commons/fam-modelq.js";
await task({ task: "beta-reader", need: "night" }, () => chat({ messages }));
```

- `task` is short and fixed (`chapter-summary`), with no dates or ids. Without one, the name of the job, the tool or the route is used (`/api/chapters/3/summary` is `chapters-summary`).
- An app says how its functions are called on the Hub's page in its manifest: `"x-family": {"model_tasks": {"offer-check": {"es": "Mirar ofertas", "en": "Looking at offers"}}}`.
- `need`: `person`, `sight`, `due` (with `due`, seconds since 1970), `back`, `night`. `person` needs a turn that a person opened: written on its own it is `sight`.
- `work` is the piece of work the call is part of. Without one, each request and each run of a job is a piece of its own. A proposal remembers the piece it came out of, and what the person keeps or discards of it goes on the account of the function that spent the model on it; for anything else, `modelq.served(work, kept=1)`.
- `fresh=True` asks for another answer to the same question. Without it, two equal requests at once get one answer, and a repeated one comes from memory.

An app that asks the model with a client of its own (`httpx` in Python, `fetch` in Node) needs nothing either: what it sends to the queue gets the headers on the way out, and only that.

`POST /api/link/chat` of the Hub takes the same names in the body: `task`, `need`, `turn`, `due`, `work`, `fresh`, `title`. Any other client sends headers: `X-Hoard-App`, `X-Hoard-For`, `X-Hoard-Class`, `X-Hoard-Turn`, `X-Hoard-Due`, `X-Hoard-Work`, `X-Hoard-Fresh`, `X-Hoard-Ticket`. They are only sent to machines of the house.

## While it waits

- `link.stream_chat` yields `status` events with `state` (`waiting`, `paused`, `away`, `running`), `place`, `eta_s`, `es`, `en` and `ticket`. `link.chat(..., on_wait=f)` and `family.chat(..., on_wait=f)` call `f` with the same.
- What a call waits in the queue does not count in its `timeout`. The exception is a plain `POST /api/link/chat` without `stream`, which cannot be told: there the wait is time too.
- The page needs no code. When something this page asked for has to wait, a notice says «Tercero, 40 s» with a way to stop it. To say it in a place of your own: `<hoard-wait></hoard-wait>`, or `<hoard-wait task="chapter-summary"></hoard-wait>` for one function, also in the background.
- `modelq.cancel(ticket)`, closing the connection or the button stop it in the server too.
- `GET /api/family/model/waits` lists the calls of the app that wait; `POST /api/family/model/cancel {ticket}` stops one.

## With the model unloaded or down

`person` and `sight` get `ModelAway` at once: `es`, `en`, `back_at`, `retry_after`. It is an `Unavailable` and a `BackendError`, so code that looked after either keeps working. Through the Hub, `error` is `no_model` and `code` is `model_away`. What said that it can wait (`need="due"`, `"back"` or `"night"`) goes to the queue and waits there, even when the model is in no list: an hour for the background, six for the night, five minutes when nobody knows when it comes back. A background call that said nothing is told at once unless the model is about to be there, so an app that has another way of doing it goes on. Do not try again in a loop: `retry_after` is already spread so that not everybody comes back at once. `ModelStopped` is the person's own decision.

## Seeing it

System, Model in the Hub (`#hub/model`): what is being answered, who waits and for how long, and where the model goes by app and function, with what came of it and a pace for each (normal, slowly, only at night, stopped). What a person asks for is never held back. `GET /api/model/queue`, `GET /api/model/spend?days=`, `POST /api/model/pace {app, task?, pace}`, `POST /api/model/cancel {ticket}`, `POST /api/model/served {work, kept, discarded}`. Tools: `hub_model_queue`, `hub_model_spend`, `hub_model_pace`, `hub_model_cancel`. A pace changed there says `model.pace.changed` on the bus; Prometheus says `prometheus.model.away` and `prometheus.model.back`.

## How the queue is known

By its signature. An answer that carries `X-Hoard-Ticket` came through it, and the address is kept in `~/.hoard/model-queue.json`. No request is made to find out, and a server that does not sign is treated as it always was.
