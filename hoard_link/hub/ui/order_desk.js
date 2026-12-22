// Orders: one sentence becomes pieces. The plan is drawn as what will come out, and the same drawing fills in as pieces arrive.
import {$, $$, api, appName, ask, clamp, closeMenu, el, esc, icon, L, lang, mark, menu, menuOpen, norm, notice, phone, reduced, takes, tr, when} from '/ui/desk_text.js';
import {D, loadThings, mixed, on, say} from '/ui/desk_data.js';
import * as Desk from '/ui/desk.js';

const SHAPE = {image: .8, design: 1.3, character: .8, mesh: 1.12, print: 1.2, video: 1.78, audio: 2.3, voice: 2.3, deck: 1.78, document: .72, text: .78, quote: 1.3, page: 1.25, table: 1.35, product: 1.35, place: 1.35, item: 1.2, card: 1.45, model: 1.2, link: 1.7};
const S = {list: null, archived: false, id: null, order: null, sel: null, how: false, note: '', kinds: null, open: false};
const N = {words: '', things: [], without: [], answers: {}, drop: [], plan: null, busy: false, error: ''};
let root, lz, tab, G = null, shownUri = '';

export async function mount(host) {
  root = host;
  host.innerHTML = `
  <aside class="col-izq h-panel" aria-label="${tr('Órdenes', 'Orders')}"><div class="rueda"></div></aside>
  <section class="mz-cen">
    <div class="mz-lz" tabindex="-1"><div class="od-pide" hidden></div><div class="od-falta solo-m"></div><div class="od-tab" role="listbox" aria-label="${tr('Piezas', 'Pieces')}"><svg class="od-hilos" aria-hidden="true"></svg></div><div class="od-pie"></div></div>
    <div class="mz-herr h-barra"></div>
  </section>
  <aside class="col-der h-panel insp" aria-label="${tr('La pieza elegida', 'The chosen piece')}"><div class="asa solo-m"><div></div><button type="button" class="h-btn h-btn-0 h-btn-i" data-a="shut" aria-label="${tr('Cerrar', 'Close')}">${icon('x')}</button></div><div class="od-ve" hidden></div><div class="rueda"></div></aside>`;
  lz = $('.mz-lz', host); tab = $('.od-tab', host);
  try { Object.assign(N, JSON.parse(localStorage.getItem('hub.order') || '{}')); } catch (_) { /* nothing half written */ }
  host.addEventListener('click', click); host.addEventListener('change', changed); host.addEventListener('input', typed); host.addEventListener('dblclick', e => { const c = e.target.closest('.od-p'); if (c) look(c.dataset.id); });
  document.addEventListener('keydown', keys); drops();
  new ResizeObserver(() => { if (!root.hidden) board(); }).observe(lz);
  on('orders', () => { list(); if (S.id) pull(); }); on('things', () => { if (!root.hidden && !S.id) panel(); });
  addEventListener('hashchange', here); addEventListener('popstate', here); phone.addEventListener('change', () => { if (!root.hidden) all(); });
  import('/api/family/gestures.js').then(m => { G = {...window.hoardGestures, ...m}; for (const c of cells.values()) c._key = ''; board(); panel(true); }).catch(e => console.error('gestures', e));
  Desk.other.selection = () => { const p = chosen(), u = !root.hidden && uriOf(p); return u ? [u] : []; };
  Desk.other.actions = () => root.hidden ? [] : acts().filter(a => a.when()).map(a => ({id: 'orders:' + a.id, title: a.title, icon: a.icon, keys: a.keys, run: () => a.go()}));
  await list();
}
export function show(yes) { root.hidden = !yes; if (yes) here(); else clearTimeout(pull.t); }

// -- address: #orders, #orders/new?words=…&u=hoard://…, #orders/<id>/<piece> ------------------------------------
function here() {
  if (root.hidden) return; const m = /^#orders(?:\/([^/?]+))?(?:\/([^/?]+))?(?:\?(.*))?$/.exec(location.hash); if (!m) return;
  const q = new URLSearchParams(m[3] || '');
  if (m[1] && m[1] !== 'new') { if (S.id !== m[1]) { S.id = m[1]; S.order = null; S.off = false; S.sel = m[2] || null; S.how = q.has('change'); S.note = ''; pull(); } else if (m[2]) choose(m[2]); return all(); }
  if (m[1] === 'new' || phone.matches || !S.list?.length) {
    if (q.has('words')) N.words = q.get('words'); const u = q.getAll('u'); if (u.length) { N.things = u.map(x => thing(x)); N.without = []; N.drop = []; N.answers = {}; } if (q.size) history.replaceState(null, '', '#orders/new');
    S.id = null; S.order = null; S.sel = null; S.open = m[1] === 'new'; all(); if (S.open || !phone.matches) { plan(0); if (m[1] === 'new') setTimeout(() => $('.od-pide textarea', root)?.focus()); } return;
  }
  location.replace('#orders/' + (S.list.find(o => ['working', 'deciding', 'stopped'].includes(o.state)) || S.list[0]).id);
}
const thing = u => { const t = D.by.get(u); return t ? {uri: t.uri, title: t.title, type: t.type, app: t.app, app_name: t.app_name} : {uri: u, title: '', type: 'data'}; };
function all() { const home = phone.matches && !S.id && !S.open; root.classList.toggle('casa', home); left(); bar(); ask_(); board(); foot(); panel(true); }

// -- what the Hub knows ------------------------------------------------------------------------------------------
export async function list() { const r = await api('/api/orders' + (S.archived ? '?archived=1' : '')); if (r.ok) { S.list = r.orders; if (!root.hidden) left(); } }
async function pull() {
  clearTimeout(pull.t); const id = S.id; if (!id) return; const r = await api('/api/orders/one?id=' + encodeURIComponent(id)); if (S.id !== id) return;
  if (r.ok) take(r); else if (r.http === 404) { notice(L(r.error) || tr('Esa orden ya no está', 'That order is no longer there'), null, {bad: true}); location.hash = '#orders/new'; return; }
  if (!root.hidden) pull.t = setTimeout(pull, S.order?.state === 'working' ? (document.hidden ? 6000 : 1300) : 20000);
}
function take(r) {
  const before = S.order; S.order = r.order; if (S.sel && !r.order.pieces.some(p => p.id === S.sel)) S.sel = null;
  if (!S.sel && !S.off && !phone.matches) { const l = r.order.pieces, p = l.find(x => x.state === 'stopped' && x.asks) || l.find(x => x.state === 'ready' && !x.implicit) || l.find(x => x.state === 'stopped'); if (p) S.sel = p.id; }
  if (root.hidden) return; bar(); board(); foot(); panel(); if (before && before.state !== r.order.state) list();
}
let turn = 0;
function plan(wait = 260) {
  clearTimeout(plan.t); try { localStorage.setItem('hub.order', JSON.stringify({words: N.words, things: N.things, without: N.without, answers: N.answers, drop: N.drop})); } catch (_) { /* this page only */ }
  plan.t = setTimeout(async () => {
    const mine = ++turn; if (!N.words.trim()) { N.plan = null; N.error = ''; board(); foot(); panel(); return; }
    N.busy = true; const r = await api('/api/orders/plan', ordered()); if (mine !== turn) return; N.busy = false;
    N.error = r.ok ? '' : r.error || tr('No se ha podido preparar', 'It could not be prepared'); if (r.ok) N.plan = r; if (S.sel && !r.pieces?.some(p => p.id === S.sel)) S.sel = null;
    if (!S.id) { bar(); board(); foot(); panel(); }
  }, wait);
}
const ordered = () => ({words: N.words, things: N.things.map(t => t.uri ? t.uri : {path: t.path, text: t.text, url: t.url, title: t.title}), without: N.without, answers: N.answers, drop: N.drop});
async function go(b) {
  if (!N.plan?.pieces?.length) { $('.od-pide textarea', root)?.focus(); return; } if (b) b.disabled = true;
  const r = await api('/api/orders', ordered());
  if (!r.ok) { if (b) b.disabled = false; notice(r.error || tr('No se ha podido encargar', 'It could not be ordered'), null, {bad: true}); const q = r.questions?.[0]; if (q) $(`[data-q="${CSS.escape(q.id)}"]`, root)?.focus(); return; }
  clean(); S.id = r.order.id; S.order = null; S.sel = null; S.off = false; take(r); location.hash = '#orders/' + r.order.id; pull(); say('orders');
}
function clean() { Object.assign(N, {words: '', things: [], without: [], answers: {}, drop: [], plan: null, error: ''}); try { localStorage.removeItem('hub.order'); } catch (_) { /* nothing stored */ } }

