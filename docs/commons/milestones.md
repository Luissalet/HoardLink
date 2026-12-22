# Milestones: what happened in an app between two dates

One small question every app can answer: «what did its owner do here between these two dates that they would remember?».
The Hub's [yearbook](../YEARBOOK.md) asks it, and `hub_milestones` gives it to any agent. An app that does not answer is
told from its [things](materials.md) (their `created` date) and its events.

## The function

```python
from .hoard_link import fam_milestones as ms

def milestones(q):                                   # q.start, q.end (UTC), q.first_day, q.last_day, q.about, q.has(date)
    for b in books():                                # what goes on for weeks: its rhythm, month by month
        yield ms.thread("book", b.id, b.title, unit="words", months=ms.by_month(words_per_day(b)), started=b.created,
                        total=b.words, where=("capítulo 14 de 22", "chapter 14 of 22"),
                        first=ms.version(b.created, text=opening_then), latest=ms.version(b.updated, text=opening_now))
    for c in finished_chapters(q.start, q.end):      # what happened one day
        yield ms.milestone("finished", "chapter", c.id, c.title, at=c.finished, of=("book", c.book), quote=c.last_lines, rank=4)

ms.install_fastapi(app, "writer", milestones)
```

Node: `js/hoard-commons/milestones.js` (`installMilestones(app, { app, milestones })`, before `installSpa`).
Vendor it with `python scripts/sync_vendored.py --apps <app> --files fam_milestones.py`, and look at the answer with
`python -m <package>.hoard_link.fam_milestones probe http://127.0.0.1:<port> --token data/mcp-token --year 2026`.

## Rules

1. Only what the person would call theirs: no autosaves, crawls, tests or jobs of a machine.
2. No invented dates. What has none is left out.
3. Money, health and mail carry `about="money" | "health" | "mail"`, and are answered only when the request names them.

## `GET /api/family/milestones?from=YYYY-MM-DD&to=YYYY-MM-DD&about=`

Both days are included, on the clock of this computer. Behind the same guard as the rest of the app's API.

```json
{"ok": true, "v": 1, "app": "writer", "from": "2026-01-01", "to": "2026-12-31", "left": 0,
 "threads": [{"uri": "hoard://writer/book/3", "kind": "book", "type": "document", "title": "El desván", "picture": null, "about": null,
   "months": {"2026-02": 8100, "2026-03": 21450}, "unit": {"es": ["palabra", "palabras"], "en": ["word", "words"]},
   "started": "2025-11-02", "last": "2026-06-11T20:40:00Z", "ended": null, "state": "open", "total": 61200,
   "where": {"es": "capítulo 14 de 22", "en": "chapter 14 of 22"},
   "first": {"at": "2025-11-02", "text": "…", "picture": null, "uri": null}, "latest": {"at": "2026-06-11", "text": "…", "picture": null, "uri": null}}],
 "milestones": [{"uri": "hoard://writer/chapter/7", "kind": "chapter", "type": "document", "title": "El desván de los relojes", "what": "finished",
   "at": "2026-03-14", "until": null, "of": "hoard://writer/book/3", "note": null, "quote": "…", "rank": 4, "first": false,
   "picture": "/api/family/milestones/picture?k=…", "about": null}]}
```

| Field | |
|---|---|
| `what` | `started finished made arrived went read played learned published resumed dropped`. The Hub writes the sentence |
| `at`, `until` | a day, or a moment in UTC. `until` for what lasted several days |
| `of` | the thread it belongs to |
| `note` | a detail in a few words, `{es, en}`: «a la tercera», «43 horas» |
| `quote` | a passage of the thing itself, up to 700 characters |
| `rank` | 1 (one of many) to 5 (what would be told to a friend) |
| `first` | the first of its kind the app has ever had, not the first of the dates asked |
| `picture` | a picture file of the app, served by the helper. Without it the first picture of the preview is used |
| `months`, `unit` | the rhythm of a thread, also outside the dates asked; units in `fam_milestones.UNITS`, or `{es: [one, many], en: [one, many]}` |
| `where`, `state` | where a thread stands; `open`, `finished` or `dropped` |
| `first`, `latest` (thread) | the first and the last version of it: a text or a picture |

At most 600 milestones (the ones with the highest `rank`) and 80 threads; `left` says how many more there were.
