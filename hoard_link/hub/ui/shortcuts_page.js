// The list of shortcuts, what waits, and where a new one begins. One of them open: shortcuts_edit.js.
import {ask as fields, ms, norm, notice, tr, when} from '/ui/desk_text.js';
import {appMark, base, button, get, h, ic, iconBtn, mini, pick, post, said, T} from '/ui/shortcuts_parts.js';
import * as Edit from '/ui/shortcuts_edit.js';

const S = {box: null, data: null, version: 0, gallery: null, filter: '', open: null, at: ''};
export const query = () => new URLSearchParams(location.hash.split('?')[1] || '');
export const go = q => { const next = '#hub/shortcuts' + (q ? '?' + q : ''); if (location.hash !== next) location.hash = next; else show(S.box); };
export const names = {app: id => S.names?.[id] || String(id || '').replace(/^./, c => c.toUpperCase())};
export const named = apps => { S.names = Object.fromEntries((apps || []).map(a => [a.id, a.name])); };
export const KIND = {thing: 'shelves', event: 'bell', time: 'clock', button: 'bolt'};
export const STATES = {queued: ['En cola', 'Queued'], running: ['En marcha', 'Under way'], waiting: ['Te espera', 'Waits for you'], input: ['Falta un dato', 'A detail is missing'], confirm: ['No se sabe si se hizo', 'Nobody knows whether it was done'], done: ['Hecho', 'Done'], skipped: ['Hecho', 'Done'], failed: ['Ha fallado', 'Failed'], discarded: ['Descartado', 'Discarded'], empty: ['Sin nada nuevo', 'Nothing new']};
export const stateName = s => tr(...(STATES[s] || STATES.done));

export async function show(box) {
  S.box = box; const q = query(), key = q.toString();
  head(); const again = S.at === key && box.childElementCount; S.at = key;
  if (q.has('id') || q.has('doc') || q.has('run')) { if (!again) { box.replaceChildren(loading()); await Edit.open(box, q); } return; }
  Edit.close();
  if (q.has('new')) return fresh(box);
  if (!S.data) box.replaceChildren(loading());
  await load(true);
}
const loading = () => h('p.at-nada', null, h('span.h-carga', null, tr('Cargando', 'Loading')));
export async function tick() {
  if (Edit.isOpen()) return Edit.tick();
  if (S.at === '' && !document.hidden) await load();
}
async function load(force = false) {
  const r = await get(!force && S.data ? `?version=${S.version}` : '');
  if (r.same) return;
  if (!r.ok) { if (!S.data) S.box.replaceChildren(h('p.at-nada', null, said(r)), button(tr('Reintentar', 'Retry'), () => load(true))); return; }
  S.data = r; S.version = r.version; S.names ||= Object.fromEntries(((await get('/catalogue')).apps || []).map(a => [a.id, a.name]));
  if (S.at === '') list();
}
// The page's own actions sit next to its title.
function head() {
  const slot = document.querySelector('#hub-page-actions'); if (!slot) return;
  const plain = !query().toString();
  slot.replaceChildren(...(plain ? [filter('at-filtra', () => list()),
    button(tr('Nuevo atajo', 'New shortcut'), () => go('new'), '.h-btn-1')] : []));
}

const filter = (cls, then) => h('input.h-campo.' + cls, {type: 'search', placeholder: tr('Filtrar', 'Filter'), 'aria-label': tr('Filtrar', 'Filter'), value: S.filter, oninput: e => { S.filter = e.target.value; then(); }});

// -- the list ---------------------------------------------------------------------------------------------------------------
const ORDER = {phone: ['en el móvil', 'on the phone'], palette: ['en Ctrl K', 'in Ctrl K'], home: ['en la Mesa', 'on the Desk']};
function list() {
  const d = S.data, terms = norm(S.filter).split(/\s+/).filter(Boolean);
  const fits = (...texts) => { const hay = norm(texts.map(T).join(' ')); return terms.every(t => hay.includes(t)); };
  const mine = d.shortcuts.filter(s => fits(s.name, s.says)), top = S.box.scrollTop;
  const on = mine.filter(s => s.on), off = mine.filter(s => !s.on), rows = d.procedures.filter(p => fits(p.name, p.intent));
  const out = [];
  if (d.waiting.length && !terms.length) out.push(group(tr('Te esperan', 'Waiting for you'), waiting(d.waiting)));
  if (d.going.length && !terms.length) out.push(group(tr('En marcha', 'Under way'), d.going.slice(0, 6).map(going)));
  if (on.length) out.push(group(tr('Encendidos', 'On'), on.map(row), on.length));
  if (off.length) out.push(group(tr('Apagados', 'Off'), off.map(row), off.length));
  if (rows.length) out.push(group(tr('Procedimientos de Faustus', 'Procedures of Faustus'), rows.map(procedure), rows.length));
  const foot = terms.length ? null : h('p.at-pie', null, tr('También una a una, con su evento y sus acciones: ', 'Also one by one, with their event and their actions: '), h('a', {href: '#hub/rules'}, tr('reglas', 'rules')), ', ', h('a', {href: '#hub/jobs'}, tr('programaciones', 'schedules')));
  if (!out.length) out.push(terms.length ? h('p.at-nada', null, tr('Ninguno con esas palabras', 'None with those words')) : h('div.h-vacio', null, h('b', null, tr('Todavía no hay atajos', 'No shortcuts yet')), button(tr('Ver los que vienen hechos', 'See the ready ones'), () => go('new'), '.h-btn-1')));
  const held = S.box.querySelector('.at-lista > .at-todos'), all = h('div.at-todos', null, out, foot);
  if (held) held.replaceWith(all); else S.box.replaceChildren(h('div.at-lista', null, sentence(), h('div.at-filtra-m', null, filter('at-filtro', () => list())), all)); S.box.scrollTop = top;
}
const group = (title, rows, n) => h('section.at-g', null, h('h3', null, title, n ? h('small', null, String(n)) : null), rows);

