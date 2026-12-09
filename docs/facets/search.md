# Global search (`search`)

One question to every app that can answer it. Module `hoard_link/hub/search.py`, UI tab "Buscar" / "Search"
(`ui/search.js`; `Ctrl+K` opens the command palette, whose «Buscar en todo el contenido» lands here with the text).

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
   (`SearchFacet.mopple_timeout_s`). `apps` becomes the memory's own `source_app`: one app as a string, several as a
   list (the memory filters, so `total`, the pages and the counts stay exact; nothing is cut on the way back); a
   request for the hub's own groups only (`mail`, `refs`, `notify`) does not ask Mopple.
   The memory's search options (below) go with it. Mopple is never started from the search.
   Not installed: nothing is reported. Not running, failing, `ok: false` or too slow: an entry in `skipped`
   (`{app: "mopple", reason}`) and the fan-out answers as before.
7. Duplicates: a hit of an app's own search whose `ref` equals a URI Mopple returned, or whose `id` (16 characters or more)
   equals the last segment of a Mopple URI of the same app, is dropped from that app's group. Shorter ids are never
   merged, and the hub's own groups are not touched. Providers that return neither a `hoard://` URI nor a long id are
   not deduplicated.

## HTTP and tool

Both routes answer the Hub's page or a family token only (`401` and no hits otherwise; see
[route-auth.md](route-auth.md)).

