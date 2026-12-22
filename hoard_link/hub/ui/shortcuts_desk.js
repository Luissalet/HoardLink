// The shortcuts that are a button on the Desk: a group in its left column, and a menu on the phone.
import {api, esc, icon, L, menu, notice, tr} from '/ui/desk_text.js';

const KEPT = 'hub.desk.shortcuts';
let list = (() => { try { return JSON.parse(localStorage.getItem(KEPT)) || []; } catch (_) { return []; } })(), tell = () => {};
export const some = () => list.length > 0;
export async function load() { const r = await api('/api/shortcuts/buttons?place=home'); if (r.ok && JSON.stringify(r.buttons) !== JSON.stringify(list)) { list = r.buttons || []; try { localStorage.setItem(KEPT, JSON.stringify(list)); } catch (_) { /* this page only */ } tell(); } }
export function start(changed) { tell = changed; load(); setInterval(() => { if (!document.hidden) load(); }, 60000); addEventListener('hashchange', () => { if (/^#mesa|^$/.test(location.hash)) load(); }); }
const mark = b => b.icon === 'play' ? 'bolt' : b.icon;
export const group = () => list.length ? `<div class="lado-g"><h3>${tr('Atajos', 'Shortcuts')}</h3>${list.map(b => `<button type="button" class="h-fila" data-at="${esc(b.id)}" title="${esc(L(b.does))}">${icon(mark(b))}<span class="h-crece">${esc(L(b.name))}</span></button>`).join('')}</div>` : '';
export const open = (at, chosen, gestures) => menu(at, list.map(b => ({label: L(b.name), icon: mark(b), run: () => run(b.id, at, chosen, gestures)})));
/** With what is selected when it takes that; if it needs a thing and there is none, the last ones are offered. */
export async function run(id, at, chosen, gestures) {
  const b = list.find(x => x.id === id); if (!b) return;
  const fits = b.takes ? chosen.filter(t => (!b.takes.app || t.app === b.takes.app) && (!b.takes.kind || t.kind === b.takes.kind) && (!b.takes.type || String(t.type).split('/')[0] === b.takes.type.split('/')[0])) : [];
  if (!b.takes || fits.length) return gestures?.shortcut(b.id, fits.map(t => t.uri), b.name);
  const r = await api('/api/shortcuts/run', {id}); if (!r.ok) return notice(r.error || tr('No se pudo', 'It could not be done'), null, {bad: true});
  if (!r.needs) return;
  const rows = (r.recent || []).filter(x => x.held?.uri).map(x => ({label: x.held.title, icon: String(x.held.type || 'data').split('/')[0], run: () => gestures?.shortcut(b.id, [x.held.uri], b.name)}));
  menu(at, rows.length ? [{head: tr('Con qué', 'With what')}, ...rows] : [{label: tr('No hay nada con lo que hacerlo', 'There is nothing to do it with'), disabled: true}], {width: 280});
}
