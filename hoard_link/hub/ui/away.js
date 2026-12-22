// The Hub away from home. On a trip it runs on a Spark and this page is on a phone, or on any other screen: apps open inside the page
// with a way back to the Desk, and the page says where it is working. At home it does nothing.
(() => {
  'use strict';
  if (!window.hoardAway) return;             // set by the door of the Spark (travel_front.py)
  const lang = () => { try { return (localStorage.getItem('hub.lang') || navigator.language || 'es').startsWith('es') ? 'es' : 'en'; } catch (_) { return 'es'; } };
  const tr = (es, en) => lang() === 'es' ? es : en;
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const short = n => String(n || '').replace(/['’]s Hoard$/i, '').replace(/ ?Hoard$/i, '') || String(n || '');
  const small = matchMedia('(max-width:760px)'), alone = matchMedia('(display-mode:standalone)');
  const ICON = {back: 'M10 3.500 5.500 8l4.500 4.500', out: 'M9 2.500h4.500V7M13.500 2.500 7.500 8.500M11.500 9.500v4h-9v-9h4'};
  const icon = n => `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="${ICON[n]}"/></svg>`;
  const css = `.aw{position:fixed;inset:0;z-index:300;display:grid;grid-template-rows:auto minmax(0,1fr);background:var(--hoard-base);padding:env(safe-area-inset-top) 0 0}
.aw>header{display:flex;align-items:center;gap:4px;height:44px;padding:0 4px;border-bottom:1px solid var(--hoard-linea)}
.aw>header .h-btn{height:40px;padding:0 10px 0 6px}.aw>header b{flex:1;min-width:0;font-weight:600;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.aw>header a.h-btn{width:40px;padding:0;justify-content:center}
.aw iframe{width:100%;height:100%;border:0;display:block;background:var(--hoard-base)}
body.aw-abierta{overflow:hidden}`;
  let frame = null, back = null;

  const own = url => { try { return new URL(url, location.href).hostname === location.hostname; } catch (_) { return false; } };
  function open(url, {app = '', name = ''} = {}) {
    if (!own(url)) { window.open(url, '_blank', 'noopener'); return; }
    const u = new URL(url, location.href);
    if (u.origin === location.origin) { close(false); if (u.href !== location.href) location.href = u.href; return; }
    if (!small.matches && !alone.matches) { if (!window.open(u.href, 'hoard-' + (app || u.port))) location.href = u.href; return; }
    if (!document.getElementById('aw-css')) { const s = document.createElement('style'); s.id = 'aw-css'; s.textContent = css; document.head.append(s); }
    if (!frame) { back = document.activeElement; history.pushState({aw: true}, '', location.href); }
    const title = short(name) || app || u.port;
    frame?.remove(); frame = document.createElement('div'); frame.className = 'aw h'; frame.setAttribute('role', 'dialog'); frame.setAttribute('aria-label', title);
    // The name tells the app that it is inside this page: what it opens of another app comes here (uri-links.js).
    frame.innerHTML = `<header class="h-barra h-arriba"><button type="button" class="h-btn h-btn-0">${icon('back')}${tr('Mesa', 'Desk')}</button><b>${esc(title)}</b><a class="h-btn h-btn-0" href="${esc(u.href)}" target="_blank" rel="noopener" aria-label="${tr('Abrir aparte', 'Open on its own')}" title="${tr('Abrir aparte', 'Open on its own')}">${icon('out')}</a></header>
      <iframe name="hoard-away" title="${esc(title)}" allow="clipboard-read; clipboard-write; microphone; camera; fullscreen; geolocation; web-share; autoplay" allowfullscreen></iframe>`;
    frame.querySelector('button').onclick = () => close(true);
    document.body.append(frame); document.body.classList.add('aw-abierta'); frame.querySelector('iframe').src = u.href;
    frame.querySelector('button').focus({preventScroll: true}); fit();
  }
  /** With the phone's keyboard open, the app gets the part of the screen that is left. */
  function fit() {
    const v = window.visualViewport; if (!frame || !v) return;
    const less = v.scale < 1.05 && innerHeight - v.height > 80; frame.style.bottom = less ? 'auto' : ''; frame.style.height = less ? v.height + 'px' : ''; frame.style.top = less ? v.offsetTop + 'px' : '';
  }
  window.visualViewport?.addEventListener('resize', fit); window.visualViewport?.addEventListener('scroll', fit);
  function close(own) {
    if (!frame) return;
    frame.remove(); frame = null; document.body.classList.remove('aw-abierta'); back?.focus?.({preventScroll: true});
    if (own) history.replaceState({}, '', location.href);
    dispatchEvent(new Event('focus'));       // the Desk looks again at what may have changed inside the app
  }
  addEventListener('popstate', () => close(false));
  addEventListener('message', e => {
    const d = e.data;
    if (d && d.type === 'hoard-open' && typeof d.url === 'string' && own(e.origin) && own(d.url) && frame && e.source === frame.querySelector('iframe').contentWindow) open(d.url, d);
  });
  window.HubAway = {open, close};

  // Where it is working, in the status bar (a phone has it in «Más»).
  async function place() {
    const at = document.getElementById('hub-place'); if (!at) return;
    try {
      const v = await (await fetch('/api/travel', {cache: 'no-store'})).json(); if (!v.ok || v.here !== 'node') return;
      const a = document.createElement('a'); a.href = '#hub/travel'; a.textContent = String(v.node || 'Spark').replace(/^Spark(\d+)$/, 'Spark $1'); a.title = tr('El Hub está de viaje', 'The Hub is on a trip'); at.replaceChildren(a);
    } catch (_) { /* no coverage: it is asked again when the page opens */ }
  }
  place();
})();
