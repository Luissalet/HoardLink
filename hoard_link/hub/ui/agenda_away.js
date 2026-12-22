// The calendar where there is no connection: some weeks kept ahead in the phone, and what is changed meanwhile, drawn until the Hub has it.
import '/api/family/offline.js';
import {api, tr} from '/ui/desk_text.js';
import {add, short} from '/ui/agenda_time.js';

const off = window.hoardOffline, PAST = 7, AHEAD = 62, EVERY = 600000;
const key = sphere => 'agenda:ahead' + (sphere ? ':' + sphere : '');
const installed = () => !!navigator.serviceWorker?.controller;
const last = i => { const e = i.wall.end || i.wall.start; return !i.all_day && e.slice(11) === '00:00' && e > i.wall.start ? add(e.slice(0, 10), -1) : e.slice(0, 10); };
/** The clock of the phone, which on a trip is the one of the place. */
export const clock = () => new Date().toLocaleString('sv').replace(' ', 'T').slice(0, 16);
export const nobody = r => !r.ok && (r.code === 'offline' || [0, 502, 503, 504].includes(r.http || 0) && r.code !== 'unavailable');

let read = 0, later = [];
try { later = JSON.parse(localStorage.getItem('hub.agenda.later') || '[]'); } catch (_) { /* nothing kept */ }
const keep = () => { try { localStorage.setItem('hub.agenda.later', JSON.stringify(later)); } catch (_) { /* this page only */ } };

/** What is kept is no longer how things are: the next answer of the Hub brings it again. */
export const old = () => { read = 0; };
/** Keep the coming weeks, so that any day of them can be seen later. */
export async function ahead(sphere = '', now = false) {
  if (!installed() || !now && Date.now() - read < EVERY) return;
  read = Date.now(); const day = clock().slice(0, 10), q = new URLSearchParams({from: add(day, -PAST), to: add(day, AHEAD), clock: 'auto', ...(sphere ? {sphere} : {})});
  await off.read(key(sphere), async () => { const r = await api('/api/agenda?' + q); if (!r.ok || r.keptAt) throw new Error('away'); return r; }).catch(() => { read = 0; });
}
/** These days as they were kept; null when nothing newer than ``than`` is here. */
export async function answer(from, to, sphere = '', than = 0) {
  const row = await off.last(key(sphere)).catch(() => null), d = row?.data; if (!d || row.at < than) return null;
  const now = clock(), out = {...d, from, to, now, today: now.slice(0, 10), kept: row.at, until: d.to, zones: (d.zones || []).filter(z => z.from <= to && z.to >= from),
    items: d.items.filter(i => i.wall.start.slice(0, 10) <= to && last(i) >= from).map(i => ({...i, wall: {...i.wall}}))};
  if (from > d.to) out.error = tr(`Sin conexión. Guardado hasta el ${short(d.to)}`, `No connection. Kept until ${short(d.to)}`);
  return out;
}

// -- what waits for the connection ------------------------------------------------------------------------------------
/** Ask for a change. Without a connection it waits in the phone, and ``mark`` says how it is drawn meanwhile. */
export async function post(path, body, {title = '', mark = null} = {}) {
  if (!installed()) return api(path, body);
  const r = await off.send(path, {body, title});
  if (r.queued) { if (mark) { later.push({q: r.id, ...mark}); keep(); } return {ok: true, queued: true, q: r.id}; }
  return {...(r.data && typeof r.data === 'object' ? r.data : {}), ok: r.ok, http: r.status};
}
export async function drop(q) { await off.drop(q); later = later.filter(l => l.q !== q); keep(); }
/** Forget what has already left, or was refused. */
export async function tidy() {
  if (!later.length) return; const ids = new Set((await off.waiting().catch(() => [])).filter(r => !r.error).map(r => r.id)), n = later.length;
  later = later.filter(l => ids.has(l.q)); if (n !== later.length) keep();
}
/** The days with what is still to be sent. */
export function over(data) {
  if (!later.length || !data?.items) return data; let l = data.items;
  for (const c of later) {
    const i = c.id && l.find(x => x.id === c.id);
    if (c.what === 'new') l = [...l, {id: 'later:' + c.q, app: 'hub', app_name: tr('Calendario', 'Calendar'), title: c.title, start: c.start, end: c.end || '', all_day: !!c.all_day, kind: c.kind || 'appointment', priority: 'normal', uri: '', url: '',
      wall: {start: c.start, end: c.end || (c.all_day ? c.start : '')}, can: ['remove'], sources: [{app: 'hub', id: 'later:' + c.q, app_name: ''}], waits: true}];
    else if (!i) continue;
    else if (c.what === 'remove') l = l.filter(x => x !== i);
    else if (c.what === 'done') Object.assign(i, {done: c.done, waits: true});
    else if (c.what === 'rename') Object.assign(i, {title: c.title, waits: true});
    else if (c.what === 'move') Object.assign(i, {all_day: !!c.all_day, waits: true, clash: null, wall: {start: c.start, end: c.end || (c.all_day ? c.start : i.wall.end && plusSame(i, c.start))}});
  }
  data.items = l.filter(i => !i.waits || i.wall.start.slice(0, 10) <= data.to && last(i) >= data.from); return data;
}
const plusSame = (i, start) => { const ms = Date.parse(i.wall.end + 'Z') - Date.parse(i.wall.start + 'Z'); return ms > 0 ? new Date(Date.parse(start + 'Z') + ms).toISOString().slice(0, 16) : ''; };
