# One door for what arrives

A photo of a paper, a link, a sentence, a voice note, a file or a screenshot goes in through one place. The Hub reads it, says
what it is and where it goes, and one tap takes it there: a bill to Kafka with its date, an object to Home, an article to Links,
a recipe to CookHoard, an idea for a scene to Writer, a parcel to Hermes. After the same answer three times in a row it goes by
itself. What is not clear waits under **Sin sitio** (Unplaced) with one concrete question.

An app writes nothing for this. The places are the ones apps declare in `x-family.materials.accepts` (`materials.md`), and every
entry that is taken somewhere is an ordinary conversion: it shows under the errands and can be resumed.

## Ways in

| From | How |
|---|---|
| The Hub's page | Inbox, **Capture** (`#hub/capture`): write, paste, drop files on it or choose them. From any other page: **Ctrl+Alt+G**, Ctrl K, or drop a file, a link or a text on it (`ui/anywhere.js`) |
| The tray, in any app | a loose piece carries the name of the app it would go to; a touch takes it there |
| The phone | Share → Hoard Hub (`/capture/share`), or `/capture`: write, a photo, files, a voice note |
| Any program on the PC | `Ctrl+Alt+G` opens a small window with what is on the clipboard at hand (`shell/README.md`) |
| An agent | `hub_capture` |

`POST /api/capture/add` takes JSON `{text | url | path, title?, note?, source?, key?, wait?}` or `multipart/form-data` with `text`,
`url`, `title`, `note`, `key`, `source` and any number of `files` (up to 200 MB). It answers at once with `{ok, ids, entries}`;
`wait` (seconds, up to 20) waits for the proposal. The same `key` twice is the same entry, and without one the header
`X-Hoard-Once` counts as it, so a queue can send again without doing it twice. `source`: `drop`, `paste`, `share`, `shortcut`,
`voice`, `camera`, `tray`, `agent`, `api`.

Without a connection the phone keeps what is written, photographed, recorded or shared, shows it with its name and sends it, once, when
the Hub answers again (`offline.md`). «Mañana» counts from the day it was said.

`POST /capture/share` is the target of a phone's share sheet. It arrives as a navigation, without the session of a page, so it
can only leave an entry waiting; the answer is `303 /capture?id=…`, or `/capture?saved=1` from the phone itself when there is no Hub.

## An entry

```json
{"id": "01KD…", "state": "waiting", "at": 1797890000.1, "source": "share", "title": "Electro Salinas S.L.", "type": "image/jpeg",
 "what": "paper", "label": {"es": "Recibo", "en": "Receipt"}, "sure": true, "settled": true, "why": ["Factura simplificada", "NIF"],
 "facts": [{"key": "amount", "raw": 478.0, "label": {"es": "Importe", "en": "Amount"}, "value": {"es": "478,00 €", "en": "€478.00"}}],
 "places": [{"id": "paper>kafka/document", "what": "paper", "to": "kafka/document", "app": "kafka", "app_name": "Kafka",
             "label": {"es": "Guardar en Kafka", "en": "Keep in Kafka"}, "picked": true}],
 "also": [{"id": "item>homehoard/item", "what": "item", "title": "Lavadora Norvik LX820", "app_name": "Home", "picked": true}],
 "ask": null, "preview": {"ok": true, "blocks": []}, "placed": []}
```

- `state`: `reading`, `waiting`, `placing`, `placed`, `discarded`.
- `places`: the proposal first, then the other likely ones. `also`: the other things the same entry gives; the picked ones go along.
- `ask`: `{text, options: [{id, label, arg?, value?, name?}]}` when it is not clear. An option with `arg` answers what an app
  needs (which account): send it as `args: {arg: value}`, or as `into` when `arg` is `into`. `name: true` asks for a title too.
- `ask.rest`: the entry is kept already (`placed`) and one of its things lacks what only the person knows (the account of the
  expense). It is answered the same way; `discard` leaves that thing out and keeps the rest. The same answer twice in a row is used from then on.
