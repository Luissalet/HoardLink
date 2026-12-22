# Mini apps, in the Hub

Facet `miniapps` (`hoard_link/hub/miniapps.py`). A mini app is a small app Faustus makes from a sentence («a laundry
counter», «a wheel with my recipes»). It is written, tried and kept in Faustus, with its data and its versions. The Hub
makes it one more thing of the family.

- The kept ones are things like any other (`hoard://faustus/miniapp/<id>`, type `miniapp`): on the Desk with a picture of how
  they are now, in the search, in the routes to other apps, and with Faustus stopped, as they were last seen.
- `POST /api/open` shows each one in a window of its own, with its size, its name and its icon. The window belongs to the
  process of Faustus, so the person is signed in once; pinned to the taskbar, it comes back to that app.
- Any table, recipe, character, place or text can become one: «Makes a mini app with this» asks what it has to do.
- «Make me an app that…» is one of the things «What can I do» offers.

| Route | What it does |
|---|---|
| `GET /api/miniapps` | the apps, latest first, and the ones being made |
| `POST /api/miniapps/make` `{request, context?, uris?, open?}` | asks Faustus for one and answers with a job; opens the window that follows it unless `open` is false. `uris`: the things it is about |
| `GET /api/miniapps/jobs/<id>` | how it goes; at the end, `result` with its `uri` |

Tools: `hub_miniapp_make`, `hub_miniapps`. When an app changes, Faustus says it on the bus (`faustus.miniapp.changed`,
`faustus.miniapp.removed`) and the Desk asks again.

## A guest that has things of its own

A facet can stand for a program that is not an app (`Facet.guest`). With `lists: True` in it, the program also has things:
`guest_ask(path, timeout)` answers `GET /api/family/things`, `/things/preview` and `/material`, and `guest_fetch(src, headers,
timeout)` gives their files, the same as an app would (`docs/commons/materials.md`). `icon` is the name of its mark in `hoard_link/hub/ui/`.

## Small windows

`desktop.open_window(..., window="<key>", uri="hoard://…")` opens a page of an app in a window beside its main one: the same
process and session, its own name, icon, size and place (`--hoard-window` in `shell/`). `uri` is what its pin opens.
