// One shortcut open: its sentence on the left, to be touched part by part, and on the right what it really had in hand at each point.
import {lang, lasts, menu, ms, notice, phone, tr, when} from '/ui/desk_text.js';
import {appMark, base, button, closePick, dataName, dataText, get, h, ic, iconBtn, mini, pick, post, said, seen, seg, slot, T, wordsOf} from '/ui/shortcuts_parts.js';
import {copy, go, KIND, named, names, putBack, remove, runNow, stateName} from '/ui/shortcuts_page.js';

let E = null, cat = null, waiting = null;                                   // what is open, the catalogue, a document on its way here
const keep = {get: k => { try { return JSON.parse(sessionStorage.getItem('at.' + k)); } catch (_) { return null; } }, set: (k, v) => { try { v ? sessionStorage.setItem('at.' + k, JSON.stringify(v)) : sessionStorage.removeItem('at.' + k); } catch (_) { /* only this page */ } }};
export const isOpen = () => !!E;
export function close() { if (E) { E.gone = true; closePick(); E = null; } }
export function draft(doc, more) { waiting = {doc, more}; }
const app = id => names.app(id);
// Every step carries the box its answers go in, so drawing it changes nothing.
const whole = s => { const key = {make: 'args', tool: 'args', hub: 'args', procedure: 'inputs', event: 'data', if: 'all'}[s.do]; if (key) s[key] ||= key === 'all' ? [] : {}; return s; };
const clean = doc => JSON.stringify(doc, (k, v) => ['id', 'store', 'on'].includes(k) && v === doc[k] ? undefined : v);

export async function open(box, q) {
  close(); let id = q.get('id') || '', view = null, runs = [], doc = null, more = {}, run = null;
  if (q.get('run')) { const r = await get('/run?id=' + encodeURIComponent(q.get('run'))); if (r.ok) { run = r.run; id = run.shortcut; } else if (!id) return lost(box, r); }
  if (!cat?.ok) cat = await get('/catalogue'); if (!cat.ok) return lost(box, cat); named(cat.apps); wordsOf(cat.words);
  if (id) {
    const r = await get('/one?id=' + encodeURIComponent(id)); if (!r.ok) return lost(box, r);
    view = r.shortcut; runs = r.runs; doc = view.doc; id = view.id; if (run && !runs.some(x => x.id === run.id)) runs.unshift(run);
  } else { const w = waiting || keep.get('new'); waiting = null; if (!w) return go('new'); doc = w.doc; more = w.more || {}; keep.set('new', w); }
  E = {box, id, view, doc: structuredClone(doc), runs, more, run: run?.id || '', side: run ? 'runs' : 'past', days: null, input: null, look: null, fields: [], asks: {}, problems: view?.problems || [], parts: view?.parts, tries: {}, outs: {}, turn: 0, slow: {}};
  E.doc.name = T(E.doc.name); delete E.doc.store; E.doc.only ||= []; (E.doc.steps ||= []).forEach(whole); E.doc.places ||= []; E.saved = id ? clean(E.doc) : '';
  const kept = id && keep.get(id); if (kept && clean(kept) !== E.saved) { E.doc = kept; E.kept = true; }
  frame(); side(); changed(true);
}
const lost = (box, r) => box.replaceChildren(h('div.h-vacio', null, h('b', null, said(r)), button(tr('Ver los atajos', 'See the shortcuts'), () => go(''))));
const dirty = () => !E.id || clean(E.doc) !== E.saved;

// -- the frame -----------------------------------------------------------------------------------------------------------------
function frame() {
  const name = h('input.at-nombre', {type: 'text', value: E.doc.name, maxlength: 120, placeholder: tr('Ponle nombre', 'Name it'), 'aria-label': tr('Nombre', 'Name'), oninput: e => { E.doc.name = e.target.value; changed(false); }});
  E.ui = {name, bar: h('div.at-barra-d'), says: h('p.at-dice'), chain: h('div.at-cadena'), side: h('aside.at-lado'), note: h('div')};
  E.box.replaceChildren(h('div.at-ed', null, h('div.at-barra', null, iconBtn('left', tr('Todos los atajos', 'All shortcuts'), () => go('')), name, E.ui.bar), E.ui.note, h('div.at-dos', null, h('div.at-izq', null, E.ui.chain), E.ui.side)));
  E.box.onkeydown = e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); if (E && dirty()) save(E.id ? E.doc.on : false); } };
  notes();
}
function notes() {
  const out = [];
  if (E.more.missing?.length) out.push(h('div.h-aviso', null, h('span.h-crece', null, tr('Sin colocar: ', 'Not placed: ') + E.more.missing.map(m => `«${m}»`).join(', ')),
    button(tr('Dejárselo a Faustus', 'Leave it to Faustus'), redo(() => {                       // before what only tells or opens it
      const end = E.doc.steps.findIndex((s, i) => E.doc.steps.slice(i).every(x => ['notify', 'tray', 'open'].includes(x.do))), at = end < 0 ? E.doc.steps.length : end;
      E.doc.steps.splice(at, 0, ...E.more.missing.map((m, i) => ({id: `f${i + 1}`, do: 'faustus', text: m.charAt(0).toUpperCase() + m.slice(1), at: 'now'}))); E.more.missing = null; notes();
    }), '.h-btn-s'), iconBtn('x', tr('Quitar', 'Dismiss'), () => { E.more.missing = null; notes(); })));
  if (E.kept) out.push(h('div.h-aviso', null, h('span.h-crece', null, tr('Tenías cambios sin guardar', 'You had unsaved changes')), button(tr('Descartarlos', 'Discard them'), () => { keep.set(E.id, null); E.doc = JSON.parse(JSON.stringify(E.view.doc)); E.doc.name = T(E.doc.name); delete E.doc.store; E.doc.steps.forEach(whole); E.kept = false; frame(); changed(true); }, '.h-btn-s')));
  E.ui.note.replaceChildren(...out);
}
function bar() {
  const d = dirty(), out = [];
  if (E.id) {
    out.push(h('label.at-on', null, h('input.h-int', {type: 'checkbox', role: 'switch', checked: E.doc.on, onchange: flip}), E.doc.on ? tr('Encendido', 'On') : tr('Apagado', 'Off')));
    out.push(button(tr('Ejecutar', 'Run'), e => runNow({id: E.id, name: E.doc.name}, e.currentTarget, {}, run => { if (!E) return; E.side = 'runs'; E.run = run.id; E.runs = [run, ...E.runs.filter(r => r.id !== run.id)]; side(); }), '', {disabled: d}));
    if (d) out.push(button(tr('Guardar', 'Save'), () => save(E.doc.on), '.h-btn-1'));
  } else out.push(button(tr('Guardar', 'Save'), () => save(false)), button(tr('Guardar y encender', 'Save and switch on'), () => save(true), '.h-btn-1'));
  out.push(iconBtn('more', tr('Más', 'More'), e => menu(e.currentTarget, [{label: tr('Ver como texto', 'See as text'), icon: 'code', run: asText}, E.id && {label: tr('Duplicar', 'Duplicate'), icon: 'plus', run: () => copy(E.id)},
    E.view?.was && {label: tr('Volver a la regla de antes', 'Back to the rule it was'), icon: 'undo', run: () => putBack(E.id)}, E.id && '-', E.id && {label: tr('Eliminar', 'Delete'), icon: 'trash', danger: true, run: () => { keep.set(E.id, null); remove(E.id, E.doc.name); }}])));
  E.ui.bar.replaceChildren(...out);
}
async function flip(e) {
  if (dirty()) { E.doc.on = e.target.checked; return bar(); }
  const r = await post('/switch', {id: E.id, on: e.target.checked}); if (!r.ok) { notice(said(r), null, {bad: true}); if (r.problems) { E.problems = r.problems; chain(); } } else { E.doc.on = r.shortcut.on; E.view = r.shortcut; }
  bar();
}
async function save(on) {
  E.pressed = true; const mine = E, r = await post('/save', {doc: {...E.doc, on, ...(E.id ? {id: E.id} : {})}}); if (mine !== E) return;
  if (!r.ok) { if (r.problems) { E.problems = r.problems; chain(); E.ui.chain.querySelector('.mal')?.scrollIntoView({block: 'center', behavior: 'smooth'}); } return notice(said(r), null, {bad: true}); }
  keep.set(E.id || 'new', null); notice(r.moved ? tr('Guardado. Ya no cabía en una regla: ahora es un atajo', 'Saved. A rule could not hold it any more: it is a shortcut now') : on && !E.doc.on ? tr('Guardado y encendido', 'Saved and switched on') : tr('Guardado', 'Saved'));
  E.doc.on = r.shortcut.on; E.view = r.shortcut; E.kept = false;
  if (E.id !== r.shortcut.id) { E.id = r.shortcut.id; history.replaceState(null, '', '#hub/shortcuts?id=' + encodeURIComponent(E.id)); E.more = {}; }
  if (!E.doc.name) { E.doc.name = T(r.shortcut.name); E.ui.name.value = E.doc.name; }
  E.saved = clean(E.doc); E.problems = r.problems; notes(); bar(); chain(); side();
}
function asText() {
  const area = h('textarea.h-campo.at-json', {spellcheck: 'false', 'aria-label': 'JSON', value: JSON.stringify(E.doc, null, 1)}), bad = h('p.h-error'), end = () => w.remove();
  const w = h('div.h', null, h('div.h-velo', {onclick: end}), h('form.h-dialogo.h-suelto.at-dlg', {role: 'dialog', 'aria-modal': 'true', onsubmit: e => { e.preventDefault(); try { const d = JSON.parse(area.value); if (!d || typeof d !== 'object' || Array.isArray(d)) throw Error(); E.doc = {only: [], steps: [], places: [], ...d, name: T(d.name)}; E.doc.steps.forEach(whole); end(); frame(); changed(true); } catch (_) { bad.textContent = tr('No es un JSON válido', 'That is not valid JSON'); } }},
    h('h2', null, tr('Como texto', 'As text')), area, bad, h('div.h-pie', null, button(tr('Cancelar', 'Cancel'), end), h('button.h-btn.h-btn-1', null, tr('Aplicar', 'Apply')))));
  w.onkeydown = e => { if (e.key === 'Escape') end(); e.stopPropagation(); }; document.body.append(w); area.focus();
}

