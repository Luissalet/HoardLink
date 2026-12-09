# Global search (`search`)

One question to every app that can answer it. Module `hoard_link/hub/search.py`, UI tab "Buscar" / "Search"
(`ui/search.js`; `Ctrl+K` focuses it from anywhere on the page).

## How it works

1. Catalogues: for every app on the contract (`app.agent_contract`) the hub reads `GET /api/agent/tools` through
   `hub.app_tools` (cached 10 minutes; an app that did not answer is retried after 20 s).
2. Picking tools (`pick_search_tools`): the name ends with `_search`, starts with `search_` or is `search`,
   `recall_search`, `library_search`; it is not marked `readOnlyHint: false` / `destructiveHint: true`; its schema has an
   input property named `query|q|text|term|search`; it requires nothing else (besides `limit`). At most 3 per app, the
   plain `search` first.
3. Calls: all in parallel (thread pool), 6 s each, `{prop: q}` plus `limit` only when the schema has it.
4. Normalising (`normalise`): the first list in the answer (`results|items|hits|matches|links|cards|documents|messages|data|...`,
   else any list of objects, one level into `result`/`data`; JSON text and MCP-style `{content: [{text}]}` are unwrapped)
   becomes `{title, snippet, id, url, score?, ref?}` from the usual keys
   (`title|name|subject|front|label|filename`, `snippet|summary|text|excerpt|back|description`, `id|uid|key|*_id`,
   `url|link|href`). Relative URLs are joined to the app's address; HTML is stripped.
5. The hub's own stores: `mail` (facet `mailgate`, mail and chats), `refs` (labels of linked records) and `notify`
   (notification history). Absent facets add nothing; one that raises becomes a group `error`.

6. Mopple (`mopple`, the family's central memory) is the first knowledge source. If the hub knows the app and it is
   running, one `mopple_recall {query, limit}` is sent in parallel with the calls above, with its own 4 s timeout
   (`SearchFacet.mopple_timeout_s`). `apps` maps as far as it maps: a single app becomes `source_app`; several apps are
   filtered on the way back; a request for the hub's own groups only (`mail`, `refs`, `notify`) does not ask Mopple.
   Other filters (`sphere`, `kinds`, `as_of`) are not exposed by the search yet. Mopple is never started from the search.
   Not installed: nothing is reported. Not running, failing, `ok: false` or too slow: an entry in `skipped`
   (`{app: "mopple", reason}`) and the fan-out answers as before.
7. Duplicates: a hit of an app's own search whose `ref` equals a URI Mopple returned, or whose `id` (16 characters or more)
   equals the last segment of a Mopple URI of the same app, is dropped from that app's group. Shorter ids are never
   merged, and the hub's own groups are not touched. Providers that return neither a `hoard://` URI nor a long id are
   not deduplicated.

## HTTP and tool

`GET /api/search?q=&apps=a,b&limit=8` -> `{ok, q, groups: [{app, name, tool, ms, results, error?, own?, knowledge?}], hits, skipped, providers, took_ms}`.
`apps` restricts the search (`mail`, `refs`, `notify` name the hub's own groups). The Mopple group (`app: "mopple"`, `knowledge: true`), when present, is always
first; its hits are `{title, snippet, id (the URI), url, ref, app (origin app), kind, score?, scope?}`. The other
groups follow: with hits first (best score, then most hits), then empty ones, failures last. `providers.mopple` is
`{ok, ms, hits, deduped, error?}` and is absent when Mopple was not asked. `skipped` lists apps with no search tool or no catalogue.
Tool `hub_search {q, apps, limit, passages}` (read-only).

### Passages

`passages` (`&passages=1` over HTTP, `passages: true` in the tool; off by default) adds `granularity: "passage"` to the
`mopple_recall` call: Mopple then ranks passages instead of documents (at most 2 per document, its default). Each hit of
the Mopple group adds `locator` (the cited passage, `""` when none), `chunk_uri` (`null` for an item without fragments)
and `also_in: [{uri, title, chunk_uri, locator, app}]` (other documents holding the same passage text); `snippet` is the
passage. The answer carries `passages: true`. The apps' own searches and the deduplication are unchanged. Without
`passages` the request and the answer are exactly as before. A Mopple too old to know passages refuses the call: the
`skipped` entry and `providers.mopple` then carry `hint` (and `providers.mopple.unsupported: ["granularity"]`), and the
search is not repeated without passages.

## UI

Input (Enter), grouped hits with the app's icon (`/api/apps/<id>/icon`); a click opens the hit's URL, or the app when it
has none. Failures and apps without a search of their own are listed under the hits. A small "Pasajes" / "Passages"
checkbox next to the button asks for passages (and repeats the search when there is a query); a passage hit shows its
locator (`§ p2`) and an "También en" / "Also in" line with the other documents; a `hint` from `skipped` is shown as a line.