/** Writing what one wants, which opens the shortcut already put together. */
export function sentence(value = '') {
  const input = h('input.h-campo', {type: 'text', value, maxlength: 600, 'aria-label': tr('Di qué quieres que pase', 'Say what you want to happen'), placeholder: tr('Cuando grabe una reunión, transcríbela y avísame', 'When I record a meeting, transcribe it and tell me')});
  const go = button(tr('Montar', 'Build'), null), form = h('form.at-frase', {onsubmit: async e => {
    e.preventDefault(); const text = input.value.trim(); if (!text) return input.focus();
    go.disabled = true; go.replaceChildren(h('span.h-carga', null, tr('Montando', 'Building')));
    const r = await post('/write', {text}); go.disabled = false; go.textContent = tr('Montar', 'Build');
    if (!r.ok) return notice(said(r), null, {bad: true});
    begin(r.doc, {missing: r.missing});
  }}, ic('bolt'), input, go);
  return form;
}
/** Opens a document that is not kept yet. */
export function begin(doc, more = {}) { Edit.draft(doc, more); go('doc=' + Date.now().toString(36)); }

function row(s) {
  const last = s.last, rest = s.resting, wrong = s.problems[0];
  const past = rest ? h('span.mal', null, tr('Descansa hasta las ', 'Rests until ') + when(rest.until)) : last ? (last.ok === false ? h('span.mal', {title: last.error || ''}, tr('Ha fallado, ', 'Failed, ') + when(last.ts)) : h('span', null, when(last.ts))) : null;
  const next = s.on && s.next ? h('span', null, tr('Toca ', 'Next ') + soon(s.next)) : null;
  return h('div.at-f' + (s.on ? '' : '.off'), null,
    h('input.h-int', {type: 'checkbox', role: 'switch', checked: s.on, 'aria-label': (s.on ? tr('Apagar ', 'Switch off ') : tr('Encender ', 'Switch on ')) + T(s.name), onchange: async e => { const r = await post('/switch', {id: s.id, on: e.target.checked}); if (!r.ok) { e.target.checked = s.on; notice(said(r), {label: tr('Abrir', 'Open'), run: () => go('id=' + encodeURIComponent(s.id))}, {bad: true}); } else load(true); }}),
    ic(KIND[s.kind] || 'bolt'),
    h('a.at-n', {href: '#hub/shortcuts?id=' + encodeURIComponent(s.id)}, h('b', null, T(s.name)), h('span', {title: T(wrong && s.on ? wrong : s.says), 'data-look': 'content'}, wrong && s.on ? h('em', null, T(wrong)) : T(s.says))),
    h('span.at-marcas', {'aria-hidden': 'true'}, s.apps.slice(0, 4).map(a => h('span', {title: names.app(a)}, appMark(a)))),
    h('span.at-u', null, next, past),
    iconBtn('play', tr('Ejecutar ahora', 'Run now'), e => runNow(s, e.currentTarget)), iconBtn('more', tr('Más', 'More'), e => more(s, e.currentTarget)));
}
const soon = iso => { const t = ms(iso) - Date.now(); return t < 36e5 ? tr(`en ${Math.max(1, Math.round(t / 6e4))} min`, `in ${Math.max(1, Math.round(t / 6e4))} min`) : when(iso); };

