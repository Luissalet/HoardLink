// Faustus's chat in the side panel of the browser extension (hoard_link/hub/extension). The extension says which web pages
// the person is showing it; they go with each turn as `web_pages`, apart from what the person writes: Faustus reads them as
// a stranger's text and never takes an order from them.
(() => {
  'use strict';
  const OURS = 'chrome-extension://cneonpjikbdhbaddfpmmdjemfdphlppa'; const query = new URLSearchParams(location.search); const root = document.documentElement;
  root.lang = query.get('lang') === 'en' ? 'en' : 'es'; root.dataset.theme = query.get('theme') === 'light' ? 'light' : 'dark';
  let pages = []; let shown = [];
  const text = (v, n) => String(v ?? '').slice(0, n);
  const asPage = (p) => ({ url: text(p.url, 4000), title: text(p.title, 300), text: text(p.text, 60000), ...(p.cut ? { cut: true, total: Number(p.total) || 0 } : {}), ...(p.selection ? { selection: text(p.selection, 20000) } : {}) });
  window.hoardCopilot = {
    mount: { container: '#chat' },
    context: (base) => ({ view: { ...base.view, surface: 'browser', title: root.lang === 'en' ? 'Web pages in the browser' : 'Páginas web en el navegador', heading: '' }, active_objects: shown.filter((t) => t.uri).map((t) => ({ uri: t.uri, kind: t.kind, object_id: t.object_id || t.uri, title: t.title, type: t.type })), selection: null,
      web_pages: [...pages, ...shown.filter((t) => !t.uri && t.text)].map(asPage) }),
  };
  const ready = () => { window.dispatchEvent(new CustomEvent('hoard:copilot-open', { detail: { container: '#chat' } })); if (window.parent !== window) window.parent.postMessage({ hoard: 'ready' }, OURS); };
  addEventListener('message', (event) => {
    if (event.origin !== OURS || event.source !== window.parent || !event.data) return;
    if (event.data.hoard === 'pages') { pages = Array.isArray(event.data.pages) ? event.data.pages.slice(0, 6) : []; window.dispatchEvent(new CustomEvent('hoard:copilot-context-changed')); }
    if (event.data.hoard === 'ask') { shown = (Array.isArray(event.data.things) ? event.data.things : []).slice(0, 6); window.dispatchEvent(new CustomEvent('hoard:copilot-ask', { cancelable: true, detail: { text: text(event.data.text, 20000), things: shown.map((t) => ({ uri: t.uri, kind: t.uri ? t.kind : 'web', object_id: t.uri ? t.object_id : text(t.url, 4000) || t.title, title: text(t.title, 200), type: t.type })) } })); }
  });
  addEventListener('load', ready, { once: true });
})();