// -- what is drawn, for a plan and for an order alike --------------------------------------------------------------
const O = () => S.id ? S.order : N.words.trim() ? N.plan : null;
const pieces = () => (O()?.pieces || []).filter(p => p.state !== 'discarded');
const chosen = () => pieces().find(p => p.id === S.sel) || null;
const uriOf = p => p?.result?.uri || (p && !p.result && p.versions?.[0]?.result?.uri) || '';
const doing = p => ['waiting', 'making'].includes(p.state);
const before = p => !p.result && p.versions?.[0]?.result ? p.versions[0] : null;
const problem = p => p.checks?.ok === false ? p.checks.notes.find(n => n.ok === false) : null;
const oddities = p => problem(p) || p.outdated?.length || p.behind;
function nodes() {
  const o = O(), P = pieces(); if (!o) return []; const refs = P.flatMap(p => [p.from?.thing, ...(p.adds || []).map(a => a.from?.thing)]), used = new Set(refs.filter(Boolean));
  const T = (o.things || []).filter(t => used.has(t.id) || !S.id && !t.guessed), levels = [...new Set(P.map(p => p.level))].sort((a, b) => a - b), off = T.length ? 1 : 0;
  return [...T.map(t => ({id: t.id, col: 0, thing: t, type: t.type.split('/')[0], up: [], rev: 'u|' + (t.uri || t.path || t.title), idle: !used.has(t.id)})),
    ...P.map(p => { const old = before(p), r = p.result || old?.result; return {id: p.id, col: off + levels.indexOf(p.level), piece: p, type: (p.type || 'data').split('/')[0], old: !!old,
      up: [p.from?.thing || p.from?.piece, ...(p.adds || []).map(a => a.from?.thing || a.from?.piece)].filter(Boolean), rev: r ? 'p|' + r.preview : ''}; })];
}
const ratios = new Map();
function arrange(list, W) {
  const cols = []; for (const n of list) (cols[n.col] ||= []).push(n); const by = new Map(list.map(n => [n.id, n])), many = Math.max(...cols.map(c => c.length)), CAP = 42;
  if (phone.matches) { let y = 0; for (const n of cols.flat()) { const r = ratios.get(n.rev) || SHAPE[n.type] || 1.3; n.h = clamp(116 / r, 56, 124); n.w = Math.min(116, n.h * r); n.x = 0; n.y = y; y += Math.max(n.h, 64) + 20; } return y; }
  // Many pieces from one single thing sit side by side in their column, not in a tower.
  const split = cols.map(c => c.length > 4 && new Set(c.map(n => n.up[0])).size === 1 && cols.length < 4 ? Math.min(3, Math.ceil(c.length / 4)) : 1), wide = split.reduce((a, b) => a + b, 0), gap = cols.length > 5 ? 34 : cols.length > 3 ? 48 : 64;
  const top = many > 7 ? 104 : many > 4 ? 136 : many > 2 ? 180 : 220, unit = clamp((W - gap * (cols.length - 1) - 18 * (wide - cols.length)) / wide, 116, many > 7 ? 150 : many > 4 ? 190 : 250); let x = 0, max = 0;
  cols.forEach((c, k) => {
    const s = split[k]; for (const n of c) { const r = clamp(ratios.get(n.rev) || SHAPE[n.type] || 1.3, .45, 3.2); let w = unit * (k ? 1 : .86), h = w / r; if (h > top) { h = top; w = h * r; } n.w = Math.round(Math.max(w, 84)); n.h = Math.round(Math.max(h, 66)); }
    const want = n => { const l = n.up.map(u => by.get(u)).filter(u => u && u.y !== undefined); return l.length ? l.reduce((a, u) => a + u.y + u.h / 2, 0) / l.length - n.h / 2 : null; };
    if (s > 1) { let y = 0; for (let i = 0; i < c.length; i += s) { const row = c.slice(i, i + s), H = Math.max(...row.map(n => n.h)); row.forEach((n, j) => { n.x = x + j * (unit + 18); n.y = y + H - n.h; }); y += H + CAP + 18; } }
    else {
      const l = c.map((n, i) => [n, want(n), i]).sort((a, b) => (a[1] === null ? 1e6 : a[1] + a[0].h / 2) - (b[1] === null ? 1e6 : b[1] + b[0].h / 2) || a[2] - b[2]); let y = -1e9, slip = 0;
      for (const [n, w] of l) { n.x = x; n.y = Math.max(y, w ?? Math.max(0, y)); if (n.y < -1e8) n.y = 0; y = n.y + n.h + CAP + 20; slip += (w ?? n.y) - n.y; }
      slip /= l.length; for (const [n] of l) n.y += slip;
    }
    x += s * unit * (k ? 1 : .86) + (s - 1) * 18 + gap; max = Math.max(max, x - gap);
  });
  const low = Math.min(...list.map(n => n.y)); let H = 0; for (const n of list) { n.y = Math.round(n.y - low); n.x = Math.round(n.x); H = Math.max(H, n.y + n.h + CAP); }
  return [H, max];
}

