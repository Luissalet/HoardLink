// Catching up: what happened while one was away, by matter, settled line by line until there is nothing left (/api/comeback).
// A line on the Desk when there is something, and a page of its own at #mesa/vuelta.
import {$, $$, api, appName, ask, el, esc, icon, L, mark, menu, menuOpen, notice, phone, reduced, tr} from '/ui/desk_text.js';
import {D, loadMatters, loadNight, loadThings, on, say, V} from '/ui/desk_data.js';
import * as Night from '/ui/desk_night.js';
import * as Matters from '/ui/desk_matters.js';

let strip = null, page = null, data = null, sel = '', since = '', G = null, busy = false, undoable = [];
const HASH = '#mesa/vuelta', here = () => location.hash.startsWith(HASH);
const INFO = new Set(['arrived', 'done', 'fixed', 'missed']);
export const setPainter = g => { G = g; };
const lines = () => (data?.matters || []).flatMap(m => m.items);
const line = id => lines().find(i => i.id === id);
const name = m => m.name || tr('Lo demás', 'Everything else');
const typeOf = i => D.by.get(i.things[0])?.type || {proposal: 'document', night: 'document', agenda: 'deadline', mail: 'text', job: 'print', question: 'ask'}[i.ref.kind] || (i.topic?.startsWith('parcel') ? 'product' : i.topic === 'deadline' ? 'deadline' : i.ref.kind === 'notice' ? 'bell' : 'data');

// -- being here, and knowing it -----------------------------------------------------------------------------------
let told = 0;
const alive = () => { if (document.hidden || Date.now() - told < 60000) return; told = Date.now(); api('/api/comeback/here', {}); };
export async function load(fresh = false) {
  const q = new URLSearchParams(); if (since) q.set('since', since); if (fresh) q.set('fresh', '1');
  const r = await api('/api/comeback' + (q.size ? '?' + q : '')); if (!r.ok) return; data = r; draw();
}

// -- the line on the Desk --------------------------------------------------------------------------------------------
const quietKey = () => data?.away ? String(Math.round(data.away.to)) : '';
function draw() {
  const c = data?.counts || {}, some = data?.away && !D.day && (c.decide || c.broken || c.info), b = D.modes?.modes?.find(m => m.id === D.modes.active)?.home?.blocks;
  let quiet = ''; try { quiet = localStorage.getItem('hub.back.quiet') || ''; } catch (_) { /* private window */ }
  if (!some || quiet === quietKey() || b?.length && !b.includes('back')) strip.replaceChildren();
  else { const h = `<div class="mz-idea vt-tira">${icon('clock')}<p data-look="content">${esc(L(data.headline))}</p><button class="h-btn h-btn-0 h-btn-s" data-b="calla" type="button">${tr('Ahora no', 'Not now')}</button><button class="h-btn h-btn-s" data-b="abre" type="button">${tr('Ponerme al día', 'Catch up')}</button></div>`; if (strip._h !== h || !strip.firstChild) { strip.innerHTML = h; strip._h = h; } }
  if (here()) show();
}