// -- after any change: draw, ask what is wrong with it, look at it again ------------------------------------------------------------------
function changed(shape = true) {
  if (shape) chain(); bar(); if (E.id) keep.set(E.id, dirty() ? E.doc : null); else keep.set('new', {doc: E.doc, more: E.more});
  later('check', check, 120); later('look', look, 250); later('past', past, shape ? 500 : 1200);
}
function later(key, fn, wait) { const mine = E; clearTimeout(E.slow[key]); E.slow[key] = setTimeout(() => mine === E && fn(), wait); }
async function check() {
  const mine = E, turn = ++E.turn, r = await post('/check', {doc: E.doc}); if (mine !== E || turn !== E.turn || !r.ok) return;
  const before = JSON.stringify([E.asks, E.problems, E.parts?.steps.map(s => s.es)]);
  Object.assign(E, {problems: r.problems, parts: r.parts, asks: r.asks || {}});
  if (JSON.stringify([E.asks, E.problems, E.parts.steps.map(s => s.es)]) !== before && !E.ui.chain.contains(document.activeElement?.closest?.('input,textarea,[contenteditable]'))) chain();
}
const blank = () => { const w = E.doc.when || {}; return w.on === 'thing' && !w.type && !w.kind || w.on === 'event' && !w.type; };          // nothing chosen yet: anything would do, which says nothing
async function look() {
  if (blank()) { E.look = null; E.fields = []; return views(); }
  const mine = E, doc = JSON.stringify(E.doc); E.looking = true;
  const [r, f] = await Promise.all([post('/preview', {doc: E.doc, input: E.input}), post('/fields', {doc: E.doc})]); if (mine !== E) return;
  E.looking = false; if (f.ok) E.fields = f.fields; if (doc !== JSON.stringify(E.doc)) return later('look', look, 250); if (r.ok) { E.look = r; views(); }
}
async function past() { const mine = E; if (E.side !== 'past') { E.past = null; return; } if (blank()) { E.past = {ok: true, none: true}; return side(); } E.days ??= E.doc.when?.month_day ? 90 : 7; const r = await post('/past', {doc: E.doc, days: E.days}); if (mine !== E) return; E.past = r; side(); }
export async function tick() {
  if (!E || document.hidden || !E.id) return;
  const live = E.runs.some(r => ['queued', 'running'].includes(r.state)); if (!live && ++E.ticks % 3) return;
  const mine = E, r = await get('/one?id=' + encodeURIComponent(E.id)); if (mine !== E || !r.ok) return;
  if (JSON.stringify(r.runs) !== JSON.stringify(E.runs)) { E.runs = r.runs; if (E.side === 'runs') side(); else tabs(); }
}

// -- the sentence ------------------------------------------------------------------------------------------------------------------------
const wrong = at => { if (!E.id && !E.pressed) return null; const p = E.problems.find(x => x.at === at); return p ? h('p.at-mal.mal', null, T(p)) : null; };
/** One line of it: what it is called, what it says, and beside it what there was in hand. */
const line = (name, body, see, cls = '') => h('div.at-paso' + cls, null, h('div.at-que', null, name), h('div.at-dice', null, body), h('div.at-mira', see ? {'data-ve': see} : null));
function chain() {
  if (!E.ui) return; const d = E.doc, on = d.when?.on, out = [];
  out.push(line(tr('Cuando', 'When'), whenBody(), 'in', '.at-cuando'));
  if (on && on !== 'thing') out.push(line(tr('Con', 'With'), withBody()));
  if (on && on !== 'time' || d.only.length) out.push(line(tr('Solo si', 'Only if'), conditions(d.only, () => changed(true), {on}), null, d.only.length ? '' : '.at-poco'));
  d.steps.forEach((s, i) => out.push(line(h('span.at-num', null, String(i + 1)), stepBody(s, i), s.id, '.at-hace')));
  out.push(line('', h('div.at-mete', null, h('button.h-btn', {type: 'button', onclick: e => choose(e.currentTarget, d.steps.length)}, ic('plus'), d.steps.length ? tr('Añadir otro paso', 'Add another step') : tr('Añadir un paso', 'Add a step')), wrong('steps')), null, '.at-poco'));
  out.push(line(tr('Al acabar', 'In the end'), endBody()));
  E.ui.chain.replaceChildren(...out); views();
}
const set = (part, value, shape = true) => { E.doc[part] = value; if (part === 'when' || part === 'with') { E.input = null; } changed(shape); };

const things = (some, onpick, {any = true, taken = null} = {}) => [
  ...(any ? [{name: tr('De cualquier app', 'From any app'), rows: cat.types.filter(t => some(t.n)).map(t => ({label: T(t.label), icon: t.type, end: t.n ? String(t.n) : '', on: taken && !taken.app && taken.type === t.type, run: () => onpick({type: t.type})}))}] : []),
  {name: tr('De una app', 'From one app'), rows: cat.things.map(t => ({label: T(t.label), icon: base(t.type), end: t.app_name, app: t.app, words: t.app_name + ' ' + t.kind, on: taken && taken.app === t.app && taken.kind === t.kind, run: () => onpick({app: t.app, kind: t.kind, type: t.type})}))}];
const oneOf = spec => { if (!spec?.type && !spec?.kind) return ''; const t = spec.app ? cat.things.find(x => x.app === spec.app && x.kind === spec.kind) : cat.types.find(x => x.type === base(spec?.type)); return t ? T(t.one) : spec?.kind || ''; };
const eventName = type => { const known = String(type || '').split('|').map(t => cat.events.find(e => e.type === t)).filter(Boolean); return known.length ? [...new Set(known.map(e => T(e.label)))].join(tr(' o ', ' or ')) : type; };

