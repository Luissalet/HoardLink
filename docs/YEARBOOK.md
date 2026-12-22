# The yearbook

A year, a month, a project or «since I began the novel», told with the person's own things and laid out as a book: to leaf
through at `/yearbook`, and to keep as a PDF of 170 × 240 mm. It works without a model and nothing leaves the computer.

## How it goes

1. **When.** A year, a month, the last 90 days, or words: «verano de 2025», «del 3 al 7 de abril», the title of a project, «desde que empecé la novela», «desde que llegó la impresora» (`yearbook_when.py`).
2. **What counts.** Before anything is shown, the page lists the apps that may have something, by name only, and the person marks them. Money, health and mail are switches of their own and start off. Apps of papers, other people or looking for work are listed unmarked.
3. **Asking.** Each chosen app is asked its [milestones](commons/milestones.md). One that does not answer is told from its things (their `created` date) and its events; `repos` are the git repositories the Hub knows. Stopped apps are started, asked and stopped again (`yearbook_gather.py`).
4. **Editing.** `yearbook_edit.py` is a pure function from those rows and the person's decisions to a book.
5. **The book.** `ui/yearbook_book.js` composes the pages, the same ones on the screen and in the PDF; on a narrow screen, one column.

## What the editor does

- A **chapter** (a month; a week in a short stretch, a quarter in one longer than two years) opens with what set it apart: the month a novel grew most, a trip, a first time, something finished, something that came back, or fourteen recipes when three were usual. Then a handful of things from different apps, each once. A chapter with nothing says so in a line, and several in a row share it.
- A **story** (four at most, none if there are none) is what shows when apps are put together: a subject that goes through several of them, things made from one another (lineage and references), a work that stops the month another thing arrives and may come back, or one that took many months. Dates are set side by side; no cause is claimed.
- **Threads** draws what went on for weeks, as thick as what was done each month. **First and latest** puts the first version of something beside the last one. **Still open** lists what began and has not ended, with where it stands. An **index** says the pages of every thing.
- Titles nobody wrote (`IMG_2033`, «Untitled») are left out, and so is a day on which most things of an app were created at once, which is an import.
- Every figure comes from a row, and every row opens its thing.

## What the person can do

Click opens a thing in its app, Space looks at it. On pointing at something: **Take out** (it goes from the whole book; Undo, and «Taken out» gives it back), **Change the text**, **Put it first** (what opens the month). **More from March** lists what was left out, to put it in. The cover's colour can be chosen. Decisions stay when the apps are asked again.
Keys: arrows, Page Up/Down, Home, End, `Delete` takes out what has the focus.

## HTTP

| | |
|---|---|
| `GET /api/yearbook` | the books made |
| `GET /api/yearbook/when?q=` | a stretch out of words: `{range: {from, to, kind, label}}` |
| `GET /api/yearbook/sources?when=` (or `from`, `to`) | who can count: `{id, name, on, private, running, starts}`, with nothing of what they have |
| `POST /api/yearbook/make {when \| range, apps, about, lang}` | starts one; `409 busy` while another is being made |
| `GET /api/yearbook/<id>?lang=` | `state` (`working` with `progress`, `ready`, `failed`, `cut`) and the `book` |
| `POST /api/yearbook/<id>/edit` | `{out: {key, name}}`, `{back: key}`, `{text: {key, value}}`, `{front: {chapter, uri}}`, `{add: uri}`, `{cloth: "#rrggbb"}` |
| `GET /api/yearbook/<id>/more?chapter=` | what was left out of a chapter |
| `POST /api/yearbook/<id>/pdf`, `GET …/pdf` | makes it, and gives it |
| `POST …/again`, `…/stop`, `…/delete` | |
| `GET /api/milestones?when=&app=&about=` | the question to the apps, on its own |

Tools: `hub_milestones`, `hub_yearbook`, `hub_yearbook_make`, `hub_yearbook_edit`, `hub_yearbook_pdf`. Event: `hub.yearbook.ready`.

## The PDF

Printed by the Edge or Chrome the Hub opens its windows with, without a window, from a page written beside the book with its own
pictures and fonts (`yearbook_print.py`). `HOARD_HUB_PRINT_BROWSER` names another Chromium and `HOARD_HUB_PRINT_ARGS` adds arguments.

State: `<data>/yearbooks/<id>/`. `book.json` (what was asked and decided), `raw.json` (what the apps said), `pics/`, `book.pdf`.