// -- the page ------------------------------------------------------------------------------------------------------------
function show() {
  if (!page) {
    page = el(`<section class="vt h" data-hoard-open="1" aria-label="${tr('Desde que te fuiste', 'Since you left')}"><header class="vt-cab h-barra h-arriba"></header><nav class="vt-izq h-panel" aria-label="${tr('Asuntos', 'Matters')}"></nav><div class="vt-cen" tabindex="-1"></div><aside class="vt-der h-panel" aria-label="${tr('Detalle', 'Details')}"></aside></section>`);
    page.addEventListener('click', click); $('#mz').append(page);
  }
  const top = $('.vt-cen', page).scrollTop; header(); side(); list(); detail(); $('.vt-cen', page).scrollTop = top;
}
function hide() { page?.remove(); page = null; sel = ''; since = ''; undoable = []; }
function header() {
  const a = data?.away, c = data?.counts || {}, left = (c.decide || 0) + (c.broken || 0);
  $('.vt-cab', page).innerHTML = `<button class="h-btn h-btn-0 h-btn-i" data-b="sale" type="button" aria-label="${tr('Volver a la mesa', 'Back to the desk')}" title="${tr('Volver a la mesa', 'Back to the desk')}">${icon('left')}</button><b class="corta">${tr('Desde que te fuiste', 'Since you left')}</b>${a ? `<button class="h-btn h-btn-0 h-btn-s vt-desde" data-b="desde" type="button">${esc(L(a.from_text))}${icon('down')}</button>` : ''}<span class="crece"></span>${c.total ? `<span class="t2 no-m">${left ? tr(`${left} por decidir`, `${left} to decide`) : tr('Nada por decidir', 'Nothing to decide')}</span><button class="h-btn h-btn-s" data-b="fin" type="button">${c.info ? tr('Dar lo demás por visto', 'Mark the rest as seen') : tr('Cerrar', 'Close')}</button>` : ''}`;
}
const pending = m => m.items.filter(i => !data.first.includes(i.id));
function side() {
  const s = $('.vt-izq', page), l = data?.matters || [];
  s.innerHTML = (data?.first?.length ? `<button type="button" class="h-fila" data-ir="first"><span class="h-crece">${tr('Vence antes', 'Due first')}</span><small class="ma-on">${data.first.length}</small></button>` : '') + l.filter(m => pending(m).length).map(m => { const d = pending(m).filter(i => !INFO.has(i.what)).length; return `<button type="button" class="h-fila" data-ir="${esc(m.id)}"><span class="h-crece">${esc(name(m))}</span><small ${d ? 'class="ma-on"' : ''}>${d || pending(m).length}</small></button>`; }).join('');
}
const HEAD = {decide: ['Por decidir', 'To decide'], broken: ['Sigue sin salir', 'Still failing'], arrived: ['Ha llegado', 'Arrived'], done: ['Se ha hecho', 'Done'], fixed: ['Falló y ya está bien', 'Failed and is fine now'], missed: ['Se pasó', 'Went by']};
const B = (a, es, en, key = '', cls = '') => `<button class="h-btn h-btn-s ${cls}" data-a="${a}" type="button">${tr(es, en)}${key ? `<kbd class="h-tecl no-m">${key}</kbd>` : ''}</button>`;
function buttons(i) {
  const a = i.actions, k = i.ref.kind; let h = '';
  if (a.includes('review')) h += B('review', i.n > 1 ? 'Revisar' : 'Ver', i.n > 1 ? 'Review' : 'See', '', 'h-btn-0');
  if (a.includes('snooze')) h += B('snooze', 'Posponer', 'Later', '', 'h-btn-0');
  if (a.includes('discard')) h += k === 'write' ? B('discard', 'Deshacer', 'Undo', '', 'h-btn-0') : B('discard', 'Descartar', 'Discard');
  if (a.includes('keep')) h += B('keep', 'Conservar', 'Keep');
  if (a.includes('answer')) h += B('answer', 'Contestar', 'Answer');
  if (a.includes('retry')) h += B('retry', 'Reintentar', 'Try again');
  if (a.includes('done')) h += B('done', 'Hecho', 'Done');
  if (!a.includes('keep') && !a.includes('done') && a.includes('seen')) h += B('seen', 'Visto', 'Seen', '', INFO.has(i.what) ? 'h-btn-0' : '');
  return h;
}
const title = i => L(i.title_i18n) || i.title;
const due = i => !i.expires ? '' : i.what === 'missed' ? tr('Caducó ', 'Ran out ') : i.late ? tr('Venció ', 'Was due ') : tr('Vence ', 'Due ');
function when(i) { const t = due(i) + L(i.when), soon = i.expires && (i.late || i.expires * 1000 - Date.now() < 36 * 36e5) && i.what === 'decide'; return `<span class="${soon ? 'h-ins h-ins-x' : 't3'}">${esc(t[0].toUpperCase() + t.slice(1))}</span>`; }
function row(i, m, tagged) {
  return `<article class="vt-l" data-id="${esc(i.id)}" tabindex="-1" ${sel === i.id ? 'aria-current="true"' : ''}><span class="vt-i">${icon(typeOf(i))}</span><div class="vt-q"><b>${esc(title(i))}</b>${tagged && m.name ? `<span class="t3 vt-m">${esc(m.name)}</span>` : ''}<div class="dos" data-look="content">${esc(L(i.text))}</div></div><span class="vt-h">${when(i)}</span><span class="vt-b">${buttons(i)}</span></article>`;
}
function list() {
  const c = $('.vt-cen', page), l = data?.matters || [];
  if (!lines().length) { c.innerHTML = `<div class="h-vacio"><b>${data?.away ? tr('Estás al día', 'You are up to date') : tr('No hay nada pendiente de una ausencia', 'Nothing is left from an absence')}</b><div class="linea"><button class="h-btn" data-b="sale" type="button">${tr('Volver a la mesa', 'Back to the desk')}</button>${since ? '' : `<button class="h-btn h-btn-0" data-b="desde" type="button">${tr('Mirar desde otro día', 'Look from another day')}</button>`}</div></div>`; return; }
  const of = new Map(l.flatMap(m => m.items.map(i => [i.id, m])));
  let h = `<p class="vt-res" data-look="content">${esc(L(data.headline))}</p>`;
  if (data.first.length) h += `<section data-m="first"><h2>${tr('Vence antes', 'Due first')}</h2>${data.first.map(id => line(id)).filter(Boolean).map(i => row(i, of.get(i.id), true)).join('')}</section>`;
  for (const m of l) {
    const mine = pending(m); if (!mine.length) continue; const open = page._more?.has(m.id), cut = mine.filter(i => m.items.indexOf(i) < m.shown), vis = open ? mine : cut, info = mine.filter(i => INFO.has(i.what)); let what = '';
    h += `<section data-m="${esc(m.id)}"><h2>${esc(name(m))}${info.length > 1 ? `<button class="h-btn h-btn-0 h-btn-s" data-b="visto" type="button">${tr('Dar por visto', 'Mark as seen')}</button>` : ''}</h2>${m.lead_by === 'model' ? `<p class="vt-lead" data-look="content">${esc(L(m.lead))}</p>` : ''}`;
    for (const i of vis) { if (i.what !== what) { what = i.what; h += `<h3>${tr(...HEAD[what])}</h3>`; } h += row(i, m); }
    if (mine.length > vis.length) h += `<button class="mz-mas" data-b="mas" type="button">${tr(`Ver ${mine.length - vis.length} más`, `See ${mine.length - vis.length} more`)}</button>`;
    h += '</section>';
  }
  c.innerHTML = h; if (!line(sel) && !phone.matches) { const f = $('.vt-l', c); if (f) { sel = f.dataset.id; f.setAttribute('aria-current', 'true'); } }
}
async function detail() {
  const d = $('.vt-der', page), i = line(sel); if (!i) { d.replaceChildren(); d._for = ''; return; } if (d._for === i.id) return; d._for = i.id;
  const m = data.matters.find(x => x.items.includes(i)), uri = i.things[0], t = D.by.get(uri);
  d.innerHTML = `<div class="vt-ficha"><h3>${esc(title(i))}</h3><p>${esc(L(i.text))}</p>${uri && t ? `<div class="vt-ve"></div>` : ''}<div class="vt-cambios"></div>${i.children?.length ? `<ul>${i.children.map(c => `<li>${esc(c)}</li>`).join('')}</ul>` : ''}
    <div class="d"><span>${tr('Asunto', 'Matter')}</span><button type="button" class="uri" data-b="asunto">${esc(m.name || tr('Ninguno', 'None'))}</button></div>${i.app ? `<div class="d"><span>App</span><span>${mark(i.app)}${esc(i.app_name)}</span></div>` : ''}
    ${uri || i.url ? `<div class="linea"><button class="h-btn h-btn-s" data-a="open" type="button">${esc(L(i.verb) || tr('Abrir', 'Open'))}</button></div>` : ''}${uri && t ? `<hoard-place uri="${esc(uri)}" after="0"></hoard-place>` : ''}</div>`;
  if (uri && t && G) { const v = $('.vt-ve', d), r = await api('/api/things/preview?uri=' + encodeURIComponent(uri)); if (d._for !== i.id) return; if (r.ok && r.blocks?.length) { const o = el(`<div class="ob" data-t="${esc(t.type)}"><div class="p"></div></div>`); v.replaceChildren(o); try { G.paint(o.firstElementChild, r, {small: true}); } catch (_) { v.remove(); } } else v.remove(); }
  if (i.ref.kind === 'proposal') { const r = await api(`/api/proposals/${i.ref.app}/${encodeURIComponent(i.ref.id)}`), p = r.proposal || r; if (d._for !== i.id || !p.changes) return; const s = v => v == null ? '' : typeof v === 'string' ? v : v.title || v.name || v.text || JSON.stringify(v); $('.vt-cambios', d).innerHTML = p.changes.filter(c => c.status === 'pending').slice(0, 4).map(c => `<div class="vt-c"><small>${esc(c.op === 'call' ? Night.called(c).where : c.label || c.path || '')}</small><div class="mz-dif">${c.before ? `<s>${esc(s(c.before).slice(0, 220))}</s>` : ''}<ins>${esc((c.op === 'call' ? Night.called(c).after : s(c.after)).slice(0, 260))}</ins></div>${c.reason ? `<small>${esc(c.reason)}</small>` : ''}</div>`).join(''); }
}