function whenBody() {
  const w = E.doc.when || {}, on = w.on, put = v => set('when', v), KINDS = [['thing', tr('Una cosa', 'A thing')], ['event', tr('Algo que pasa', 'An event')], ['time', tr('Una hora', 'A time')], ['button', tr('Un botón', 'A button')]];
  const pickKind = k => { if (k === on) return; const was = (E.was ||= {}); was[on] = {when: w, with: E.doc.with}; const back = was[k]; E.doc.with = back?.with ?? null; if (k === 'button' && !E.doc.places.length) E.doc.places = ['palette']; put(back?.when || {thing: {on: 'thing', change: 'new'}, event: {on: 'event', type: ''}, time: {on: 'time', at: '09:00'}, button: {on: 'button'}}[k]); };
  const out = [seg(KINDS, on, pickKind, tr('Qué lo pone en marcha', 'What starts it'))], say = h('p.at-frs');
  if (on === 'thing') {
    const kind = slot(oneOf(w) + (w.app ? tr(' de ', ' from ') + app(w.app) : '') || tr('elige qué cosa', 'choose what thing'), at => pick(at, things(() => true, v => put({on, change: w.change || 'new', ...v}), {taken: w}), {width: 360}), {empty: !oneOf(w)});
    const CH = {new: ['entre', 'arrives'], changed: ['cambie', 'changes'], any: ['entre o cambie', 'arrives or changes']};
    const change = slot(tr(...(CH[w.change || 'new'] || CH.any)), at => pick(at, [{rows: Object.entries(CH).map(([k, t]) => ({label: tr(...t), on: k === (w.change || 'new'), run: () => put({...w, change: k})}))}], {width: 190}));
    say.append(...(lang() === 'es' ? ['Cuando ', change, ' ', kind] : ['When ', kind, ' ', change]));
  } else if (on === 'event') {
    say.append(tr('Cuando ', 'When '), slot(eventName(w.type) || tr('elige qué tiene que pasar', 'choose what has to happen'), at => pick(at, [
      {name: '', rows: cat.events.filter(e => e.known).map(e => ({label: T(e.label), end: e.app_name, app: e.app, words: e.type, on: e.type === w.type, run: () => put({...w, type: e.type, source: undefined, unless_recent: undefined})}))},
      {name: tr('Otros avisos', 'Other events'), rows: cat.events.filter(e => !e.known).map(e => ({label: e.type, end: e.app_name, app: e.app, on: e.type === w.type, run: () => put({...w, type: e.type, source: undefined, unless_recent: undefined})}))}], {width: 440}), {empty: !w.type}), w.source ? tr(' en ', ' in ') + app(w.source) : '');
    if (w.unless_recent) say.append(h('span.at-ap', null, tr(', salvo si acaba de pasar lo contrario', ', unless the opposite just happened')));
  } else if (on === 'time') clock(say, w, put);
  else if (on === 'button') say.append(tr('Cuando lo pida', 'When I ask'));
  else say.append(h('span.at-ap', null, tr('Elige qué lo pone en marcha', 'Choose what starts it')));
  return [...out, say, wrong('when')];
}
const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], DAY = {es: ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo'], en: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']};
const daysOf = w => { const l = [w.days || []].flat(); return l.includes('weekdays') ? DAYS.slice(0, 5) : l.includes('weekend') || l.includes('weekends') ? DAYS.slice(5) : l.filter(d => DAYS.includes(d)); };
function clock(say, w, put) {
  const list = daysOf(w), every = /^(\d+)\s*([mhd])/.exec(w.every || ''), unit = {m: ['minutos', 'minutes'], h: ['horas', 'hours'], d: ['días', 'days']};
  const mode = w.date ? 'date' : w.month_day ? 'month' : every ? 'every' : list.length === 5 && !list.includes('sat') && !list.includes('sun') ? 'week' : list.length && list.length < 7 ? 'days' : 'daily', at = w.at || '09:00';
  const today = () => { const d = new Date(Date.now() + 864e5); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const keepUp = w.catch_up === false ? {catch_up: false} : {}, MODES = {daily: [tr('Cada día', 'Every day'), {at}], week: [tr('De lunes a viernes', 'Monday to Friday'), {at, days: ['weekdays']}], days: [tr('Ciertos días', 'Some days'), {at, days: ['fri']}], month: [tr('Cada mes', 'Every month'), {at, month_day: 1}], every: [tr('Cada', 'Every'), {every: '6h'}], date: [tr('Un solo día', 'One day'), {at, date: today()}]};
  say.append(slot(MODES[mode][0], a => pick(a, [{rows: Object.entries(MODES).map(([k, [t, v]]) => ({label: k === 'every' ? tr('Cada cierto tiempo', 'Every so often') : t, on: k === mode, run: () => { if (k === mode) return; E.days = null; put({on: 'time', ...v, ...keepUp}); }}))}], {width: 220})), ' ');
  if (mode === 'every') {
    say.append(h('input.h-campo.at-n3', {type: 'number', min: 1, max: 999, value: every[1], 'aria-label': tr('Cada cuánto', 'How often'), onchange: e => put({...w, every: `${Math.max(1, +e.target.value || 1)}${every[2]}`})}), ' ', slot(tr(...unit[every[2]]), a => pick(a, [{rows: Object.entries(unit).map(([k, t]) => ({label: tr(...t), on: k === every[2], run: () => put({...w, every: every[1] + k})}))}], {width: 160})));
    return;
  }
  if (mode === 'date') say.append(h('input.h-campo.at-fecha', {type: 'date', value: w.date, 'aria-label': tr('Día', 'Day'), onchange: e => e.target.value && put({...w, date: e.target.value})}), ' ');
  if (mode === 'month') {
    say.append(slot(w.month_day === 'last' ? tr('el último día', 'on the last day') : tr('el día', 'on day'), a => pick(a, [{rows: [[1, tr('El día', 'On day')], ['last', tr('El último día', 'On the last day')]].map(([k, t]) => ({label: t, on: (k === 'last') === (w.month_day === 'last'), run: () => put({...w, month_day: k})}))}], {width: 180, search: false})), ' ');
    if (w.month_day !== 'last') say.append(h('input.h-campo.at-n3', {type: 'number', min: 1, max: 31, value: w.month_day, 'aria-label': tr('Día del mes', 'Day of the month'), onchange: e => put({...w, month_day: Math.min(31, Math.max(1, Math.round(+e.target.value) || 1))})}), ' ');
  }
  if (mode === 'days') say.append(h('span.at-dias', {role: 'group'}, DAYS.map((d, i) => h('button.is-plain', {type: 'button', 'aria-pressed': String(list.includes(d)), title: DAY[tr('es', 'en')][i], 'aria-label': DAY[tr('es', 'en')][i], onclick: () => { const n = DAYS.filter(x => x === d ? !list.includes(d) : list.includes(x)); if (n.length) put({...w, days: n}); }}, tr('LMXJVSD', 'MTWTFSS')[i]))), ' ');
  say.append(tr('a las ', 'at '), h('input.h-campo.at-hora', {type: 'text', inputmode: 'numeric', value: at.replace(/^0(\d:)/, '$1'), placeholder: '18:30', 'aria-label': tr('Hora', 'Time'), onchange: e => { const t = hour(e.target.value); t ? put({...w, at: t}) : e.target.setAttribute('aria-invalid', 'true'); }}));
}

const hour = s => { const m = /^\s*(\d{1,2})(?:\s*[:.h]\s*(\d{2}))?\s*(am|pm)?\s*$/i.exec(s); if (!m) return ''; let n = +m[1]; if (/pm/i.test(m[3]) && n < 12) n += 12; return n < 24 && +(m[2] || 0) < 60 ? String(n).padStart(2, '0') + ':' + (m[2] || '00') : ''; };

function withBody() {
  const spec = E.doc.with, on = E.doc.when.on, put = v => set('with', v), say = h('p.at-frs'), from = spec?.from || '';
  const pickThings = (at, make) => pick(at, things(() => true, v => put(make(v)), {taken: spec}), {width: 360});
  const start = at => pick(at, [{rows: [
    {label: tr('Nada más', 'Nothing else'), on: !from, run: () => put(null)},
    ...(on === 'event' ? [{label: tr('Lo que trae el aviso', 'What the event brings'), detail: tr('Su cosa, su archivo o su dirección', 'Its thing, its file or its address'), on: from === 'event', run: () => put({from: 'event'})}] : []),
    ...(on === 'button' ? [{label: tr('Lo que tenga elegido', 'What I have selected'), detail: tr('Sale en Ctrl K sobre las cosas de ese tipo', 'Shown in Ctrl K on things of that kind'), on: from === 'selected', run: () => pickThings(at, v => ({from: 'selected', ...v}))}, {label: tr('Un texto que escribo al pulsarlo', 'A text I type when I press it'), on: from === 'text', run: () => put({from: 'text'})}] : []),
    {label: tr('Las cosas de un tipo', 'The things of a kind'), detail: tr('Las nuevas, las de la semana o la última', "The new ones, the week's or the latest"), on: from === 'things', run: () => pickThings(at, v => ({from: 'things', since: on === 'time' ? 'last' : '', ...(on === 'time' ? {} : {limit: 1}), as: 'each', ...v}))},
    {label: tr('Una cosa concreta', 'One particular thing'), on: from === 'one', run: () => thing(at, {}, t => put({from: 'one', uri: t.uri, title: t.title}))}]}], {width: 320, search: false});
  if (!from) say.append(slot(tr('nada más', 'nothing else'), start));
  else if (from === 'event') say.append(slot(tr('lo que trae el aviso', 'what the event brings'), start));
  else if (from === 'text') say.append(slot(tr('un texto que escribo', 'a text I type'), start));
  else if (from === 'one') say.append(slot(spec.title ? `«${spec.title}»` : tr('una cosa', 'one thing'), start));
  else if (from === 'selected') say.append(slot(tr('lo que tenga elegido', 'what I have selected'), start), ', ', slot(oneOf(spec) + (spec.app ? tr(' de ', ' from ') + app(spec.app) : ''), at => pickThings(at, v => ({from: 'selected', ...v}))));
  else {
    const one = spec.limit === 1, SINCE = {last: tr('desde la última vez', 'since the last time'), '1d': tr('del último día', 'of the last day'), '7d': tr('de los últimos 7 días', 'of the last 7 days'), '30d': tr('de los últimos 30 días', 'of the last 30 days'), '': tr('de siempre', 'of all time')};
    const HOW = {each: tr('por separado', 'one by one'), together: tr('juntos en un solo texto', 'put together in one text'), latest: tr('solo lo último', 'only the latest')}, how = one ? 'latest' : spec.as === 'together' ? 'together' : 'each';
    say.append(slot(oneOf({app: spec.app, kind: spec.kind, type: spec.type}).replace(/^(una?|an?) /, m => how === 'latest' ? '' : m.startsWith('un') ? 'cada ' : 'each ').replace(/^./, c => c.toUpperCase()) + (spec.app ? tr(' de ', ' from ') + app(spec.app) : ''), start));
    say.append(', ', slot(HOW[how], at => pick(at, [{rows: Object.entries(HOW).map(([k, t]) => ({label: t, on: k === how, run: () => put({...spec, limit: k === 'latest' ? 1 : spec.limit === 1 ? undefined : spec.limit, as: k === 'together' ? 'together' : 'each'})}))}], {width: 250})));
    if (!one) say.append(', ', slot(SINCE[spec.since || ''] || spec.since, at => pick(at, [{rows: Object.entries(SINCE).filter(([k]) => k !== 'last' || on === 'time').map(([k, t]) => ({label: t, on: k === (spec.since || ''), run: () => put({...spec, since: k})}))}], {width: 230})));
    const q = h('input.h-campo.at-q', {type: 'text', value: spec.q || '', placeholder: tr('que contengan…', 'containing…'), 'aria-label': tr('Que contengan', 'Containing'), oninput: e => { E.doc.with.q = e.target.value; changed(false); }});
    say.append(' ', q);
  }
  return [say, wrong('with')];
}
/** Choose one thing, by its title. */
const thing = (at, spec, run) => pick(at, async q => { const r = await get('/things?limit=24' + Object.entries({...spec, q}).filter(([, v]) => v).map(([k, v]) => `&${k}=${encodeURIComponent(v)}`).join('')); return [{rows: (r.things || []).map(t => ({label: t.title, end: app(t.app), app: t.app, icon: base(t.type), detail: t.summary || '', run: () => run(t)}))}]; }, {width: 420, placeholder: tr('Buscar por el título', 'Search by title')});

const OPS = {contains: ['contiene', 'contains'], lacks: ['no contiene', 'does not contain'], is: ['es', 'is'], not: ['no es', 'is not'], over: ['pasa de', 'is over'], under: ['no llega a', 'is under'], exists: ['tiene algo', 'has something']};
function conditions(list, tell, {on = '', result = false} = {}) {
  const usable = () => E.fields.filter(f => f.from !== 'clock' && (result || f.from !== 'result')), first = () => result ? 'result.title' : on === 'event' ? usable().find(f => f.from === 'event')?.path || 'event.data.title' : 'thing.title';
  const rows = list.map((c, i) => h('p.at-frs.at-cond', null, i ? h('span.at-y', null, tr('y', 'and')) : null, slot(dataName(c.field, E.fields), at => pick(at, [{rows: [...usable().map(f => ({label: T(f.label), end: String(f.value || '').slice(0, 44), words: f.path, on: f.path === c.field, run: () => { c.field = f.path; tell(); }}))]}], {width: 360})), ' ',
    slot(tr(...(OPS[c.op || 'contains'] || OPS.contains)), at => pick(at, [{rows: Object.entries(OPS).map(([k, t]) => ({label: tr(...t), on: k === (c.op || 'contains'), run: () => { c.op = k; if (k === 'exists') delete c.value; tell(); }}))}], {width: 190})), ' ',
    c.op === 'exists' ? null : h('input.h-campo.at-v', {type: 'text', value: Array.isArray(c.value) ? c.value.join(', ') : c.value ?? '', 'aria-label': tr('Valor', 'Value'), placeholder: ['contains', 'lacks', undefined].includes(c.op) ? tr('una palabra, u otra', 'a word, or another') : '', oninput: e => { c.value = e.target.value; changed(false); }}),
    iconBtn('x', tr('Quitar', 'Remove'), () => { list.splice(i, 1); tell(); }, '.h-btn-0.h-btn-s')));
  return [...rows, h('button.h-btn.h-btn-0.h-btn-s.at-otra', {type: 'button', onclick: () => { list.push({field: first(), op: 'contains', value: ''}); tell(); E.ui.chain.querySelectorAll('.at-v')[list.length - 1]?.focus(); }}, ic('plus'), list.length ? tr('Otra condición', 'Another condition') : tr('Poner una condición', 'Add a condition'))];
}

// -- steps -----------------------------------------------------------------------------------------------------------------------------------
async function choose(at, index, replace = false) {
  const after = index ? E.doc.steps[index - 1].id : '', wait = pick(at, [{rows: [{label: tr('Mirando qué se puede hacer', 'Looking at what can be done')}]}], {width: 480, search: false}), mine = E;
  const r = await post('/options', {doc: E.doc, after}); if (mine !== E || !wait.isConnected) return;
  if (!r.ok) { closePick(); return notice(said(r), null, {bad: true}); }
  const ICON = {orders: 'orders', note: 'bell', save: 'folder', faustus: 'ask', app: 'apps', go: 'right', play: 'right'};
  pick(at, r.groups.map(g => ({name: T(g.name), rows: g.options.map(o => ({label: T(o.title), detail: T(o.detail), end: o.app ? app(o.app) : '', app: o.app, icon: o.type || ICON[o.icon] || o.icon || 'bolt', words: (o.via || []).map(app).join(' ') + (o.outside ? tr(' sale fuera publicar', ' goes outside publish') : ''), run: () => put(o.step)}))})), {width: 520, first: 7, placeholder: tr('Convertir, añadir, avisar…', 'Turn into, add, tell…')});
  function put(step) {
    let n = 1; while (E.doc.steps.some(s => s.id === 's' + n)) n++;
    E.doc.steps.splice(index, replace ? 1 : 0, whole({...structuredClone(step), id: 's' + n})); changed(true);
    requestAnimationFrame(() => { const row = E.ui.chain.querySelectorAll('.at-hace')[index]; row?.scrollIntoView({block: 'nearest', behavior: 'smooth'}); row?.querySelector('.at-dice .vacio, .at-dice input, .at-dice textarea, .at-dice [contenteditable]')?.focus({preventScroll: true}); });
  }
}
const part = (label, node) => h('label.at-parte', null, h('span', null, label), node);
const text = (step, key, more = {}) => dataText(step[key] || '', {fields: () => E.fields, onchange: v => { step[key] = v; changed(false); }, ...more});
const redo = fn => (...a) => { fn(...a); changed(true); };

function stepBody(s, i) {
  const says = E.parts?.steps.find(x => x.id === s.id), list = E.doc.steps, out = [], sentence = T(says) || '';
  const head = main => h('div.at-cab', null, h('p.at-frs', null, main), iconBtn('more', tr('Más', 'More'), e => menu(e.currentTarget, [{label: tr('Cambiarlo por otro', 'Change it for another'), icon: 'pencil', run: () => choose(e.target.closest('.at-cab') || E.ui.chain, i, true)},
    {label: tr('Añadir uno antes', 'Add one before'), icon: 'plus', run: () => choose(e.target.closest('.at-cab') || E.ui.chain, i)}, i > 0 && {label: tr('Subir', 'Move up'), icon: 'down', run: redo(() => list.splice(i - 1, 0, list.splice(i, 1)[0]))}, i < list.length - 1 && {label: tr('Bajar', 'Move down'), icon: 'down', run: redo(() => list.splice(i + 1, 0, list.splice(i, 1)[0]))},
    '-', {label: tr('Quitar', 'Remove'), icon: 'x', run: () => { const gone = list.splice(i, 1)[0]; changed(true); notice(tr('Paso quitado', 'Step removed'), {label: tr('Deshacer', 'Undo'), run: () => { if (!E) return; list.splice(i, 0, gone); changed(true); }}); }}]), '.h-btn-0.h-btn-s'));
  const what = (label, empty = false) => slot(label, at => choose(at, i, true), {empty});
  const by = says?.app ? h('small.at-por', null, appMark(says.app), app(says.app)) : null;
  if (s.do === 'make') {
    out.push(head([what(sentence || tr('elige qué sale', 'choose what comes out'), !sentence), by]));
    if (s.into) out.push(h('p.at-frs', null, tr('en ', 'in '), intoSlot(s)));
    for (const a of E.asks[s.id] || []) out.push(part(T(a.label) || a.arg, answer(a, s.args, a.arg)));
  } else if (s.do === 'write') {
    out.push(head(tr('Escribe con eso', 'Writes from it')), text(s, 'text', {lines: true, placeholder: tr('Resúmelo en cinco frases', 'Summarise it in five sentences'), label: tr('Qué escribe', 'What it writes')}));
  } else if (s.do === 'notify') {
    out.push(head(tr('Te avisa', 'Tells you')), part(tr('Título', 'Title'), text(s, 'title')), part(tr('Texto', 'Text'), text(s, 'body')));
  } else if (s.do === 'save') out.push(head(tr('Guarda una copia en una carpeta', 'Saves a copy in a folder')), text(s, 'folder', {placeholder: cat.folder, label: tr('Carpeta', 'Folder')}));
  else if (s.do === 'place') out.push(head([tr('Lo pone en el proyecto ', 'Puts it in the project '), slot(cat.projects.find(p => p.id === s.project)?.title || s.title || tr('elige cuál', 'choose which'), at => pick(at, [{rows: cat.projects.map(p => ({label: p.title, icon: 'folder', on: p.id === s.project, run: redo(() => { s.project = p.id; s.title = p.title; })}))}], {empty: tr('No hay proyectos en la Mesa', 'No projects on the Desk')}), {empty: !s.project})]));
  else if (s.do === 'if') out.push(head(tr('Sigue solo si', 'Goes on only if')), h('div.at-si', null, conditions(s.all, () => changed(true), {result: true})));
  else if (s.do === 'faustus') out.push(head([tr('Se lo encarga a Faustus', 'Leaves it to Faustus'), ' ', seg([['now', tr('Ahora', 'Now')], ['tonight', tr('Esta noche', 'Tonight')]], s.at === 'tonight' ? 'tonight' : 'now', redo(v => { s.at = v; }))]), text(s, 'text', {lines: true, placeholder: tr('Qué tiene que hacer', 'What it has to do')}));
  else if (s.do === 'order') out.push(head(tr('Encarga con eso', 'Orders from it')), text(s, 'text', {lines: true, placeholder: tr('Su retrato, un modelo 3D y una figura para imprimir', 'Their portrait, a 3D model and a figure to print'), label: tr('Qué encarga', 'What it orders')}));
  else if (s.do === 'procedure') { out.push(head([tr('Ejecuta el procedimiento ', 'Runs the procedure '), slot(s.title || s.procedure || tr('elige cuál', 'choose which'), async at => { const l = await get(''); pick(at, [{rows: (l.procedures || []).map(p => ({label: p.name, detail: p.intent, run: redo(() => { s.procedure = p.id; s.title = p.name; s.params = p.params; })}))}], {width: 400, empty: tr('Faustus no tiene ninguno', 'Faustus has none')}); }, {empty: !s.procedure})])); for (const p of s.params || []) out.push(part(p.label || p.name, answer({arg: p.name, type: p.type}, s.inputs, p.name))); }
  else if (s.do === 'tool' || s.do === 'hub') out.push(...toolBody(s, head, sentence, by));
  else if (['start_app', 'stop_app', 'restart_app'].includes(s.do)) out.push(head([slot({start_app: tr('Abre', 'Opens'), stop_app: tr('Cierra', 'Closes'), restart_app: tr('Reinicia', 'Restarts')}[s.do], at => pick(at, [{rows: [['start_app', tr('Abre', 'Opens')], ['stop_app', tr('Cierra', 'Closes')], ['restart_app', tr('Reinicia', 'Restarts')]].map(([k, t]) => ({label: t, on: k === s.do, run: redo(() => { s.do = k; })}))}], {width: 160})), ' ', slot(s.app ? s.app.includes('${') ? tr('la app del aviso', 'the app of the event') : app(s.app) : tr('una app', 'an app'), at => pick(at, [{rows: cat.apps.map(a => ({label: a.name, dot: a.id, words: a.id, on: a.id === s.app, run: redo(() => { s.app = a.id; })}))}]), {empty: !s.app})]));
  else if (s.do === 'event') { out.push(head(sentence || tr('Avisa a las demás apps', 'Tells the other apps')), part(tr('Aviso', 'Event'), text(s, 'type', {placeholder: 'digest.item'}))); for (const k of Object.keys(s.data)) out.push(part(human(k), answer({arg: k}, s.data, k))); }
  else if (s.do === 'tray' || s.do === 'open') out.push(head(sentence));
  else { out.push(head(what(sentence || s.do || tr('elige qué hace', 'choose what it does'), !s.do))); if (s.do) out.push(raw(s)); }
  out.push(wrong(s.id)); return out;
}
const human = k => dataName(String(k), []);
function raw(s) {                                                               // what this page has no words for is still there, as text
  const {id, do: kind, ...rest} = s; return h('textarea.h-campo.at-json.corto', {spellcheck: 'false', 'aria-label': kind, value: JSON.stringify(rest, null, 1), onchange: e => { try { const v = JSON.parse(e.target.value); for (const k of Object.keys(s)) if (!['id', 'do'].includes(k)) delete s[k]; Object.assign(s, v, {id, do: kind}); e.target.removeAttribute('aria-invalid'); changed(true); } catch (_) { e.target.setAttribute('aria-invalid', 'true'); } }});
}
function answer(a, into, key) {
  const v = into[key] ?? a.default ?? '', put = x => { if (x === '' || x === undefined) delete into[key]; else into[key] = x; changed(false); };
  if (a.options?.length || a.enum?.length) { const l = (a.options || a.enum).map(o => typeof o === 'object' ? [o.value ?? o.id, T(o.label) || o.value] : [o, String(o)]); return h('select.h-sel', {onchange: e => put(l[e.target.selectedIndex - 1]?.[0] ?? '')}, h('option', null, ''), l.map(([x, t]) => { const o = h('option', null, t); o.selected = x === v; return o; })); }
  if (a.type === 'boolean') return h('input.h-cas', {type: 'checkbox', checked: v === true, onchange: e => put(e.target.checked)});
  if (['object', 'array'].includes(a.type) || v && typeof v === 'object') return h('input.h-campo', {type: 'text', value: v === '' ? '' : JSON.stringify(v), spellcheck: 'false', onchange: e => { try { put(e.target.value.trim() ? JSON.parse(e.target.value) : ''); e.target.removeAttribute('aria-invalid'); } catch (_) { e.target.setAttribute('aria-invalid', 'true'); } }});
  const number = ['number', 'integer'].includes(a.type);
  return dataText(String(v), {fields: () => E.fields, onchange: x => put(number && x.trim() !== '' && !isNaN(+x) ? +x : x), placeholder: a.description || ''});
}
function intoSlot(s) {
  const late = typeof s.into === 'object', [a, k] = late ? String(s.into.latest).split('/') : (/^hoard:\/\/([^/]+)\/([^/]+)/.exec(s.into) || []).slice(1), t = cat.things.find(x => x.app === a && x.kind === k), name = T(t?.label).toLowerCase() || k;
  const label = late ? (s.into.q ? tr(`lo último de ${name} que contenga «${s.into.q}»`, `the latest ${name} containing “${s.into.q}”`) : tr(`lo último de ${name}`, `the latest ${name}`)) : `«${s.into_title || s.into}»`;
  return slot(label, at => pick(at, async q => { const r = await get(`/things?app=${a}&kind=${k}&limit=20${q ? '&q=' + encodeURIComponent(q) : ''}`); return [{rows: [{label: tr('Lo último que haya', 'The latest there is'), icon: 'clock', on: late && !s.into.q, run: redo(() => { s.into = {latest: `${a}/${k}`}; })}, ...(q ? [{label: tr(`Lo último que contenga «${q}»`, `The latest containing “${q}”`), icon: 'search', run: redo(() => { s.into = {latest: `${a}/${k}`, q}; })}] : [])]},
    {name: tr('Siempre la misma', 'Always the same'), rows: (r.things || []).map(x => ({label: x.title, icon: base(x.type), end: x.updated ? when(x.updated) : '', on: s.into === x.uri, run: redo(() => { s.into = x.uri; s.into_title = x.title; })}))}]; }, {width: 380}));
}
const tools = new Map();
const toolsOf = id => { if (!tools.has(id)) tools.set(id, get('/tools?app=' + encodeURIComponent(id)).then(r => { if (!r.ok) tools.delete(id); return r; })); return tools.get(id); };
function toolBody(s, head, sentence, by) {
  const owner = s.do === 'hub' ? 'hub' : s.app, args = s.args, out = [];
  const pickTool = async at => { const r = await toolsOf(owner); if (!r.ok) return notice(said(r), null, {bad: true}); pick(at, [{rows: r.tools.map(t => ({label: human(t.name), detail: t.description, words: t.name, on: t.name === s.tool, run: redo(() => { if (s.tool !== t.name) s.args = {}; s.tool = t.name; })}))}], {width: 480, first: 60}); };
  const which = slot(s.tool ? sentence : tr('elige la herramienta', 'choose the tool'), pickTool, {empty: !s.tool});
  out.push(head(s.do === 'hub' ? which : [slot(s.app ? app(s.app) : tr('elige la app', 'choose the app'), at => pick(at, [{rows: cat.apps.filter(a => a.id !== 'hub').map(a => ({label: a.name, dot: a.id, words: a.id, on: a.id === s.app, run: redo(() => { if (s.app !== a.id) { s.tool = ''; s.args = {}; } s.app = a.id; })}))}]), {empty: !s.app}), s.app ? [': ', which] : null]));
  const box = h('div.at-args'), draw = props => {
    const names = Object.keys(props), shown = [...new Set([...names.filter(k => props[k].must || k in args), ...Object.keys(args)])], left = names.filter(k => !shown.includes(k));
    box.replaceChildren(...shown.map(k => part(h('span', {title: props[k]?.description || ''}, human(k)), h('div.at-arg', null, answer({...props[k], arg: k, description: ''}, args, k), props[k]?.must ? null : iconBtn('x', tr('Quitar', 'Remove'), () => { delete args[k]; changed(false); draw(props); }, '.h-btn-0.h-btn-s')))),
      left.length ? h('button.h-btn.h-btn-0.h-btn-s.at-otra', {type: 'button', onclick: e => pick(e.currentTarget, [{rows: left.map(k => ({label: human(k), detail: props[k].description || '', words: k, run: () => { args[k] = props[k].type === 'boolean' ? true : props[k].default ?? ''; draw(props); }}))}], {width: 380, first: 40})}, ic('plus'), tr('Otro dato', 'Another field')) : '');
  };
  draw({}); if (s.tool && owner) toolsOf(owner).then(r => { const t = r.ok && r.tools.find(x => x.name === s.tool); if (t && box.isConnected) draw(Object.fromEntries(Object.entries(t.schema.properties || {}).map(([k, v]) => [k, {...v, type: [v.type].flat()[0], options: v.enum, must: (t.schema.required || []).includes(k)}]))); });
  out.push(box); return out;
}

const every = s => { const [n, es, en] = s < 60 ? [s, 'segundos', 'seconds'] : s < 3600 ? [s / 60, 'minutos', 'minutes'] : s < 86400 ? [s / 3600, 'horas', 'hours'] : [s / 86400, 'días', 'days']; return tr(`una vez cada ${Math.round(n)} ${es}`, `once every ${Math.round(n)} ${en}`); };
function endBody() {
  const d = E.doc, PLACES = [['home', tr('Mesa', 'Desk')], ['palette', 'Ctrl K'], ['phone', tr('Móvil', 'Phone')]], WAIT = [[0, tr('siempre que pase', 'every time')], [600, tr('una vez cada 10 minutos', 'once every 10 minutes')], [3600, tr('una vez cada hora', 'once an hour')], [21600, tr('una vez cada 6 horas', 'once every 6 hours')], [86400, tr('una vez al día', 'once a day')]];
  const link = E.id && d.places.includes('phone') ? location.origin + '/s/' + E.id : '';
  return [h('p.at-frs', null, seg([['do', tr('Dejarlo hecho', 'Leave it done')], ['propose', tr('Proponérmelo antes', 'Propose it first')]], d.result || 'do', redo(v => { d.result = v; }))),
    h('p.at-frs', null, tr('Botón en', 'Button in'), ' ', h('span.at-sitios', {role: 'group'}, PLACES.map(([k, t]) => button(t, redo(() => { d.places = PLACES.map(p => p[0]).filter(p => p === k ? !d.places.includes(k) : d.places.includes(p)); }), '.h-btn-s', {'aria-pressed': String(d.places.includes(k))})))),
    link ? h('p.at-frs.at-enlace', null, h('a', {href: link, target: '_blank', rel: 'noopener'}, link), button(tr('Copiar', 'Copy'), () => navigator.clipboard?.writeText(link).then(() => notice(tr('Dirección copiada', 'Address copied'))), '.h-btn-0.h-btn-s')) : null,
    ['thing', 'event'].includes(d.when?.on) ? h('p.at-frs', null, tr('Como mucho, ', 'At most, '), slot(WAIT.find(x => x[0] === +d.cooldown_s)?.[1] || (d.cooldown_s ? every(d.cooldown_s) : WAIT[0][1]), at => pick(at, [{rows: WAIT.map(([n, t]) => ({label: t, on: n === +d.cooldown_s, run: redo(() => { d.cooldown_s = n; })}))}], {width: 230}))) : null,
    E.noting ? h('textarea.h-campo.at-nota', {rows: 2, value: d.note || '', placeholder: tr('Nota', 'Note'), 'aria-label': tr('Nota', 'Note'), oninput: e => { d.note = e.target.value; changed(false); }}) : h('button.h-btn.h-btn-0.h-btn-s.at-otra', {type: 'button', onclick: () => { E.noting = true; chain(); E.ui.chain.querySelector('.at-nota').focus(); }}, d.note ? ic('text') : ic('plus'), d.note ? tr('Ver la nota', 'See the note') : tr('Una nota', 'A note'))];
}

// -- what there was in hand at each point ----------------------------------------------------------------------------------------------------------
function views() {
  if (!E.ui) return;
  for (const cell of E.ui.chain.querySelectorAll('[data-ve]')) {
    const at = cell.dataset.ve, made = at === 'in' ? entered() : left(at), key = made ? JSON.stringify(made.key) : '';
    if (cell._key === key && cell.childElementCount) continue; cell._key = key; cell.replaceChildren(...(made ? [made.node()].flat().filter(Boolean) : []));
  }
}
const label = o => ({appName: app, ...o});
function entered() {
  const l = E.look; if (!l) return null; const one = l.input, held = one?.held, many = one?.things || one?.many;
  const n = l.inputs.length, i = Math.max(0, l.inputs.findIndex(x => one && (held?.uri ? x.held?.uri === held.uri : x.trigger.event_id === one.trigger.event_id))), step = d => { const x = l.inputs[(i + d + n) % n]; E.input = x.trigger.event_id ? {event_id: x.trigger.event_id} : x.held?.uri ? {uri: x.held.uri} : null; look(); };
  const walk = n > 1 ? h('div.at-pasa', null, iconBtn('left', tr('La anterior', 'The one before'), () => step(1), '.h-btn-0.h-btn-s'), h('span', null, tr(`${i + 1} de ${n}`, `${i + 1} of ${n}`)), iconBtn('right', tr('La siguiente', 'The next one'), () => step(-1), '.h-btn-0.h-btn-s')) : null;
  const moment = one?.trigger?.when && E.doc.when.on !== 'time' && E.doc.when.on !== 'button' ? when(one.trigger.when) : '';
  return {key: ['in', one, n, i, l.inputs.map(x => x.held?.uri || x.trigger.event_id)], node: () => !one ? (E.doc.when?.on ? h('p.at-sin', null, E.doc.when.on === 'button' && !E.doc.with ? '' : tr('Todavía no ha entrado nada así', 'Nothing like this has come in yet')) : null)
    : [many?.[0]?.title ? h('div.at-ve', null, h('div.at-mini.varias', null, many.slice(0, 3).map(x => mini(x, '.hoja'))), h('div.at-ve-t', null, many.slice(0, 3).map(x => h('small', null, h('span', null, x.title))), many.length > 3 ? h('small', null, tr(`y ${many.length - 3} más`, `and ${many.length - 3} more`)) : null)) : held ? seen({...held, title: held.title || one.trigger.title}, label({meta: many ? tr(`${many.length} juntas`, `${many.length} together`) : [moment, held.summary].filter(Boolean).join(', ')})) : one.trigger.title ? h('div.at-ve', null, h('div.at-mini', null, ic('bell')), h('div.at-ve-t', null, h('b', null, one.trigger.title), h('small', null, moment))) : null, walk]};
}
const upTo = id => { const i = E.doc.steps.findIndex(s => s.id === id); return JSON.stringify([E.look?.input?.held?.uri || E.look?.input?.trigger?.event_id || E.look?.input?.many, E.doc.steps.slice(0, i + 1)]); };
function left(id) {
  const s = E.doc.steps.find(x => x.id === id), l = E.look?.steps.find(x => x.id === id), t = E.tries[id]; if (!s) return null;
  if (t?.busy) return {key: ['busy', t.state], node: () => h('div.at-ve', null, h('div.at-mini', null, h('span.h-carga')), h('div.at-ve-t', null, h('b', null, stateName(t.state)), h('small', null, h('span', null, E.look?.input?.held?.title || ''))))};
  if (!l) return null;
  const again = l.in && ['make', 'write', 'tool', 'procedure'].includes(s.do) ? (text, cls) => button(text, () => attempt(id), '.h-btn-s' + (cls || '')) : () => null, bad = t?.error ? h('p.at-mal.mal', null, t.error) : null;
  return {key: [l, t?.error, s.do, E.outs[id]?.key === upTo(id)], node: () => {
    if (l.how === 'stopped') return h('p.at-sin', null, tr('Con esta no llega aquí', 'With this one it does not get here'));
    if (s.do === 'if') return h('p.at-sin' + (l.passes ? '.bien' : ''), null, ic(l.passes ? 'check' : 'x'), l.passes ? tr('Esta sigue', 'This one goes on') : tr('Esta se queda aquí', 'This one stops here'));
    if (s.do === 'notify' && l.says) return h('div.at-av', null, ic('bell'), h('div', null, h('b', null, l.says.title), l.says.body ? h('span', null, l.says.body) : null));
    if (l.pieces?.length) return h('ul.at-pzs', null, l.pieces.slice(0, 6).map(p => h('li' + (p.missing ? '.mal' : ''), {title: p.missing ? T(p.why) : p.title || ''}, ic(p.missing ? 'x' : base(p.type)), T(p.name))));
    if (l.says?.title && s.do !== 'faustus') return h('p.at-sin.ruta', {title: l.says.title}, ic(s.do === 'save' ? 'folder' : 'bolt'), h('span', null, l.says.title));
    if (l.out && !l.same) return [seen(l.out, label({meta: l.how === 'before' ? tr('así salió', 'how it came out') : ''})), bad, h('div.at-pasa', null, again(tr('Repetir', 'Again'), '.h-btn-0'))];
    const mine = !l.out && E.outs[id]?.key === upTo(id) ? E.outs[id].thing : null; if (mine) return [seen(mine, label({meta: tr('así salió', 'how it came out')})), bad, h('div.at-pasa', null, again(tr('Repetir', 'Again'), '.h-btn-0'))];
    if (l.expects && !l.same) return [h('div.at-ve.hueco', null, l.like ? mini(l.like, '.tenue') : h('div.at-mini', null, ic(base(l.expects.type))), h('div.at-ve-t', null, h('b', null, l.into?.title || l.expects.title || ''), h('small', null, l.expects.app ? appMark(l.expects.app) : null, h('span', null, l.like ? tr('será parecido a este', 'it will be like this one') : l.expects.app ? app(l.expects.app) : '')), again(tr('Probar hasta aquí', 'Try up to here')))), bad];
    if (l.args?.some(a => a.value)) return h('dl.at-dl', null, l.args.filter(a => a.value).slice(0, 4).map(a => [h('dt', null, human(a.name)), h('dd', {title: a.value}, a.value)]));
    return bad;
  }};
}
/** Try it for real with what is on the right, up to a step. What comes out stays in its app. */
async function attempt(id) {
  const mine = E, t = E.tries[id] = {busy: true, state: 'running'}; views();
  const given = E.look?.input, r = await post('/try', {doc: E.doc, upto: id, ...(given?.held?.uri ? {uri: given.held.uri} : given?.trigger?.event_id ? {event_id: given.trigger.event_id} : {})});
  const over = (error, run) => { if (mine !== E) return; for (const s of run?.steps || []) if (s.held && s.state === 'done') E.outs[s.id] = {key: upTo(s.id), thing: s.held}; E.tries[id] = {error}; look().then(views); };
  if (!r.ok) return over(said(r)); if (!r.run) return over(T(r.says) || tr('No hay con qué probarlo', 'There is nothing to try it with'));
  for (let run = r.run; mine === E;) {
    if (!['queued', 'running'].includes(run.state)) {
      if (run.state === 'input') return ask(run, () => over(''));
      return over(run.state === 'failed' ? T(run.error) || tr('Ha fallado', 'It failed') : '', run);
    }
    if (t.state !== run.state) { t.state = run.state; views(); }
    const next = await get(`/run?id=${run.id}&wait=4`); if (!next.ok) return over(said(next)); run = next.run;
  }
}
async function ask(run, then) {
  const {ask: form} = await import('/ui/desk_text.js'), asks = run.asks || run.steps[run.at]?.asks || [];
  const v = await form(T(run.steps[run.at]) || T(run.name), asks.map(a => ({name: a.arg, label: T(a.label) || a.arg, value: a.default ?? ''})), {ok: tr('Seguir', 'Go on')});
  if (v) { const r = await post('/decide', {run: run.id, decision: 'answer', args: v}); if (!r.ok) notice(said(r), null, {bad: true}); }
  then?.(v);
}

// -- the past and what it has done --------------------------------------------------------------------------------------------------------------------
function tabs() {
  const n = E.runs.length, w = E.runs.filter(r => ['waiting', 'input', 'confirm'].includes(r.state)).length, tab = (k, t, c) => h('button.is-plain', {type: 'button', role: 'tab', 'aria-selected': String(E.side === k), onclick: () => { E.side = k; side(); if (k === 'past' && !E.past) past(); }}, t, c ? h('small', null, String(c)) : null);
  const bar = h('div.h-tabs', {role: 'tablist'}, tab('past', tr('Con el pasado', 'Against the past')), E.id ? tab('runs', tr('Historial', 'History'), w || n) : null);
  const old = E.ui.side.querySelector('.h-tabs'); if (old) old.replaceWith(bar); return bar;
}
function side() {
  if (!E.ui) return; const body = h('div.at-lado-c'); body.append(...(E.side === 'runs' ? ran() : was()));
  const top = E.ui.side.querySelector('.at-lado-c')?.scrollTop || 0; E.ui.side.replaceChildren(tabs(), body); body.scrollTop = top;
}
const day = d => new Date(d + 'T12:00:00').toLocaleDateString(lang() === 'es' ? 'es-ES' : 'en-GB', {day: 'numeric', month: 'long'});
function was() {
  const p = E.past, spans = seg([[7, tr('7 días', '7 days')], [30, tr('30 días', '30 days')], [90, tr('90 días', '90 days')]], E.days, n => { E.days = n; past(); }, tr('Cuánto', 'How far'));
  if (!p) return [h('p.at-nada', null, h('span.h-carga', null, tr('Mirando', 'Looking')))];
  if (!p.ok) return [h('p.at-nada', null, said(p))]; if (p.none) return [];
  const max = Math.max(1, ...p.by_day.map(d => d.n)), out = [h('div.at-habria', null, h('b', null, T(p.says)), spans)];
  if (p.total) out.push(h('div.at-barras', {role: 'img', 'aria-label': T(p.says)}, p.by_day.map(d => h('span', {title: `${day(d.day)}: ${d.n}`}, h('i', {style: `--n:${d.n / max}`, 'data-n': d.n ? '' : null}), p.by_day.length < 10 ? h('small', null, tr('DLMXJVS', 'SMTWTFS')[new Date(d.day + 'T12:00:00').getDay()]) : null))));
  if (T(p.note)) out.push(h('p.at-aparte', null, T(p.note)));
  const n = p.left || {}, L = [[n.only, tr('por la condición', 'by the condition')], [n.cooldown, tr('por ir muy seguidas', 'for coming too close')], [n.recent, tr('por lo que acababa de pasar', 'for what had just happened')]].filter(x => x[0]);
  if (L.length) out.push(h('p.at-aparte', null, tr('Se habrían quedado fuera ', 'Left out: ') + L.map(([c, t]) => `${c} ${t}`).join(', ')));
  if (p.total) out.push(h('div.at-corridas', null, p.runs.map(r => { const use = () => { E.input = r.trigger.event_id ? {event_id: r.trigger.event_id} : r.held?.uri ? {uri: r.held.uri} : null; look(); E.ui.chain.scrollIntoView({block: 'start', behavior: 'smooth'}); };
    return h('button.at-cor.is-plain', {type: 'button', onclick: use, title: tr('Verlo con esta', 'See it with this one')}, r.held ? mini(r.held, '.chico') : h('div.at-mini.chico', null, ic(KIND[E.doc.when.on] || 'bolt')), h('span', null, h('b', null, (r.things ? tr(`${r.things.length} cosas juntas`, `${r.things.length} things together`) : '') || r.held?.title || r.trigger.title || T(E.parts?.when)), h('small', null, when(r.trigger.when || r.trigger.ts), r.already ? h('span', null, tr(', ya hecho', ', already done')) : null))); }), p.total > p.runs.length ? h('p.at-aparte', null, tr(`y ${p.total - p.runs.length} más`, `and ${p.total - p.runs.length} more`)) : null));
  return out;
}
function ran() {
  if (!E.runs.length) return [h('p.at-nada', null, tr('Todavía no ha corrido', 'It has not run yet'))];
  return E.runs.map(r => {
    const wide = E.run === r.id, thing = r.held || r.first, bad = r.state === 'failed';
    const act = (d, args) => async () => { const res = await post('/decide', {run: r.id, decision: d, args}); if (!res.ok) notice(said(res), null, {bad: true}); const one = await get('/one?id=' + encodeURIComponent(E.id)); if (E && one.ok) { E.runs = one.runs; side(); } };
    const acts = {waiting: [button(tr('Conservar', 'Keep'), act('keep'), '.h-btn-s.h-btn-1'), button(tr('Descartar', 'Discard'), act('discard'), '.h-btn-s')], input: [button(tr('Completar', 'Fill in'), () => ask(r, () => tick(E.ticks = 2)), '.h-btn-s.h-btn-1'), button(tr('Descartar', 'Discard'), act('discard'), '.h-btn-s')], confirm: [button(tr('Repetir el paso', 'Repeat the step'), act('again'), '.h-btn-s.h-btn-1'), button(tr('Darlo por hecho', 'Take it as done'), act('skip'), '.h-btn-s'), button(tr('Descartar', 'Discard'), act('discard'), '.h-btn-s')],
      failed: r.id.startsWith('log-') ? [] : [button(tr('Reintentar', 'Try again'), act('again'), '.h-btn-s')], discarded: [button(tr('Deshacer', 'Undo'), act('undo'), '.h-btn-s')]}[r.state] || [];
    return h('section.at-run' + (wide ? '.on' : ''), null, h('button.at-cor.is-plain', {type: 'button', 'aria-expanded': String(wide), onclick: () => { E.run = wide ? '' : r.id; side(); }}, thing ? mini(thing, '.chico') : h('div.at-mini.chico', null, ic(KIND[r.trigger?.kind] || 'bolt')),
      h('span', null, h('b', null, thing?.title || r.trigger?.title || when(r.ts)), h('small' + (bad ? '.mal' : ['waiting', 'input', 'confirm'].includes(r.state) ? '.toca' : ''), null, stateName(r.state), h('span', null, ', ' + when(r.ts) + (r.mode === 'trial' ? tr(', de prueba', ', a trial') : r.by === 'person' ? tr(', a mano', ', by hand') : ''))))),
      wide ? h('div.at-run-d', null, h('ol', null, r.steps.map(s => h('li' + (s.state === 'failed' ? '.mal' : ['done', 'skipped'].includes(s.state) ? '' : '.off'), null, ic({done: 'check', skipped: 'check', failed: 'x', running: 'clock', waiting: 'eye'}[s.state] || 'more'), h('span', null, T(s), s.error ? h('em', null, T(s.error)) : null, s.note ? h('small', null, s.order ? h('a', {href: '#hub/orders'}, T(s.note)) : T(s.note)) : null), s.ms > 900 ? h('small', null, lasts(s.ms / 1000)) : null))),
        r.error && !r.steps.some(s => s.error) ? h('p.at-mal.mal', null, T(r.error)) : null, r.held?.uri && r.held.uri !== r.first?.uri ? seen(r.held, label({})) : null) : null, acts.length && (wide || r.state !== 'discarded' && r.state !== 'failed') ? h('div.at-pasa', null, acts) : null);
  });
}
