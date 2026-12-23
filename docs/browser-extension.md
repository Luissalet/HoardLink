# The browser extension

`hoard_link/hub/extension` is a Manifest V3 extension for Chrome and Brave with no build step. It brings the gestures of the family to any web
page and does everything the two earlier extensions did (the one of Links and Faustus Browser Session), which stay valid for whoever has only
that app.

## Install

The Hub says it in **System → Browser**: open `chrome://extensions`, turn on developer mode, press “Load unpacked” and choose the folder. It has
the same fixed id as Faustus Browser Session (`cneonpjikbdhbaddfpmmdjemfdphlppa`), so it takes its place, keeps its saved sessions and needs no
change in Faustus's relay. When the Hub brings a newer version, the extension reloads itself the next time the browser opens or within half an
hour, unless one of its windows is open.

The browser does not give Ctrl K to an extension by itself: the palette starts on Alt K and the keys are changed in
`chrome://extensions/shortcuts`. A page that uses those keys keeps them; pressing twice opens the palette.

## What it does

| Gesture | What happens |
|---|---|
| Palette (Alt K, or the menu of the right button) | Over the page, with the chosen sentence, picture, table, link or video; with nothing chosen, what the page is: a recipe, a product, an event, a person, an article. The rows are the family's own: convert, add to, tray, ask Faustus, tonight. |
| Highlight (Alt Shift H) | Kept in Links with a note and a colour, and in the Hub while Links is closed. Found again by its words, what surrounds them and its heading; the panel says when the text has changed or is gone. They show by themselves only on the sites where it is allowed. |
| Save folded (Alt Shift L) | The page as it is seen, signed in or not, or the PDF, DOCX or EPUB of the tab, saved in Links and opened at fold level 2. Without the Hub it goes straight to Links. |
| Side panel (Alt Shift F, or the button) | What is already known of the page, its highlights, Faustus, the tabs lent to Faustus and the tray. Text, links, pictures and files can be dropped on it, and something from the tray can be put in the field of the page. |

The number on the button is what is already known of the page: saved, highlighted, made with it or cited; and watched or someone's site when the app that
knows it says so (`web` in its `things`, docs/commons/materials.es.md).

What leaves a page keeps where it came from: a sentence goes with author, title and an address that opens at those words; a picture has its
author, licence and page written inside the file (EXIF and XMP), without encoding it again; a table goes as CSV; a recipe, an event or a person
goes with the fields the page itself declares.

## What it may touch

- Nothing is put on a page, and nothing is read from it, until the person presses something of the extension there (`activeTab`). Permission for a
  whole site is asked for only to show the highlights by themselves, once per site.
- Without being asked, it tells the Hub on this computer the address of the page in front, to say what is known of it. The Hub looks, answers and
  forgets it. It can be turned off in the settings.
- On banks, payments and mail it does nothing at all: it reads nothing and does not tell the address (`lib/quiet.js`; the person adds and takes out
  sites). It does not run in private windows.
- What a page says is text of a stranger. It is kept and shown as data; Faustus gets it as `web_pages`, apart from what the person writes, and no
  sentence of a page is ever an order.
- `debugger` is for the tabs Faustus uses, as in Faustus Browser Session: tabs are listed with quiet sites masked, and such a tab is used only when
  the person lends it from the panel.

## Inside

`sw.js` is the worker; `lib/` what it shares with its pages (Hub client, quiet sites, words, capture); `page/` what is put on a page when asked;
`ui/` the palette frame, the panel and the settings; `agent/` Faustus's hands. `common/` and four files of `agent/` are copies:
`python scripts/sync_extension.py [--faustus DIR]` brings them, `--check` says what is behind.
Its pages have the look of the Hub: `common/theme.css` is the shared theme and `ui/look.css` the Hub's parts and its light colours; the palette takes
both from there.

The Hub's side is the facet `browser` (`hoard_link/hub/browser_extension.py`). The browser itself writes the origin of the requests, which no page
can send:

| Route | What it does |
|---|---|
| `POST /api/browser/known {url}` | What the person has of a page, from what the Hub keeps: no app is started. |
| `POST /api/browser/keep {what: page, quote or image, page, …}` | Makes a thing of what was chosen and gives back its address. |
| `POST /api/browser/marks {url}`, `/marks/save`, `/marks/remove` | The highlights of a page. |
| `POST /api/browser/hello`, `/panel`, `/folder`, `GET /api/browser` | Version, Faustus's chat for the panel, the folder, the state. |

Tools: `hub_web_known`, `hub_web_highlights`, `hub_browser_extension`.

`tests/extension/test_extension_browser.py` loads the extension in Chromium with a real Hub on ten kinds of page and the difficult ones
(`tests/extension/pages.py`): its own Ctrl K under a strict policy, an open dialog, a page that gives orders, a page that changes between visits.
