# The calendar

`today.py` gathers the dates (every app, the calendar of Faustus, the Hub's own appointments and the calendars from outside) and
`agenda.py` makes a calendar of them: one line per thing, each hour on the clock of its place, changes made where the date
lives, time found for the work, and a subscription for the phone.

## What is one thing

`agenda_merge.py` joins what several apps tell: by the key a mirror carries (`dedupe_key`), an address (`uri`, `same`), the
`origin` of a copied date or the `uid` of a calendar event; and then the same flight number on the same day, or the same words at
the same time in two different apps. The second kind is marked `sure: false` in `sources`, and `POST /api/agenda/apart {a, b}` says
they are two. Two rows of one app are never joined by their words.

An app that is stopped answers with what it last said (`saved_at`); running ones are asked every half hour for the days around
now so that there is always something to show.

## Clocks

Hours are wall time in the zone where they happen. During a trip (`travel` items that land on another clock, or a `trip` with a
zone) the page shows the clock of the place, as a ticket does; `clock=home` shows the usual one. `wall` carries the hours to draw and
`start_there` / `end_there` the ones of another place when they differ. The person's own zone is the one of the machine unless
they choose it in the settings.

## Routes

| | |
|---|---|
| `GET /api/agenda?from=&to=&sphere=&clock=auto\|home&refresh=` | `{items, sources, zones, holidays, modes, today, now, errors}`; an item has `wall`, `lasts`, `clash`, `sources`, `can`, `fixed` |
| `POST /api/agenda/parse {text}` | what a phrase means: `title, start, end, rule, repeats, place, person, tz, guess, where, places, clash, spans` |
| `POST /api/agenda/add {text \| title, start, …, where?}` | writes it where it belongs: `{id, app, undo}` |
| `POST /api/agenda/change {id, action, start?, end?, all_day?, title?, scope?}` | `move`, `done`, `reopen`, `rename`, `remove`, `edit`; `scope` is `one`, `after` or `all` for a repetition; `409 fixed` says who sets the date |
| `POST /api/agenda/undo {undo}` | |
| `POST /api/agenda/when {id \| title, minutes, due?, app?, again?}` | `{slots, pieces, short, free, after, could_move, left, placed}`; `asks: "minutes"` when nobody said how long it takes |
| `POST /api/agenda/place {id \| title, start, minutes \| pieces, again?}` | reserves it |
| `GET /api/agenda/plan` | `{late: [{title, minutes, short, free, due}]}`: what will not be done by its date |
| `POST /api/agenda/lasts {id, minutes}`, `/apart {a, b, apart}` | |
| `GET\|POST /api/agenda/settings` | `{tz, hours: {sphere: [{days, start, end}]}, region}` |
| `GET /api/agenda/calendars`, `POST …/import {url \| text, name?}`, `/edit`, `/remove`, `/refresh` | calendars from outside: an address (`https`, `webcal`) is read again every six hours; nothing is ever sent |
| `GET /api/agenda/feeds`, `POST …/save {id?, name, what}`, `/renew`, `/remove`, `/reach {open}`, `GET …/qr?id=` | subscriptions |
| `GET /calendar/<secret>.ics` | one subscription; needs no session, only its address |

`what` of a subscription: `apps`, `kinds`, `spheres` (empty: everything), `not_apps`, `not_kinds`, `detail` (`full`, `title`, `busy`) and `alarms`.

`reach {open: true}` opens a small port that serves the calendars and nothing else, to the home network and, when the computer is
in the person's private network of devices, over HTTPS there.

An hour without a zone (`start` in `add`, `move` and, with `clock: "auto"`, in `place`) is read where the person is that day:
nine in the evening of a day in Tokyo is nine there. `clock: "home"` reads it at home. The gaps of `when` are in the hours of home and carry
`wall` when the page draws them elsewhere.

`GET /api/agenda/event?id=` gives every field of one of the Hub's own appointments (notes, reminders, repetition).

Event: `hub.agenda.changed {what}`. Tools: `hub_agenda`, `hub_agenda_add`, `hub_agenda_change`, `hub_agenda_when`, `hub_agenda_undo`,
`hub_calendars`, `hub_calendar_feeds`.

## When there is time

`agenda_time.py` looks between now and the date of the thing, inside the hours of its sphere (`settings.hours`), around what is
already there. The hours of a mode are for the apps of that mode: a chapter goes there first and a paper never does. Holidays, eves
and days of a trip come last. What fits in no gap is cut in pieces; what does not fit says how much is missing, the first gap after the
date and which reserved stretch could move. Every half hour the plan is checked and what does not fit is told once.

## The page

`#hub/today`: `agenda.js` (what is shown, changes and their way back), `agenda_grid.js` (hours, month, list and the pointer),
`agenda_panel.js` (month and calendars on the left; work with a date, the chosen thing and its gaps on the right), `agenda_new.js` (the
phrase), `agenda_share.js` (subscriptions, calendars from outside, hours), `agenda_away.js` (without a connection), `agenda_time.js`
(days and hours as text) and `agenda.css`.
The browser never converts a zone: it draws `wall`.

Dragging moves a thing in its app; what sets its own date says why and offers to reserve that time; a deadline dropped on the hours
reserves them; an empty stretch drawn with the pointer asks what it is. Holding a thing over the arrows turns the page. Keys: `N` new, `T` today,
`D` `S` `M` `L` views, arrows, `X` done, `Del` remove, `Ctrl Z` undo, `Shift` + arrows move by a quarter of an hour or a day.

On a phone the bar stands at the bottom, over the navigation; a thing opens as a sheet with «Tomorrow», «Monday» and «A week later»
to put it off with one touch, and touching a day of the month opens its list.

## Without a connection

A phone that installed the page keeps from a week ago to two months ahead (`agenda:ahead` in `hoardOffline`, renewed every ten
minutes while the Hub answers), so any of those days opens, also the ones never looked at. «Now» and «today» are the ones of the
phone, which on a trip has the clock of the place. Moving, finishing, renaming, removing, reserving and writing something new wait in
the phone and leave in order when the connection is back; meanwhile they are drawn as «Not sent» and can be taken back. Nobody reads a
phrase there: the day and the hour are chosen by hand, or left for the Hub, which reads «tomorrow» from the moment it was written
(`X-Hoard-Did-At`).