// -- settling ------------------------------------------------------------------------------------------------------------------
function next(id) { const l = $$('.vt-l', page).map(n => n.dataset.id), k = l.indexOf(id); return l[k + 1] || l[k - 1] || ''; }
async function settle(i, action, extra = {}) {
  if (busy) return; busy = true; const n = $(`.vt-l[data-id="${CSS.escape(i.id)}"]`, page), after = next(i.id); n?.classList.add('fuera');
  const [r] = await Promise.all([api('/api/comeback/settle', {ids: [i.id], action, ...(since ? {since} : {}), ...extra}), new Promise(ok => setTimeout(ok, reduced.matches ? 0 : 170))]); busy = false;
  if (!r.ok) { n?.classList.remove('fuera'); notice(L(r.error) || tr('No se ha podido hacer', 'It could not be done'), null, {bad: true}); return; }
  undoable.push(i.id); sel = after; const said = {keep: ['Conservado', 'Kept'], discard: i.ref.kind === 'write' ? ['Deshecho', 'Undone'] : ['Descartado', 'Discarded'], done: ['Hecho', 'Done'], snooze: ['Pospuesto', 'Put off'], seen: ['Visto', 'Seen'], retry: ['En marcha', 'Under way']}[action];
  if (action !== 'seen') notice(tr(...said), i.ref.kind === 'write' && action === 'discard' ? null : {label: tr('Deshacer', 'Undo'), run: () => undo(i.id)});
  await load(); focus(); if (['keep', 'discard'].includes(action)) { loadNight(); loadThings(true); }
}
async function undo(id = undoable.pop()) { if (!id) return; undoable = undoable.filter(x => x !== id); const r = await api('/api/comeback/settle', {ids: [id], action: 'undo'}); if (!r.ok) notice(L(r.error) || tr('Ya no se puede deshacer', 'It can no longer be undone'), null, {bad: true}); sel = id; await load(true); focus(); loadNight(); }
const focus = () => { const n = $(`.vt-l[data-id="${CSS.escape(sel || '-')}"]`, page || document); n?.focus({preventScroll: true}); n?.scrollIntoView({block: 'nearest'}); };
function later(i, at) { menu(at, [['evening', 'Esta tarde', 'This evening'], ['tomorrow', 'Mañana', 'Tomorrow'], ['week', 'La semana que viene', 'Next week']].map(([until, es, en]) => ({label: tr(es, en), icon: 'clock', run: () => settle(i, 'snooze', {until})}))); }
async function act(i, a, at) {
  if (a === 'snooze') return later(i, at); if (a === 'open') return i.things[0] ? say('open', i.things[0]) : i.url && window.open(i.url, '_blank');
  if (a === 'answer') { if (i.ref.kind === 'question') { const v = await ask(L(i.text), [{name: 'text', label: tr('Respuesta', 'Answer'), max: 600}], {ok: tr('Enviar', 'Send')}); if (v) { const r = await api('/api/night/queue', {...(i.things[0] ? {uri: i.things[0]} : {}), title: i.title, instruction: v.text, answers: i.ref.id}); if (r.ok) settle(i, 'seen'); else notice(L(r.error), null, {bad: true}); } } else location.hash = '#hub/flows'; return; }
  if (a === 'review') { const piece = i.ref.kind === 'night' && D.night?.pieces?.find(p => p.id === i.ref.id), prop = i.ref.kind === 'proposal' && (D.proposals.find(p => p.id === i.ref.id) || {app: i.ref.app, id: i.ref.id, app_name: i.app_name, uri: i.things[0]}); if (piece || prop) { await Night.review({id: i.id, night: piece || undefined, prop: prop || undefined, app: i.app, uri: i.things[0], title: i.title, type: typeOf(i), n: i.n, text: L(i.text)}); const gone = setInterval(() => { if (!document.querySelector('.mz-rev')) { clearInterval(gone); load(true); } }, 400); } else act(i, 'open'); return; }
  settle(i, a);
}
async function finish() {
  const r = await api('/api/comeback/close', {}); if (!r.ok) { notice(L(r.error), null, {bad: true}); return; }
  data = null; await load(true); leave(); if (r.waiting) notice(tr(r.waiting === 1 ? 'Una cosa sigue esperando en su sitio' : `${r.waiting} cosas siguen esperando en su sitio`, r.waiting === 1 ? 'One thing still waits in its place' : `${r.waiting} things still wait in their place`));
}
function leave() { hide(); history.replaceState(null, '', '#mesa'); dispatchEvent(new HashChangeEvent('hashchange')); }
function from(at) {
  const go = v => { since = v; sel = ''; load(true); };
  menu(at, [{label: tr('Desde la última vez', 'Since last time'), icon: 'clock', run: () => go('')}, ...[['ayer', 'Desde ayer', 'Since yesterday'], ['3d', 'Tres días', 'Three days'], ['7d', 'Una semana', 'One week'], ['14d', 'Dos semanas', 'Two weeks']].map(([v, es, en]) => ({label: tr(es, en), icon: 'clock', run: () => go(v)})),
    {label: tr('Desde otro día…', 'Since another day…'), icon: 'deadline', run: async () => { const v = await ask(tr('Desde qué día', 'Since which day'), [{name: 'day', label: tr('Día', 'Day'), value: new Date(Date.now() - 864e5 * 10).toISOString().slice(0, 10), max: 10}], {ok: tr('Ver', 'See')}); if (v) go(v.day); }}]);
}
async function click(e) {
  const b = e.target.closest('[data-b]')?.dataset.b, a = e.target.closest('[data-a]')?.dataset.a, n = e.target.closest('.vt-l'), go = e.target.closest('[data-ir]')?.dataset.ir;
  if (go) { $(`section[data-m="${CSS.escape(go)}"]`, page)?.scrollIntoView({block: 'start', behavior: reduced.matches ? 'auto' : 'smooth'}); return; }
  if (b === 'sale') leave(); else if (b === 'fin') finish(); else if (b === 'desde') from(e.target.closest('button'));
  else if (b === 'mas') { (page._more ||= new Set()).add(e.target.closest('section').dataset.m); list(); } else if (b === 'visto') { const m = e.target.closest('section').dataset.m; await api('/api/comeback/settle', {matter: m, action: 'seen', ...(since ? {since} : {})}); load(true); }
  else if (b === 'asunto') { const i = line(sel); if (i?.things.length) Matters.change(e.target, i.things); } else if (n || a) { const i = line(n ? n.dataset.id : sel); if (!i) return; if (n && sel !== i.id) { sel = i.id; $$('.vt-l[aria-current]', page).forEach(x => x.removeAttribute('aria-current')); n.setAttribute('aria-current', 'true'); detail(); } if (a) act(i, a, e.target.closest('button')); else if (phone.matches && i.things[0] && G) G.preview(i.things[0], {from: n}); }
}
document.addEventListener('keydown', e => {
  if (!page || menuOpen() || document.querySelector('.mz-rev,.mz-dlg,dialog[open]') || e.target.closest?.('input,textarea,select') || e.ctrlKey || e.metaKey || e.altKey) return;
  const l = $$('.vt-l', page), k = l.findIndex(n => n.dataset.id === sel), i = line(sel), key = e.key.length === 1 ? e.key.toLowerCase() : e.key; let hit = true;
  const go = d => { const n = l[Math.max(0, Math.min(l.length - 1, k + d))]; if (n) { sel = n.dataset.id; l.forEach(x => x.toggleAttribute('aria-current', false)); n.setAttribute('aria-current', 'true'); focus(); detail(); } };
  if (key === 'Escape') leave(); else if (key === 'j' || key === 'ArrowDown') go(1); else if (key === 'k' || key === 'ArrowUp') go(-1); else if (key === 'z') undo();
  else if (!i) hit = false; else if (key === 'a') { const a = ['keep', 'done', 'seen'].find(x => i.actions.includes(x)); if (a) act(i, a); } else if (key === 'x') { if (i.actions.includes('discard')) act(i, 'discard'); else if (i.actions.includes('seen')) act(i, 'seen'); }
  else if (key === 'p') { if (i.actions.includes('snooze')) later(i, l[k]); } else if (key === 'Enter') { if (e.target.closest('button')) hit = false; else act(i, i.actions.includes('review') ? 'review' : 'open'); } else if (key === ' ') { if (e.target.closest('button')) hit = false; else if (i.things[0] && G) G.preview(i.things[0], {from: l[k]}); } else hit = false;
  if (hit) { e.preventDefault(); e.stopImmediatePropagation(); }
}, true);

