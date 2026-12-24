// The agenda without a connection: the coming weeks are read ahead on the phone, and what is changed meanwhile is drawn until the Hub
// has it (docs/commons/offline.md). The worker of the page keeps what is sent; here is only how it looks until then.
import '/api/family/offline.js';
import {api, tr} from '/ui/page_parts.js';
import {dayOf, lastDay, lasting, later as after, plus, short} from '/ui/agenda_days.js';

const off = window.hoardOffline, PAST = 7, AHEAD = 62, EVERY = 600000;
const key = sphere => 'agenda:ahead' + (sphere ? ':' + sphere : '');
export const away = answer => !answer?.ok && !off.online;

let read = 0, marks = [];
try { marks = JSON.parse(localStorage.getItem('hub.agenda.later') || '[]'); } catch (_) { /* nothing kept */ }
const keep = () => { try { localStorage.setItem('hub.agenda.later', JSON.stringify(marks)); } catch (_) { /* this page only */ } };

/** Reads the coming weeks, so that any day of them can be seen later. Only where the page has its worker: a phone. */
export async function ahead(sphere = '', now = false) {
  if (!navigator.serviceWorker?.controller || !off.online || !now && Date.now() - read < EVERY) return;
  read = Date.now();
  const day = dayOf(new Date()), asked = new URLSearchParams({from: plus(day, -PAST), to: plus(day, AHEAD), ...(sphere ? {sphere} : {})});
  await off.read(key(sphere), async () => { const answer = await api('/api/agenda?' + asked); if (!answer?.ok || !off.online) throw new Error('away'); return answer; }).catch(() => { read = 0; });
}
/** Those days as they were kept, or null. */
export async function kept(from, to, sphere = '') {
  const row = await off.last(key(sphere)).catch(() => null), data = row?.data;
  if (!data) return null;
  if (from > data.to) return {ok: false, error: tr(`Sin conexión. Guardado hasta el ${short(data.to)}.`, `No connection. Kept until ${short(data.to)}.`)};
  return {...data, from, to, today: dayOf(new Date()), until: data.to, items: data.items.filter(item => item.wall.start.slice(0, 10) <= to && lastDay(item) >= from).map(item => ({...item, wall: {...item.wall}}))};
}

/** What was asked for and waits in the phone (`answer.queued`): `mark` says how it is drawn meanwhile. */
export function waits(answer, mark) { if (answer?.queued && answer.id && mark) { marks.push({q: answer.id, ...mark}); keep(); } }
/** Forgets what has already left, was refused or was taken back. */
export async function tidy() {
  if (!marks.length) return;
  const here = new Set((await off.waiting().catch(() => [])).filter(row => !row.error).map(row => row.id)), n = marks.length;
  marks = marks.filter(mark => here.has(mark.q));
  if (n !== marks.length) keep();
}
export const drop = async q => { await off.drop(q); await tidy(); };
/** The days with what is still to be sent. */
export function over(answer) {
  if (!marks.length || !answer?.items) return answer;
  let items = answer.items;
  for (const mark of marks) {
    const item = items.find(one => mark.id && one.id === mark.id);
    if (mark.what === 'new') items = [...items, {id: 'later:' + mark.q, app: 'hub', app_name: tr('Calendario', 'Calendar'), title: mark.title, start: mark.start, all_day: Boolean(mark.all_day), kind: mark.kind || 'appointment', uri: '', can: ['remove'], waits: true,
      wall: {start: mark.start, end: mark.end || (mark.all_day ? mark.start : '')}, sources: [{app: 'hub', id: 'later:' + mark.q, app_name: tr('Calendario', 'Calendar')}]}];
    else if (!item) continue;
    else if (mark.what === 'remove') items = items.filter(one => one !== item);
    else if (mark.what === 'done') Object.assign(item, {done: mark.done, waits: true});
    else if (mark.what === 'rename') Object.assign(item, {title: mark.title, waits: true});
    else if (mark.what === 'move') Object.assign(item, {all_day: Boolean(mark.all_day), waits: true, clash: null, wall: {start: mark.start, end: mark.end || (mark.all_day ? mark.start : item.wall.end && !item.all_day ? after(mark.start, lasting(item.wall.start, item.wall.end)) : '')}});
  }
  return {...answer, items: items.filter(item => !item.waits || item.wall.start.slice(0, 10) <= answer.to && lastDay(item) >= answer.from)};
}
/** `again()` when something kept left, was refused or was taken back, and when the connection is back. */
export function listen(again) { const heard = ({detail}) => { if (['sent', 'failed', 'dropped', 'online'].includes(detail.what)) void tidy().then(again); }; addEventListener('hoard-offline', heard); return () => removeEventListener('hoard-offline', heard); }