const cells = new Map(); // piece or thing → its element, kept while it is on the board
function board() {
  if (!tab || root.hidden) return; const l = nodes(); tab.hidden = !l.length; const W = tab.clientWidth, H = l.length ? arrange(l, W || 800) : 0, first = !cells.size;
  tab.classList.toggle('mueve', !first && !reduced.matches); tab.style.height = (Array.isArray(H) ? H[0] : H) + 'px'; tab.style.minWidth = phone.matches || !H ? '' : H[1] + 'px';
  const live = new Set(l.map(n => n.id)); for (const [id, c] of cells) if (!live.has(id)) { cells.delete(id); c._clean?.(); c.remove(); }
  for (const n of l) { let c = cells.get(n.id); if (!c) { c = el(`<div class="mz-cel od-p" role="option" tabindex="-1" data-id="${esc(n.id)}"><div class="ob"><div class="p"></div><div class="mz-pend"></div></div><div class="mz-cap"></div></div>`); cells.set(n.id, c); tab.append(c); } cell(c, n); }
  threads(l);
}
function cell(c, n) {
  const p = n.piece, ob = c.firstElementChild, on = S.sel === n.id; c.style.width = phone.matches ? '100%' : n.w + 'px'; ob.style.width = n.w + 'px'; ob.style.height = n.h + 'px'; const at = `translate(${n.x}px,${n.y}px)`; if (c._at !== at) { c.style.transform = at; c._at = at; }
  if (ob.dataset.t !== n.type) ob.dataset.t = n.type; c.setAttribute('aria-selected', on); c.classList.toggle('od-idle', !!n.idle); c.classList.toggle('od-was', !!n.old && n.rev !== '');
  const uri = n.thing ? n.thing.uri : p.result?.uri; if (uri) c.dataset.hoardThing = uri; else delete c.dataset.hoardThing;
  const ghost = !n.rev || n.old, h = ghost && p ? inside(p, n) : '', pend = $('.mz-pend', c); pend.hidden = !h; if (pend._h !== h) { pend.innerHTML = h; pend._h = h; } ob.classList.toggle('od-hueco', !n.rev);
  const cap = n.thing ? `<b>${esc(n.thing.title || n.thing.text || tr('Texto', 'Text'))}</b><small>${n.thing.app ? mark(n.thing.app) : ''}<span>${esc(appName(n.thing.app_name || '') || L(n.thing.type_label) || '')}</span>${!S.id ? `<button type="button" class="od-x" data-a="unthing" data-id="${esc(n.id)}" aria-label="${tr('Quitar', 'Remove')}">${icon('x')}</button>` : ''}</small>` : `<b>${esc(nameOf(p))}</b><small>${line(p)}</small>`, cp = c.lastElementChild; if (cp._h !== cap) { cp.innerHTML = cap; cp._h = cap; }
  if (c._key !== n.rev) { c._key = n.rev; c._clean?.(); c._clean = null; $('.p', c).replaceChildren(); if (n.rev && G) paint(c, n); }
}
const nameOf = p => p.of && pieces().filter(x => x.name.es === p.name.es).length > 1 ? p.title : L(p.name) || p.title;
function inside(p, n) {
  if (p.state === 'stopped') return `<span class="od-mal">${esc(L(p.error) || tr('Se ha parado', 'It stopped'))}</span>`;
  if (p.state === 'making') { const g = p.progress || {}; return `<span class="h-sub">${esc(L(g.step) || '')}${g.try > 1 ? tr(`, intento ${g.try}`, `, try ${g.try}`) : ''}</span><div class="h-prog" style="--v:${g.part || .04}"></div>`; }
  if (p.held) return `<span class="h-sub">${esc(L(p.held))}</span>`;
  return n.old ? `<span class="h-sub">${tr('Se rehace', 'Being made again')}</span>` : `<span class="od-ic">${icon(n.type)}</span>`;
}
function line(p) {
  const app = `${mark(p.app)}<span>${esc(appName(p.app_name))}</span>`, st = p.state;
  if (p.held) return `<span class="mz-marca">${tr('espera', 'waits')}</span>${app}`;
  if (!st || st === 'waiting') return st && p.stuck ? `<span class="mz-marca">${tr('espera a la parada', 'waits for the stopped one')}</span>` : `${app}<span>${esc(takes(p.seconds))}</span>`;
  if (st === 'making') return `${app}<span>${esc(takes(Math.max(1, p.seconds - (p.progress?.spent_s || 0))))}</span>`;
  if (st === 'stopped') return `<span class="mz-marca x">${p.asks ? tr('te pregunta', 'asks you') : tr('parada', 'stopped')}</span>${app}`;
  const odd = problem(p); if (odd) return `<span class="mz-marca" title="${esc(L(odd))}">${esc(L(odd))}</span>`;
  if (p.outdated?.length) return `<span class="mz-marca">${tr('cambió', 'changed:')} ${esc(p.outdated[0])}</span>`; if (p.behind) return `<span class="mz-marca">${tr('de antes del cambio', 'from before the change')}</span>`;
  return st === 'kept' ? `<span class="od-si">${icon('check')}</span>${app}` : p.implicit ? app : `<span class="mz-marca">${tr('por decidir', 'to decide')}</span>${app}`;
}
function threads(l) {
  const by = new Map(l.map(n => [n.id, n])), svg = $('.od-hilos', tab); if (phone.matches) { svg.replaceChildren(); return; }
  const h = l.flatMap(n => n.up.map((u, i) => { const a = by.get(u); if (!a) return ''; const x1 = a.x + a.w + 5, y1 = a.y + a.h / 2, x2 = n.x - 5, y2 = n.y + n.h / 2, d = Math.max(16, (x2 - x1) / 2), k = n.piece?.state === 'making' ? 'va' : S.sel && (S.sel === n.id || S.sel === a.id) ? 'on' : ''; return `<path class="${k}${i ? ' pon' : ''}" d="M${x1} ${y1}C${x1 + d} ${y1} ${x2 - d} ${y2} ${x2} ${y2}"/>`; })).join('');
  if (svg._h !== h) { svg.innerHTML = h; svg._h = h; }
}

// -- previews -------------------------------------------------------------------------------------------------------
const PV = new Map();
function preview(n) {
  const key = n.rev; if (!PV.has(key)) { const t = n.thing, r = n.piece && (n.piece.result || before(n.piece)?.result); PV.set(key, (t ? t.uri ? api('/api/things/preview?uri=' + encodeURIComponent(t.uri)) : t.preview ? api(t.preview) : Promise.resolve({}) : api(r.preview)).then(d => d.ok && d.blocks?.length ? {...d, uri: d.uri || t?.uri || r?.uri} : null)); if (PV.size > 300) PV.delete(PV.keys().next().value); }
  return PV.get(key).then(d => d || (n.thing ? plain(n.thing) : plain({title: n.piece.title, type: n.type})));
}
const plain = t => ({title: t.title, type: t.type, blocks: [{as: 'text', format: 'markdown', text: (t.title ? '# ' + t.title + '\n\n' : '') + (t.text || t.summary || '')}]});
function paint(c, n) {
  preview(n).then(data => {
    if (c._key !== n.rev || !c.isConnected || !G) return; try { c._clean = G.paint($('.p', c), data, {small: true, onratio: r => shape(n.rev, r)}); } catch (e) { console.warn('preview', n.id, e); }
    if (!reduced.matches && n.piece && !n.old && S.id) $('.p', c).animate([{opacity: 0}, {opacity: 1}], {duration: 160}); shape(n.rev, G.ratio(data));
  });
}
function shape(key, r) { if (!r || Math.abs((ratios.get(key) || 0) / r - 1) < .02) return; ratios.set(key, r); clearTimeout(shape.t); shape.t = setTimeout(board, 60); }
async function look(id) {
  const n = nodes().find(x => x.id === id); if (!n || !G || !n.rev) return; const ring = nodes().filter(x => x.rev), from = i => cells.get(i)?.querySelector('.ob') || undefined, give = x => x.piece?.result?.uri || x.thing?.uri || null;
  let k = ring.findIndex(x => x.id === id); const what = give(n) || await preview(n);
  G.preview(what, {from: from(id), step: d => { const next = ring[k + d], u = next && give(next); if (!u) return null; k += d; choose(next.id); return {uri: u, from: from(next.id)}; }, onClose: () => cells.get(S.sel)?.focus({preventScroll: true})});
}

// -- the list of orders ------------------------------------------------------------------------------------------------
const said = o => ({working: `${o.made} ${tr('de', 'of')} ${o.total}${o.left_s ? ', ' + takes(o.left_s) : ''}`, deciding: tr(`${o.ready} por decidir`, `${o.ready} to decide`), stopped: tr(o.stopped === 1 ? '1 parada' : `${o.stopped} paradas`, `${o.stopped} stopped`),
  paused: tr(`En pausa, ${o.made} de ${o.total}`, `Paused, ${o.made} of ${o.total}`), archived: `${o.made} ${tr('de', 'of')} ${o.total}`, done: tr(o.kept === 1 ? '1 pieza' : `${o.kept} piezas`, o.kept === 1 ? '1 piece' : `${o.kept} pieces`)}[o.state] || '');
const rows = new Map();
function left() {
  const boxes = [$('.col-izq .rueda', root)], l = S.list || []; if (root.classList.contains('casa')) boxes.push($('.od-pie', root));
  for (const box of [boxes.at(-1)]) {
    const groups = S.archived ? [[tr('Archivadas', 'Archived'), l]] : [[tr('En marcha', 'Under way'), l.filter(o => ['working', 'paused', 'stopped'].includes(o.state))], [tr('Por decidir', 'To decide'), l.filter(o => o.state === 'deciding')], [tr('Hechas', 'Done'), l.filter(o => o.state === 'done')]];
    const h = document.createDocumentFragment(); h.append(el(`<div class="lado-g"><button type="button" class="h-fila" data-a="new" aria-current="${!S.id}">${icon('plus')}<span class="h-crece">${tr('Orden nueva', 'New order')}</span><kbd class="h-tecl no-m">N</kbd></button></div>`));
    for (const [title, some] of groups) if (some.length) { const g = el(`<div class="lado-g"><h3>${esc(title)}</h3></div>`); for (const o of some) g.append(row(o)); h.append(g); }
    h.append(el(`<div class="lado-g"><button type="button" class="h-fila" data-a="archived" aria-pressed="${S.archived}">${icon('folder')}<span class="h-crece">${tr('Archivadas', 'Archived')}</span></button><a class="h-fila" href="#hub/orders" style="text-decoration:none">${icon('agora')}<span class="h-crece">${tr('Órdenes del Ágora', 'Agora orders')}</span></a></div>`));
    const top = box.scrollTop; box.replaceChildren(h); box.scrollTop = top;
  }
}
function row(o) {
  let n = rows.get(o.id); if (!n) { n = el(`<button type="button" class="h-fila od-o" data-o="${esc(o.id)}"><span class="mi"><span class="ob"><span class="p"></span></span></span><span class="h-crece"><b class="corta"></b><small></small></span></button>`); rows.set(o.id, n); }
  n.setAttribute('aria-current', o.id === S.id); $('b', n).textContent = o.title; const s = $('small', n); s.textContent = said(o); s.classList.toggle('mz-marca', ['deciding', 'stopped'].includes(o.state));
  const first = o.shows?.at(-1), key = first ? first.preview : ''; if (n._k !== key && G) { n._k = key; const ob = $('.ob', n); ob.dataset.t = first?.type || ''; if (first) api(first.preview).then(d => { if (n._k === key && d.ok && d.blocks?.length) { n._clean?.(); n._clean = G.paint($('.p', n), d, {small: true}); } }); else $('.p', n).innerHTML = ''; }
  return n;
}

