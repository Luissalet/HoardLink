# Speed: what the family gives, and the rules

A click answers in 100 ms, an app shows its content in 1 s, and nothing works while nobody looks. Three common pieces
do most of it. `install_spa` / `installSpa` install the first one alone.

## 1. Compression for a phone

`hoard_link/fast.py` (`Shrink`) and `js/hoard-commons/shrink.js` compress pages, scripts, styles and JSON when the
request comes from another machine. On this one nothing is compressed: the memory copy is faster. Streams, ranges and
images pass untouched. `HOARD_SHRINK=0` turns it off. An app with its own server: `fast.install(app)` or
`installShrink(app)`.

An app that serves others inside it compresses once, outside: what goes inside another app comes plain, because its page
is often completed on the way (a bar, addresses, the manifest). So the one outside needs `fast.install(app)`, or
`fast.Shrink(app)` when it is not a Starlette app.

## 2. Long lists: `ui/fast.js`

A list of 10,000 rows painted whole costs seconds. `fast.js` paints what is on screen and reserves the space of the
rest, so the scroll bar has its real size and nothing jumps. Rows may have different heights, and may sit in a grid.
Below 120 rows it does nothing.

React (bundled from the package folder of your app, or from `server/hoard-commons/fast.js` in a Node app):

```jsx
import * as React from 'react';
import { rowsHook } from '../../kafka_hoard/hoard_link/ui/fast.js';
const useRows = rowsHook(React);

const list = useRows(papers, { as: 'tr' });               // 'li' in a <ul>, 'div' (the default) elsewhere
<tbody ref={list.ref}>{list.before}{list.rows.map((p) => <Row key={p.id} paper={p} />)}{list.after}</tbody>
```

`longList(React)` is the same as a component: `<Long as="ul" items={rows} list={ref}>{(row, i) => <Row key={row.id} />}</Long>`.
Use it for a list inside another one (a section by day or by state) and with the keyboard: `ref.current.show(i)`.

Without a build:

```js
import { rowsInto } from '/api/family/fast.js';
const list = rowsInto(tbody, papers, (p) => rowElement(p));     // an element or its HTML
list.update(filtered);
```

`list.show(i)` brings a row into view even when it is not painted (a deep link, a selection moved with the keyboard).
`list.first` is the position of the first painted row. Options: `size` (first guess of a row's height), `over` (rows
painted beyond the edge), `from` (from how many rows on). The rows must be direct children of the box, with the box's own
layout; one hook per group in a list with headings.

## 3. Repeated work: `every`

```js
import { every } from '/api/family/fast.js';
const stop = every(15000, async () => { const r = await load(); return r.changed; });
```

It runs only while the window is on show, and at once when it comes back. A job that answers `false` or fails is asked
less and less. `stop.now()` asks now. Prefer an event when there is one (`/api/events/stream` of the Hub); `every` is for
what has none.

## Rules

- **What the first screen needs, and no more.** A list asks for its columns, not for the whole text of each document. A
  heavy view (editor, map, 3D, chart) is a `lazy(() => import(...))` of its own.
- **Ask at once what does not depend on the rest**: `Promise.all`, never a chain of `await`.
- **What is known is shown now**, and the rest arrives in the space reserved for it (`h-esq` with its shape).
- **Thumbnails, not originals**, with `loading="lazy"`, `decoding="async"` and their `width` and `height`.
- **An index for each `WHERE` and `ORDER BY` of a list**, one transaction for many rows, and `synchronous=NORMAL` with WAL.
- **Nothing heavy at import time**: `numpy`, `PIL`, `cv2`, `mcp` and the like are imported in the function that uses them.
