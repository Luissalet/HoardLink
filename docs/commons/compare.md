# Compare: before and after, of anything

Two versions of a thing, one against the other: what changed as data, in one line, and on screen, piece by piece. No model is called: everything
is counted. Code: `hoard_link/fam_compare.py` (Python), `hoard_link/ui/compare.js` (Node and browser; both run `tests/vectors/compare.json`),
`compare-view.js` (`<hoard-compare>`), `compare-mesh.js` and `compare-solid.js` (3D), `compare-slides.js` (decks and albums), `compare-sound.js` and
`compare-wave.js` (sound), `compare-pages.js` (documents), `compare-film.js` (videos), `hoard_link/hub/compare.py`, `compare_pages.py` and
`compare_film.py` (the Hub). `hoard_link/ui/` is
canonical; `js/hoard-commons/` holds the copies (`scripts/sync_vendored.py`).

## In a page

Nothing to load: `/api/family/gestures.js`, already in every page, defines the element and brings the rest the first time one appears.

```html
<hoard-compare before="hoard://cicero/deck/7?revision=r-1f0c" after="hoard://cicero/deck/7"></hoard-compare>
```
```js
const c = document.createElement('hoard-compare');
c.data = { before, after };                                                   // both in the hand
c.before = before; c.after = after;                                            // the same, one by one: what React does with <hoard-compare before={…}>
hoardGestures.compare(before, after, { title, labels: ['18:00', 'Now'], choose, onChoose, view, from });   // in a window
hoardGestures.compare(before, after, { apply: (merged, { kept, discarded }) => save(merged) });           // chosen part by part, handed over with a button
await hoardGestures.compare.glance(before, after, { most: 6 });     // short, for a card: {summary, lines: [{label, parts}], more}
```

Each side is an address, a text, a block of a preview (`{as: 'table', columns, rows}`), a whole preview answer (`{type, title, blocks}`), a list of
records, any object, or `null` (there was nothing).

| attribute | |
|---|---|
| `before`, `after` | addresses. `?revision=…` is that version; `?at=<ISO date>`, the one of that moment |
| `before-label`, `after-label` | «18:00», "Draft 3" |
| `choose` | lets the person choose, change by change, what stays (everything starts kept) |
| `view` | `together`, `sides` (text); `sides`, `page`, `text` (document); `sides`, `curtain`, `one` (video); `curtain`, `blink`, `difference`, `sides` (picture); `distance`, `blink`, `sides` (solid) |
| `bare`, `fill` | without the bar of the summary; as tall as its box, scrolling inside |

Events: `hoard-compare` `{result, error?}`, `hoard-compare-go` `{change}`, `hoard-compare-choose` `{kept, discarded, merged}`. Members: `result`,
`merged`, `next()`, `previous()`, `go(id)`, `keep(ids | 'all')`, `discard(ids | 'all')`. Keys, with the focus inside: J and K go through the changes, A keeps,
X discards (as in the proposals), the arrows move the curtain or turn the solid, `+ - 0` zoom. In a sound or a video, Space plays and B goes to the other one at the same moment; in a
document page by page, B shows the page of before in its place.

`glance` (also exported by `compare.js`) gives a text as one line, with what did not change cut when it is long, and the rest as one line per change.
`parts` is what a change has, plus `'>'` for what came from another place.

## Where it already is

- **The look** (Space): earlier versions in the card, each against the one of now. **Ctrl K**: «Compare» with two things selected (first of all when they are of one kind), «What changed» with
  one that has earlier versions, and «Compare with …» for what the tray holds.
- **`<hoard-proposal>` and the Hub's review**: what changes inside an item, a table or a long text is listed one by one, pictures and solids
  proposed as files are compared, and «Compare» opens the window, where only some of it can be kept: the mix takes the place of the change
  (`POST …/<id>/changes`) and is kept.
- **The desk's time bar**: on an earlier day things look as they were, when their app or the Hub kept that revision, and «See what changed» compares with now.
- **What the agents did** (`#hub/changes`): a thing the Hub had seen before those changes is compared with now.

## The changes as data

```python
from .hoard_link.fam_compare import compare, merge
```
```js
import { compare, merge, plain } from './hoard-commons/compare.js';       // plain(result): ready for JSON
```

`compare(a, b, names=…)` → `{v, type, same, unknown, summary: {es, en}, counts, changes, parts, measures}`. A change:

```json
{"id": "c1", "op": "change", "how": "shorter", "path": "p1/s1", "label": {"es": "Párrafo 1, frase 1", "en": "Paragraph 1, sentence 1"},
 "before": "…", "after": "…", "parts": [["=", "Marta llegó al faro "], ["-", "cuando ya era "], ["=", "de noche."]], "part": 0}
```