`GET /api/search?q=&apps=a,b&limit=8` -> `{ok, q, groups: [{app, name, tool, ms, results, error?, own?, knowledge?}], hits, skipped, providers, took_ms}`.
`apps` restricts the search (`mail`, `refs`, `notify` name the hub's own groups). The Mopple group (`app: "mopple"`, `knowledge: true`), when present, is always
first; its hits are `{title, snippet, id (the URI), url, ref, app (origin app), kind, score?, scope?}`. The other
groups follow: with hits first (best score, then most hits), then empty ones, failures last. `providers.mopple` is
`{ok, ms, hits, deduped, error?}` and is absent when Mopple was not asked. `skipped` lists apps with no search tool or no catalogue.
Tool `hub_search {q, apps, limit, passages, match, prefix, with_title, order, order_by, offset, per_document, kinds,
meta, locator_prefix, locator_prefix_not, scope, freshness, dates, matched_terms, facets}` (read-only). `POST /api/search` takes the same
names in a JSON body; the page uses it so that the words never travel in a request line (the hub's request log keeps
request lines at debug level). Nothing in the search logs the words.

### Passages

`passages` (`&passages=1` over HTTP, `passages: true` in the tool; off by default) adds `granularity: "passage"` to the
`mopple_recall` call: Mopple then ranks passages instead of documents (at most 2 per document, its default). Each hit of
the Mopple group adds `locator` (the cited passage, `""` when none), `chunk_uri` (`null` for an item without fragments)
and `also_in: [{uri, title, chunk_uri, locator, app}]` (other documents holding the same passage text); `snippet` is the
passage. The answer carries `passages: true`. The apps' own searches and the deduplication are unchanged. Without
`passages` the request and the answer are exactly as before. A Mopple too old to know passages refuses the call: the
`skipped` entry and `providers.mopple` then carry `hint` (and `providers.mopple.unsupported: ["granularity"]`), and the
search is not repeated without passages.

### Memory options, pages and counts

The options of the central memory's recall are forwarded as they are, after the same checks `fam_know.recall` and the
memory apply (an unknown name, a wrong value or a refused combination answers 400 before anything is asked):
`match` (`any`, `all`, `text`, `phrase`, `substring`), `prefix` (with `all`/`text`/`phrase`), `with_title` (with
`all`/`phrase`/`substring`), `order` (`relevance`, `recent`), `order_by` (`valid_from`, `recorded_from`, `meta.<key>`;
with `recent` only), `offset`, `per_document` (1-20, with passages), `kinds` (list), `meta` (`{key: value | [values]}`),
`locator_prefix` / `locator_prefix_not` (lists), `scope` (a sphere name or `{sphere, project, world}`), `freshness`,
`dates` and `matched_terms` (booleans: each memory hit then adds `dates: {valid_from, valid_to, recorded_from}`, and
`matched_terms` / `matched_words`, the words of the query it matched and the words of its text they matched).
Over GET: booleans as `1`/`0`, lists comma-separated or as a JSON list, `meta` and `scope` as JSON. Without any of them
the request to Mopple is exactly the classic one.

- `limit` is 0 to 500 (hits per source; the apps' own searches get at most 50). Above 100 needs a paged option, as in
  the memory. `limit: 0` asks the memory for the count alone (`offset: 0` is added so the answer is the paged one) and
  answers `count_only: true`.
- Any paged option makes the memory's answer paged: the search adds `total`, `has_more`, `offset`, `terms`
  (`{used, dropped, too_short, prefixed?}`) and `freshness` (`{app: {last_recorded, imports, last_ok?, lag_s?,
  failing?, stale}}`; `stale` when an importer failed on its last run or none succeeded within 48 h; an app without
  importers is never stale).
- Options only the memory understands (`kinds`, `meta`, `locator_prefix`, `locator_prefix_not`, `scope`), a page after
  the first (`offset > 0`) and `limit: 0` ask the memory alone: no app search, no hub store, `sources: "memory"`.
- `memory` says how the memory did: `up`, `down` (not running), `error`, `building` (a `substring` search while its
  trigram index is being built: `retry_after_s`, `providers.mopple.reason: "substring_index_building"`), `absent` (not
  installed) or `skipped` (only the hub's own stores asked). An older memory that refuses an option is named in
  `providers.mopple.unsupported` with a `hint`; nothing is retried without it.
- Every hit with a `hoard://` URI (the memory's and the apps' own) carries `open`: where it opens, from
  `open_uri.resolve` with one app snapshot (`url`, `exact`, `app`, `app_name`, `state`, `action`, `hosted_in`,
  `guest_name`, `module`, `locator_used`, `reason`, `note`, and `memory_page` when the place is not exact and the
  memory can show the item: see [open-uri.md](open-uri.md)). Memory hits carry `date` when the hit has one
  (`valid_from`, `recorded_from`, ... or `source.added_at`).
- `facets: true` (first page only) adds `facets: {ok, ms, exact: true, complete: true, total, apps: [{app, name,
  count, exact: true}], kinds: [{kind, count, exact: true}], partial?}`: the memory's own counts
  (`facets: ["origin_app", "kind"]` of `mopple_recall`), exact for the whole result list and computed in the page's own
  call: no window of hits is read and nothing is approximate. With an `apps` filter the origin apps are counted once
  more without it, and with a `kinds` filter the types without it (one `limit: 0` recall each, in parallel with the
  page, 1.5 s), so the chips of the other apps and types keep their numbers and can be added; an app's count keeps
  the type filter and a type's count keeps the app filter. A count beside the page that is not back in time leaves
  the filtered counts and names the dimension in `partial` (`["apps"]`, `["kinds"]`). A selected app or type without
  hits is listed with `count: 0`. `facets` gives the paged answer (`total`, `has_more`...) even without another paged
  option.
- An older memory that refuses `dates`, `matched_terms` or `facets` is asked once more without them: the hits come
  back, `providers.mopple.unsupported` names what was left out (with a `hint`) and `facets` is `{ok: false, error:
  "unsupported"}`. Any other refused option is named and not retried, as before.

## UI

The tab is the family's search engine. A box that searches while typing (two letters, 300 ms, the previous request
aborted; Enter searches at once), Documents / Passages, match (any word, all, exact phrase, inside a word, word start =
all + prefix), order (relevance, newest), scope (everything or the active sphere, when the sphere selector is there),
chips for origin apps and types with the memory's exact counts (several apps and several types can be on at once; the
chips that are off keep their own counts), the exact total, «Searched / Dropped / Too short», a warning per late app
and the freshness detail, and «Load more» (20 per page, memory only). Each result: title, origin app (a hosted app
with its host), type, how long ago it is from (the full date on hover), snippet and title with the words it matched
marked (the memory's `matched_words`, whole words; the words of the query for the apps' own hits), readable locator,
«exact» or «home» and «stopped»; actions: Open (through `ui/open_uri.js`, shared with the palette:
`HubOpenUri.openHit`, `badge`, `startQuestion`; a stopped app asks inside the row before starting), See in the memory
(only when its app has no exact place and the memory runs: the memory's own page of the item,
`HubOpenUri.openMemory`), Copy URI and See related (searches the title). The apps' own hits are under «Other sources», five per app with «Show more». States: idle hint, searching,
nothing found (with «Try any word» / «Clear filters»), error with Retry, memory down or not installed, index being
built (counts down and retries by itself). The state lives in the hash: `#hub/search?q=&view=passages&match=&order=
&app=&kind=a,b&scope=`; typing replaces the entry, every other change pushes one, so a search can be linked, reloaded
and undone with Back (`app=` holds one app or several, comma-separated). Keyboard: Arrow Down from the box to the results, arrows between results, Home/End, Enter opens.
Browser test: `tests/hub/test_search_browser.py` (1440 and 390 px; `HUB_SEARCH_SHOTS=<folder>` saves screenshots).
