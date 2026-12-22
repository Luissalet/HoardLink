/* Hoard Hub — open by URI (facet open_uri). One small client for the page: where a hoard://<app>/<type>/<id> URI opens
   (GET /api/open), the central memory's hits already resolved (GET /api/open/recall) and opening one in its app's own
   window (POST /api/open, starting the app first only when asked). The command palette, the Search tab and «Hoy» share
   openHit, badge and startQuestion from here; memoryPage / openMemory offer the central memory's own page of an item
   when its app cannot go to the exact place («Ver en la memoria»); relative and marked help show a hit's date and the
   words it matched; links(root) turns the hoard:// URIs written in any text of the Hub into family links. */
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
  const fold = value => String(value).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const WORD = /[\p{L}\p{N}_]/u;
  let linksScript = null;        // the «family links» module, imported once
  const {el, api} = window.HubFacets.ctx;

  function previewButton(label, kind, action) {
    const button = el('button', kind, label);
    button.type = 'button';
    button.onclick = action;
    return button;
  }

  async function copyText(text, container = document.body) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* fall back below */ }
    const focused = document.activeElement;
    const area = el('textarea');
    area.value = text; area.readOnly = true; area.style.position = 'fixed'; area.style.opacity = '0';
    container.append(area);
    area.select();
    try { return document.execCommand('copy'); } catch (_) { return false; }
    finally { area.remove(); focused?.focus(); }
  }

  function familyAddress(uri, locator) {
    if (!uri?.startsWith('hoard://') || !locator) return uri;
    const fragment = encodeURIComponent(locator).replace(/[.!'()*~]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
    return uri.split('#', 1)[0] + '#' + fragment;
  }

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
    async open(uri, locator, {start = false, mode = 'window', title, origin} = {}) {
      const result = await json(await fetch('/api/open', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({uri, locator: locator || undefined, start, mode, title: title || undefined,
          origin: {...window.hoardGestures?.here?.(), ...origin}})}));      // where the person is, and what the caller knows better
      if (result?.ok) window.HubTodayHome?.resumeChanged?.();
      // The Hub runs on a machine that cannot open windows here: the page goes to the address itself.
      if (result?.mode === 'url' && result.url) { const detail = {app: result.app, name: title}; if (window.HubAway?.open) window.HubAway.open(result.url, detail); else location.href = result.url; }
      return result;
    },
    /** Opens a resolved hit ({uri, locator, open: {action, ok, note...}}) and says how it went in a toast; the one
        path the palette and the Search tab share. A stopped app is started first when the hit says action: start, so
        the caller asks before calling this. Resolves to the POST answer, or null when nothing was sent. */
    async openHit(hit, {mode = 'window', origin} = {}) {
      const toast = window.hubToast || (() => {});
      const where = hit?.open || {};
      if (where.ok === false || where.action === 'unavailable') { toast(say(where.note) || where.error || tr('No se puede abrir', 'Cannot open'), 'err'); return null; }
      let res = null;
      try {
        // origin: where the person came from ({view, hash, label}); «Hoy» offers the way back to it.
        res = await this.open(hit.uri, hit.locator, {start: where.action === 'start', mode, title: hit.title, origin});
        const gone = ['not_found', 'unknown_app'].includes(res.code) && say(res.note);
        if (!res.ok) toast(gone || res.error || tr('No se pudo abrir', 'Could not open'), 'err', gone ? hit.uri : say(res.note));
        else toast(res.exact ? tr(`Abierto en ${res.app_name}`, `Opened in ${res.app_name}`) : say(res.note), res.exact ? 'ok' : 'info', res.exact ? say(res.note) : res.url);
      } catch (error) { toast(String(error), 'err'); }
      return res;
    },
    /** The short label of where a resolved hit opens: exact place, the app's home, or unavailable. */
    badge(where = {}) {
      if (where.ok === false || where.action === 'unavailable') return {kind: 'unavailable', text: tr('no disponible', 'unavailable')};
      return where.exact ? {kind: 'exact', text: tr('exacto', 'exact')} : {kind: 'home', text: tr('portada', 'home')};
    },
    /** The central memory's page of a resolved hit ({url, app, app_name, state}) when its app cannot open the exact
        place and the memory runs; null otherwise. */
    memoryPage(where = {}) {
      const page = where && where.memory_page;
      return page && page.url ? page : null;
    },
    memoryLabel: () => tr('Ver en la memoria', 'See in the memory'),
    tabUrl(where) {
      return where?.action === 'open' && where.exact ? where.url || '' : '';
    },
    /** Opens the memory's page of a hit in the memory's own window (POST /api/open {target: "memory"}); the owning app
        is neither started nor opened. Resolves to the POST answer, or null when there is no such page. */
    async openMemory(hit, {mode = 'window'} = {}) {
      const toast = window.hubToast || (() => {});
      if (!this.memoryPage(hit?.open)) { toast(tr('La memoria central no puede mostrar este elemento ahora', 'The central memory cannot show this item now'), 'err'); return null; }
      let res = null;
      try {
        res = await json(await fetch('/api/open', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({uri: hit.uri, locator: hit.locator || undefined, target: 'memory', mode, title: hit.title || undefined})}));
        if (!res.ok) toast(res.error || tr('No se pudo abrir', 'Could not open'), 'err');
        else {
          window.HubTodayHome?.resumeChanged();
          toast(tr(`Abierto en ${res.opened_app_name || 'la memoria central'}`, `Opened in ${res.opened_app_name || 'the central memory'}`), 'ok', hit.title || '');
        }
      } catch (error) { toast(String(error), 'err'); }
      return res;
    },
    /** {ok, uri, app, kind, id, title, app_name, known, reason}: what a URI names (GET /api/open/describe). */
    async describe(uri, signal) {
      return json(await fetch('/api/open/describe?' + qs({uri}), {signal}));
    },
    async setPin(hit, pinned) {
      try {
        const answer = await api('/api/today/home/pins', {
          uri: hit.uri, locator: hit.locator, title: hit.title, app: hit.app,
          revision: hit.revision, scope: hit.scope, pinned,
        });
        if (answer?.ok) {
          window.HubTodayHome?.resumeChanged();
          return true;
        }
      } catch (_) { /* the caller keeps the original item and reports the failure */ }
      return false;
    },
    /** Show the citation already returned by search, in the same scope and without reading the source app. */
    showPreview(hit, {origin, locator = hit.locator, terms, open, openMemory, onOpenTab, onClose} = {}) {
      const dialog = el('dialog', 'hub-uri-preview');
      dialog.setAttribute('aria-labelledby', 'hub-uri-preview-title');
      const title = el('h2', '', hit.title || hit.uri);
      title.id = 'hub-uri-preview-title';
      const close = previewButton(tr('Cerrar', 'Close'), 'ghost small', () => dialog.close());
      close.autofocus = true;
      const head = el('header', 'hub-uri-preview-head');
      head.append(title, close);
      const details = el('dl', 'hub-uri-preview-meta');
      const dates = hit.dates || {};
      const day = value => value ? this.absolute(typeof value === 'number' && value < 1e11 ? value * 1000 : value) : '';
      for (const [label, value] of [
        [tr('Origen', 'Source'), origin],
        [tr('Ubicación', 'Location'), locator],
        [tr('Fecha', 'Date'), day(dates.valid_from || hit.date)],
        [tr('Vigente hasta', 'Valid until'), day(dates.valid_to)],
        [tr('Registrado', 'Recorded'), dates.recorded_from !== dates.valid_from ? day(dates.recorded_from) : ''],
      ]) {
        if (value) details.append(el('dt', '', label), el('dd', '', value));
      }
      const excerpt = el(hit.snippet ? 'blockquote' : 'p', 'hub-uri-preview-excerpt');
      if (hit.snippet) excerpt.append(this.markedHit(hit.snippet, hit, terms));
      else excerpt.textContent = tr('Este resultado no trae un fragmento.', 'This result has no excerpt.');
      const actions = el('footer', 'hub-uri-preview-actions');
      for (const [label, kind, action] of [
        [tr('Abrir', 'Open'), 'primary small', open],
        [this.memoryLabel(), 'ghost small', openMemory],
      ]) {
        if (action) actions.append(previewButton(label, kind, () => { dialog.close(); action(); }));
      }
      const tabUrl = this.tabUrl(hit.open);
      if (tabUrl) {
        actions.append(previewButton(tr('Abrir en otra pestaña', 'Open in new tab'), 'ghost small', () => {
          window.open(tabUrl, '_blank', 'noopener');
          onOpenTab?.();
        }));
      }
      dialog.append(head, details, excerpt, actions);
      if (hit.uri?.startsWith('hoard://')) {
        if (window.HubRelated) {
          actions.append(previewButton(window.HubRelated.title(), 'ghost small', () => window.HubRelated.show(hit)));
        }
        const feedback = el('p', 'hub-uri-preview-feedback');
        feedback.setAttribute('role', 'status');
        const address = familyAddress(hit.uri, hit.locator);
        const copy = hit.locator ? tr('Copiar enlace al pasaje', 'Copy passage link') : tr('Copiar enlace de familia', 'Copy family link');
        actions.append(previewButton(copy, 'ghost small', async () => {
          feedback.textContent = await copyText(address, dialog) ? tr('Enlace copiado', 'Link copied') : address;
        }));
        const pin = previewButton(hit.locator ? tr('Fijar pasaje', 'Pin passage') : tr('Fijar elemento', 'Pin item'),
          'ghost small', async () => {
            pin.disabled = true;
            feedback.textContent = tr('Fijando en Inicio…', 'Pinning to Home…');
            const ok = await this.setPin(hit, true);
            feedback.textContent = ok ? tr('Fijado en la Mesa', 'Pinned to the Desk')
              : tr('No se pudo fijar. Vuelve a intentarlo.', 'Could not pin. Try again.');
            pin.disabled = ok;
          });
        actions.append(pin);
        dialog.append(feedback);
      }
      dialog.addEventListener('close', () => { dialog.remove(); onClose?.(); }, {once: true});
      document.body.append(dialog);
      dialog.showModal();
    },
    copyText,
    familyAddress,
    /** A date as time ago ("hace 3 días", "2 months ago"); '' when it is not a date. */
    relative(value) {
      if (value === null || value === undefined || value === '') return '';
      const ts = typeof value === 'number' ? (value > 1e11 ? value : value * 1000) : Date.parse(value);
      if (!isFinite(ts)) return '';
      const secs = Math.round((ts - Date.now()) / 1000), abs = Math.abs(secs);
      const rtf = new Intl.RelativeTimeFormat(es() ? 'es-ES' : 'en', {numeric: 'auto'});
      if (abs < 60) return rtf.format(secs, 'second');
      if (abs < 3600) return rtf.format(Math.round(secs / 60), 'minute');
      if (abs < 86400) return rtf.format(Math.round(secs / 3600), 'hour');
      if (abs < 86400 * 45) return rtf.format(Math.round(secs / 86400), 'day');
      if (abs < 86400 * 548) return rtf.format(Math.round(secs / (86400 * 30.44)), 'month');
      return rtf.format(Math.round(secs / (86400 * 365.25)), 'year');
    },
    /** The full date, for a title attribute. */
    absolute(value) {
      const d = new Date(value);
      return isNaN(d) ? String(value || '') : d.toLocaleString(es() ? 'es-ES' : undefined, {dateStyle: 'long', timeStyle: 'short'});
    },
    /** A fragment with `text` and the given words inside <mark>: whole words (no case, no accents) when `whole`, any
        occurrence otherwise. Only text is inserted. */
    marked(text, terms, {whole = false} = {}) {
      const frag = document.createDocumentFragment();
      text = String(text || '');
      const ws = [...new Set((terms || []).map(fold).filter(w => w.length >= (whole ? 1 : 2)))].sort((a, b) => b.length - a.length);
      if (!ws.length || !text) { frag.append(text); return frag; }
      let folded = '';
      const map = [];
      for (let i = 0; i < text.length; i++) { for (const ch of fold(text[i])) { folded += ch; map.push(i); } }
      const ranges = [];
      for (const w of ws) {
        let at = folded.indexOf(w);
        while (at >= 0) {
          const end = at + w.length;
          if (!whole || (!(at > 0 && WORD.test(folded[at - 1])) && !(end < folded.length && WORD.test(folded[end])))) ranges.push([map[at], map[end - 1] + 1]);
          at = folded.indexOf(w, end);
        }
      }
      ranges.sort((a, b) => a[0] - b[0]);
      const merged = [];
      for (const r of ranges) { const last = merged[merged.length - 1]; if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]); else merged.push([...r]); }
      let pos = 0;
      for (const [a, b] of merged) {
        if (a > pos) frag.append(text.slice(pos, a));
        const m = document.createElement('mark'); m.textContent = text.slice(a, b); frag.append(m);
        pos = b;
      }
      frag.append(text.slice(pos));
      return frag;
    },
    /** A hit's text with the words it matched marked: the memory's own matched_words (whole words) when the hit has
        them, else the words of the query anywhere. */
    markedHit(text, hit, fallbackTerms) {
      return Array.isArray(hit?.matched_words) ? this.marked(text, hit.matched_words, {whole: true}) : this.marked(text, fallbackTerms || []);
    },
    /** Turns the hoard:// URIs written under `root` (now and later) into family links that open through the Hub's own
        /api/open. The script is the one every app serves; it is imported once. Never throws; resolves to the handle
        ({refresh, disconnect}) or null. */
    links(root, options = {}) {
      if (!root) return Promise.resolve(null);
      if (!linksScript) linksScript = import('/api/family/uri-links.js').catch(() => null);
      return linksScript.then(mod => {
        try { return mod && mod.enhance ? mod.enhance(root, {endpoint: '/api/open', lang: es() ? 'es' : 'en', ...options}) : null; }
        catch (_) { return null; }
      });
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