- `op`: `change`, `add`, `remove`, `move`. What moved is one change, not one that goes and another that comes.
- `how`. Text: `shorter longer words rewritten divided fused punctuation spelling paragraph sentence split joined`. Table: `cell formula recalculated row
  column sorted`, with `row` and `col` as `[before, now]` (−1: it was not there), `delta` and `formula`. Picture: `region` (`box`, 0 to 1), `tone`, `size`.
  Solid: `width depth height weight volume closed turned place` (`box` in millimetres, `delta`: more than zero sticks out). Code: `lines indent`.
  Deck or album: `picture`, with `pair: [before, now]` (−1: it was not there). Sound: `stretch pause level length`, with `at: [[from, to], [from, to]]` in
  seconds of each. Document: those of a text, with `pages: [before, now]` (from 1; 0: none), `picture` and `layout` (the same text, laid out in another way).
  Video: `shot length tone picture`, with `pair` as in a deck and `at` as in a sound, and what the sound says apart from the cuts. Objects: `field item`; `minor: true` is a saving date and the like, which the summary leaves out.
- `names` calls the fields of an object: `{"eyes": "Ojos"}` or `{"eyes": {"es": …, "en": …}}`. The usual ones have a name already.
- `unknown: true`: it cannot compare the inside; the page shows the two and says so. `parts[n].partial`: only the beginning of a side came.
- Texts are cut where the proposals cut them (`sentences` of `fam_proposals`), joining the passages of one sentence («El Sr. Ortiz»).
- A preview that brings a document and the text taken out of it tells each change once, on its page; the summary starts with the facts that changed.
- A cell may be `{"v": 310, "f": "=SUM(B1:B4)"}` or the text `=…`. Rows are followed by the column that names them, or by what they share.

`merge(a, b, ["c1", "c4"])` is `a` with only those changes, the same kind of value. With all of them it is exactly `b`; with none, exactly `a`. It mixes
texts, code, tables, records, objects and facts; of a picture or a solid it takes one or the other.

A solid is laid on the other before measuring (another origin, another side down). The page measures the distance point by point in a worker, and from
60,000 triangles on it shows the two side by side meanwhile; Python gives sizes, volume, surface and whether it is closed (STL, OBJ and GLB, with
numpy). A block may carry `grams`.

A deck is followed slide by slide: what every slide shares (the template) says nothing of which is which, and one that moved is not one out and one in.
Two sounds are aligned by what is heard in them, so what comes after a cut is still compared with itself; the grain of another take or of noise is not a
change. The page listens in a worker; Python reads WAV by itself and the rest with ffmpeg, when it is there.

A document is compared by its text, and each change is marked on the page. The Hub reads it (PDF, and what else PyMuPDF opens): heads, feet and page
numbers stay out, a word cut at the end of a line is one word and a paragraph that goes on in the next page is one paragraph, so another font or margin is
not a change of every line. `GET /api/compare/sheets?src=` (text, words with their boxes, pictures) and `GET /api/compare/page?src=&n=&w=` (a page drawn)
take in `src` the address a preview gives for the file.
Word, slides, OpenDocument, RTF and web pages have no pages of their own: they are compared by their words, also with the PDF made of them.

Two videos are compared shot by shot: a shot that lasts less is found inside the one of before, so both play at the same moment of it.
`GET /api/compare/film?before=&after=` reads a few small frames a second and the sound with ffmpeg; without it, or when a file is not one the Hub serves,
the two are shown and nothing is claimed.

## Earlier versions

An app that keeps versions gives a fourth function, what `preview` would have said then:

```python
fam_materials.install_fastapi(app, "cicero", things=…, preview=…, material=…, past=lambda ref, revision, at: blocks_of(ref.id, revision, at))
```
```js
installMaterials(app, { app: "links", things, preview, material, past: (ref, { revision, at }) => … });
```

It gets the revision or the date (the other one is empty) and answers blocks, `{title, revision, summary, updated, blocks}` or nothing. For the apps that do not keep them, the
Hub keeps the last thirty views it has shown of each thing, with the pictures, solids, sounds (up to 16 MB) and PDFs somebody looked at; a file nobody
opened back then comes with `lost: true` and is not compared. `GET /api/things/preview?uri=&revision=` (or `at=`), 404 `no_version`;
`GET /api/things/versions?uri=` → `{versions: [{revision, title, since, until, now}]}`; `full=1` brings texts and tables whole.

## In the Hub

`POST /api/compare {before, after, names?, limit?}` (or `GET ?before=&after=`) and the tools `hub_compare` and `hub_thing_versions`.

## Another kind of thing

`loaders[kind]` reads its file into the block, `pairers[kind]` measures one against the other, `compare.js` says what changed and `painters[kind]` draws it:
`{views: [[id, word]], paint(ctx) → {go(change), key(event), stop()}}` (`compare-solid.js` is an example).