// -- the bar on top --------------------------------------------------------------------------------------------------------
function bar() {
  const b = $('.mz-herr', root), o = S.order; let h;
  if (!S.id) h = `<button type="button" class="h-btn h-btn-0 h-btn-i solo-m" data-a="home" aria-label="${tr('Órdenes', 'Orders')}">${icon('left')}</button><b class="corta">${esc(N.words.trim() && N.plan?.title || tr('Orden nueva', 'New order'))}</b><span class="crece"></span>${N.words || N.things.length ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="clean">${tr('Vaciar', 'Clear')}</button>` : ''}<button type="button" class="h-btn h-btn-1 solo-m" data-a="go" ${N.plan?.pieces?.length && N.words.trim() ? '' : 'disabled'}>${tr('Encargar', 'Have it done')}</button>`;
  else if (!o) h = `<span class="h-esq" style="width:220px"></span>`;
  else {
    const ready = pieces().filter(p => p.state === 'ready'), wait = ready.filter(p => !p.implicit), st = {working: said(o), deciding: said(o), stopped: said(o), paused: said(o), done: tr('Hecha', 'Done'), archived: tr('Archivada', 'Archived')}[o.state];
    h = `<button type="button" class="h-btn h-btn-0 h-btn-i solo-m" data-a="home" aria-label="${tr('Órdenes', 'Orders')}">${icon('left')}</button><input class="od-tit" data-f="title" value="${esc(o.title)}" aria-label="${tr('Título', 'Title')}" maxlength="200"><span class="${['deciding', 'stopped'].includes(o.state) ? 'mz-marca' : 't2'} corta no-m">${esc(st)}</span><span class="crece no-m"></span>${o.undo ? `<button type="button" class="h-btn h-btn-0 h-btn-s no-m" data-a="undo">${icon('undo')}${tr('Deshacer', 'Undo')}<kbd class="h-tecl">Z</kbd></button>` : ''}
    ${['working', 'paused'].includes(o.state) ? `<button type="button" class="h-btn h-btn-s no-m" data-a="pause">${o.state === 'paused' ? tr('Seguir', 'Resume') : tr('Pausar', 'Pause')}</button>` : ''}${wait.length > 1 ? `<button type="button" class="h-btn h-btn-s no-m" data-a="keepall">${tr('Conservar todo', 'Keep all')}</button>` : ''}<button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s" data-a="more" aria-label="${tr('Más', 'More')}">${icon('more')}</button>`;
  }
  if (b._h !== h && !b.contains(document.activeElement?.closest?.('input'))) { b.innerHTML = h; b._h = h; }
}

// -- asking: the sentence, what is in front, the usual orders ------------------------------------------------------------------
function ask_() {
  const b = $('.od-pide', root); b.hidden = !!S.id || root.classList.contains('casa'); if (b.hidden) return;
  if (!b._made) {
    b._made = true; b.innerHTML = `<div class="od-delante"></div><textarea class="h-campo" rows="2" data-f="words" spellcheck="true" aria-label="${tr('Qué quieres que salga', 'What should come out')}" placeholder="${tr('Haz el cartel de este capítulo y un vídeo de 30 segundos', 'Make the poster of this chapter and a 30 second video')}"></textarea>`;
  }
  const t = $('textarea', b); if (t.value !== N.words && document.activeElement !== t) t.value = N.words; grow(t); front();
}
const grow = t => { t.style.height = 'auto'; t.style.height = clamp(t.scrollHeight + 2, 54, 220) + 'px'; };
function front() {
  const b = $('.od-delante', root), h = N.things.map((t, i) => `<span class="od-cosa">${icon((t.type || 'data').split('/')[0])}<span class="corta">${esc(t.title || t.url || t.path || (t.text || '').slice(0, 60) || t.uri)}</span>${t.app ? `<small>${esc(appName(t.app_name || t.app))}</small>` : ''}<button type="button" data-a="out" data-i="${i}" aria-label="${tr('Quitar', 'Remove')}">${icon('x')}</button></span>`).join('') + `<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="add">${icon('plus')}${N.things.length ? tr('Añadir', 'Add') : tr('Poner algo delante', 'Put something in front')}</button>`;
  if (b._h !== h) { b.innerHTML = h; b._h = h; }
}
function pickThing(at, types, then) {
  const input = el(`<input class="h-campo" placeholder="${tr('Buscar', 'Search')}">`), box = el('<div></div>'), file = el('<input type="file" multiple hidden>');
  const m = menu(at, [{node: input}, {node: box}, ...(types ? [] : ['-', {label: tr('Archivo…', 'File…'), icon: 'open', run: () => file.click()}])], {width: Math.min(380, innerWidth - 24)}); file.onchange = () => files([...file.files]);
  const paint = () => { const w = norm(input.value).split(/\s+/).filter(Boolean), l = D.things.filter(t => (!types || types.includes(t.type)) && w.every(x => t.key.includes(x))).slice(0, 10); box.replaceChildren(...l.map(t => { const b = el(`<button type="button" class="h-fila">${icon(t.type)}<span class="h-crece">${esc(t.title)}</span><small>${esc(appName(t.app_name))}</small></button>`); b.onclick = () => { closeMenu(); then(t); }; return b; })); };
  input.oninput = paint; input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('button', box)?.click(); } }; paint(); input.focus();
}
function add(list) { for (const t of list) if (t && !N.things.some(x => t.uri ? x.uri === t.uri : x.path && x.path === t.path || x.text && x.text === t.text)) { N.things.push(t); N.without = N.without.filter(u => u !== t.uri); } N.drop = []; front(); bar(); plan(0); }
async function files(l) { if (!l.length || !G) return; const had = new Set(G.tray.items().map(x => x.id)), now = await G.tray.addFiles(l); add(now.filter(x => !had.has(x.id)).map(x => ({path: x.path, uri: x.uri, title: x.title, type: x.type}))); }
function drops() {
  root.addEventListener('dragover', e => { if (![...(e.dataTransfer?.types || [])].some(x => ['application/x-hoard-thing', 'Files'].includes(x))) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; root.classList.add('cae'); });
  root.addEventListener('dragleave', e => { if (!root.contains(e.relatedTarget)) root.classList.remove('cae'); });
  root.addEventListener('drop', e => { root.classList.remove('cae'); const l = G?.dragData(e) || [], f = [...(e.dataTransfer?.files || [])]; if (!l.length && !f.length) return; e.preventDefault(); e.stopPropagation(); if (S.id) { location.hash = '#orders/new'; } l.length ? add(l.map(t => ({uri: t.uri, path: t.path, text: t.text, url: t.url, title: t.title, type: t.type || 'data', app: t.app}))) : files(f); });
}
async function usual() { if (S.kinds) return; const r = await api('/api/orders/kinds'); S.kinds = r.ok ? r.kinds : []; if (!S.id) foot(); }
function foot() {
  if (root.classList.contains('casa')) return left(); const b = $('.od-pie', root), o = O(); let h = '';
  if (!S.id && !N.words.trim()) { usual(); h = (S.kinds || []).map(k => { const t = k.with[0]; return `<button type="button" class="od-tipo" data-k="${esc(k.id)}"><span class="mi"><span class="ob" data-t="${esc(t?.type || k.of[0])}"><span class="p"></span></span>${t ? '' : icon(k.of[0])}</span><span class="crece"><b>${esc(L(k.name))}</b><span>${esc(L(k.words))}</span></span><small>${esc(t ? k.things.length > 1 ? tr(`${k.things.length} piezas`, `${k.things.length} parts`) : t.title : '')}</small></button>`; }).join(''); }
  else if (o) {
    const gone = S.id ? o.pieces.filter(p => p.state === 'discarded') : [];
    h = (!S.id && o.unclear ? `<p>${tr('Di qué tiene que salir: un retrato, un vídeo, una presentación, una figura…', 'Say what should come out: a portrait, a video, a presentation, a figure…')}</p>` : '') + (o.missing || []).map(m => `<p><b>${esc(L(m.name))}</b> ${esc(L(m.why))}</p>`).join('')
      + (gone.length ? `<p class="t3">${tr('Descartadas', 'Discarded')}: ${gone.map(p => `<button type="button" class="uri" data-a="back" data-id="${esc(p.id)}" title="${tr('Volver a hacerla', 'Make it again')}">${esc(nameOf(p))}</button>`).join(', ')}</p>` : '') + (!S.id && N.drop.length ? `<p class="t3"><button type="button" class="uri" data-a="undrop">${tr(N.drop.length === 1 ? 'Volver a poner la que has quitado' : `Volver a poner las ${N.drop.length} que has quitado`, N.drop.length === 1 ? 'Put back the one you took out' : `Put back the ${N.drop.length} you took out`)}</button></p>` : '');
  }
  if (!S.id && N.error) h = `<p class="h-error">${esc(N.error)}</p>` + h; if (b._h === h && b.childElementCount) return; b.innerHTML = h; b._h = h; b.classList.toggle('tipos', !S.id && !N.words.trim());
  if (G) for (const k of S.kinds || []) { const n = $(`[data-k="${k.id}"] .p`, b), t = k.with[0]; if (n && t) api('/api/things/preview?uri=' + encodeURIComponent(t.uri)).then(d => { if (d.ok && d.blocks?.length && n.isConnected) G.paint(n, d, {small: true}); }); }
}

