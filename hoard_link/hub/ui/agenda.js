// The calendar page: what day it shows, what it loads, and every change with its way back.
import {$, $$, api, el, esc, icon, L, menu, notice, phone, tr} from '/ui/desk_text.js';
import {add, dayText, lasting, long, mondayOf, monthOf, monthText, plus, short} from '/ui/agenda_time.js';
import {on} from '/ui/desk_data.js';
import * as Grid from '/ui/agenda_grid.js';
import * as Panel from '/ui/agenda_panel.js';
import {compose} from '/ui/agenda_new.js';
import * as Away from '/ui/agenda_away.js';

const kept = (() => { try { return JSON.parse(localStorage.getItem('hub.agenda') || '{}'); } catch (_) { return {}; } })();
export const S = {
  view: kept.view || (phone.matches ? 'list' : 'week'), day: '', data: null, off: new Set(kept.off || []), clock: 'auto', sel: '', hh: kept.hh || 44,
  work: [], late: [], when: null, prefs: null, sphere: '', today: '', now: '', fresh: '', list: 28,
};
const keep = () => { try { localStorage.setItem('hub.agenda', JSON.stringify({view: S.view, off: [...S.off], hh: S.hh})); } catch (_) { /* this page only */ } };
let root = null, shown = false, asked = 0;
const seen = new Map();

// -- what is on the page -------------------------------------------------------------------------------------
export const span = () => {
  if (S.view === 'day') return [S.day, S.day];
  if (S.view === 'week') return phone.matches ? [S.day, add(S.day, 2)] : [mondayOf(S.day), add(mondayOf(S.day), 6)];
  if (S.view === 'month') { const a = mondayOf(monthOf(S.day)); return [a, add(a, 41)]; }
  return [S.day, add(S.day, S.list - 1)];
};
export const items = () => (S.data?.items || []).filter(i => i.sources.some(s => !S.off.has(s.app)));
export const item = id => (S.data?.items || []).find(i => i.id === id) || S.work.find(i => i.id === id) || null;
export const zoneOf = day => S.clock === 'home' ? null : (S.data?.zones || []).find(z => z.from <= day && day <= z.to) || null;
export const isOwn = i => i.id.startsWith('hub:event:');

/** Some days of the calendar: the Hub's answer or, without a connection, what the phone keeps. What waits to be sent is on both. */
async function ask(q, from, to) {
  let res = await api('/api/agenda?' + q);
  if (Away.nobody(res) || res.keptAt) { const own = await Away.answer(from, to, S.sphere, res.keptAt || 0); if (own) res = own; else if (res.keptAt) { res.now = Away.clock(); res.today = res.now.slice(0, 10); } } else if (res.ok) void Away.ahead(S.sphere);
  if (Away.nobody(res) && res.code === 'offline') res.error = tr('Sin conexión, y estos días no están guardados', 'No connection, and these days are not kept');
  return res.ok ? Away.over(res) : res;
}
export async function load({refresh = false, quiet = false} = {}) {
  if (!S.day) S.day = S.today || new Date().toLocaleDateString('sv');
  const [from, to] = span(), q = new URLSearchParams({from, to, clock: S.clock, ...(S.sphere ? {sphere: S.sphere} : {}), ...(refresh ? {refresh: 1} : {})}), key = String(q), mine = ++asked;
  if (!quiet && seen.has(key)) { S.data = seen.get(key); draw(); }
  const res = await ask(q, from, to);
  if (mine !== asked) return;
  if (!res.ok) { if (!S.data) S.data = {items: [], sources: [], zones: [], holidays: {}, modes: [], error: L(res.error) || tr('No se ha podido leer la agenda', 'The calendar could not be read')}; else notice(L(res.error) || tr('No se ha podido leer la agenda', 'The calendar could not be read'), {label: tr('Reintentar', 'Retry'), run: load}, {bad: true}); draw(); return; }
  const first = !S.today;
  S.today = res.today; S.now = res.now; S.at = Date.now(); S.data = res; seen.delete(key); seen.set(key, res); if (seen.size > 12) seen.delete(seen.keys().next().value);
  if (first && !kept.moved && S.day !== S.today && !/d=/.test(location.hash)) { S.day = S.today; load({quiet: true}); return; }
  draw();
}
export async function loadWork() {
  const t = S.today || new Date().toLocaleDateString('sv'), [a, p] = await Promise.all([ask(new URLSearchParams({from: add(t, -14), to: add(t, 30), ...(S.sphere ? {sphere: S.sphere} : {})}), add(t, -14), add(t, 30)), api('/api/agenda/plan')]);
  if (a.ok) S.work = a.items.filter(i => !i.done && i.all_day && WORK.has(i.kind) && (i.can?.length || i.minutes));
  if (p.ok) S.late = p.late || [];
  Panel.draw();
}
const WORK = new Set(['deadline', 'task', 'renewal', 'maintenance', 'followup', 'review', 'exam', 'publish', 'other']);
export const isWork = i => WORK.has(i.kind) && i.all_day;