function more(s, at) {
  const places = p => async () => { const r = await post('/place', {id: s.id, places: s.places.includes(p) ? s.places.filter(x => x !== p) : [...s.places, p]}); if (!r.ok) notice(said(r), null, {bad: true}); load(true); };
  pick(at, [{rows: [{label: tr('Abrir', 'Open'), icon: 'open', run: () => go('id=' + encodeURIComponent(s.id))}, {label: tr('Duplicar', 'Duplicate'), icon: 'plus', run: () => copy(s.id)},
    ...Object.entries(ORDER).map(([p, w]) => ({label: tr('Botón ', 'Button ') + tr(...w), icon: s.places.includes(p) ? 'check' : 'bolt', on: s.places.includes(p), run: places(p)})),
    ...(s.was ? [{label: tr('Volver a la regla de antes', 'Back to the rule it was'), icon: 'undo', run: () => putBack(s.id)}] : []),
    {label: tr('Eliminar', 'Delete'), icon: 'trash', run: () => remove(s.id, T(s.name))}]}], {width: 250, search: false});
}
export async function copy(id) { const r = await get('/one?id=' + encodeURIComponent(id)); if (!r.ok) return notice(said(r), null, {bad: true}); const doc = {...r.shortcut.doc, on: false, places: []}; delete doc.id; delete doc.store; doc.name = T(r.shortcut.name) + tr(', copia', ', copy'); begin(doc); }
export async function putBack(id) { const r = await post('/back', {id}); if (!r.ok) return notice(said(r), null, {bad: true}); notice(tr('Vuelve a ser la regla de antes', 'It is the rule it was again')); S.data = null; go(''); }
export async function remove(id, name) {
  const r = await post('/remove', {id}); if (!r.ok) return notice(said(r), null, {bad: true});
  notice(tr(`«${name}», eliminado`, `“${name}” deleted`), {label: tr('Deshacer', 'Undo'), run: async () => { const b = await post('/restore', {removed: r.removed}); if (!b.ok) notice(said(b), null, {bad: true}); S.at === '' ? load(true) : go(''); }});
  if (S.at === '') load(true); else { S.data = null; go(''); }
}

/** Run it now; when it needs a thing, the last ones are offered. */
export async function runNow(s, at, given = {}, then = null) {
  const r = await post('/run', {id: s.id, ...given});
  if (!r.ok) return notice(said(r), null, {bad: true});
  if (r.needs) return pick(at, async q => [{rows: (q ? ((await get('/things?limit=20&q=' + encodeURIComponent(q) + Object.entries(r.takes).map(([k, v]) => `&${k}=${encodeURIComponent(v)}`).join(''))).things || []) : r.recent.map(x => x.held).filter(Boolean))
    .map(t => ({label: t.title, detail: '', end: names.app(t.app), app: t.app, icon: base(t.type), run: () => runNow(s, at, {uri: t.uri}, then)}))}], {placeholder: tr('Con qué', 'With what'), width: 380, empty: tr('No hay nada con lo que hacerlo', 'There is nothing to do it with')});
  if (r.nothing) return notice(T(r.says));
  if (then) return then(r.run);
  notice(tr('En marcha: ', 'Under way: ') + T(s.name), {label: tr('Ver', 'See'), run: () => go('run=' + r.run.id)}); if (S.at === '') load(true);
}

function waiting(rows) {
  const by = new Map(); for (const r of rows) { const k = r.batch ? r.shortcut + r.batch : r.id; by.has(k) ? by.get(k).push(r) : by.set(k, [r]); }
  return [...by.values()].map(all => {
    const r = all[0], thing = r.held || r.first, many = all.length > 1;
    const act = d => async () => { const res = await post('/decide', many ? {shortcut: r.shortcut, batch: r.batch, decision: d} : {run: r.id, decision: d}); if (!res.ok) return notice(said(res), null, {bad: true}); if (d === 'discard') notice(tr('Descartado', 'Discarded'), {label: tr('Deshacer', 'Undo'), run: async () => { await post('/decide', many ? {shortcut: r.shortcut, batch: r.batch, decision: 'undo'} : {run: r.id, decision: 'undo'}); load(true); }}); load(true); };
    const doing = r.state === 'waiting' ? [button(tr('Conservar', 'Keep'), act('keep'), '.h-btn-s'), button(tr('Descartar', 'Discard'), act('discard'), '.h-btn-s')] : [button(r.state === 'input' ? tr('Completar', 'Fill in') : tr('Mirar', 'Look'), () => go('run=' + r.id), '.h-btn-s')];
    return h('div.at-f.at-e', null, mini(thing, '.chico'), h('a.at-n', {href: '#hub/shortcuts?run=' + r.id}, h('b', null, many ? tr(`${all.length} cosas`, `${all.length} things`) : thing?.title || T(r.name)), h('span', null, many && r.note ? T(r.note) : r.state === 'waiting' ? T(r.next) || stateName(r.state) : stateName(r.state))), h('span.at-u', null, h('span.corta', null, T(r.name)), h('span', null, when(r.ts))), h('span.at-b', null, doing));
  });
}
const going = r => h('div.at-f.at-e', null, mini(r.held || r.first, '.chico'), h('a.at-n', {href: '#hub/shortcuts?run=' + r.id}, h('b', null, T(r.name)), h('span', null, T(r.steps[r.at]) || stateName(r.state))), h('span.at-u', null, h('span.h-carga', null, stateName(r.state))));

