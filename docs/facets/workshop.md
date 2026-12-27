# The workshop (facet `workshop`)

What the DGX Sparks are for right now: the language model, or a workshop for agents and heavy jobs. Page: **Taller** in the menu
(`#hub/workshop`); without Sparks, among the pages of System. Prometheus moves the machines and runs the heavy jobs, on the Spark where it lives, so that part also
works from the phone with this computer off (`docs/WORKSHOP.md` of Prometheus). The Hub adds what needs this computer: its
repositories, the agents of the Agora and bringing their work back.

| Part | Module |
|---|---|
| Routes, tools, page | `hoard_link/hub/workshop.py`, `ui/workshop.js`, `ui/workshop.css` |
| Code there and back over SSH | `hoard_link/hub/workshop_shell.py`, `workshop_remote.py` (runs on the Spark), `workshop_shot.py` |
| Orders for agents | `hoard_link/hub/workshop_orders.py` |
| What somebody new has to know | `hoard_link/hub/workshop_brief.py` |
| Files between the page and Prometheus | `hoard_link/hub/workshop_relay.py` |
| Command line | `scripts/taller.py` |
| For the apps («in the workshop») | `hoard_link/workshop.py` |

## Orders

An order says what is wanted, of which repositories, with which agent, model and effort, until when and with which test. Each
line of the goal that begins with a dash is one agent's part; without parts, several agents do the same to choose from. Each
agent gets a Spark with room, its own copy of every repository with a hundred ports and a data folder, and a sheet with only
what it needs. The Agora's console starts it on this computer, where its session is already open, with the permissions the
person uses there; it works on the Spark through `taller`. When no Spark is a workshop, one without a model is opened for the
order (nothing is unloaded for it); while the model holds them all, the order waits and says so.

The form asks for two things: what is wanted and where. Agent, model, effort, how many, until when, machine and test are under
**More details**, which says in one line what they are now and remembers the last ones. Before sending it says which Spark it
goes to, how long the last ones took to start (or how long preparing a Spark takes) and that nothing touches the PC until it is
kept.

## The machines

Each Spark of the workshop has its own **Close**: what is left there is warned and stopped, it stays free and the model is not
loaded. **Back to the model** loads it. Both say before what stops and how long it takes. What runs on each one is said in plain
words («tests», «server on 26300»); its commands are in the title of the line.

`waiting` (with the reason) → `preparing` → `working` → `delivered`; an agent that ends without handing in is collected as it
is. Then **keep**: the PC's newest code goes under its commits, the test runs, and the commits go to the PC's branch and to
GitHub, one agent after another. It stops, with nothing moved, at `conflict` (also when a file was left without a commit; caches do not count) or `tests_failed`; the same agent can go on with
what is written to it. **Discard** deletes its copies.

State: `<data>/workshop/` (`orders.json`, `copies.json`, `sparks.json`, `orders/<order>/<agent>/` with the sheet, the delivery
and the pictures). Repositories come from the Hub's `repos.json`; `workshop/repos.json` `{id: folder}` adds or corrects.

## Tools

`hub_workshop_status`, `_brief`, `_open`, `_close`, `_copy`, `_run`, `_bring`, `_send`, `_orders`, `_decide`, `_report`, `_job`.
`hub_workshop_brief` gives a new chat everything it needs in one call, with the state of that moment.

## Command line

    taller ficha                                  the same sheet
    taller lleva writer writer-notes              a copy on the Spark with fewer of them
    taller @writer-notes corre check.sh           a bash script of this computer, run there
    taller @writer-notes cambia changes.txt       text changes, all or none
    taller @writer-notes foto :23000 --movil      a picture of a page that runs there
    taller @writer-notes integra --prueba "uv run pytest -q"
    taller cierra spark2                          closes that workshop and loads nothing

Copies, commands and integrating work with the Hub closed; orders, jobs and the machines need it. If the PC gets new commits
while the tests run, `integra` aligns again and repeats the tests only when they touch the same files. `taller ayuda` lists
everything.

## Routes

- `GET /api/workshop` all the page shows; `/status` the machines, as Prometheus says; `/providers` who can be sent, with models and quota left; `/brief` the sheet.
- `POST /api/workshop/orders`, `/orders/plan`, `/orders/<id>/<keep|discard|stop|continue|remove>`; `GET /orders/<id>`.
- `POST /api/workshop/call {name, arguments}` a `workshop_*` tool of Prometheus; `POST /files` and `GET /file?u=` its files,
  streamed; `/workshop/ui.js` and `/workshop/ui.css` its page module.

Events: `hub.workshop.order.created`, `.started`, `.delivered`, `.failed`, `.kept`. When the last agent of an order ends there is
one notice.

Tests: `tests/test_workshop_shell.py`, `tests/test_workshop_hub.py`, `tests/test_taller_command.py` (a make-believe Spark: `ssh`
is a script that runs the order here).
