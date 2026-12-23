# The living map (facet `live_map`)

The family drawn as a house at night. Every app has a window that is always in the same place; it lights up while the app works,
and what one app asks another runs along the walls. In the middle, Faustus, the Hub and the Agora; in the cellar, the model and
the machines. It answers, at a glance: what is going on now, who has the model, why something has not come out and where a thing
came from. Nothing moves when nothing happens.

- In the Hub: System, **What is going on** (`#hub/map`, `ui/map_page.js`): now, the model and the machines, the apps, who asks what of whom,
  and what was happening at any hour. `#map` and `/map` lead there.
- On a monitor all day: `/map?screen=1` (the house, in large text; the buttons come back when the mouse moves), and the
  ambient view `ui/ambient/mapa.js` of [screens](screens.md), which uses no GPU.

## Files

| File | What it does |
|---|---|
| `hub/live_map_moves.py` | The plan of the house (`HOUSE`), what each event of the bus stands for (`moves_of`) and the past (`Past`) |
| `hub/live_map.py` | The picture of now, its reasons in words, the routes, the stream and the tool |
| `ui/map.js` | The windows, the column on the right, the news from the Hub, hands and keyboard |
| `ui/map_house.js` | Where each window goes and the ways along the walls. Pure, tested without a browser |
| `ui/map_light.js` | Glass and light in WebGL2. It draws only when something changes |
| `ui/map_inside.js` | An open window: an app at work, its things and who it talks to; one thing with its lineage; the model; a machine |
| `ui/map_time.js` | The strip of the day, the timetable, any earlier moment and «the day in a minute» |

On a slow GPU the light is painted with fewer pixels, down to half, and only while that makes it faster. The words keep all of theirs.

All the text is HTML, so without WebGL (a phone, a virtual machine) the map loses the glass and nothing else, and a screen reader
hears each window: name, state, what it does and for whom. Arrow keys go from window to window, Enter opens, Escape goes back.

## Where it all comes from

It keeps no record of its own.

- **Now**: calls the Hub is passing on, jobs (`worktrack`), conversions (`materials`), orders (`orders`: one line each, their conversions are
  not told again), GPU leases, turns of Faustus
  (`faustus.turn.started|completed|ended`, with who they are for), the Agora, what waits (`/api/waiting`), calls that stopped
  being repeated (`stalled_calls`), the machines (Prometheus and placement).
- **Before**: the bus (`events.py`) and what changed in each thing (`desk.changes`). When the bus prunes the machinery's rows
  (calls, pages read, turns) it keeps how many there were in each minute, 120 days: `EventLog.minutes`.
- The only file, `map.json`, says in which wing the window of an app outside the plan was put, so it never moves.

A machine that stops answering is said first, with the time it was last heard and the apps that live on it.

## Routes

| Route | |
|---|---|
| `GET /api/map` | The whole picture: `floors`, `places`, `flows`, `turns`, `model` (with `use.hour` and `use.day` by who), `machines`, `agents`, `waiting`, `way`, `trouble`, `say` |
| `GET /api/map/stream` | Server-Sent Events: `all`, then `state` (only what changed) and `moves` |
| `GET /api/map/day?since&until&step` | A stretch by the minute, with its marks and when each app was open |
| `GET /api/map/moves?since&until` | One by one, up to six hours |
| `GET /api/map/at?t&span` | What was going on around a moment |
| `GET /api/map/app?id` | Who asks an app for what in the last day, how it goes and its jobs |
| `GET /api/map/why?id\|uri\|app` | Why something has not come out |
| `GET /api/map/now` | A few large facts without clocks, for views that stay on |
| `POST /api/map/stop-run {session}` | Stop a turn of Faustus |
| `GET /api/desk/changes?since&until` | Every change of every thing between two moments |

## Tool

`hub_map {about?, at?, minutes?}`: without arguments, what everything is doing, who has the model, what waits and what fails.
`about` takes an app, a `hoard://` address, an errand or some words of its title, and says why it is stuck. `at` (a date or epoch
seconds) tells what was going on then.