// -- the column on the right: the piece, or what is left to decide before starting ---------------------------------------------------
const lineOf = (k, v) => v ? `<div class="d"><span>${esc(k)}</span><span>${v}</span></div>` : '';
const go_ = (id, title) => `<button type="button" class="uri" data-ir="${esc(id)}">${esc(title)}</button>`;
function titleOf(ref) { const o = O(), t = ref?.thing && o.things.find(x => x.id === ref.thing), p = ref?.piece && o.pieces.find(x => x.id === ref.piece); return t ? go_(t.id, t.title || t.text || '') : p ? go_(p.id, nameOf(p)) : ref?.words ? tr('la frase', 'the sentence') : ''; }
function panel(force = false) {
  const box = $('.col-der', root), wheel = $('.col-der>.rueda', root), o = O(), p = chosen(), t = !p && S.sel && o?.things?.find(x => x.id === S.sel); box.classList.toggle('sube', phone.matches && !!(p || t)); root.classList.toggle('como', S.how);
  if (phone.matches) { const f = $('.od-falta', root), q = !S.id && !root.classList.contains('casa') && N.words.trim() ? before_(false) : ''; if (f._h !== q && !f.contains(document.activeElement)) { f.innerHTML = q; f._h = q; } }
  if (!force && wheel.contains(document.activeElement) && /TEXTAREA|INPUT|SELECT/.test(document.activeElement.tagName)) return;
  big(p, t); const h = p ? S.id ? piece(p) : ghost(p) : t ? source(t) : S.id ? o ? whole(o) : '' : N.words.trim() ? before_() : recent();
  if (wheel._h !== h) { const top = wheel.scrollTop; wheel.innerHTML = h; wheel._h = h; wheel.scrollTop = top; } const a = $('.asa>div', box); a.innerHTML = p ? `<b>${esc(p.title)}</b><span class="t3">${esc(appName(p.app_name))}</span>` : t ? `<b>${esc(t.title)}</b>` : `<b>${tr('Por decidir', 'To decide')}</b>`;
}
function big(p, t) {
  const v = $('.od-ve', root), n = (p || t) && nodes().find(x => x.id === (p || t).id), key = n?.rev && G ? n.rev : ''; v.hidden = !key; if (shownUri === key) return; shownUri = key; v._clean?.(); v._clean = null; v.replaceChildren(); if (!key) return;
  preview(n).then(d => { if (shownUri !== key) return; const r = clamp(G.ratio(d), .8, 2.6), b = el('<div></div>'), kind = (d.blocks.find(x => x.as !== 'facts') || d.blocks[0]).as; v.style.setProperty('--r', kind === 'mesh' ? 1.05 : kind === 'audio' ? 3.4 : kind === 'text' || kind === 'document' ? .95 : r); v.append(b); b.className = 'k-' + kind; const small = ['text', 'document', 'table', 'code', 'page', 'link', 'facts', 'gallery'].includes(kind); try { v._clean = G.paint(b, d, small ? {small: true} : {}); } catch (e) { console.warn('preview', key, e); } });
}
const steps = p => `<div class="ruta">${p.steps.map(s => `<div class="paso et">${mark(s.app)}<b>${esc(appName(s.app_name || s.app))}</b><span class="t3">${esc(takes(s.time))}</span><span class="q" title="${esc(L(s.does))}">${esc(L(s.does))}</span></div>`).join('') || `<div class="paso">${esc(L(p.does))}</div>`}</div>`;
const fromOf = p => [titleOf(p.from), ...(p.adds || []).map(a => titleOf(a.from))].filter(Boolean).join(', ');
function redone(p) { const o = O(), by = o.pieces, out = []; let wave = [p.id]; while (wave.length) { wave = by.filter(x => x.state !== 'discarded' && !out.includes(x) && x.after.some(a => wave.includes(a))); out.push(...wave); wave = wave.map(x => x.id); } return out; }
function piece(p) {
  const st = p.state, can = st === 'ready' || st === 'kept', hear = p.hears && S.order.pieces.find(x => x.id === p.hears.piece), then = hear ? redone(hear).filter(x => x.id !== p.id) : [], names = l => { const n = l.map(x => nameOf(x)); return n.length > 1 ? n.slice(0, -1).join(', ') + tr(' y ', ' and ') + n.at(-1) : n[0]; }, notes = p.checks?.notes || [];
  let h = `<div class="cuerpo"><h2 class="nom">${esc(p.title)}</h2>${lineOf(tr('Sale de', 'Made from'), fromOf(p))}${lineOf('App', `${mark(p.app)}<span class="corta">${esc(appName(p.app_name))}${p.finished && p.started ? ', ' + takes(p.finished - p.started) : ''}</span>`)}${st === 'kept' ? lineOf(tr('Decidida', 'Decided'), `<span class="od-si">${icon('check')}</span>${tr('conservada', 'kept')}`) : ''}</div>`;
  if (st === 'stopped') h += `<div class="sec"><h3>${p.asks ? tr('Te pregunta', 'It asks you') : tr('Se ha parado', 'It stopped')}</h3>${p.asks ? `<div class="pide">${p.asks.map(a => `<label>${esc(L(a.label))}${field(a, a.default ?? '', 'data-ask', a.arg)}</label>`).join('')}</div><div class="linea" style="padding-top:8px"><button type="button" class="h-btn h-btn-1" data-a="answer">${tr('Seguir', 'Go on')}</button></div>` : `<p>${esc(L(p.error))}</p><div class="linea"><button type="button" class="h-btn" data-a="again">${tr('Repetir', 'Try again')}</button><button type="button" class="h-btn h-btn-0" data-a="no">${tr('Dejarla', 'Leave it out')}</button></div>`}</div>`;
  if (p.held) h += `<div class="sec"><h3>${esc(L(p.held))}</h3><div class="linea"><button type="button" class="h-btn" data-a="again">${tr('Probar ahora', 'Try now')}</button><button type="button" class="h-btn h-btn-0" data-a="no">${tr('Dejarla', 'Leave it out')}</button></div></div>`;
  if (can || before(p) && hear) h += `<div class="od-dec">${st === 'ready' ? `<button type="button" class="h-btn ${S.how ? '' : 'h-btn-1'}" data-a="yes">${tr('Conservar', 'Keep')}<kbd class="h-tecl no-m">A</kbd></button>` : ''}<button type="button" class="h-btn" data-a="how" aria-pressed="${S.how}">${tr('Así no…', 'Not like that…')}<kbd class="h-tecl no-m">C</kbd></button>${can ? `<button type="button" class="h-btn" data-a="no">${tr('Descartar', 'Discard')}<kbd class="h-tecl no-m">X</kbd></button>` : ''}</div>`;
  const ways = p.offers || [];
  if (S.how && (hear || ways.length)) h += `<div class="pide od-no">${hear ? `<textarea class="h-campo" data-f="note" rows="2" placeholder="${tr('más vieja, sin capa…', 'older, without the cape…')}" aria-label="${tr('Qué cambia', 'What changes')}">${esc(S.note)}</textarea><p>${hear.id === p.id ? '' : tr(`Se rehace desde ${esc(nameOf(hear))}`, `Made again from ${esc(nameOf(hear))}`) + (then.length ? '' : '.')}${then.length ? (hear.id === p.id ? tr('Con ella se rehace ', 'It also makes again ') : tr(', también ', ', and so ')) + esc(names(then)) + '.' : ''}</p>` : ''}${ways.map(w => `<label>${esc(L(w.label))}${field(w, w.value, 'data-way', w.arg)}</label>`).join('')}<div class="linea"><button type="button" class="h-btn h-btn-1" data-a="change">${tr('Rehacer', 'Make it again')}</button><button type="button" class="h-btn h-btn-0" data-a="how">${tr('Cancelar', 'Cancel')}</button></div></div>`;
  else if (S.how) h += `<div class="pide od-no"><p>${tr('Quien la hace no admite indicaciones.', 'What makes it takes no directions.')}</p><div class="linea"><button type="button" class="h-btn" data-a="again">${tr('Repetirla igual', 'Make it again as it is')}</button></div></div>`;
  if (p.outdated?.length || p.behind) h += `<div class="sec"><h3>${tr('Se ha quedado atrás', 'Out of date')}</h3><p>${p.behind ? esc(tr('No lleva el cambio: ', 'It does not carry the change: ') + (p.behind.note || '')) : esc(tr('Ha cambiado ', 'Changed: ') + p.outdated.join(', '))}</p><div class="linea"><button type="button" class="h-btn h-btn-s" data-a="${p.behind ? 'carry' : 'again'}">${tr('Rehacer', 'Make it again')}</button></div></div>`;
  if (notes.length) h += `<div class="sec"><h3>${tr('Comprobado', 'Checked')}</h3><ul class="od-mira">${notes.map(n => `<li class="${n.ok === false ? 'no' : n.ok ? 'si' : ''}">${icon(n.ok === false ? 'x' : n.ok ? 'check' : 'more')}<span>${esc(L(n))}</span></li>`).join('')}</ul></div>`;
  if (p.notes?.length) h += `<div class="sec"><h3>${tr('Le has dicho', 'You told it')}</h3>${p.notes.map(n => `<p>«${esc(n.text)}»</p>`).join('')}</div>`;
  if (p.versions?.length) h += `<div class="sec"><h3>${tr('Cómo estaba', 'How it was')}</h3><div class="vers">${p.versions.slice(0, 8).map(v => `<div class="h-fila"><time>${esc(when(v.at))}</time><span class="h-crece">${esc(v.weak ? tr('no pasaba la comprobación', 'it did not pass the check') : v.note ? tr('antes de «', 'before “') + v.note + tr('»', '”') : tr('anterior', 'earlier'))}</span>${p.result ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="versus" data-v="${v.id}">${tr('Comparar', 'Compare')}</button>` : ''}<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="restore" data-v="${v.id}">${tr('Volver', 'Go back')}</button></div>`).join('')}</div></div>`;
  h += `<div class="sec"><h3>${tr('Cómo se hace', 'How it is made')} <small>${esc(takes(p.seconds))}</small></h3>${steps(p)}</div>`;
  if (p.result) h += `<div class="sec"><div class="dest"><button type="button" class="h-fila" data-a="look">${icon('eye')}<span class="h-crece">${tr('Vistazo', 'Quick look')}</span><kbd class="h-tecl no-m">${tr('Espacio', 'Space')}</kbd></button>${p.result.uri ? `<button type="button" class="h-fila" data-a="open">${icon('open')}<span class="h-crece">${tr('Abrir en', 'Open in')} ${esc(appName(p.app_name))}</span><kbd class="h-tecl no-m">${tr('Intro', 'Enter')}</kbd></button><button type="button" class="h-fila" data-a="turn">${icon('move')}<span class="h-crece">${tr('Convertir en…', 'Turn into…')}</span></button><button type="button" class="h-fila" data-a="tray">${icon('tray')}<span class="h-crece">${tr('A la bandeja', 'To the tray')}</span></button>` : p.result.file ? `<a class="h-fila" href="${esc(p.result.file)}" download style="text-decoration:none">${icon('down')}<span class="h-crece">${tr('Guardar el archivo', 'Save the file')}</span></a>` : ''}</div></div>`;
  return h;
}
function ghost(p) {
  const deps = redone(p).filter(x => x.from?.piece === p.id || x.after.includes(p.id));
  return `<div class="cuerpo"><h2 class="nom">${esc(p.title)}</h2>${lineOf(tr('Sale de', 'Made from'), fromOf(p))}${lineOf(tr('Tarda', 'Takes'), esc(takes(p.seconds)))}${lineOf(tr('Máquina', 'Machine'), esc(L(p.machine)))}${deps.length ? lineOf(tr('La usan', 'Used by'), deps.map(x => go_(x.id, nameOf(x))).join(', ')) : ''}</div><div class="sec"><h3>${tr('Cómo se hace', 'How it is made')}</h3>${steps(p)}</div><div class="sec"><div class="dest"><button type="button" class="h-fila" data-a="drop">${icon('x')}<span class="h-crece">${tr('Quitarla de la orden', 'Take it out of the order')}</span><kbd class="h-tecl no-m">X</kbd></button></div></div>${phone.matches ? '' : `<div class="od-dec">${button()}</div>`}`;
}
// What something can be made of, of every kind there is: chapters, parts, papers, recordings, tables.
const MAKES = new Set(['text', 'document', 'mesh', 'audio', 'voice', 'table', 'deck', 'image', 'video', 'design', 'recipe', 'character', 'page', 'code', 'print', 'place']);
const recent = () => { const said = new Set(), l = mixed(D.things.filter(t => MAKES.has(t.type) && !t.apart && !N.things.some(x => x.uri === t.uri) && !said.has(t.title) && said.add(t.title)), 24); return l.length ? `<div class="sec" style="border:0;box-shadow:none"><h3>${tr('Poner delante', 'Put in front')}</h3><div class="dest">${l.map(t => `<button type="button" class="h-fila" data-add="${esc(t.uri)}">${icon(t.type)}<span class="h-crece">${esc(t.title)}</span><small>${esc(appName(t.app_name))}</small></button>`).join('')}</div></div>` : ''; };
const source = t => `<div class="cuerpo"><h2 class="nom">${esc(t.title || t.text || '')}</h2>${lineOf('App', t.app ? mark(t.app) + esc(appName(t.app_name)) : '')}${lineOf(tr('Cambiada', 'Changed'), t.updated ? esc(when(t.updated)) : '')}</div>${t.uri ? `<div class="sec"><div class="dest"><button type="button" class="h-fila" data-a="openthing" data-u="${esc(t.uri)}">${icon('open')}<span class="h-crece">${tr('Abrir en', 'Open in')} ${esc(appName(t.app_name))}</span></button></div></div>` : ''}`;
function whole(o) {
  const mach = [...new Set(pieces().map(p => L(p.machine)).filter(Boolean))];
  return `<div class="cuerpo"><h2 class="nom">${esc(o.title)}</h2>${lineOf(tr('Encargada', 'Ordered'), esc(when(o.created)))}${lineOf(tr('Piezas', 'Pieces'), `${o.made} ${tr('de', 'of')} ${o.total}`)}${o.left_s && o.state !== 'stopped' ? lineOf(tr('Le quedan', 'Left'), esc(takes(o.left_s))) : ''}${lineOf(tr('Máquina', 'Machine'), esc(mach.join(', ')))}</div><div class="sec"><h3>${tr('Lo que pediste', 'What you asked')}</h3><p>${esc(o.words)}</p></div>${details(o)}`;
}
const TONE = {red: '#c0392b', orange: '#d9822b', yellow: '#e0bf3a', green: '#4f8f4f', blue: '#3f6fb5', purple: '#7d55a8', pink: '#d98aa6', brown: '#80583a', black: '#1a1a1a', white: '#f4f3ef', grey: '#8c8c88'};
const details = o => o.details?.length ? `<div class="sec"><h3>${tr('Que no falte', 'Must be there')}</h3><ul class="od-mira">${o.details.map(d => `<li>${d.colour && TONE[d.colour] ? `<i class="od-tono" style="background:${TONE[d.colour]}"></i>` : icon('check')}<span>${esc(d.text)}</span></li>`).join('')}</ul></div>` : '';
const button = () => `<button type="button" class="h-btn h-btn-1" data-a="go" ${N.plan?.pieces?.length ? '' : 'disabled'}>${tr('Encargar', 'Have it done')}<kbd class="h-tecl no-m">Ctrl ${tr('Intro', 'Enter')}</kbd></button>`;
function field(q, value, attr, key) {
  const a = `${attr}="${esc(key)}" class="h-${q.options ? 'sel' : 'campo'}"`; if (!q.options) return `<input ${a} value="${esc(value ?? '')}" ${typeof value === 'number' ? 'inputmode="decimal"' : ''}>`;
  return `<select ${a}>${q.options.map(x => { const v = typeof x === 'object' ? x.value ?? x.id : x, l = typeof x === 'object' ? L(x.label) || v : x; return `<option value="${esc(v)}" ${String(v) === String(value) ? 'selected' : ''}>${esc(l)}</option>`; }).join('')}</select>`;
}
function before_(full = true) {
  const o = N.plan; if (!o) return `<div class="cuerpo"><span class="h-esq" style="width:60%;display:block;margin-top:14px"></span></div>`; if (!o.pieces?.length) return '';
  const q = o.questions || [], heavy = [...new Set(o.pieces.filter(p => p.time !== 'seconds').map(p => L(p.machine)).filter(Boolean))], starts = [...new Set(o.pieces.flatMap(p => p.starts || []))].map(a => appName(D.apps.get(a)?.name || a[0].toUpperCase() + a.slice(1)));
  const qs = q.map(x => `<label>${esc(L(x.label))}${x.kind === 'thing' ? `<select class="h-sel" data-q="${esc(x.id)}">${x.value ? '' : `<option value="" selected disabled>${tr('Elige', 'Choose')}</option>`}${x.options.map(t => `<option value="${esc(t.uri)}" ${t.uri === x.value ? 'selected' : ''}>${esc(t.title)}${t.app_name ? ', ' + esc(appName(t.app_name)) : ''}</option>`).join('')}<option value="?">${tr('Otra cosa…', 'Something else…')}</option></select>` : field(x, x.value, 'data-q', x.id)}</label>`).join('');
  return `${q.length ? `<div class="sec od-q"><h3>${tr('Por decidir', 'To decide')}</h3><div class="pide">${qs}</div></div>` : ''}<div class="cuerpo">${lineOf(tr('Piezas', 'Pieces'), String(o.pieces.length))}${lineOf(tr('Tarda', 'Takes'), esc(takes(o.seconds)))}${lineOf(tr('Máquina', 'Machine'), esc(heavy.join(', ') || L(o.pieces[0].machine)))}${lineOf(tr('Arranca', 'Starts'), starts.length ? `<span>${esc(starts.join(', '))}</span>` : '')}</div>${details(o)}${full ? `<div class="od-dec">${button()}</div>` : ''}`;
}

// -- choosing and deciding -------------------------------------------------------------------------------------------------------
function choose(id) { if (S.sel !== id) { S.how = false; S.note = ''; } S.sel = id; S.off = !id; board(); panel(true); if (id) cells.get(id)?.scrollIntoView({block: 'nearest', inline: 'nearest'}); }
async function send(path, body, text) {
  const r = await api('/api/orders/' + path, {id: S.id, ...body}); if (!r.ok) { notice(L(r.error) || tr('No se ha podido', 'It did not work'), r.origin?.uri ? {label: tr('Abrirla', 'Open it'), run: () => say('open', r.origin.uri)} : null, {bad: true}); return null; }
  take(r); pull(); list(); say('orders'); if (text) notice(text, r.undo ? {label: tr('Deshacer', 'Undo'), run: () => send('undo', {undo: r.undo})} : null); return r;
}
const worth = x => /^-?\d+([.,]\d+)?$/.test(x.trim()) ? +x.trim().replace(',', '.') : x.trim();
async function decide(what, ids = [S.sel], note, values) {
  const p = S.order.pieces.find(x => x.id === ids[0]), all_ = ids[0] === 'all'; if (!p && !all_) return; const next = what === 'keep' || what === 'discard' ? pieces().filter(x => x.state === 'ready' && !x.implicit && !ids.includes(x.id))[0] : null;
  const r = await send('decide', {pieces: ids, decision: what, note, values}, {keep: all_ ? tr('Conservadas', 'Kept') : tr('Conservada', 'Kept'), discard: tr('Descartada', 'Discarded'), change: tr('Se rehace', 'Being made again'), again: tr('Se repite', 'Being made again')}[what]);
  if (r) { S.how = false; S.note = ''; if (what === 'discard' && !next) S.sel = null; if (next && !phone.matches) choose(next.id); else { board(); panel(true); } if (what === 'keep') loadThings(true); }
}
function acts() {
  const p = chosen(), o = S.order, has = s => !!S.id && !!p && s.includes(p.state);
  return [
    {id: 'yes', title: {es: 'Conservar', en: 'Keep'}, icon: 'check', keys: 'A', when: () => has(['ready']), go: () => decide('keep')},
    {id: 'how', title: {es: 'Así no…', en: 'Not like that…'}, icon: 'pencil', keys: 'C', when: () => has(['ready', 'kept']), go: () => { S.how = !S.how; panel(true); $('[data-f=note],[data-way]', root)?.focus(); }},
    {id: 'no', title: {es: 'Descartar', en: 'Discard'}, icon: 'x', keys: 'X', when: () => has(['ready', 'kept', 'stopped']), go: () => decide('discard')},
    {id: 'drop', title: {es: 'Quitarla de la orden', en: 'Take it out of the order'}, icon: 'x', keys: 'X', when: () => !S.id && !!p, go: () => { N.drop.push(p.id); S.sel = null; plan(0); }},
    {id: 'again', title: {es: 'Repetirla', en: 'Make it again'}, icon: 'redo', keys: '', when: () => has(['ready', 'kept', 'stopped']), go: () => decide('again')},
    {id: 'keepall', title: {es: 'Conservar todo', en: 'Keep all'}, icon: 'check', keys: '', when: () => !!S.id && pieces().filter(x => x.state === 'ready').length > 1, go: () => decide('keep', ['all'])},
    {id: 'pause', title: o?.state === 'paused' ? {es: 'Seguir', en: 'Resume'} : {es: 'Pausar', en: 'Pause'}, icon: 'clock', keys: '', when: () => ['working', 'paused'].includes(o?.state), go: () => send('pause', {paused: o.state !== 'paused'}, o.state === 'paused' ? tr('Sigue', 'Resumed') : tr('En pausa', 'Paused'))},
    {id: 'undo', title: {es: 'Deshacer', en: 'Undo'}, icon: 'undo', keys: 'Z', when: () => !!o?.undo, go: () => send('undo', {}, tr('Deshecho', 'Undone'))},
    {id: 'like', title: {es: 'Encargar otra como esta', en: 'Order another like this'}, icon: 'orders', keys: '', when: () => !!o, go: () => { clean(); N.words = o.words; N.things = o.things.filter(t => t.uri && !t.guessed && !t.named).map(t => ({uri: t.uri, title: t.title, type: t.type, app: t.app, app_name: t.app_name})); location.hash = '#orders/new'; }},
    {id: 'archive', title: o?.state === 'archived' ? {es: 'Sacar del archivo', en: 'Take out of the archive'} : {es: 'Archivar', en: 'Archive'}, icon: 'folder', keys: '', when: () => !!o, go: async () => { const back = o.state === 'archived', r = await send('edit', {archived: !back}, back ? tr('De vuelta', 'Back') : tr('Archivada', 'Archived')); if (r && !back) location.hash = '#orders'; }},
    {id: 'new', title: {es: 'Orden nueva', en: 'New order'}, icon: 'plus', keys: 'N', when: () => true, go: () => { location.hash = '#orders/new'; }},
  ];
}
const act = id => acts().find(a => a.id === id && a.when())?.go();
async function versus(v) {
  const p = chosen(), old = p?.versions.find(x => x.id === +v); if (!old || !G?.compare) return; const [a, b] = await Promise.all([api(old.result.preview), api(p.result.preview)]);
  if (a.ok && b.ok) G.compare(a, b, {title: p.title, labels: [tr('Antes', 'Before'), tr('Ahora', 'Now')], from: cells.get(p.id)?.querySelector('.ob')}); else notice(tr('Una de las dos ya no está', 'One of the two is no longer there'), null, {bad: true});
}
async function click(e) {
  const b = e.target.closest('button,a'), c = e.target.closest('.od-p');
  if (!b) { if (c) choose(c.dataset.id); else if (e.target.closest('.mz-cen') && !e.target.closest('.od-pide,.mz-herr') && S.sel) choose(null); return; }
  if (b.dataset.o) { location.hash = '#orders/' + b.dataset.o; return; } if (b.dataset.ir) return choose(b.dataset.ir);
  if (b.dataset.k) { const k = S.kinds.find(x => x.id === b.dataset.k); N.words = L(k.words); N.things = k.things.map(u => { const t = k.with.find(x => x.uri === u); return t ? {...t, app: D.by.get(u)?.app} : thing(u); }); N.answers = {}; N.drop = []; N.without = []; S.open = true; all(); plan(0); return; }
  if (b.dataset.add) { add([thing(b.dataset.add)]); panel(true); return $('.od-pide textarea', root)?.focus(); }
  const a = b.dataset.a, p = chosen(); if (!a) return;
  if (a === 'new') { location.hash = '#orders/new'; } else if (a === 'home') { S.id = null; S.open = false; S.order = null; location.hash = '#orders'; } else if (a === 'archived') { S.archived = !S.archived; await list(); }
  else if (a === 'go') go(b); else if (a === 'clean') { clean(); S.sel = null; const t = $('.od-pide textarea', root); if (t) t.value = ''; all(); t?.focus(); } else if (a === 'shut') { S.how = false; choose(null); }
  else if (a === 'add') pickThing(b, null, t => add([thing(t.uri)])); else if (a === 'out') { N.things.splice(+b.dataset.i, 1); front(); plan(0); }
  else if (a === 'unthing') { const t = N.plan.things.find(x => x.id === b.dataset.id); N.things = N.things.filter(x => t.uri ? x.uri !== t.uri : x.title !== t.title); if (t.uri) N.without.push(t.uri); front(); plan(0); } else if (a === 'undrop') { N.drop = []; plan(0); }
  else if (a === 'back') decide('again', [b.dataset.id]); else if (a === 'look') look(S.sel); else if (a === 'open') say('open', p.result.uri); else if (a === 'openthing') say('open', b.dataset.u); else if (a === 'turn') G?.palette({things: [{uri: p.result.uri, title: p.result.title || p.title, type: p.type}]}); else if (a === 'tray') { G?.tray.add([{uri: p.result.uri, title: p.result.title || p.title, type: p.type}]); notice(tr('En la bandeja', 'In the tray')); }
  else if (a === 'change') {
    const n = ($('[data-f=note]', root)?.value || '').trim(), was = chosen()?.offers || [], values = {}; for (const i of $$('[data-way]', root)) { const w = was.find(x => x.arg === i.dataset.way), v = worth(i.value); if (v !== '' && String(v) !== String(w?.value ?? '')) values[w.arg] = v; }
    if (!n && !Object.keys(values).length) return $('[data-f=note],[data-way]', root)?.focus(); document.activeElement?.blur(); decide('change', [S.sel], n, values);
  }
  else if (a === 'carry') decide('change', [S.sel], p.behind.note); else if (a === 'answer') { const args = {}; for (const i of $$('[data-ask]', root)) { if (!i.value.trim()) return i.focus(); args[i.dataset.ask] = worth(i.value); } document.activeElement?.blur(); send('answer', {piece: S.sel, args}, tr('Sigue', 'Going on')); }
  else if (a === 'restore') send('restore', {version: +b.dataset.v}, tr('Ha vuelto la de antes', 'The earlier one is back')); else if (a === 'versus') versus(b.dataset.v);
  else if (a === 'more') menu(b, acts().filter(x => x.when() && !['drop', 'new'].includes(x.id) && (phone.matches || !['undo', 'pause', 'keepall'].includes(x.id)) && !['yes', 'how', 'no', 'again'].includes(x.id)).map(x => ({label: L(x.title), icon: x.icon, detail: phone.matches ? '' : x.keys, run: x.go}))); else act(a);
}
function typed(e) {
  const f = e.target.dataset.f; if (f === 'words') { N.words = e.target.value; N.drop = []; grow(e.target); if (!N.words.trim()) { S.sel = null; foot(); board(); } else { const k = $('.od-pie', root); if (k.classList.contains('tipos')) foot(); } plan(); } else if (f === 'note') S.note = e.target.value;
}
async function changed(e) {
  const t = e.target, q = t.dataset.q; if (t.dataset.f === 'title' && S.order && t.value.trim() && t.value.trim() !== S.order.title) { t.blur(); return send('edit', {title: t.value.trim()}, tr('Título cambiado', 'Title changed')); } if (!q) return;
  const row = N.plan.questions.find(x => x.id === q); if (t.value === '?') { t.value = row.value || ''; return pickThing(t, row.types, x => { N.answers[q] = x.uri; plan(0); }); }
  N.answers[q] = row.kind === 'thing' || !/^-?\d+([.,]\d+)?$/.test(t.value.trim()) ? t.value.trim() : +t.value.trim().replace(',', '.'); t.blur(); plan(0);
}
function keys(e) {
  if (!root || root.hidden || menuOpen() || document.querySelector('.mz-rev,.mz-dlg,dialog[open],.h-vistazo,[data-hoard-open]')) return; const t = e.target, f = t.closest?.('input,textarea,select,[contenteditable]'), k = e.key, mod = e.ctrlKey || e.metaKey;
  if (f) { if (k === 'Escape') f.blur(); else if (k === 'Enter' && f.dataset.f === 'words' && (mod || !e.shiftKey && !phone.matches)) { e.preventDefault(); go(); } else if (k === 'Enter' && f.dataset.f === 'note' && !e.shiftKey) { e.preventDefault(); $('[data-a=change]', root)?.click(); } else if (k === 'Enter' && f.matches('.od-tit,[data-q]')) f.blur(); return; }
  if (mod && k === 'Enter' && !S.id) { e.preventDefault(); return go(); } if (mod && k.toLowerCase() === 'z' && S.order?.undo) { e.preventDefault(); return act('undo'); } if (mod || e.altKey) return;
  if (/^Arrow/.test(k)) { const l = nodes(); if (!l.length) return; e.preventDefault(); return choose(step(l, k)); } if (t.closest?.('.mz-top,.mz-est') && k !== 'Escape') return;
  if (k === 'Escape') { if (S.how) { S.how = false; panel(true); } else if (S.sel) choose(null); return; } if (t.closest?.('button,a') && (k === ' ' || k === 'Enter')) return;
  const id = {a: 'yes', c: 'how', z: 'undo', n: 'new', x: S.id ? 'no' : 'drop', Delete: S.id ? 'no' : 'drop'}[k.length === 1 ? k.toLowerCase() : k]; if (id) { e.preventDefault(); return act(id); }
  if (k === ' ' && S.sel) { e.preventDefault(); e.stopPropagation(); look(S.sel); } else if (k === 'Enter' && chosen()?.result?.uri) { e.preventDefault(); say('open', chosen().result.uri); }
}
function step(l, k) {
  arrange(l, tab.clientWidth); const me = l.find(n => n.id === S.sel) || null; if (!me) return l[0].id; if (phone.matches) { const i = l.indexOf(me) + (k === 'ArrowDown' || k === 'ArrowRight' ? 1 : -1); return (l[i] || me).id; }
  const mid = n => n.y + n.h / 2, side = {ArrowRight: 1, ArrowLeft: -1}[k]; if (side) { const c = l.filter(n => n.col === me.col + side).sort((a, b) => (side > 0 ? !a.up.includes(me.id) - !b.up.includes(me.id) : !me.up.includes(a.id) - !me.up.includes(b.id)) || Math.abs(mid(a) - mid(me)) - Math.abs(mid(b) - mid(me))); return (c[0] || me).id; }
  const c = l.filter(n => n.col === me.col).sort((a, b) => a.y - b.y || a.x - b.x), i = c.indexOf(me) + (k === 'ArrowDown' ? 1 : -1); return (c[i] || me).id;
}