let later = 0;
export const stale = () => { seen.clear(); clearTimeout(later); later = setTimeout(() => { if (shown && !document.hidden && !Grid.busy()) { load({quiet: true}); loadWork(); } }, 350); };

export function draw() { if (!root) return; bar(); Grid.draw(); Panel.draw(); }
export function pick(id, {open = true} = {}) { S.sel = id || ''; if (S.when && S.when.id !== S.sel) S.when = null; Grid.mark(); Panel.draw({open: open && !!id}); }
export function go(day, view) { if (day) S.day = day; if (view) S.view = view; if (view) keep(); address(); load(); }
export function step(n) {
  if (S.view === 'month') { const [y, m] = S.day.split('-').map(Number), d = new Date(Date.UTC(y, m - 1 + n, 1)); go(d.toISOString().slice(0, 10)); } else go(add(S.day, n * (S.view === 'week' ? phone.matches ? 3 : 7 : S.view === 'list' ? 7 : 1)));
}
export const toggle = app => { S.off.has(app) ? S.off.delete(app) : S.off.add(app); keep(); draw(); };
export const zoom = hh => { S.hh = Math.max(26, Math.min(110, Math.round(hh))); keep(); };

// -- the address: #hub/today?d=2026-12-24&v=week&i=… -----------------------------------------------------------
function address() { if (!shown) return; const q = new URLSearchParams({d: S.day, v: S.view}); history.replaceState(history.state, '', '#hub/today?' + q); }
function fromHash() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  if (/^\d{4}-\d\d-\d\d$/.test(q.get('d') || '')) S.day = q.get('d');
  if (['day', 'week', 'month', 'list'].includes(q.get('v'))) S.view = q.get('v');
  if (q.get('i')) S.sel = q.get('i');
  return q;
}

