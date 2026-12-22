# Embeds: things of one app, alive inside the documents of another

A table of one app in a presentation of another, a 3D model in a report, a character beside the chapter. The thing is not copied: the
document shows it, knows where it comes from and, when the original changes, gets the change as a proposal. No app has code for another:
everything comes out of `things`, `preview` and `material` ([materials](materials.md)).

Code: `hoard_link/fam_inlays.py` (the host, Python), `js/hoard-commons/fam-inlays.js` (the host, Node), `hoard_link/ui/embed.js` (the page),
`hoard_link/hub/embeds.py` (the Hub). `fam_embed.py` is something else: vectors of texts.

## What the document keeps

One line of text, a **mark**:

```html
<hoard-embed uri="hoard://nightingale/table/12" part="rows=1-12;cols=Mes,Ventas" mode="live" revision="r-1f" seen="5d1c…">Ventas por mes</hoard-embed>
```

* `seen` names a **snapshot**: what was seen, with its files, kept for good in the host's own data (`<data>/embeds/`) under a name made from its
  content. The document opens with the other app stopped, gone or on another machine, and without a Hub; undoing the document undoes the embed.
* `mode`: `live` (a changed original arrives as a proposal) or `fixed` (it stays and says that the original has changed).
* `part`, optional: `rows=1-12`, `cols=A,B`, `show=bars|line|area|pie`, `page=3`, `quote=…;before=…;after=…`, `section=…`,
  `view=<yaw>,<pitch>,<zoom>` (a model, radians), `area=x,y,w,h` (0 to 1), `t=12-40` (seconds), `block=1`. `;` separates; the characters
  `% ; = < > " & #` go percent-encoded. `hoard://app/kind/id#rows=1-5` says a part in the address itself.

An app whose documents are blocks keeps the same as an object on the block: `"embed": {uri, part, mode, revision, seen, title}`.

## The host

```python
inlays = fam_inlays.install_fastapi(app, data_dir, "atlas", proposals=proposals)
```

adds `/api/family/embeds…`, the element, the tools `embed_make` and `embed_check` (in the catalogue of the app's proposals) and, for a `live` embed
whose original changed, a proposal of session `embeds`: the marks are found in what the app's `load` returns, in any text and at any depth.
What the person discards does not come back until the original changes again. `refit(block, snapshot, mark, host)` gives a block app its block again;
`title(uri)` names the document. A server that is not Starlette calls `fam_inlays.answer(inlays, method, path, query, body)`.

```js
const inlays = createInlays({ app: "writer", dataDir, proposals, title: (uri) => … });     // refit too, for an app of blocks
installInlays(app, inlays);                                                               // Express, after express.json() and before the SPA
```

is the same in Node (`fam-inlays.js`), over the same folder and with the same marks: either twin reads what the other wrote.

| route | |
|---|---|
| `POST /api/family/embeds {uri, part, mode, host, title}` | `{mark, embed, snapshot}` |
| `GET /api/family/embeds/<seen>`, `…/file/<name>` | a kept snapshot and its files; they never change |
| `POST …/check {host, marks}` | `{items: [{uri, part, seen, state, now?, mark?, reason?, proposal?, change?, decided?}]}`; `state` is `same`, `changed`, `lost`, `gone` or `unknown` |
| `POST …/bake {text, to}` | the text with its embeds as plain HTML, Markdown or words |

On the way out: `inlays.bake(text, "html" | "markdown" | "text")`, and `inlays.pieces(mark)` for an exporter of its own: `table` {columns, rows, numeric},
`image` {path, vector?, width, height, alt}, `text` {text, format, quote, code} and a `caption`. A table leaves as a table, a chart as a vector with its
picture beside, a model as a picture from the chosen angle with its size. Never a gap.

## The page

```html
<script type="module" src="/api/family/embed.js"></script>
```

The element inherits font and colour, so it sits on paper and on a dark page. It paints from memory when it was painted before, loads the rest near
the screen, and asks once per document whether the originals have changed. A page that cleans its HTML lets `hoard-embed` through with its attributes.

`hoardEmbeds.attach(editor, {host, insert, change})` takes things from a drop, a pasted `hoard://` address and Ctrl K (`links: false` when the editor cannot hold a bare address); `hoardEmbeds.choose({uri, host, part})`
is the window that picks a thing and its part. `<hoard-embedded uri>` lists the documents that show a thing and what it has inside.

## The Hub

`GET /api/embeds/take?uri=&part=&host=` cuts the part and returns the snapshot. `POST /api/embeds/check` compares: another revision only counts when that
part is different. `POST /api/embeds/placed` keeps what each document holds as rows of the lineage of `materials` (route `embed`), so `GET /api/embeds?uri=`,
`/api/things/one` and `/api/materials/lineage` answer from both ends, and a document cannot end up inside itself (`loop`). When an original
changes the running hosts are told (event `embeds.changed`); a stopped one looks when the document is opened. Tool: `hub_embeds`.

Models are drawn by `hub/mesh_picture.py` with the camera of `gestures.js`; charts by `hub/table_chart.py`. Both work without a browser.
