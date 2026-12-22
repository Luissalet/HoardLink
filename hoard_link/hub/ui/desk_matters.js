// Living matters: what one is in the middle of, worked out by the Hub (/api/matters). A group in the left column, a filter of
// the Desk like a project, and the menu that corrects them. Nobody has to declare one; what is changed by hand stays.
import {$, api, appName, ask, el, esc, icon, L, menu, norm, notice, tr} from '/ui/desk_text.js';
import {D, loadMatters, newProject, say, thing, V} from '/ui/desk_data.js';

let filter = () => {};
const by = id => D.matters.find(m => m.id === id);
async function edit(body, text) {
  const r = await api('/api/matters/edit', body);
  if (!r.ok) { notice(L(r.error) || tr('No se ha podido guardar', 'It could not be saved'), null, {bad: true}); return null; }
  await loadMatters(); if (text) notice(text, r.undo ? {label: tr('Deshacer', 'Undo'), run: async () => { await api('/api/matters/undo', {undo: r.undo}); loadMatters(); }} : null);
  return r;
}
export const nameOf = id => by(id)?.name || '';

export function column() {
  const on = V.matter; if (!D.matters.length && !D.closedMatters?.length) return '';
  const row = m => {
    const near = m.due && m.due.at * 1000 - Date.now() < 2 * 864e5, tail = near ? `<span class="h-ins ${m.due.at * 1000 < Date.now() + 864e5 ? 'h-ins-x' : ''}" title="${esc(m.due.title)}">${esc(L(m.due.when))}</span>` : `<small ${m.waiting ? `class="ma-on" title="${esc(tr(`${m.waiting} por decidir`, `${m.waiting} to decide`))}"` : ''}>${m.waiting || m.things}</small>`;
    return `<button type="button" class="h-fila" data-ma="${esc(m.id)}" data-hoard-own-drop="1" aria-pressed="${on === m.id}" title="${esc(m.name + '. ' + m.apps.map(a => `${appName(a.app_name)}: ${a.things}`).join(', '))}"><span class="h-crece">${esc(m.name)}</span>${tail}</button>`;
  };
  return `<div class="lado-g"><h3>${tr('Asuntos', 'Matters')}<button type="button" data-mam="1" aria-label="${tr('Corregir asuntos', 'Correct matters')}" title="${tr('Corregir asuntos', 'Correct matters')}">${icon('more')}</button></h3>${D.matters.map(row).join('')}</div>`;
}
/** A click in the column. True when it was ours. */
export function click(b) {
  if (b.dataset.ma) { filter({matter: V.matter === b.dataset.ma ? null : b.dataset.ma, project: null, pile: null}); return true; }
  if (b.dataset.mam) { all(b); return true; }
  return false;
}
function all(at) {
  menu(at, [...D.matters.map(m => ({label: m.name, icon: 'folder', detail: tr('Corregir', 'Correct'), run: () => one(at, m.id)})),
    ...(V.sel.size ? ['-', {label: tr(`Asunto nuevo con lo elegido (${V.sel.size})`, `New matter with what is chosen (${V.sel.size})`), icon: 'plus', run: create}] : []),
    ...(D.closedMatters?.length ? [{head: tr('Cerrados', 'Closed')}, ...D.closedMatters.slice(0, 8).map(m => ({label: m.name, icon: 'undo', detail: tr('Reabrir', 'Reopen'), run: () => edit({id: m.id, close: false}, tr(`«${m.name}» vuelve a estar abierto`, `“${m.name}” is open again`))}))] : [])], {width: 270});
}
async function create() {
  const uris = [...V.sel], v = await ask(tr('Asunto nuevo', 'New matter'), [{name: 'name', label: tr('Nombre', 'Name'), max: 80}], {ok: tr('Crear', 'Create')});
  if (v) { const r = await edit({name: v.name, add: uris}, tr(`Asunto «${v.name}» creado`, `Matter “${v.name}” created`)); if (r) filter({matter: r.id, project: null}); }
}
export function one(at, id) {
  const m = by(id); if (!m) return;
  menu(at, [
    {label: tr('Cambiar nombre', 'Rename'), icon: 'pencil', run: async () => { const v = await ask(tr('Nombre del asunto', 'Name of the matter'), [{name: 'name', label: tr('Nombre', 'Name'), value: m.name, max: 80}]); if (v && v.name.trim() !== m.name) edit({id, name: v.name.trim()}, tr('Nombre cambiado', 'Renamed')); }},
    ...(D.matters.length > 1 ? [{label: tr('Juntar con…', 'Join with…'), icon: 'move', run: () => menu(at, D.matters.filter(x => x.id !== id).map(x => ({label: x.name, icon: 'folder', run: () => edit({id, merge: x.id}, tr(`«${x.name}» está ahora en «${m.name}»`, `“${x.name}” is now in “${m.name}”`))})))}] : []),
    ...(V.sel.size ? [{label: tr(`Añadir lo elegido (${V.sel.size})`, `Add what is chosen (${V.sel.size})`), icon: 'plus', run: () => edit({id, add: [...V.sel]}, tr(`Añadido a «${m.name}»`, `Added to “${m.name}”`))}] : []),
    ...(m.project || !m.uris?.length ? [] : [{label: tr('Hacerlo proyecto', 'Make it a project'), detail: tr('con sus cosas', 'with its things'), icon: 'folder', run: async () => { await newProject(m.name, m.uris); loadMatters(); }}]),
    {label: m.pinned ? tr('Dejar de fijar', 'Unpin') : tr('Fijar arriba', 'Pin on top'), icon: 'shelves', run: () => edit({id, pin: !m.pinned})},
    '-', {label: tr('Cerrar el asunto', 'Close the matter'), detail: tr('las cosas se quedan', 'things stay'), icon: 'check', run: () => { if (V.matter === id) filter({matter: null}); edit({id, close: true}, tr(`«${m.name}» cerrado`, `“${m.name}” closed`)); }},
  ]);
}
/** Put things in another matter, or in none: from the menu of a thing. */
export function change(at, uris) {
  const now = D.matters.find(m => uris.every(u => m.uris.includes(u)));
  menu(at, [{head: tr('Asunto', 'Matter')}, ...D.matters.filter(m => m !== now).map(m => ({label: m.name, icon: 'folder', run: () => edit({id: m.id, add: uris}, tr(`Ahora en «${m.name}»`, `Now in “${m.name}”`))})),
    ...(now ? [{label: tr(`Quitar de «${now.name}»`, `Take out of “${now.name}”`), icon: 'x', run: () => edit({id: now.id, remove: uris}, tr(`Fuera de «${now.name}»`, `Out of “${now.name}”`))}] : []),
    '-', {label: tr('Asunto nuevo', 'New matter'), icon: 'plus', run: async () => { const v = await ask(tr('Asunto nuevo', 'New matter'), [{name: 'name', label: tr('Nombre', 'Name'), value: thing(uris[0])?.title || '', max: 80}], {ok: tr('Crear', 'Create')}); if (v) edit({name: v.name, add: uris}, tr(`Asunto «${v.name}» creado`, `Matter “${v.name}” created`)); }}]);
}
export function mount(column_, apply) {
  filter = apply;
  column_.addEventListener('contextmenu', e => { const b = e.target.closest('[data-ma]'); if (b) { e.preventDefault(); one({x: e.clientX, y: e.clientY}, b.dataset.ma); } });
  const ours = e => e.dataTransfer && [...e.dataTransfer.types].includes('application/x-hoard-thing'), row = e => ours(e) && e.target.closest?.('[data-ma]'); let lit = null;
  const light = n => { if (lit !== n) { lit?.classList.remove('cae'); n?.classList.add('cae'); lit = n; } };
  column_.addEventListener('dragover', e => { const b = row(e); light(b || null); if (b) { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'link'; } });
  column_.addEventListener('dragleave', e => { if (!column_.contains(e.relatedTarget)) light(null); });
  column_.addEventListener('drop', e => { const b = row(e); light(null); if (!b) return; e.preventDefault(); e.stopPropagation(); let l = []; try { l = JSON.parse(e.dataTransfer.getData('application/x-hoard-thing')).map(x => x.uri).filter(Boolean); } catch (_) { /* not ours */ } if (l.length) edit({id: b.dataset.ma, add: l}, tr(`Añadido a «${nameOf(b.dataset.ma)}»`, `Added to “${nameOf(b.dataset.ma)}”`)); });
}
/** Rows of Ctrl K: each matter, and going back to where one was. */
export const rows = text => D.matters.filter(m => !text || norm(m.name).includes(norm(text)) || norm('asunto matter ' + m.name).includes(norm(text))).map(m => ({id: 'ma:' + m.id, group: {es: 'Asuntos', en: 'Matters'}, title: m.name, icon: 'folder', after: String(m.things), keywords: 'asunto matter en que ando', run: () => { location.hash = '#mesa'; filter({matter: m.id, project: null, pile: null}); }}));
