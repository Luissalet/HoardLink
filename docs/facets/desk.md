# The Desk

Facet `desk` (`hoard_link/hub/desk.py`, page in `hub/ui/desk*.js`). The things of the person, not
the apps that keep them, and each thing knows what it can become. The things come from the `materials` facet and stay in
their apps; the Desk keeps only what the person decides about them (projects, what goes in each, what stays off the page)
and one line every time a thing changes. All of it lives in `<data>/desk.db` and works with every app stopped.

## The page

The Hub has no page of its own for the Desk today: `#mesa` leads to Home, its files (`hub/ui/desk*.js`) are kept out of the page, and
the things are found in Search. The routes and tools below work, and this is what the page did with them.

| Part | What it does |
|---|---|
| Shelves | Every thing with its own preview, in its own proportions, by project or by day (**By recent**). A shelf takes one of each kind in turn, never three of a kind side by side, and the rest of a kind is piled. Loose records (an expense, a contact), a table with no rows and a page that says nothing share one line below. A table in a small view shows whole columns, fewer of them when it is narrow. |
| Its day | The day somebody did something with it. When an app reads its papers again, moves its data or looks at a price, a thing keeps the day it had (`hoard_link/hub/touched.py`); an app that knows better sends `touched`. |
| Projects | The six used last and the rest one press away. Those an order or a trial left in an app stand apart under **Orders and trials**; one made here by hand is never one of them. |
| At the end | **Gathered by the agents**: what a robot found to read, and what the agents keep for themselves (skills, procedures, notes to each other). A thing titled with its address is called by what is said of it. |
| List | The same things by day, one line each. Both draw only what is on screen: 2,000 things scroll the same as 20. |
| Top | What the night left and the changes proposed by any app, with the change itself in the row; the day's suggestion; things that look like one project; what is new. One suggestion at a time: the next takes its place when it is answered. |
| Chosen | What it is, what it comes from and what came from it, **Turn into…** with the route and how long it takes, now or tonight, earlier versions, its project, its title where the app allows it. |
| Nothing chosen | What is under way, what is left for tonight, what is overdue, due today and in the next days, done or moved to tomorrow right there. |
| Time | The bar at the bottom shows how much changed each day. A day shows the Desk as it was. On a phone, in a low window or in a mode without it, **See another day** (the filter button, or Ctrl K) brings it. |
| Modes, search, filters | A mode chooses types, apps and projects (`docs/facets/modes.md`). |

Keys: Space looks, Enter opens in its app, P asks Faustus, E has something done, L moves to a project, B leaves it in the tray, F2
changes the title, Del takes it off the page, Ctrl Z undoes, `/` searches, arrows move, Esc lets go.

On a phone the first thing is what the night left, one card at a time with its two buttons under the thumb; a thing opens a
sheet, and the section list stands at the bottom.

## Bringing something back

It never writes over what there is now. The nightly backup that holds that day is unpacked in a folder of its own, a second
copy of the app opens on it with no window and no way to reach the Hub, and the thing is saved apart (`copy`) or proposed as
changes on the live one, to keep one by one (`proposal`, for apps that take proposals).

## Routes

| Route | What it does |
|---|---|
| `GET /api/desk` | projects, which things go in each, what is off the page |
| `POST /api/desk/place` | `{uris, project?, title?}`: into a project, by id or by name; without either, in none |
| `POST /api/desk/project` | `{id?, from?, title?, uris?, remove?}`: create, rename, dissolve |
| `POST /api/desk/order`, `/hide`, `/undo` | order of the projects; off the page (`{uris?, kinds?, hidden}`); `{undo}` as any of these answered it |
| `POST /api/desk/title` | `{uri, title}`: in its app, directly or through its proposals |
| `GET /api/desk/timeline?days=&until=` | changes per day |
| `GET /api/desk/at?day=` | every thing as it was at the end of that day |
| `GET /api/desk/versions?uri=` | earlier states with the backup that holds each, `can_title`, `can_propose` |
| `POST /api/desk/recover`, `GET /api/desk/recover?id=` | `{uri, day, as: copy or proposal}`; the job and its result |
| `GET /api/desk/ideas`, `POST /api/desk/idea` | loose things that look like one project; `{id, accept, title?}` |
| `POST /api/desk/due` | `{id, action: done, tomorrow or undo}` on an item of the agenda, in the app that keeps it |
| `GET /api/desk/look?uri=` | the first page of a document without a picture, drawn once per revision; `image: null` when it cannot be drawn |

Tools: `hub_desk`, `hub_desk_place`, `hub_desk_project`, `hub_desk_hide`, `hub_desk_undo`, `hub_desk_versions`, `hub_desk_recover`,
`hub_desk_title`, `hub_desk_ideas`, `hub_desk_due`.

Event: `desk.changed` when the arrangement changes.

## What the page keeps in the browser

The last copy of the things, the arrangement and the previews are in IndexedDB, so the page paints before the Hub answers and
then corrects itself. View, size, grouping and mode are in `localStorage` (`hub.desk.2`). Without a connection it goes on
showing that copy, and what is decided is sent when the connection is back.

## Pieces

`shell.js` draws the frame (sections, status bar, phone bar) and loads the older screens the first time one is opened.
`desk.js` wires the page and its actions, `desk_data.js` holds the data, `desk_board.js` lays out shelves and list,
`desk_panel.js` what is chosen, `desk_night.js` what waits for a decision, `desk_time.js` the days. `system.css` dresses every
older screen in the family theme; their own sheets are in `@layer system` and only place things.