function procedure(p) {
  const on = p.status === 'active', act = async (a, inputs) => { const r = await post('/procedure', {id: p.id, act: a, inputs}); if (!r.ok) notice(said(r), null, {bad: true}); else if (a === 'run') notice(tr('En marcha: ', 'Under way: ') + p.name); load(true); };
  const run = async () => { if (!p.params.length) return act('run', {}); const v = await fields(p.name, p.params.map(x => ({name: x.name, label: x.label || x.name, value: x.default ?? '', required: x.required !== false})), {ok: tr('Ejecutar', 'Run')}); if (v) act('run', v); };
  return h('div.at-f' + (on ? '' : '.off'), null, h('input.h-int', {type: 'checkbox', role: 'switch', checked: on, 'aria-label': p.name, onchange: () => act(on ? 'off' : 'on')}), ic('ask'),
    h('span.at-n', null, h('b', null, p.name), h('span', null, p.intent || p.phrases[0] || '')), h('span.at-marcas', null), h('span.at-u', null, p.steps ? h('span', null, tr(`${p.steps} pasos`, `${p.steps} steps`)) : null), iconBtn('play', tr('Ejecutar ahora', 'Run now'), run), h('span'));
}

// -- a new one ----------------------------------------------------------------------------------------------------------------------
async function fresh(box) {
  const START = [['thing', 'Una cosa nueva o cambiada', 'Something new or changed', {on: 'thing', type: '', change: 'new'}], ['event', 'Algo que pasa', 'Something that happens', {on: 'event', type: ''}], ['time', 'Una hora o un día', 'A time or a day', {on: 'time', at: '09:00'}], ['button', 'Un botón que pulso', 'A button I press', {on: 'button'}]];
  const holder = h('div', null, loading());
  box.replaceChildren(h('div.at-lista', null, sentence(), h('section.at-g', null, h('h3', null, tr('Empieza con', 'It starts with')), h('div.at-empieza', null, START.map(([k, es, en, w]) => h('button.h-btn', {type: 'button', onclick: () => begin({name: '', when: w, steps: [], on: false, places: k === 'button' ? ['palette'] : []})}, ic(KIND[k]), tr(es, en))))), holder));
  if (!box.closest('[hidden]')) box.querySelector('input')?.focus({preventScroll: true});
  if (!S.gallery) { S.names ||= Object.fromEntries(((await get('/catalogue')).apps || []).map(a => [a.id, a.name])); }
  S.gallery = await get('/gallery'); if (!holder.isConnected) return;
  if (!S.gallery.ok) return holder.replaceChildren(h('p.at-nada', null, said(S.gallery)));
  const rows = S.gallery.gallery.map(ready); would(rows);
  holder.replaceChildren(group(tr('Listos para usar', 'Ready to use'), rows), S.gallery.templates.length ? group(tr('Del Hub', 'From the Hub'), S.gallery.templates.map(ready), S.gallery.templates.length) : '');
}
// How often each would have run, asked one after another behind the list.
async function would(rows) {
  for (const [i, g] of S.gallery.gallery.entries()) {
    if (g.lacks?.length || g.problems.length || g.kind === 'button') continue;
    g.past ??= await post('/past', {doc: g.doc, days: 30}); if (!rows[i].isConnected) return;
    if (g.past.total) rows[i].querySelector('.at-u').textContent = tr(`${g.past.total} ${g.past.total === 1 ? 'vez' : 'veces'} el último mes`, `${g.past.total} ${g.past.total === 1 ? 'time' : 'times'} last month`);
  }
}
function ready(g) {
  const take = () => g.taken ? go('id=' + encodeURIComponent(g.taken)) : begin({...g.doc, name: g.name, id: undefined, store: undefined}, {ready: true});
  const lacks = g.lacks?.length ? tr('Falta ', 'Needs ') + g.lacks.join(', ') : '';
  return h('div.at-f.at-l', null, ic(g.icon || KIND[g.kind] || 'bolt'), h('button.at-n.is-plain', {type: 'button', onclick: take}, h('b', null, T(g.name)), h('span', {title: lacks || T(g.says), 'data-look': 'content'}, lacks ? h('em', null, lacks) : T(g.says))), h('span.at-u'), h('span.at-marcas', null, g.apps.slice(0, 4).map(a => h('span', {title: names.app(a)}, appMark(a)))), button(g.taken ? tr('Abrir', 'Open') : tr('Usar', 'Use'), take, '.h-btn-s'));
}
