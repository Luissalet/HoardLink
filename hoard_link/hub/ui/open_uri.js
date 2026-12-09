/* Hoard Hub — open by URI (facet open_uri). One small client for the page: where a hoard://<app>/<type>/<id> URI opens
   (GET /api/open), the central memory's hits already resolved (GET /api/open/recall) and opening one in its app's own
   window (POST /api/open, starting the app first only when asked). The command palette and the Search tab share openHit,
   badge and startQuestion from here. */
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

  const es = () => { try { return (localStorage.getItem('hub.lang') || navigator.language || 'en').startsWith('es'); } catch (_) { return false; } };
  const tr = (a, b) => es() ? a : b;
  const say = note => note?.[es() ? 'es' : 'en'] || '';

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
    async open(uri, locator, {start = false, mode = 'window', title} = {}) {
      return json(await fetch('/api/open', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({uri, locator: locator || undefined, start, mode, title: title || undefined})}));
    },
    /** Opens a resolved hit ({uri, locator, open: {action, ok, note...}}) and says how it went in a toast; the one
        path the palette and the Search tab share. A stopped app is started first when the hit says action: start, so
        the caller asks before calling this. Resolves to the POST answer, or null when nothing was sent. */
    async openHit(hit, {mode = 'window'} = {}) {
      const toast = window.hubToast || (() => {});
      const where = hit?.open || {};
      if (where.ok === false || where.action === 'unavailable') { toast(say(where.note) || where.error || tr('No se puede abrir', 'Cannot open'), 'err'); return null; }
      let res = null;
      try {
        res = await this.open(hit.uri, hit.locator, {start: where.action === 'start', mode, title: hit.title});
        if (!res.ok) toast(res.error || tr('No se pudo abrir', 'Could not open'), 'err', say(res.note));
        else toast(res.exact ? tr(`Abierto en ${res.app_name}`, `Opened in ${res.app_name}`) : say(res.note), res.exact ? 'ok' : 'info', res.exact ? say(res.note) : res.url);
      } catch (error) { toast(String(error), 'err'); }
      return res;
    },
    /** The short label of where a resolved hit opens: exact place, the app's home, or unavailable. */
    badge(where = {}) {
      if (where.ok === false || where.action === 'unavailable') return {kind: 'unavailable', text: tr('no disponible', 'unavailable')};
      return where.exact ? {kind: 'exact', text: tr('exacto', 'exact')} : {kind: 'home', text: tr('portada', 'home')};
    },
    /** The question to ask before starting a stopped app to open a hit (null when nothing must start). */
    startQuestion(where = {}) {
      if (where.action !== 'start') return null;
      const name = where.app_name || where.app;
      return {text: tr(`${name} está parada. ¿Arrancarla y abrir el resultado?`, `${name} is stopped. Start it and open the result?`),
        confirm: tr(`Arrancar ${name} y abrir`, `Start ${name} and open`)};
    },
  };
  window.dispatchEvent(new CustomEvent('hub:open-uri-ready'));
})();
