/* Hoard Hub: «Averías» (facet faults). Everything that is wrong. First what is down or missing now, the same list as State
   and the status bar (GET /api/today/home?block=attention); then the errors of the apps, one line per cause, from
   GET /api/faults: what somebody pointed at with F8 first. Last, the check of every app (GET /api/audit), when asked for. A line opens to its picture, the place in the source and what was
   done; a repair is looked at (before and after) and kept or discarded right there. Plain DOM, es + en. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/faults.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = CSS; document.head.append(link); }
  let box, now, list, review, attention = null, data = null, all = false, open = '', loadedAt = 0, failed = false;
  const whole = new Map();
  const button = (label, cls, onclick) => { const b = el('button', cls, label); b.type = 'button'; b.onclick = e => { e.stopPropagation(); onclick(b); }; return b; };
  const when = ts => {
    const d = new Date(ts * 1000), days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5), at = lang() === 'es' ? 'es-ES' : undefined;
    const hour = d.toLocaleTimeString(at, {hour: '2-digit', minute: '2-digit'});
    return days === 0 ? tr('hoy, ', 'today, ') + hour : days === 1 ? tr('ayer, ', 'yesterday, ') + hour : d.toLocaleDateString(at, {weekday: 'short', day: 'numeric', month: 'short'});
  };
  const ENDED = {stopped: ['dejó de pasar', 'it stopped happening'], quiet: ['dos semanas sin pasar', 'two weeks without it'], person: ['cerrada a mano', 'closed by hand'], fixed: ['arreglada', 'fixed']};
  function state(f) {
    const w = f.work || {};
    if (f.status === 'fixed' || f.status === 'closed') return L({es: (ENDED[f.closed_by] || ENDED.person)[0], en: (ENDED[f.closed_by] || ENDED.person)[1]});
    if (f.status === 'proposed') return tr('hay un arreglo', 'there is a fix');
    if (f.status === 'kept') return tr('arreglada, falta volver a abrir la app', 'fixed, the app has to be opened again');
    return ({queued: w.when === 'tonight' ? tr('en la cola de esta noche', 'in the queue for tonight') : tr('en cola para arreglar', 'waiting to be mended'), written: tr('el arreglo está escrito', 'the fix is written'), repeating: tr('repitiéndola en una copia', 'repeating it in a copy'), mending: tr('buscando el arreglo', 'looking for the fix'),
      not_repeated: tr('no se ha podido repetir', 'it could not be repeated'), no_change: tr('sin arreglo todavía', 'no fix yet'), failed: tr('no se pudo intentar', 'it could not be tried'), discarded: tr('arreglo descartado', 'fix discarded')})[w.state] || '';
  }
  const post = async (path, body = {}) => { const res = await api(path, body).catch(error => ({ok: false, error: String(error)})); if (!res?.ok) toast(res?.error || tr('No se pudo', 'It could not be done'), 'err'); await load(); return res; };
  async function decide(f, decision, target) {
    target.disabled = true;
    const res = await post(`/api/night/deliveries/${f.work.piece}/decide`, {decision});
    if (res?.ok) { whole.delete(f.id); toast(decision === 'keep' ? tr('Conservado', 'Kept') : tr('Descartado', 'Discarded'), 'ok'); }
  }
  function actions(f) {
    const row = el('span', 'av-acts'), w = f.work || {};
    if (f.status === 'proposed' && w.piece) row.append(button(tr('Conservar', 'Keep'), 'h-btn h-btn-1 h-btn-s', b => decide(f, 'keep', b)), button(tr('Descartar', 'Discard'), 'h-btn h-btn-0 h-btn-s', b => decide(f, 'discard', b)));
    else if (f.status === 'open') row.append(...(['queued', 'written'].includes(w.state) ? [] : [button(tr('Arreglar', 'Mend'), 'h-btn h-btn-s', b => { b.disabled = true; post(`/api/faults/${f.id}/repair`, {when: 'now'}); })]), button(tr('Cerrar', 'Close'), 'h-btn h-btn-0 h-btn-s', () => post(`/api/faults/${f.id}/close`)));
    else if (f.status === 'kept') row.append(button(tr('Abrir la app', 'Open the app'), 'h-btn h-btn-s', () => window.hubOpenApplication?.(f.app)));
    else if (f.status !== 'working') row.append(button(tr('Sigue mal', 'Still wrong'), 'h-btn h-btn-0 h-btn-s', () => post(`/api/faults/${f.id}/reopen`)));
    else row.append(el('span', 'h-carga', ''));
    return row;
  }
  function line(f) {
    const li = el('li', 'av-fila'); li.dataset.id = f.id; li.dataset.status = f.status; li.tabIndex = 0; li.setAttribute('aria-expanded', String(open === f.id));
    const app = el('span', 'av-app', f.app_name || f.app); const mark = el('i', 'h-canal'); mark.style.setProperty('--hoard-tono', `var(--hoard-tono-${f.app}, var(--hoard-tinta-3))`); app.prepend(mark);
    const main = el('span', 'av-main'); main.append(el('b', '', L(f.title)));
    const more = [f.by === 'person' ? '' : f.after.length ? tr('al pulsar ', 'on pressing ') + f.after.map(s => `«${s}»`).join(', ') : f.affects.join(', '), state(f)].filter(Boolean).join('. '); if (more) main.append(el('small', '', more.replace(/^./, c => c.toUpperCase())));
    const last = el('span', 'av-dato', when(f.last_at)); last.title = tr('La última vez', 'The last time');
    const first = el('span', 'av-dato av-primera', f.times > 1 || f.days > 1 ? tr('desde ', 'since ') + when(f.first_at).split(',')[0] : ''); const times = el('span', 'av-dato h-num', f.times > 1 ? `${f.times.toLocaleString()} ${tr('veces', 'times')}` : '');
    const head = el('div', 'av-cab'); head.append(app, main, times, first, last, actions(f)); li.append(head);
    const flip = () => { open = open === f.id ? '' : f.id; if (location.hash.startsWith('#hub/faults')) history.replaceState(null, '', '#hub/faults' + (open ? `?id=${open}` : '')); render(); };
    head.onclick = flip; li.onkeydown = e => { if (e.target === li && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); flip(); } };
    if (open === f.id) li.append(detail(f));
    return li;
  }
  function section(title, ...nodes) { const s = el('section', 'av-parte'); s.append(el('h3', '', title), ...nodes); return s; }
  function rows(items, cls = 'av-datos') { const ul = el('ol', cls); for (const i of items) { const li = el('li'); li.append(...(Array.isArray(i) ? i : [i])); ul.append(li); } return ul; }
  function detail(f) {
    const pane = el('div', 'av-det'); const d = whole.get(f.id);
    if (!d) { pane.append(el('span', 'h-carga', tr('Leyendo', 'Reading'))); api(`/api/faults/${f.id}`).then(r => { if (r?.ok) { whole.set(f.id, r); if (open === f.id) render(); } }); return pane; }
    const r = d.report || {}, w = d.work || {}, e = d.event || d.causes?.[0]?.event || {}; const left = el('div', 'av-izq'), right = el('div', 'av-dcha'); pane.append(left, right);
    if (w.before && w.after) {
      const pair = customElements.get('hoard-compare') ? document.createElement('hoard-compare') : el('div', 'av-par');
      if (pair.localName === 'hoard-compare') pair.data = {before: {as: 'image', src: w.before}, after: {as: 'image', src: w.after}};
      else for (const [src, label] of [[w.before, tr('Antes', 'Before')], [w.after, tr('Después', 'After')]]) { const fig = el('figure'), img = el('img'); img.src = src; img.alt = label; fig.append(img, el('figcaption', '', label)); pair.append(fig); }
      left.append(pair);
    } else if (f.picture) {
      const frame = el('div', 'av-foto'), img = el('img'); img.src = f.picture; img.alt = L(f.title); frame.append(img); const p = r.picture || {}, zone = r.zone; if (p.whole && p.size) frame.style.maxWidth = `${Math.round(560 * p.size[0] / p.size[1])}px`;
      if (zone && p.whole && p.size) { const m = el('i'); m.style.cssText = `left:${100 * zone[0] / p.size[0]}%;top:${100 * zone[1] / p.size[1]}%;width:${100 * zone[2] / p.size[0]}%;height:${100 * zone[3] / p.size[1]}%`; frame.append(m); }
      left.append(frame);
    }
    if (w.summary) right.append(section(tr('El arreglo', 'The fix'), el('p', '', L(w.summary)), ...(w.files?.length ? [rows(w.files)] : [])));
    if (w.state === 'written' && w.piece) { const page = el('iframe', 'av-escrito'); page.src = `/api/night/deliveries/${w.piece}/preview`; page.title = tr('El arreglo', 'The fix'); page.setAttribute('sandbox', ''); right.append(section(tr('El arreglo', 'The fix'), page)); }
    if (w.cause) right.append(section(tr('La causa', 'The cause'), el('p', '', L(w.cause))));
    if (w.state === 'not_repeated') right.append(section(tr('Lo que se probó', 'What was tried'), ...(w.tried?.length ? [rows(w.tried.map(L))] : []), ...(w.missing ? [el('p', '', L(w.missing))] : [])));
    else if (w.refusal) right.append(section(tr('Por qué no hay arreglo', 'Why there is no fix'), el('p', '', L(w.refusal))));
    if (d.where?.length) right.append(section(tr('Dónde está', 'Where it is'), rows(d.where.slice(0, 4).map(x => { const code = el('code', '', x.text); return [el('b', '', `${x.file}:${x.line}`), el('small', '', L(x.why)), code]; }), 'av-sitios')));
    if (f.how) right.append(section(tr('Cómo verlo', 'How to see it'), el('p', '', f.how)));
    if (r.steps?.length) right.append(section(tr('Pasos', 'Steps'), rows(r.steps.slice(-8).map(s => s.text))));
    const asked = [...(r.requests || []).slice(-3), ...(e.request ? [e.request] : [])]; if (asked.length) right.append(section(tr('Peticiones', 'Requests'), rows(asked.map(q => `${q.method} ${q.path} ${q.status || q.error || ''}`))));
    if (e.trace || e.stack) { const pre = el('pre', 'av-traza', e.trace || e.stack); right.append(section(tr('Error', 'Error'), pre)); }
    right.append(el('small', 'av-pie', [d.version, d.commit?.slice(0, 7), Object.keys(d.screens || {}).slice(0, 3).join(', ')].filter(Boolean).join(', ')));
    return pane;
  }
  /** What is down, full or late now, each with the way to put it right. */
  function drawNow() {
    if (!now) return; now.replaceChildren(); const items = attention?.items || []; if (!items.length) return;
    const ul = el('ul', 'av-lista av-ahora');
    for (const x of items) {
      const li = el('li', 'av-fila'), head = el('div', 'av-cab'), app = el('span', 'av-app', x.name || 'Hub'), main = el('span', 'av-main'), acts = el('span', 'av-acts');
      const mark = el('i', 'h-canal'); mark.style.setProperty('--hoard-tono', `var(--hoard-tono-${x.app || 'hub'}, var(--hoard-tinta-3))`); app.prepend(mark);
      main.append(el('b', '', L(x.text))); const why = (x.reason_text && L(x.reason_text)) || x.detail || [x.lane, x.source].filter(Boolean).join(', '); if (why) main.append(el('small', '', why));
      if (x.launchable) acts.append(button(tr('Abrir la app', 'Open the app'), 'h-btn h-btn-s', b => { b.disabled = true; post(`/api/apps/${x.app}/start`).then(ask); }));
      if (x.act) acts.append(button(L(x.act.label), 'h-btn h-btn-s', b => { b.disabled = true; post(x.act.path, x.act.body).then(ask); }));
      if (x.href && !(x.launchable && x.href === '#hub/apps')) { const go = el('a', 'h-btn h-btn-0 h-btn-s', tr('Ver', 'See')); go.href = x.href; acts.append(go); }
      head.append(app, main, acts); li.append(head); ul.append(li);
    }
    now.append(el('h3', 'av-tit', tr('Ahora mismo', 'Right now')), ul);
  }
  async function ask() {
    const res = await api('/api/today/home?block=attention').catch(() => null), block = res?.blocks?.attention;
    if (block && block.state !== 'unavailable') { attention = block; dispatchEvent(new CustomEvent('hub:attention', {detail: block})); drawNow(); render(); }
  }
  /** The check of every app: contract, access, events, copy of the shared code and data. It asks them all, so only on request. */
  function drawReview() {
    const tab = document.querySelector('#tab-audit'); if (!review || !tab || review.contains(tab.firstElementChild)) return;
    review.append(el('summary', '', tr('Revisar todas las aplicaciones', 'Check every application')), ...tab.children);
    review.addEventListener('toggle', () => { if (review.open && !document.querySelector('#audit-table').childElementCount) document.querySelector('#audit-run').click(); });
  }
  function render() {
    if (!list) return; list.replaceChildren();
    if (failed) { const v = el('div', 'h-vacio'); v.append(el('b', '', tr('No se pudo leer', 'It could not be read')), button(tr('Reintentar', 'Try again'), 'h-btn', load)); list.append(v); return; }
    if (!data) { list.append(el('span', 'h-carga', tr('Leyendo', 'Reading'))); return; }
    if (!data.faults.length && attention?.items?.length) list.append(el('p', 'av-nada', tr('Las aplicaciones no han dado errores. F8 en cualquiera apunta lo que veas mal.', 'The applications have given no errors. F8 in any of them notes what you see wrong.')));
    else if (!data.faults.length) { const v = el('div', 'h-vacio'); v.append(el('b', '', tr('Nada roto', 'Nothing broken')), el('span', '', tr('F8 en cualquier app apunta lo que veas mal.', 'F8 in any app notes what you see wrong.'))); list.append(v); }
    else { if (attention?.items?.length) list.append(el('h3', 'av-tit', tr('Errores', 'Errors'))); const ul = el('ul', 'av-lista'); ul.append(...data.faults.map(line)); list.append(ul); }
    const foot = el('div', 'av-mas');
    if (data.minor || all) foot.append(button(all ? tr('Solo lo que molesta', 'Only what bothers') : tr(`Ver ${data.minor} menores`, `Show ${data.minor} minor ones`), 'h-btn h-btn-0 h-btn-s', () => { all = !all; load(); }));
    if (foot.childNodes.length) list.append(foot);
    if (data.closed.length) { list.append(el('h3', 'av-tit', tr('Ya no pasan', 'They no longer happen'))); const ul = el('ul', 'av-lista av-fin'); ul.append(...data.closed.map(line)); list.append(ul); }
  }
  async function load() {
    const res = await api(`/api/faults${all ? '?all=1&closed=1' : ''}`).catch(() => null); failed = !res?.ok; loadedAt = Date.now();
    if (res?.ok) { for (const f of [...res.faults, ...res.closed]) { const old = whole.get(f.id); if (old && (old.status !== f.status || JSON.stringify(old.work?.at) !== JSON.stringify(f.work?.at) || old.times !== f.times)) whole.delete(f.id); } data = res; }
    render();
  }
  const hash = () => { if (review && /^#hub\/faults\?(.*&)?review=1/.test(location.hash)) { review.open = true; review.scrollIntoView({block: 'start'}); } const m = /^#hub\/faults\?id=(f_[0-9a-f]{12})/.exec(location.hash); if (m && open !== m[1]) { open = m[1]; if (data && ![...data.faults, ...data.closed].some(f => f.id === open)) { all = true; load(); } else render(); } };
  H.register('faults', {
    placement: 'tab', label: {es: 'Averías', en: 'Faults'}, order: 58,
    copilot: {context: () => ({active_objects: open ? [{type: 'fault', id: open}] : [], view: {section: 'faults'}, pending_forms: []}), refresh: load},
    mount(container) { box = container; now = el('div', 'av'); list = el('div', 'av'); review = el('details', 'av av-repaso'); box.replaceChildren(now, list, review); drawReview(); addEventListener('hashchange', hash);
      bus.addEventListener('lang', () => { drawNow(); render(); review.querySelector('summary').textContent = tr('Revisar todas las aplicaciones', 'Check every application'); }); render(); load(); hash(); addEventListener('hub:attention', e => { attention = e.detail; drawNow(); }); },
    load: () => { ask(); hash(); return load(); }, tick: () => { if (Date.now() - loadedAt > 15000) { load(); ask(); } },
  });
})();
