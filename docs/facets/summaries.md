# What interrupts, and the two summaries of the day (facet `summaries`)

Only what expires interrupts. Everything else waits for a summary in the morning (`digest.at`, 08:30) and another in the
evening (`digest.evening`, 19:00), where each thing takes one line with its last state. Modules
`hoard_link/hub/notice_rules.py` (the decision, pure functions) and `hoard_link/hub/summaries.py` (the facet); page
`ui/summaries.js` (Inbox → Summary). There is no second store and no second sender: notices live in `notify.db`, the
push is the digest of [Today](today.md), the channels are those of [Notifications](notify.md).

## The decision

`NotifyFacet.send` asks `judge(note)` before routing. It reads the notice:

- **what it is about** (`topic`: a restock, a delivery today, a deadline, an outage…) from its group, its key and its words;
- **which thing** (`thing`): `phileas:s_1|eta|2026-12-16` and `phileas:s_1|delivered` are the same parcel;
- **its type** (`kind`, `phileas/parcel/eta`): what the person can silence;
- **when it expires**: `expires` when the app says it, else the date of the key or of the text («hasta el 18 dic, 19:00»);
- **what can be done about it** (`action`).

The ordered rules (`<data>/notice-rules.json`) then choose a lane; the first that matches wins and anything else goes to
the summary.

| Rule | Lane |
|---|---|
| `urgent`, `reminder` | `now` |
| `machine`: heartbeats, automation watch, rate notices | `silent` |
| `restock`, `parcel-today`, `flight` | `now` |
| `deadline`: expires within 40 h | `now` |
| `outage`: an app with an open window, a GPU lease, opened in the last two hours or part of the active mode | `now` |
| `expiring`: expires within 12 h and there is something to do | `now` |
| `repeats`: the same was said three times in two weeks (an outage: in a day) | `silent` |

`now` still respects the sphere's quiet hours and the active [mode](modes.md); what they hold goes to the next summary.
The same news about the same thing interrupts once a day. `"interrupt": "priority"` in `notify.json` goes back to letting
each app's priority decide.

**Learning.** Opening, finishing or setting a line aside is noted per type. Three set aside in a row stop a type from
interrupting; six archive it; four of the last five opened let it interrupt when it expires. Rules marked `fixed`
(urgent, reminder, flight, deadline) and the person's own rules are never shifted. What was learned is listed and can be
forgotten.

## The summary

`compose(sphere, since)` gathers the window's notices by thing and leaves out what expired, was opened and settled, was
silenced or is over: the app that fell is running again, the job was repeated and finished, the purchase has its place,
the decision was taken, the deadline is no longer in the agenda (or the agenda above already lists it), the restock sold
out. A delivered parcel and the purchase that asks where to keep it are one line. Five or more of one type fold into one.
With nothing to tell, the summary is stored and nobody is interrupted. An evening missed is told in the morning.

Actions on a line: `open`, `done`, `dismiss`, `snooze` (this evening, tomorrow, next week, `+3h`, a date), `mute` (adds a
visible rule for that type) and `undo`. A deadline that is done is marked in the paperwork app too (a repeating one moves
to its next date), and undoing opens it again. A new state of the thing brings the line back. A desktop notification opens
through `GET /n/<id>`, which notes that it was opened.

Nothing is deleted from `notify.db`. A store from an earlier version is read once: what each notice was about is filled in,
and the ones older than a day are marked archived. All of them stay in the Notifications tab and in `GET /api/notify?q=`.

`digest.item` events of the rules and the apps join the notices, unless the app sent the same notice itself.

Routes and tools: [modes and summaries](../commons/modes-and-summaries.md).
