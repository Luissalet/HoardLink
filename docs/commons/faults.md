# «This is wrong», the same in every app

Press **F8** in any page of the family, point at what is wrong, say it in three words and go on. The errors nobody says
come to the same list by themselves. Nothing leaves this computer, and nothing interrupts: the list
([facets/faults.md](../facets/faults.md)) is there when somebody wants to look.

## What an app does

Nothing. `install_spa` / `installSpa` (through `fam_gestures.install_fastapi` / `installGestures`) serve the two scripts,
put the first one at the start of `<head>` and pass what they gather on to the Hub. After syncing the shared code
(`scripts/sync_vendored.py`, `--files fam_faults.py` brings everything it needs) an app has it.

- A session guard lets `GESTURES_PUBLIC_PATHS` through: the two scripts are in it.
- An app that serves its HTML itself passes it through `inject_script` / `injectGestures`, as for the gestures.
- A server that is not Starlette or Express keeps `site = fam_faults.site_of("atlas", __file__)` and answers what
  `fam_faults.serve(site, method, path, query, raw)` gives, `(status, body)` or None, once it knows the page is its own.
- `HOARD_FAULTS=0` leaves it out; `window.hoardGestures = {off: ['faults']}` leaves out the key in one page.
- An Express app with its own error handler calls `sawError(error, req)` from `hoard-commons/fam-faults.js` in it.
  `installErrorHandlers` already does.

## The gesture

| | |
|---|---|
| F8 | point; F8 again or Escape leaves |
| Ctrl K, «This is wrong» | the same; with one thing selected, about that thing |
| Two fingers held, on a phone | the same, where the fingers are; also «It is wrong» under a long press |
| ↑ ↓ | the element around, the one inside |
| Drag | an area instead of an element |

While pointing the page does not notice: menus stay open and rows lit, because `faults-watch.js` listens before anybody
else. Then a small panel asks what is wrong and shows what goes inside, piece by piece; any piece, or any line of it, can
be taken out. Enter keeps it.

| Piece | What it is |
|---|---|
| Picture | the window as it was, drawn by the page itself (`shoot()`), with the place marked; or only the place |
| Place | the address, the element, how to find it again, the rules that draw it, the thing it belongs to and what looks off |
| Steps | the last 60 things done in this page, with the element of each |
| Console, failed requests | the last 30 and 20, with what was sent and what came back |
| Version, window | version, commit and build; size, density, theme and language |
| State of the page | what it keeps in the browser, its fields and where it was scrolled |
| Data on screen | the answers of the app that this screen was drawn with (what it read is asked again on the spot): with them the screen can be drawn the same in another copy |

Passwords, tokens and keys are never read.

`window.hoardFaults` (after the first F8, or `import('/api/family/faults.js')`): `start({el, at})`, `describe(el)`,
`measure(el)` (what can be told to be wrong without asking: text cut off, overlaps, contrast, an image that does not load,
a raw value, another language, something unlike the others of its kind, a button that did nothing…), `find(place)`,
`shoot()`. `await window.__hoardWatch.point({el})` starts from a button of the app.

## What fails by itself

- **In the page**: uncaught errors, rejections nobody handles, errors written to the console, answers with a 5xx and files
  that do not load. An error the page throws because the server failed a moment before counts as that failure.
- **In the server**: exceptions that reach it or are logged with their traceback, and answers with a 5xx, with the request,
  the frames that are the app's and the values the last two had. An answer that says that something is switched off
  (`…_unavailable`, `offline`, `no_model`) is an answer, not a fault.

While the Hub is off they wait in `<data>/faults-outbox.jsonl` and go with the next page that opens.

## The way back

When a page opens it asks its app, once, what has been fixed: the notice appears where it happened, one time, with before
and after. It is only said when the version that runs has the change. The same answer names the causes still open here;
doing the same without the error three times closes them.

## Routes in the app

| | |
|---|---|
| `GET /api/family/faults-watch.js`, `/faults.js` | the scripts |
| `POST /api/family/faults/report` | a report; `202 {waiting: true}` when the Hub is off |
| `POST /api/family/faults/seen` `{events, passed}` | errors of the page, causes that did not happen again |
| `GET /api/family/faults/here?screen=` | `{fixed: [...], watching: [...]}` |
| `POST /api/family/faults/told` `{ids}`, `/still` `{id}`, `/forget` `{id}` | said; it is still wrong; take the report back |
| `GET /api/family/faults/version` | version and commit that run |