// -- changes ------------------------------------------------------------------------------------------------------
const DRAWN = {move: b => ({what: 'move', start: b.start, end: b.end, all_day: b.all_day}), done: () => ({what: 'done', done: true}), reopen: () => ({what: 'done', done: false}), remove: () => ({what: 'remove'}), rename: b => ({what: 'rename', title: b.title})};
/** What was done waits in the phone: say it, draw it and let it be taken back. */
export function waits(said, q) { seen.clear(); last = ''; notice(tr(`${said}, sin enviar`, `${said}, not sent yet`), {label: tr('Deshacer', 'Undo'), run: () => Away.drop(q).then(() => { seen.clear(); load({quiet: true}); loadWork(); })}); load({quiet: true}); loadWork(); }
/** Run one change, say what happened where, and offer the way back. */
export async function change(body, said, {before} = {}) {
  const res = await Away.post('/api/agenda/change', body, {title: said, mark: DRAWN[body.action] && {id: body.id, ...DRAWN[body.action](body)}});
  if (!res.ok) { before?.(); draw(); refused(res, body); return null; }
  if (res.queued) { waits(said, res.q); return res; }
  if (S.sel === body.id && res.id && res.id !== body.id) S.sel = res.id;
  done(said, res.undo); return res;
}
export function done(said, undo) { seen.clear(); last = undo || ''; notice(said, undo ? {label: tr('Deshacer', 'Undo'), run: () => back(undo)} : null); load({quiet: true}); loadWork(); }
export function refused(res, body) {
  const i = item(body?.id), free = res.code === 'fixed' && i && body.start?.length > 10;
  notice(L(res.error) || tr('No se ha podido cambiar', 'It could not be changed'), free ? {label: tr('Reservar ese rato', 'Reserve that time'), run: () => reserve(i, body.start, 60)} : null, {bad: res.code !== 'fixed'});
}
let last = '';
export async function back(token = last) {
  if (!token) return; last = '';
  const res = await Away.post('/api/agenda/undo', {undo: token}, {title: tr('Deshacer un cambio', 'Undo a change')});
  if (res.queued) return notice(tr('Se deshará al volver la conexión', 'It will be undone when the connection is back'));
  seen.clear(); notice(res.ok ? tr('Deshecho', 'Undone') : L(res.error) || tr('No se ha podido deshacer', 'It could not be undone'), null, {bad: !res.ok}); load({quiet: true}); loadWork();
}
/** Keep a stretch for a thing. */
export async function reserve(i, start, minutes, extra = {}) {
  const said = tr(`Reservado: ${short(start)}`, `Reserved: ${short(start)}`), res = await Away.post('/api/agenda/place', {id: i.id, near: i.start, title: i.title, start, minutes, clock: S.clock, ...extra},
    {title: `${i.title}, ${short(start)}`, mark: extra.pieces?.length > 1 || extra.clock === 'home' && zoneOf(start.slice(0, 10)) ? null : {what: 'new', title: i.title, kind: 'block', start, end: plus(start, minutes)}});
  if (!res.ok) { refused(res, {}); return; }
  if (res.queued) { S.when = null; waits(said, res.q); return; }
  S.when = null; done(tr(`Reservado: ${short(start)}`, `Reserved: ${short(start)}`), res.undo);
}
/** Which ones of a repetition: asked where the pointer is. */
export const scope = (i, at) => !i.rule ? Promise.resolve('one') : new Promise(ok => {
  let said = false; const say = v => () => { said = true; ok(v); };
  const m = menu(at, [{head: tr('Se repite', 'It repeats')}, {label: tr('Solo esta', 'Only this one'), run: say('one')}, {label: tr('Esta y las siguientes', 'This and the next ones'), run: say('after')}, {label: tr('Todas', 'All of them'), run: say('all')}]);
  new MutationObserver((_, o) => { if (!m.isConnected) { o.disconnect(); setTimeout(() => said || ok(null)); } }).observe(document.body, {childList: true});
});
/** Move or resize. ``to``: {start, end?, all_day}. */
export async function move(i, to, at) {
  const own = {start: i.start, end: i.end, all_day: i.all_day, wall: i.wall};
  const can = i.can || [], timed = !to.all_day;
  if (!can.includes('move') || timed && i.all_day && !can.includes('time')) {
    if (timed && i.all_day) return reserve(i, to.start, i.minutes || 60);
    return refused({code: 'fixed', error: i.fixed || {es: `${i.app_name} no deja cambiar esa fecha`, en: `${i.app_name} does not let that date be changed`}}, {id: i.id, start: to.start});
  }
  const s = await scope(i, at); if (!s) { draw(); return; }
  i.all_day = to.all_day; i.wall = {start: to.start, end: to.end || (to.all_day ? to.start : i.wall.end)}; Grid.draw();
  const where = i.app === 'hub' || i.app === 'faustus' ? '' : `${i.app_name.replace(/['’]s Hoard$| ?Hoard$/i, '')}: `;
  await change({id: i.id, action: 'move', start: to.start, ...(to.end ? {end: to.end} : {}), all_day: to.all_day, near: own.start, scope: s, clock: S.clock},
    where + (to.start === own.wall.start && to.end ? to.all_day ? tr('hasta el ', 'until ') + short(to.end) : tr('ahora dura ', 'now it lasts ') + long(lasting(to.start, to.end)) : tr('ahora, ', 'now ') + short(to.start)), {before: () => Object.assign(i, own)});
}
export async function finish(i) { await change({id: i.id, action: i.done ? 'reopen' : 'done', near: i.start}, i.done ? tr('Pendiente otra vez', 'Open again') : tr(`Hecho: ${i.title}`, `Done: ${i.title}`)); }
export async function remove(i, at) { if (i.id.startsWith('later:')) { await Away.drop(i.id.slice(6)); pick(''); seen.clear(); load({quiet: true}); return; } const s = await scope(i, at); if (!s) return; if (await change({id: i.id, action: 'remove', near: i.start, scope: s}, tr(`Quitado: ${i.title}`, `Removed: ${i.title}`))) pick(''); }
export async function rename(i, title, at) { const s = await scope(i, at); if (s) await change({id: i.id, action: 'rename', title, near: i.start, scope: s}, tr('Nombre cambiado', 'Name changed')); }
export function openIn(i) {
  const uri = i.uri || '', url = i.url || '';
  if (uri && !uri.startsWith('hoard://hub/')) window.hoardGestures?.openThing?.({uri, title: i.title}, {outside: true}); else if (/^https?:/.test(url)) open(url, '_blank', 'noopener');
}
export const opens = i => !!i.uri && !i.uri.startsWith('hoard://hub/') || /^https?:/.test(i.url || '');

