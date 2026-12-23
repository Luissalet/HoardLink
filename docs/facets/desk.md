# The Desk

Facet `desk` (`hoard_link/hub/desk.py`, page in `hub/ui/desk*.js`). The things of the person, not
the apps that keep them, and each thing knows what it can become. The things come from the `materials` facet and stay in
their apps; the Desk keeps only what the person decides about them (projects, what goes in each, what stays off the page)
and one line every time a thing changes. All of it lives in `<data>/desk.db` and works with every app stopped.

## The page

Inbox, **Desk** (`#hub/desk`, `ui/desk_page.js`; `#mesa` leads there): a list by project or by day, with a filter by words and by app.

| Part | What it does |
|---|---|
| Days | Two weeks at a time, with how much changed each day. A press shows every thing as it was at the end of that day, and what changed or went since |
| Projects | Made here or already used by the apps, joined by name: rename, move up or down, remove (its things stay in their apps) |
| A thing | Opens in its app. **More**: its project, its title where the app allows it, off the Desk, and its earlier states, each to bring back |
| Above | One idea at a time of loose things that look like one project |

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
