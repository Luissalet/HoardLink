/* Yesterday's version in the Apps page (facet yesterday): the button of each app, the line of the photo and the address
   #hub/apps?version=<app> that a warning opens. The dialogs are in yesterday.js. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const { api, L } = H.ctx;
  const t = (es, en) => L({ es, en });
  const dialogs = () => import('/ui/yesterday.js');
  const open = id => dialogs().then(m => m.open(id));
  const list = () => dialogs().then(m => m.list());
  window.hubYesterday = { open, list };
  let known = null, line = null;

  function card(el) {
    const a = known?.apps?.find(x => x.id === el.dataset.id && ['whole', 'partial'].includes(x.state));
    const offer = a && (a.changed || a.on_yesterday);
    let inside = el.querySelector('.act-yesterday'), told = el.querySelector('.act-on-yesterday');
    if (!offer) { inside?.remove(); told?.remove(); return; }
    if (!inside) {
      inside = document.createElement('button'); inside.type = 'button'; inside.className = 'act-yesterday ghost'; inside.onclick = () => open(el.dataset.id);
      el.querySelector('.act-detail')?.before(inside);
    }
    inside.textContent = a.on_yesterday ? t('Volver a la versión nueva', 'Return to the new version') : t('Volver a la versión de ayer', "Go back to yesterday's version");
    if (a.on_yesterday && !told) {
      told = document.createElement('button'); told.type = 'button'; told.className = 'act-on-yesterday ghost'; told.onclick = () => open(el.dataset.id);
      el.querySelector('.app-management')?.before(told);
    }
    if (a.on_yesterday) told.textContent = t('En la versión de ayer', "On yesterday's version"); else told?.remove();
  }
  function paint() {
    const page = document.getElementById('hub-apps');
    if (!page) return;
    page.querySelectorAll('.card[data-id]').forEach(card);
    if (!known?.apps?.length) { line?.remove(); line = null; return; }
    if (!line) {
      line = document.createElement('p'); line.className = 'ay-linea'; line.append(document.createElement('span'), Object.assign(document.createElement('button'), { type: 'button', className: 'ghost small', onclick: list }));
      page.prepend(line);
    }
    const on = known.apps.filter(a => a.on_yesterday).length;
    line.firstChild.textContent = on ? t(`${on} ${on === 1 ? 'app está' : 'apps están'} en la versión de ayer`, `${on} ${on === 1 ? 'app is' : 'apps are'} on yesterday's version`)
      : t('Cualquier app puede volver a la versión de ayer', "Any app can go back to yesterday's version");
    line.lastChild.textContent = t('Versiones de ayer', "Yesterday's versions");
  }
  async function load() {
    const r = await api('/api/yesterday').catch(() => null);
    if (r?.ok) { known = r; paint(); }
  }
  function address() {
    const id = /^#hub\/apps\?version=([\w.-]+)$/.exec(location.hash)?.[1];
    if (id) open(id); else if (/^#hub\/apps\?versions=/.test(location.hash)) list();
  }
  const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/ui/yesterday.css'; document.head.append(css);
  const page = document.getElementById('hub-apps');
  if (page) new MutationObserver(rows => { if (known && rows.some(r => [...r.addedNodes].some(n => n.nodeType === 1 && (n.matches('.card') || n.querySelector('.card'))))) paint(); }).observe(page, { childList: true, subtree: true });
  addEventListener('hashchange', () => { address(); if (/^#hub\/apps\b/.test(location.hash)) load(); });
  addEventListener('hub:version', load);
  setInterval(() => { if (!document.hidden && page?.offsetParent) load(); }, 20000);
  load(); address();
})();
