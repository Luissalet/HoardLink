# Working without a connection

One way for every app: what was read last is still there, what is sent waits and leaves in order when the connection is back, and a file can be kept to use meanwhile. Browser part: `hoard_link/ui/offline.js`. App part: `hoard_link/fam_offline.py` and its Node twin `js/hoard-commons/fam-offline.js`.

## In a page

```js
import '/api/family/offline.js';            // leaves window.hoardOffline; the service worker uses the same file
const off = window.hoardOffline;
```

**Read.** The network first. If it does not answer, or takes more than 3.5 s and something was kept, the last good answer; for the next 8 s the rest of the page does not wait for the same silence again. A page that answers with `X-Hoard-Build` equal to the build the worker keeps gets its scripts and styles from there, without asking for each one. A page of another build waits up to 20 s for its own files, and none of them is mixed with the kept ones: the next worker keeps them all together.

```js
const { data, at, kept } = await off.read('listening', () => api('/api/listening'));   // kept: true when it is the one from `at` (ms)
```

An error with a `status` between 400 and 499 is passed on: it did answer, and the thing is gone.

**Send.** It leaves now if it can. If not, it is kept and leaves in order later, also with the page closed where the browser allows it.

```js
const r = await off.send('/api/capture/add', { body: formData });                  // {ok, status, data} or {ok: true, queued: true, id}
await off.send('/api/listening/7/place', { body: { at: 812.4 }, key: 'place:7' });  // the last one with a key replaces the ones still waiting
```

- `body`: an object (JSON), a `FormData` with files, a `Blob` or a text. `method`: `POST` by default. `title`: how it is shown while it waits.
- Every send carries `X-Hoard-Did-At` (when it was done, ISO) and `X-Hoard-Once` (its id).
- A refusal (4xx) is not lost and does not hold the rest: it stays in `waiting()` with its `error`, to be tried again or dropped.
- With no room left: `{ok: false, error: 'space'}`.

**Keep files** (sound, images, PDF).

```js
const r = await off.keep('audio:7', '/api/listening/7/audio', { revision, bytes, meta, progress: (have, of) => … });
// {ok: true, bytes} · {ok: false, reason: 'space', need, free} · {ok: false, reason: 'network', have}: the next call goes on from there
const src = await off.url('audio:7');       // blob: with jumps inside the file, also on iOS; null until it is whole
await off.kept();                           // [{key, url, revision, bytes, have, whole, meta, at}]
await off.release('audio:7');  await off.space();   // {free, used, persisted}
```

It goes on from the middle if the server answers `Range` requests; otherwise it starts over. Another `revision` replaces the file.

**Show it.** `off.waiting()` gives `[{id, key, url, title, at, tries, error, status}]`; `off.flush()`, `off.drop(id)`, `off.retry(id)`, and `off.online` is the last thing known. Event `hoard-offline` on `window` with `{what}`: `queued`, `sent`, `failed`, `dropped`, `progress`, `kept`, `released`, `refreshed`, `online`, `offline`.

## With the service worker the page changes nothing

The app says what is kept and what may leave later, and plain `fetch` calls work without a connection.

```python
from .hoard_link import fam_offline
fam_offline.install_fastapi(app, name="Boltagon's Hoard", short_name="Boltagon", static_dir=STATIC,
    reads=[r"/api/listening(/[^/]+)?"],                    # GETs answered with what was kept
    sends=[r"/api/listening/[^/]+/(place|marks)"],         # POSTs that may leave later
    share={"to": "/api/capture/add", "then": "/?shared=1"})   # optional: appear in the phone's Share
```

```js
import { installOffline } from "./hoard-commons/fam-offline.js";       // before the routes of the app
installOffline(app, { name: "Links Hoard", staticDir: DIST, reads: [/^\/api\/links$/], sends: [] });
```

- It serves `/sw.js` (scope `/`), `/manifest.webmanifest` and `/api/family/offline.js`. `service.install_pwa(…, reads=…, sends=…, share=…)` is the same. One service worker per app: a page that already registers `/sw.js` needs nothing else; the rest call `hoardOffline.register()`.
- `reads` and `sends` are regular expressions of whole paths, without the query.
- `hoardOffline.last(key)` is what `read(key, …)` kept, without asking anybody: `{data, at}` or nothing. For what a page prepares before it is needed (the coming weeks of a calendar).
- A POST in `sends` without a connection is answered `202 {"ok": true, "queued": true, "id": "…"}`. A kept answer carries `X-Hoard-Kept` (ms). What is in neither list goes to the network as always, and a stream of events is never kept.
- When the worker is installed it keeps the page with everything it loads, following its modules and styles.
- `share`: the phone's Share sends a form (`title`, `text`, `url`, `files`) to `share.at` (`/share-in` by default). If the app answers there, its answer is shown; without a connection the form waits for `share.to` and the page goes to `share.then`.

`sends` is for what can be repeated or undone: deciding, noting, marking, leaving something at the door. Nothing that pays, sends outside or deletes.

## Only once

An answer can be lost after the work was done. `install_fastapi` and `installOffline` remember the good answers by `X-Hoard-Once` (in `<data>/sent-once.jsonl`, 2,000 or 30 days) and give the same one to a repeated request, with `X-Hoard-Again: 1`, without doing it twice. Errors are not remembered. `fam_offline.did_at(request.headers)` / `didAt(req)` says when the person did it.

`send(url, {first: true})` keeps what cannot be made again (a photo, a recording) before it leaves: closing the page half way loses nothing. A server has to refuse a body that does not arrive whole, or the repeated request gets the answer of the half one.

## The Hub

`hoard_link/hub/offline.py` says which of the Hub's addresses take part, and `ui/away_notice.js` says «No connection» at the bottom of the page, with what is still to be sent. On the Hub's own computer the page does not install the worker; `localStorage['hub.offline'] = '1'` does, to try it.