export const rows = text => { const w = tr('Ponerme al día', 'Catch up'); return !text || /desde|fuiste|vuelta|dia|pone|noved|pasad|catch|since|news|up/i.test(text.normalize('NFD').replace(/[\u0300-\u036f]/g, '')) ? [{id: 'vuelta', group: {es: 'Hacer', en: 'Do'}, title: w, detail: data?.away ? L(data.headline) : tr('Qué ha pasado desde que te fuiste', 'What happened since you left'), icon: 'recent', always: Boolean(text), keywords: 'desde que te fuiste ponme al dia novedades que ha pasado catch up since', run: () => { if (!data?.away) since = 'ayer'; location.hash = HASH; load(true); }}] : []; };
export function mount(host) {
  strip = host; strip.addEventListener('click', e => { const b = e.target.closest('[data-b]')?.dataset.b; if (b === 'abre') location.hash = HASH; if (b === 'calla') { try { localStorage.setItem('hub.back.quiet', quietKey()); } catch (_) { /* this page only */ } strip.replaceChildren(); strip._h = ''; } });
  for (const t of ['pointerdown', 'keydown']) addEventListener(t, alive, {passive: true, capture: true}); alive();
  on('comeback', () => { clearTimeout(load.t); load.t = setTimeout(() => load(), 300); }); on('night modes day', () => data && draw());
  addEventListener('hashchange', () => { if (here()) { if (data) show(); load(); } else if (page) hide(); });
  load(); setInterval(() => { if (!document.hidden) load(); }, 120000);
}