- `same`: this very thing was kept before, and where.
- `pages`: `{ids, sure}`, the photos with words that came with this one within three minutes, in order: perhaps they are the pages of one
  paper. `sure` when they number themselves («Página 2 de 3»). `joined`: of how many photos this paper is made.
- `missing`: what could not be used to read it (`ocr`, `extract`, `hear`, `web`).
- `placed`: `[{what, app, app_name, uri, title, state, auto, at, job}]`; `auto` when it went by itself.

| | |
|---|---|
| `GET /api/capture?state=waiting\|placed\|discarded&limit=` | `{ok, entries, counts: {waiting, reading, placed_today}}` |
| `GET /api/capture/one?id=` · `/count` · `/file/<id>?w=` | one; only the numbers; its bytes, or a small picture |
| `POST /api/capture/place` | `{id, choice?, also?, title?, set?, to?, into?, args?, wait?}`. Without `choice`, the proposal. `set` corrects facts (`amount`, `due`, `price`…). `to`: any other `app/kind`, or the id of a material route |
| `POST /api/capture/place_many` | `{ids}`: each to its proposal |
| `POST /api/capture/join` | `{ids, wait?}`: those photos are the pages of one paper; they become one PDF, one entry. `{id, apart: true}` takes them apart |
| `POST /api/capture/undo` | `{id}`: out of where it went and waiting again. Each app undoes it; one that cannot is asked to delete the thing, with `things[].discard` or its `<kind>_delete`, only if it was born with this entry and nobody has touched it since. `left` lists what stays |
| `POST /api/capture/discard` · `/restore` | `{id}`; discarded entries can come back for two weeks. `restore` with `again: true` reads a waiting one again |
| `GET /api/capture/habits`, `POST` | what goes by itself: `{sig, to?, direct: true\|false}`, `{forget: sig, to?}` |

Events: `capture.waiting {id, title, what}`, `capture.placed {id, title, app, uri, auto, things}`.
Tools: `hub_capture`, `hub_captures`, `hub_capture_place`, `hub_capture_undo`, `hub_capture_join`, `hub_capture_habits`.
In a page of the Hub: `import {capture, open, count} from '/ui/capture.js'`, or `window.HubCapture`; `capture` takes files, a
`DataTransfer`, `{text}` or `{url}`. Any element with `data-hub-capture` opens the panel and shows the count in its `.cuenta`.

## How it decides

1. **Reading** (`capture_read.py`). Documents with the light readers; photos, screenshots and scans with Kafka's OCR (a phone's HEIC is first made a JPEG with its date and
   its place, with the optional `pillow-heif`; the original stays); recordings
   with Boltagon, on the card or on the processor, with the names of the person's characters as words to expect; addresses by what the page says of itself (its JSON-LD and metadata). No model.
2. **Sorting** (`capture_sort.py`). Signs with a weight that add up as independent evidence, on text without accents and with
   optional spaces, because a photo loses them. Each guess keeps the words that say so, and the amounts, dates, names and numbers.
3. **Places** (`capture_ways.py`). For each kind of entry, the places in order of preference; the first that an installed app
   declares wins, and when none is there, whoever accepts that type. A new app is offered without a line here.
4. **What was answered before.** A place chosen twice for the same kind of thing from the same origin comes first; three times in
   a row and it goes by itself (five for the kind in general). Only entries that are sure go alone. A correction starts the count
   again, and what is corrected is remembered for the entries that look like it. What an app asks (an account) is answered with
   the usual answer after two alike; it is in the same list, and forgetting it makes the question come back.
5. **A model, only if one is already loaded** and the rules did not settle it: the language model for words, the vision model for a
   photo without any. The entry is on screen before; the answer changes it only while nobody has touched it.

`tests/hub/capture_bank.py` and `capture_bank_second.py` hold a hundred invented entries with the place each belongs to. The test
asks for a right place at the first go, and for nothing that is sure and wrong.

Files are in `<data>/capture/<id>/` for 90 days after they are placed; the app that takes them keeps its own copy.
