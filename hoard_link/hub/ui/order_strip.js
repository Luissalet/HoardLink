// Orders on the Desk: what is being made and the pieces that wait to be kept or discarded.
import {$, api, appName, el, esc, icon, L, notice, phone, reduced, takes, tr, when} from '/ui/desk_text.js';
import {D, loadThings, on, say} from '/ui/desk_data.js';

let host = null, G = null, W = {orders: [], waiting: []}, more = false;
/** Its place on the Desk is over what the night left. */
export function start(before) {
  host = el('<div class="mz-ordenes"></div>'); before.before(host); host.addEventListener('click', click); on('orders', () => load()); on('day modes', draw); phone.addEventListener('change', draw); load();
  import('/api/family/gestures.js').then(m => { G = {...window.hoardGestures, ...m}; host._key = ''; draw(); }).catch(() => { /* the icons stay */ });
}

export async function load() {
  clearTimeout(load.t); const [o, w] = await Promise.all([api('/api/orders?limit=30'), api('/api/orders/waiting')]); if (o.ok) W.orders = o.orders; if (w.ok) W.waiting = w.waiting;
  say('ordered', W.waiting.length); draw(); if (W.orders.some(x => x.state === 'working')) load.t = setTimeout(load, document.hidden ? 15000 : 4000);
}
export function draw() {
  if (!host) return; const making = D.day ? [] : W.orders.filter(o => o.state === 'working'), all = D.day ? [] : W.waiting, cap = phone.matches ? 99 : innerWidth >= 1700 ? 8 : 5, vis = more ? all : all.slice(0, cap);
  const key = JSON.stringify([making.map(o => [o.id, o.title, o.made, o.total]), all.map(x => [x.id, x.title, x.uri, x.text]), more, phone.matches, innerWidth >= 1700]);
  if (host._key === key) { for (const o of making) { const n = $(`[data-o="${CSS.escape(o.id)}"] .t2`, host); if (n) n.textContent = far(o); } return; } host._key = key; host.replaceChildren(); if (!making.length && !all.length) return;
  host.append(el(`<header>${icon('orders')}<b>${tr('Órdenes', 'Orders')}</b>${all.length ? `<span class="h-ins h-ins-on">${all.length} ${tr('por decidir', 'to decide')}</span>` : ''}<span class="crece"></span><button type="button" class="h-btn h-btn-0 h-btn-s" data-s="new">${tr('Orden nueva', 'New order')}</button></header>`));
  for (const o of making) host.append(el(`<button type="button" class="od-va" data-o="${esc(o.id)}"><span class="corta crece">${esc(o.title)}</span><span class="t2">${esc(far(o))}</span><span class="h-prog" style="--v:${(o.made + .4) / Math.max(1, o.total)}"></span></button>`));
  if (!all.length) return; const rows = el('<div class="nf-dos"></div>'); for (const x of vis) rows.append(row(x)); host.append(rows);
  if (phone.matches && all.length > 1) { const dots = el(`<div class="mz-puntos" aria-hidden="true">${vis.map((_, i) => `<i class="${i ? '' : 'on'}"></i>`).join('')}</div>`); host.append(dots); rows.addEventListener('scroll', () => { const i = Math.round(rows.scrollLeft / rows.clientWidth); [...dots.children].forEach((d, k) => d.classList.toggle('on', k === i)); }, {passive: true}); }
  if (all.length > vis.length) host.append(el(`<button class="mz-mas" data-s="more" type="button">${tr(`Ver ${all.length - vis.length} más`, `See ${all.length - vis.length} more`)}</button>`));
}
const far = o => `${o.made} ${tr('de', 'of')} ${o.total}${o.left_s ? ', ' + takes(o.left_s) : ''}`;
function row(x) {
  const b = x.stopped ? `<button class="h-btn h-btn-s" data-s="open" type="button">${x.kind === 'question' ? tr('Contestar', 'Answer') : tr('Ver', 'See')}</button>`
    : `<button class="h-btn h-btn-0 h-btn-s" data-s="how" type="button">${tr('Así no…', 'Not like that…')}</button><button class="h-btn h-btn-s" data-s="no" type="button">${tr('Descartar', 'Discard')}</button><button class="h-btn h-btn-s" data-s="yes" type="button">${tr('Conservar', 'Keep')}</button>`;
  const n = el(`<div class="nf" tabindex="0" data-id="${esc(x.id)}" ${x.uri ? `data-hoard-thing="${esc(x.uri)}"` : ''}><span class="t3 hh">${esc(when(x.at))}</span><span class="mm">${icon((x.type || 'data').split('/')[0])}</span><div class="qq"><div><b>${esc(x.title)}</b></div><div class="dos">${esc(L(x.text))}</div></div><span class="bb">${b}</span></div>`);
  n._x = x; if (!x.stopped) api(x.ref.preview).then(d => { if (d.ok && d.blocks?.length && G) { const o = el(`<span class="ob" data-t="${esc((x.type || '').split('/')[0])}"><span class="p"></span></span>`); $('.mm', n).replaceChildren(o); try { G.paint(o.firstElementChild, d, {small: true}); } catch (_) { /* the icon stays */ } } }); return n;
}
async function decide(n, x, decision) {
  n.classList.add('fuera'); const [r] = await Promise.all([api('/api/orders/decide', {id: x.ref.order, pieces: [x.ref.piece], decision}), new Promise(ok => setTimeout(ok, reduced.matches ? 0 : 200))]);
  if (!r.ok) { n.classList.remove('fuera'); return notice(L(r.error) || tr('No se ha podido', 'It did not work'), null, {bad: true}); }
  notice(decision === 'keep' ? tr('Conservada', 'Kept') : tr('Descartada', 'Discarded'), {label: tr('Deshacer', 'Undo'), run: async () => { await api('/api/orders/undo', {undo: r.undo}); say('orders'); }}); say('orders'); if (decision === 'keep') loadThings(true);
}
function click(e) {
  const b = e.target.closest('button'), n = e.target.closest('.nf'), s = b?.dataset.s; if (b?.dataset.o) { location.hash = '#orders/' + b.dataset.o; return; }
  if (s === 'new') { location.hash = '#orders/new'; } else if (s === 'more') { more = true; draw(); } else if (n && (s === 'yes' || s === 'no')) decide(n, n._x, s === 'yes' ? 'keep' : 'discard');
  else if (n) location.hash = `#orders/${n._x.ref.order}/${n._x.ref.piece}${s === 'how' ? '?change' : ''}`;
}
