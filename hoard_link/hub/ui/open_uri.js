/* Hoard Hub — open by URI (facet open_uri). One small client for the page: where a hoard://<app>/<type>/<id> URI opens
   (GET /api/open), the central memory's hits already resolved (GET /api/open/recall) and opening one in its app's own
   window (POST /api/open, starting the app first only when asked). The command palette and any tab can use it. */
(() => {
  'use strict';
  async function json(response) {
    let data = null;
    try { data = await response.json(); } catch (_) { data = {ok: false, error: `HTTP ${response.status}`}; }
    if (data && data.ok === undefined) data.ok = response.ok;
    return data;
  }
  const qs = params => Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');

  window.HubOpenUri = {
    /** {ok, url, exact, app, app_name, state, action: open|start|unavailable, note: {es, en}, ...} */
    async resolve(uri, locator, signal) {
      return json(await fetch('/api/open?' + qs({uri, locator}), {signal}));
    },
    /** {ok, memory: up|down|error, hits: [{uri, title, snippet, app, kind, locator, date, open: {...}}]} */
    async recall(q, {limit = 8, passages = true, signal} = {}) {
      return json(await fetch('/api/open/recall?' + qs({q, limit, passages: passages ? 1 : 0}), {signal}));
    },
    /** Opens it in the app's own window; a stopped app is started first only with start: true. */
    async open(uri, locator, {start = false, mode = 'window'} = {}) {
      return json(await fetch('/api/open', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({uri, locator: locator || undefined, start, mode})}));
    },
  };
  window.dispatchEvent(new CustomEvent('hub:open-uri-ready'));
})();
