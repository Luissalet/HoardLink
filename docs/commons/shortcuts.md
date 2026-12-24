# Shortcuts: when this happens, with these things, do this and this

«When I record a meeting, transcribe it and tell me.» One list holds everything that runs on its own: the shortcuts kept here,
the rules, the scheduled jobs and Faustus's compiled procedures. A rule or a job is read as a shortcut and written back where it
lives with everything it had; when it is given something a rule cannot say, it becomes a shortcut, and `POST /back` puts the
original back.

Code: `hoard_link/hub/shortcuts.py` (store, routes, tools, what starts one), `shortcuts_model.py` (the document and its
sentences), `shortcuts_run.py` (running it), `shortcuts_look.py` (what it would do and would have done), `shortcuts_words.py`
and `shortcuts_events.py` (from a sentence), `shortcuts_gallery.py` (ten to start with), `shortcuts_names.py` (words for the Hub's own rules). Page:
`#hub/shortcuts`, `hoard_link/hub/ui/shortcuts*.js`. State: `<data>/shortcuts.db`.

## What an app does for it

Nothing, if it declares its [materials](materials.md). The things that can start one, the steps that can follow and what comes
out of each are worked out from there. Two things help:

* `created` in the rows of `/api/family/things`, so a new thing is told from an old one seen for the first time, and the test
  against the past has dates;
* events with a `title` and a `uri`, a `path` or a `url` in their data: what the event brings can then be worked on.

## The document

```json
{"name": "Las facturas que archivo, a las cuentas", "on": false,
 "when": {"on": "thing", "app": "kafka", "kind": "document", "change": "new"},
 "only": [{"field": "thing.title", "op": "contains", "value": "factura, recibo"}],
 "steps": [{"id": "s1", "do": "make", "to": "ledger/tx", "chain": ["ledger:expense_record"]}, {"id": "s2", "do": "notify", "title": "${result.title}"}],
 "result": "propose", "places": ["palette"], "cooldown_s": 0, "note": ""}
```

| Part | Values |
|---|---|
| `when.on` | `thing` (`app`+`kind`, or `type` for any app; `change`: `new`, `changed`, `any`), `event` (`type`, `source?`), `time` (`at` with `days?`, `at` with `month_day` (1 to 31 or `last`), `every`, or `date` with `at` for a single day), `button` |
| `with` | for the last three: `{from: "things", app, kind, type, q?, since: last/1d/7d/30d, limit, as: each/together}`, `{from: "one", uri}`, `{from: "selected", type…}` and `{from: "text"}` for a button, `{from: "event"}` |
| `only[].op` | `contains`, `lacks`, `is`, `not`, `over`, `under`, `exists`. A comma in `value` means «or» |
| `steps[].do` | `make` (`chain` of `app:entry` ids from the materials, `export?` a format, `into?` a uri or `{latest: "app/kind", q?}`, `args?`), `write` (the language model; what reads as a machine's goes back to it once, [prose](prose.md)), `if`, `notify`, `faustus` (`at`: `now`/`tonight`), `order` (several pieces, by the [orders](orders.md); each waits to be kept), `procedure`, `save`, `place` (a project of the Desk), `tray`, `open`, and the actions of the rules: `tool`, `hub`, `event`, `start_app`, `stop_app`, `restart_app`, `profile_start`, `profile_stop`, `brain` |
| `result` | `do`, or `propose`: it prepares what it can without changing anything and waits for a yes before the first step that does |
| `places` | where it is a button: `home` (the Desk), `palette` (Ctrl K of every app), `phone` (`/s/<id>`) |

Texts take `${thing.title}`, `${thing.summary}`, `${result.title}`, `${result.text}`, `${result.open}`, `${event.data.<name>}`,
`${steps.s1.uri}`, `${today}` and `${count}`.

## From a sentence

`/write` reads it with the language model when it answers, checked against what the installed apps really have, and with words when it does
not. It knows hours in words («a las seis y media» is said of the afternoon), days of the month («a final de mes»), a single day («el viernes
a las 6»), questions («dime qué plazos tengo» writes the answer and tells it) and things by their name. What no step can do comes in
`missing`; the page offers to leave it to Faustus. How people say each event of the apps («cuando archive una factura en Kafka», «tell me when
I go over budget») is in `shortcuts_events.py`: it is read as that event, narrowed by what it carries (the kind of document, who sends it).
When no app tells that something happens, the shortcut comes without a when and `notes` says so; when only a part cannot be checked, `notes`
says which part.

Things put together go to the language model with a share each when they do not all fit whole.

## It keeps itself in check

* A thing starts it once it has stopped changing (12 s if new, 90 s if changed). What it makes itself never starts it, and shortcuts
  started by what others made stop at the fourth.
* More than 12 at once in ten minutes wait for one yes to all.
* The same failure three times in a row makes it rest (5 min, 15 min, 1 h, 6 h). It says so once.
* A conversion that waits, asks for a detail or loses its answer parks the run; it goes on after a restart of the Hub. A step whose answer
  was lost is not repeated without asking.

## Routes

All under `/api/shortcuts`. Reading: `GET` (everything; `?version=` answers `same: true`), `/one?id=`, `/runs?id=&limit=`,
`/run?id=&wait=` (up to 25 s), `/waiting`, `/buttons?place=&uri=&type=`, `/gallery`, `/catalogue`, `/things?type=&app=&kind=&q=`,
`/tools?app=` (`hub` for its own). Writing or asking with a body: `/save {doc}`, `/switch {id, on}`, `/place {id, places}`,
`/remove {id}` and `/restore {removed}`, `/back {id}`, `/run {id, uri? | uris? | event_id? | text? | path? | url?}`,
`/try {doc, upto, uri?}`, `/decide {run | batch + shortcut, decision, args?}`, `/preview {doc, input?}`, `/past {doc, days}`,
`/options {doc, after}`, `/fields {doc}`, `/check {doc}`, `/write {text, lang?, model?}`, `/procedure {id, act, inputs?}`.

`/run` without a thing answers `{needs: "thing", takes, recent}` when the person has to choose one; `latest: true` takes the last.

An app reaches `/buttons`, `/run`, `/decide` and `/write` through its own `/api/family/hub/…`; `window.hoardGestures.shortcut(id, things)` runs
one from any page and follows it to its end. In Ctrl K, a sentence that starts with «cuando», «cada» or «when» offers to build one:
`/write {text, save: true}` keeps it switched off and answers with the `url` where it opens. The ones that are a button somewhere are also found by what
they do, and by voice, through `can_do()` (facet `can`).

The page also calls any tool of an app as a step, with its fields; tries a step for real up to where it is; duplicates a shortcut; and runs and switches
the procedures of Faustus. A button may be on the Desk (`home`), in Ctrl K (`palette`) or on the phone.

## Events and tools

`shortcut.ran` (`{shortcut, name, run, ok, state, by, title, result}`) and `shortcut.waiting` (`{shortcut, name, run, state, title,
next}`). They never start a shortcut.

`hub_shortcuts`, `hub_shortcut_write`, `hub_shortcut_save`, `hub_shortcut_switch`, `hub_shortcut_remove`, `hub_shortcut_options`,
`hub_shortcut_preview`, `hub_shortcut_past`, `hub_shortcut_run`, `hub_shortcut_runs`, `hub_shortcut_decide`, `hub_shortcut_place`.