// -- the bar -------------------------------------------------------------------------------------------------------
const VIEWS = [['day', 'Día', 'Day'], ['week', 'Semana', 'Week'], ['month', 'Mes', 'Month'], ['list', 'Lista', 'List']];
function bar() {
  $('.cl-t', root).textContent = phone.matches ? short(S.day).replace(/^\S+ /, '') : S.view === 'day' ? dayText(S.day) : monthText(...(S.view === 'month' ? [S.day, S.day] : span()));
  $$('.cl-v button', root).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === S.view))); $('.cl-vm', root).value = S.view;
  const z = (S.data?.zones || [])[0], c = $('.cl-reloj', root); c.hidden = !z && S.clock === 'auto';
  c.setAttribute('aria-pressed', String(S.clock === 'home')); c.textContent = tr('Hora de casa', 'Home time');
}
export function more(b) { menu(b, [{label: tr('Calendarios de fuera', 'Calendars from outside'), icon: 'link', run: () => share('outside')}, {label: tr('Llevar al móvil', 'Take to the phone'), icon: 'deadline', run: () => share('feeds')}, {label: tr('Horas y zona', 'Hours and zone'), icon: 'clock', run: () => share('hours')}, '-', ...(phone.matches && ((S.data?.zones || []).length || S.clock === 'home') ? [{label: S.clock === 'home' ? tr('Hora del viaje', 'Time of the trip') : tr('Hora de casa', 'Home time'), icon: 'place', run: () => { S.clock = S.clock === 'home' ? 'auto' : 'home'; load(); }}] : []), {label: tr('Volver a leer las apps', 'Read the apps again'), icon: 'redo', run: () => load({refresh: true})}, ...(phone.matches ? ['-', {head: tr('Se ven', 'Shown')}, ...(S.data?.sources || []).filter(s => s.items || S.off.has(s.id)).map(s => ({label: s.name.replace(/['’]s Hoard$| ?Hoard$/i, ''), icon: S.off.has(s.id) ? 'x' : 'check', run: () => toggle(s.id)}))] : [])]); }
export const share = tab => import('/ui/agenda_share.js').then(m => m.open(tab));

export function mount(host) {
  root = host;
  host.innerHTML = `<aside class="col-izq h-panel" aria-label="${tr('Mes y calendarios', 'Month and calendars')}"><div class="rueda"></div></aside>
  <section class="mz-cen"><div class="cl-cu" tabindex="-1"></div><div class="mz-herr h-barra">
    <span class="cl-nav"><button type="button" class="h-btn h-btn-0 h-btn-i" data-a="prev" aria-label="${tr('Antes', 'Before')}">${icon('left')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" data-a="next" aria-label="${tr('Después', 'After')}">${icon('right')}</button></span>
    <button type="button" class="h-btn h-btn-s" data-a="today">${tr('Hoy', 'Today')}</button><b class="cl-t corta"></b>
    <button type="button" class="h-btn h-btn-0 h-btn-s cl-reloj no-m" data-a="clock" hidden></button>
    <div class="h-seg cl-v no-m" role="group" aria-label="${tr('Vista', 'View')}">${VIEWS.map(([v, a, b]) => `<button type="button" data-v="${v}">${tr(a, b)}</button>`).join('')}</div>
    <select class="h-sel cl-vm solo-m" aria-label="${tr('Vista', 'View')}">${VIEWS.map(([v, a, b]) => `<option value="${v}">${v === 'week' ? tr('3 días', '3 days') : tr(a, b)}</option>`).join('')}</select>
    <button type="button" class="h-btn h-btn-1 h-btn-s cl-mas" data-a="new" title="N">${icon('plus')}<span class="no-m">${tr('Nueva', 'New')}</span></button>
    <button type="button" class="h-btn h-btn-0 h-btn-i" data-a="more" aria-label="${tr('Más', 'More')}">${icon('more')}</button></div></section>
  <aside class="col-der h-panel insp" aria-label="${tr('Lo que queda y lo elegido', 'What is left and what is chosen')}"><div class="asa solo-m"><div></div><button type="button" class="h-btn h-btn-0 h-btn-i" data-a="close" aria-label="${tr('Cerrar', 'Close')}">${icon('x')}</button></div><div class="rueda"></div></aside>`;
  Grid.mount($('.cl-cu', host)); Panel.mount($('.col-izq .rueda', host), $('.col-der', host));
  $('.cl-vm', host).onchange = e => go('', e.target.value);
  host.addEventListener('click', e => {
    const v = e.target.closest('.cl-v [data-v]'); if (v) return go('', v.dataset.v);
    const b = e.target.closest('[data-a]'), a = b?.dataset.a; if (!a) return;
    if (a === 'prev') step(-1); else if (a === 'next') step(1); else if (a === 'today') go(S.today || ''); else if (a === 'new') compose({at: b}); else if (a === 'more') more(b); else if (a === 'close') pick(''); else if (a === 'clock') { S.clock = S.clock === 'home' ? 'auto' : 'home'; load(); }
  });
  addEventListener('keydown', keys); addEventListener('hashchange', () => { if (shown) { const q = fromHash(); if (q.has('d') || q.has('i')) load(); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && shown) { load({quiet: true}); loadWork(); } });
  phone.addEventListener('change', () => load());
  setInterval(() => { if (shown && !document.hidden) Grid.tick(); }, 30000); setInterval(() => { if (shown && !document.hidden && !Grid.busy()) load({quiet: true}); }, 300000);
  const sphere = () => { const s = document.documentElement.dataset.sphere || ''; if (s !== S.sphere) { S.sphere = s; if (shown) { load(); loadWork(); } } };
  new MutationObserver(sphere).observe(document.documentElement, {attributes: true, attributeFilter: ['data-sphere']}); sphere();
  api('/api/agenda/settings').then(r => { if (r.ok) { S.prefs = r; if (shown) Grid.draw(); } });
  addEventListener('hoard-offline', ({detail}) => { if (['sent', 'failed', 'dropped', 'online'].includes(detail.what)) void Away.tidy().then(() => { stale(); if (detail.what !== 'dropped') void Away.ahead(S.sphere, true); }); });
  navigator.serviceWorker?.addEventListener('controllerchange', () => void Away.ahead(S.sphere)); setTimeout(() => void Away.tidy().then(() => Away.ahead(S.sphere)), 4000);
  on('agenda', stale); on('things', () => { if (Date.now() - S.at > 60000) stale(); });
  window.hubAgenda = {stale, context: () => { const i = item(S.sel); return {active_objects: i ? [{kind: 'calendar_item', object_id: i.id, title: i.title, uri: i.uri || ''}] : [], view: {section: 'today', day: S.day, view: S.view}, pending_forms: window.hubAgenda.forms?.() || []}; }};
}
/** The minute it is now on the page's clock. */
export const nowWall = () => S.now ? plus(S.now, Math.floor((Date.now() - S.at) / 60000)) : '';
export function show(yes) {
  const was = shown; shown = yes; root.hidden = !yes; if (!yes || was) return;
  const q = fromHash(); load().then(() => { if (q.get('i')) Panel.draw({open: true}); if (q.has('new')) compose({at: $('.cl-mas', root), text: q.get('new')}); }); loadWork();
}
function keys(e) {
  if (!shown || e.defaultPrevented || $('.mz-dlg') || e.ctrlKey && e.key.toLowerCase() !== 'z' || e.metaKey || e.altKey) return;
  if (e.target.closest?.('input,textarea,select,[contenteditable=true],.h-dialogo,.mz-menu,.cl-nueva')) return;
  const k = e.key.toLowerCase(), i = item(S.sel); let used = true;
  if (k === 'z' && e.ctrlKey) back(); else if (k === 't') go(S.today); else if (k === 'd') go('', 'day'); else if (k === 's' || k === 'w') go('', 'week'); else if (k === 'm') go('', 'month'); else if (k === 'l') go('', 'list');
  else if (k === 'n') compose({at: $('.cl-mas', root)}); else if (k === 'arrowleft') step(-1); else if (k === 'arrowright') step(1);
  else if (k === 'escape' && S.sel) pick(''); else if (k === 'enter' && i && opens(i)) openIn(i); else if ((k === 'delete' || k === 'backspace') && i?.can?.includes('remove')) remove(i, Grid.at(i.id)); else if (k === 'x' && i?.can?.includes('done')) finish(i); else used = false;
  if (used) e.preventDefault();
}
