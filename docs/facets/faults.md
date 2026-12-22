# What is wrong, one line per cause (facet `faults`)

Module `hoard_link/hub/faults.py`, page `ui/faults.js` (System → Faults: above, what is down or missing now, from the `attention` block of `today_home` ([today.md](today.md): a facet that knows of something wrong gives `attention()` and it shows here, in State, in the status bar and in `hub_faults`); below, on request, the check of every app, `GET /api/audit`), places in the source `hoard_link/hub/fault_where.py`.
How it gets here from every app: [commons/faults.md](../commons/faults.md).

## The list

- **Said by somebody** (F8) goes first, always. Errors that had already happened on the way there go inside the report and
  leave the list.
- **Seen by the apps** is joined by cause: the kind of error, its message without its data and the function of the app where
  it was raised. What page and server saw of one request is one line. It is shown when it bothers: it came after something
  the person did, on several days, in several places or again after being fixed. The rest is a number («14 minor ones»).
- **Found by others** (`hub_fault_note`): test users, test runs, agents.

It sends no notice. What stops happening closes itself: three times the same thing without the error, or two weeks without
it. If it comes back, so does the line.

`status`: `open`, `working` (Faustus is on it), `proposed` (a fix to keep or discard), `kept` (the change is in, the app has not
started with it yet), `fixed`, `closed` (`closed_by`: `stopped`, `quiet`, `person`).

## Where it is

`where` gives the places of the source that explain a fault, without a model: the frame where it was raised; for a build that
lost its names, the source that has the same words around that column; the route that answers a failed request; the rule that
sets the property that looks off; the component that writes that text, also through a table of translations.

    python -m hoard_link.hub.fault_where <app folder> <report.json>

## Routes

| | |
|---|---|
| `GET /api/faults?app=&all=1&closed=1` | `{faults, minor, closed, apps}` |
| `GET /api/faults/<id>` | whole, with `where`, `causes`, `work`; `?state=1` adds the state of the page and its data |
| `GET /api/faults/<id>/picture`, `/picture/before`, `/picture/after` | |
| `POST /api/faults/note` `{app, words, by, how?, screen?, severity?, key?}` | |
| `POST /api/faults/<id>/repair` `{when: "now" \| "tonight"}` | hands it to Faustus |
| `POST /api/faults/<id>/close`, `/reopen` | |
| `POST /api/faults/<id>/work` | how the repair goes, from Faustus: `state` is `queued`, `written`, `repeating`, `mending`, `proposed`, `kept`, `not_repeated`, `no_change`, `discarded`, `undone` or `failed` |

Apps use `/report`, `/seen`, `/here`, `/told`, `/still` and `/forget` with their own token.

## To Faustus

What somebody pointed at goes to Faustus on its own, and waits here while it is off; anything else in the list goes with
«Mend» (`/repair`). A Faustus that takes faults (`POST /api/faults/take`) repeats it and leaves a change to keep. Any other gets it in its
night queue ([night.md](night.md)) as `brief()` tells it: what is wrong, the element, the error, the requests, the steps and the code around the
three likeliest places. `work.mark` is its place in that queue; it leaves it when the fault is closed or taken back. In the
morning `work.state` is `written` and `work.piece` the night's page with the cause and the change, which opens inside the line.

Tools: `hub_faults`, `hub_fault_note`, `hub_fault_repair`, `hub_fault_close`. Events: `fault.reported` `{id, app, title}`,
`faults.changed`. Data: `<data>/faults.db` and `<data>/faults/<id>/`; what ended leaves after 45 days.
