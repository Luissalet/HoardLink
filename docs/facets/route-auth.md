# Who may call the Hub's data routes

The Hub listens on loopback only, but any local process can reach it. Routes that return family data (search hits,
titles and excerpts of the central memory, what the person opened, which apps run) answer only:

* **the Hub's page** — a request from the page itself (`Sec-Fetch-Site: same-origin`/`none` and the Hub's own origin;
  writes also carry the page's session header, `X-Hoard-UI-Session`), or
* **a family token** — `Authorization: Bearer <token>`: the Hub's `data/mcp-token` or any app's own token.

Actions of the Hub itself (settings, restore passes, reloads, clearing history) take the Hub's page or the Hub's token
only; an app's token gets `403`. Anything else gets `401` (`403` from the cross-site guard) and no data. The helpers
are `deny_anonymous(req)` and `deny_unless_hub(req)` in `hoard_link/hub/facets.py`; every new data route starts with
one of them.

| Route | Who may call it | Anonymous |
|---|---|---|
| `GET /api/open?uri=&locator=` | page / family token | 401 |
| `POST /api/open` | page (with session) / family token (apps relay with their own token, `fam_open.py`) | 401 (403 for a page without session) |
| `GET /api/open/recall?q=` | page / family token | 401 |
| `GET /api/open/describe?uri=` | page / family token | 401 |
| `GET /api/family/open?uri=`, `GET /api/family/open/describe?uri=` (the same two, under the names every app serves) | page / family token | 401 |
| `POST /api/family/open` | page (with session) / family token | 401 (403 for a page without session) |
| `GET /api/family/uri-links.js` | anyone: the script of «family links», no data | 200 |
| `GET /api/today/home` | page / family token | 401 |
| `POST /api/today/home/settings`, `/history/clear` | page / Hub token | 403 |
| `GET /api/app-restore` | page / family token | 401 |
| `POST /api/app-restore`, `/api/app-restore/settings` | page / Hub token | 401 |
| `GET /api/knowledge/status` | page / family token | 401 |
| `GET /api/search`, `POST /api/search` | page / family token | 401 (403 for a page without session) |
| `GET /api/manifests` | page / family token | 401 |
| `POST /api/manifests/reload` | page / Hub token | 401 |

`tests/hub/test_route_auth.py` walks this table: every route without credentials (and with a forged cross-site
browser) gets 401/403 with no data and runs nothing; an app token reaches the family routes and gets 403 on the Hub's
actions; the Hub token and the page's session reach all of them.

Older read routes of the Hub (`/api/apps`, `/api/events`, `/api/backups`, ...) keep their previous behaviour; this
table covers the routes added with the front page, the URI opener, the central memory panel, restore and search.