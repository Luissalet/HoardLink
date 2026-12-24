// «Atajos»: what runs on its own or with a button. Written from a sentence or by its parts, tried without doing anything,
// run, switched on and off, and what each time left (GET /api/shortcuts, docs/commons/shortcuts.md). The rules and the
// schedules are in their own pages, beside this one.
import {api, button, choice, dialog, el, empty, field, input, keep, many, node, notice, openThing, said, sure, text, tr, when} from '/ui/page_parts.js';

const ROUTE = '/api/shortcuts';
let root = null, list = null, runsBox = null, gallery = null, catalogue = null, was = '', turn = 0;
const STATE = {queued: ['en cola', 'queued'], running: ['en marcha', 'running'], waiting: ['espera tu respuesta', 'waits for your answer'], input: ['falta un dato', 'lacks a detail'],
  confirm: ['no se sabe si se hizo', 'not known whether it was done'], done: ['hecho', 'done'], failed: ['falló', 'failed'], skipped: ['no hacía falta', 'not needed'], discarded: ['descartado', 'discarded'], cancelled: ['cancelado', 'cancelled'], undone: ['deshecho', 'undone']};
const PLACES = [['home', 'En la Mesa', 'On the Desk'], ['palette', 'En Ctrl K de las apps', 'In Ctrl K of the apps'], ['phone', 'En el móvil', 'On the phone']];

export function mount(box) {
  root = box; list = el('div', 'pg-list'); runsBox = el('div'); gallery = el('details', 'examples');
  const sentence = input('text', '', {placeholder: tr('Cuando archive una factura en Kafka, avísame', 'When I file an invoice in Kafka, tell me'), maxLength: 500, required: true});
  sentence.setAttribute('aria-label', tr('Qué quieres que se haga solo', 'What you want done on its own'));
  const form = el('form', 'tab-tools pg-sentence'), write = el('button', 'primary small', tr('Escribir el atajo', 'Write the shortcut'));
  form.append(sentence, write, button(tr('Empezar de cero', 'Start from nothing'), () => edit({name: '', when: {on: 'button'}, with: null, only: [], steps: [], result: 'do', places: [], on: false}), 'ghost small'));
  form.onsubmit = async event => {
    event.preventDefault(); write.disabled = true;
    const answer = await api(ROUTE + '/write', {text: sentence.value.trim(), lang: tr('es', 'en')});
    write.disabled = false;
    if (!answer.ok) { notice(said(answer), {bad: true}); return; }
    sentence.value = '';
    edit(answer.doc, answer);
  };
  gallery.append(el('summary', '', tr('Para empezar', 'To start with')));
  gallery.addEventListener('toggle', () => { if (gallery.open) loadGallery(); });
  list.append(empty(tr('Cargando…', 'Loading…')));
  procedures = el('div');
  root.replaceChildren(form, runsBox, list, procedures, gallery);
  keep(root, load, 8);
}

/** #hub/shortcuts?run=…: what one time left, from a notice. */
async function fromAddress() {
  const id = new URLSearchParams((/^#hub\/shortcuts\?(.*)$/.exec(location.hash) || [])[1] || '').get('run');
  if (!id) return;
  history.replaceState(null, '', '#hub/shortcuts');
  const answer = await api(`${ROUTE}/run?id=${encodeURIComponent(id)}`);
  if (answer.run) dialog(text(answer.run.name), body => body.append(node('ul', 'pg-lines', runLine(answer.run)))); else notice(said(answer), {bad: true});
}
export async function load() {
  if (!list) return;
  fromAddress();
  const mine = ++turn, answer = await api(ROUTE).catch(() => null);
  if (mine !== turn) return;
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  paintProcedures(answer.procedures || []);
  const signature = JSON.stringify([answer.shortcuts.filter(one => one.store === 'shortcuts'), answer.waiting, answer.going, answer.failed, tr('es', 'en')]);
  if (signature === was) return;
  was = signature;
  const own = answer.shortcuts.filter(one => one.store === 'shortcuts');
  const live = [...answer.waiting || [], ...answer.going || []];
  runsBox.replaceChildren(...live.length ? [node('div', 'pg-card', node('ul', 'pg-lines', live.map(run => runLine(run, true))))] : []);
  list.replaceChildren(...own.length ? own.map(card) : [empty(tr('Aún no hay atajos.', 'There are no shortcuts yet.'))]);
}

/** The procedures of Faustus: run and switched here, written there. */
let procedures = null, wasProcedures = '';
function paintProcedures(rows) {
  const mark = JSON.stringify([rows, tr('es', 'en')]); if (mark === wasProcedures && procedures.children.length === (rows.length ? 1 : 0)) return; wasProcedures = mark;
  const act = async (one, what, inputs) => {
    const answer = await api(ROUTE + '/procedure', {id: one.id, act: what, ...(inputs ? {inputs} : {})}).catch(() => null);
    notice(answer?.ok ? what === 'run' ? tr('En marcha', 'Under way') : what === 'on' ? tr('Encendido', 'On') : tr('Apagado', 'Off') : said(answer), {bad: !answer?.ok}); wasProcedures = ''; await load();
  };
  const run = one => {
    if (!one.params?.length) return act(one, 'run');
    dialog(one.name, (body, close) => {
      const made = one.params.map(row => [row.name || row.id, input('text', row.default ?? '', {required: row.required !== false && row.default === undefined}), row.label ? text(row.label) : row.description || row.name]), form = el('form', 'pg-list');
      form.append(node('div', 'pg-fields', made.map(([, box, label]) => field(label, box))), node('div', 'pg-actions', el('button', 'primary small', tr('Hacerlo', 'Do it'))));
      form.onsubmit = event => { event.preventDefault(); close(); act(one, 'run', Object.fromEntries(made.map(([key, box]) => [key, box.value]))); }; body.append(form);
    });
  };
  procedures.replaceChildren(...rows.length ? [node('article', 'pg-card', el('h3', '', tr('Procedimientos de Faustus', 'Procedures of Faustus')), node('ul', 'pg-lines', rows.map(one => { const on = one.status === 'active';
    return node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name), el('small', '', [one.intent, on ? '' : tr('Apagado', 'Off')].filter(Boolean).join(' · '))), node('div', 'pg-actions', on ? button(tr('Hacerlo ahora', 'Do it now'), () => run(one)) : null, button(on ? tr('Apagar', 'Turn off') : tr('Encender', 'Turn on'), () => act(one, on ? 'off' : 'on'), 'ghost small')))); })))] : []);
}
function card(one) {
  const last = one.last ? tr('Última vez: ', 'Last time: ') + [when(one.last.ts), STATE[one.last.state] ? tr(...STATE[one.last.state]) : ''].filter(Boolean).join(' · ') : '';
  const toggle = button(one.on ? tr('Apagar', 'Turn off') : tr('Encender', 'Turn on'), async () => { await post('/switch', {id: one.id, on: !one.on}); }, one.on ? 'ghost small' : 'small');
  return node('article', 'pg-card' + (one.on ? '' : ' is-off'),
    node('div', 'pg-head', node('div', 'pg-title', el('h3', '', text(one.name)), el('span', '', text(one.says)), last ? el('small', '', last) : null),
      el('span', 'chip ' + (one.on ? 'on' : ''), one.on ? tr('Encendido', 'On') : tr('Apagado', 'Off'))),
    one.problems?.length ? el('p', 'err', one.problems.map(text).join('. ')) : null,
    node('div', 'pg-actions', button(tr('Hacerlo ahora', 'Do it now'), () => run(one)), toggle,
      button(tr('Editar', 'Edit'), async () => { const whole = await api(`${ROUTE}/one?id=${encodeURIComponent(one.id)}`); whole.ok ? edit(whole.shortcut.doc) : notice(said(whole), {bad: true}); }, 'ghost small'),
      button(tr('Duplicar', 'Duplicate'), async () => { const whole = await api(`${ROUTE}/one?id=${encodeURIComponent(one.id)}`); if (!whole.ok) { notice(said(whole), {bad: true}); return; } const doc = structuredClone(whole.shortcut.doc); delete doc.id; delete doc.from_gallery; doc.on = false; doc.name = text(doc.name) + tr(', copia', ', copy'); edit(doc, {}); }, 'ghost small'),
      button(tr('Lo que ha hecho', 'What it did'), () => history(one), 'ghost small'), el('span', 'spacer'),
      button(tr('Borrar', 'Delete'), async () => {
        const answer = await post('/remove', {id: one.id});
        if (answer.ok) notice(tr('Borrado', 'Deleted'), {label: tr('Deshacer', 'Undo'), run: () => post('/restore', {removed: answer.removed})});
      }, 'ghost danger small')));
}
async function post(path, body) {
  const answer = await api(ROUTE + path, body);
  if (!answer.ok) notice(said(answer), {bad: true});
  was = ''; await load();
  return answer;
}

// -- running it --------------------------------------------------------------------------------------------------------
async function run(one, more = {}) {
  const answer = await api(ROUTE + '/run', {id: one.id, ...more});
  if (!answer.ok) { notice(said(answer), {bad: true}); return; }
  if (answer.needs) { ask(one, answer); return; }
  was = ''; load();
  notice(tr('En marcha', 'Under way'));
  const made = await api(`${ROUTE}/run?wait=20&id=${encodeURIComponent(answer.run.id)}`).catch(() => null);
  if (made?.run) { const state = made.run.state; notice(`${text(one.name)}: ${tr(...(STATE[state] || STATE.running))}`, {bad: state === 'failed', ...(state === 'failed' ? {label: tr('Ver', 'See'), run: () => history(one)} : {})}); }
  was = ''; load();
}
function ask(one, needs) {
  dialog(needs.needs === 'thing' ? tr('¿Con qué?', 'With what?') : text(one.name), (body, close) => {
    if (needs.needs !== 'thing') {
      const words = input('textarea', '', {required: true}), form = el('form', 'pg-list');
      form.append(field(tr('Texto', 'Text'), words), node('div', 'pg-actions', el('button', 'primary small', tr('Hacerlo', 'Do it'))));
      form.onsubmit = event => { event.preventDefault(); close(); run(one, {text: words.value}); };
      body.append(form); return;
    }
    const rows = el('ul', 'pg-lines');
    for (const recent of needs.recent || []) rows.append(node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(recent.trigger.title)), el('small', '', text(recent.held?.summary))), button(tr('Con esto', 'With this'), () => { close(); run(one, {uri: recent.trigger.uri}); }))));
    body.append(rows.children.length ? rows : empty(tr('No hay nada de ese tipo.', 'There is nothing of that kind.')));
  });
}
function runLine(run, named = false) {
  const failed = (run.steps || []).find(step => step.state === 'failed'), left = run.result || run.held;
  const what = {waiting: [['keep', tr('Conservar', 'Keep')], ['discard', tr('Descartar', 'Discard')]], confirm: [['again', tr('Repetir', 'Do it again')], ['skip', tr('Saltar', 'Skip')], ['discard', tr('Descartar', 'Discard')]], input: [['discard', tr('Descartar', 'Discard')]]}[run.state] || [];
  return node('li', '', node('div', 'pg-line',
    node('div', 'pg-title', el('b', '', named ? text(run.name) : when(run.ts)), el('small', '', [tr(...(STATE[run.state] || STATE.done)), named ? when(run.ts) : '', text(run.trigger?.title)].filter(Boolean).join(' · ')),
      failed ? el('small', 'err', `${text(failed)}: ${text(failed.error) || text(run.note)}`) : text(run.note) ? el('small', '', text(run.note)) : null),
    node('div', 'pg-actions', left?.uri ? button(tr('Abrir lo que salió', 'Open what came out'), () => openThing(left.uri, text(left.title)), 'ghost small') : null,
      ...what.map(([id, label], i) => button(label, () => post('/decide', {run: run.id, decision: id}), i ? 'ghost small' : 'small')))),
    node('ol', 'pg-steps', (run.steps || []).map(step => el('li', step.state === 'done' ? '' : 'hint', `${text(step)}${STATE[step.state] ? ' · ' + tr(...STATE[step.state]) : ''}`))));
}
function history(one) {
  dialog(text(one.name), async body => {
    const answer = await api(`${ROUTE}/runs?limit=30&id=${encodeURIComponent(one.id)}`);
    body.append(answer.ok && answer.runs.length ? node('ul', 'pg-lines', answer.runs.map(run => runLine(run))) : empty(answer.ok ? tr('Aún no se ha hecho.', 'It has not run yet.') : said(answer)));
  });
}
async function loadGallery() {
  const answer = await api(ROUTE + '/gallery');
  if (!answer.ok) return;
  gallery.querySelector('.pg-list')?.remove();
  gallery.append(node('div', 'pg-list', answer.gallery.map(one => node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(one.name)), el('small', '', text(one.says)), one.lacks?.length ? el('small', 'err', tr('Falta: ', 'Lacks: ') + one.lacks.join(', ')) : null),
    button(tr('Usar este', 'Use this one'), () => { const {id, store, ...doc} = one.doc; return edit({...doc, name: text(doc.name), on: false}); })))));
}

// -- writing it ----------------------------------------------------------------------------------------------------------
const WHEN = [['button', 'Con un botón', 'With a button'], ['time', 'A una hora', 'At a time'], ['thing', 'Cuando entre algo', 'When something arrives'], ['event', 'Cuando pase algo', 'When something happens']];
const OP = [['contains', 'contiene', 'contains'], ['lacks', 'no contiene', 'does not contain'], ['is', 'es', 'is'], ['not', 'no es', 'is not'], ['over', 'más de', 'over'], ['under', 'menos de', 'under'], ['exists', 'tiene algo', 'has something']];
const options = rows => rows.map(([id, es, en]) => [id, tr(es, en)]);

async function edit(start, written = null) {
  catalogue ||= await api(ROUTE + '/catalogue');
  const doc = structuredClone(start), fresh = !doc.id;
  doc.name = text(doc.name); doc.only ||= []; doc.steps ||= []; doc.places ||= [];
  dialog(fresh ? tr('Nuevo atajo', 'New shortcut') : tr('Editar el atajo', 'Edit the shortcut'), (body, close) => {
    const says = el('p', 'hint'), problems = el('p', 'err'), look = el('div', 'pg-list'), form = el('form', 'pg-list');
    let checked = 0, stepNames = [];
    const check = async () => {
      const mine = ++checked, answer = await api(ROUTE + '/check', {doc});
      if (mine !== checked || !answer.ok) return;
      stepNames = answer.parts.steps;
      says.textContent = text(answer.parts.whole);
      problems.textContent = answer.problems.map(text).join('. '); problems.hidden = !problems.textContent;
      form.querySelectorAll('[data-step]').forEach((place, i) => { place.textContent = text(stepNames[i]) || ''; });
    };
    const changed = () => { look.replaceChildren(); check(); };

    const paint = () => {
      const name = input('text', doc.name, {maxLength: 120, required: true}); name.oninput = () => { doc.name = name.value; };
      const on = choice(tr('Cuándo', 'When'), [...doc.when.on ? [] : [['', tr('Elige cuándo', 'Choose when')]], ...options(WHEN)], doc.when.on || '', value => { doc.when = {on: value, ...(value === 'time' ? {at: '09:00'} : value === 'thing' ? {app: catalogue.things[0]?.app, kind: catalogue.things[0]?.kind, change: 'new'} : value === 'event' ? {type: catalogue.events[0]?.type} : {})}; if (value === 'thing') doc.with = null; paint(); changed(); });
      form.replaceChildren(node('div', 'pg-fields', wide(field(tr('Nombre', 'Name'), name)), field(tr('Cuándo', 'When'), on), ...whenFields()),
        node('div', 'pg-fields', withFields()), conditions(), steps(),
        field(tr('Al terminar', 'At the end'), choice(tr('Al terminar', 'At the end'), [['do', tr('Hacerlo todo solo', 'Do everything on its own')], ['propose', tr('Prepararlo y esperar mi sí', 'Prepare it and wait for my yes')]], doc.result || 'do', value => { doc.result = value; changed(); })),
        ['thing', 'event'].includes(doc.when.on) ? field(tr('Como mucho', 'At most'), choice(tr('Como mucho', 'At most'), known([['0', tr('Siempre que pase', 'Every time')], ['600', tr('Una vez cada 10 minutos', 'Once every 10 minutes')], ['3600', tr('Una vez cada hora', 'Once an hour')], ['21600', tr('Una vez cada 6 horas', 'Once every 6 hours')], ['86400', tr('Una vez al día', 'Once a day')]], String(doc.cooldown_s || 0), tr(`Una vez cada ${Math.round((doc.cooldown_s || 0) / 60)} minutos`, `Once every ${Math.round((doc.cooldown_s || 0) / 60)} minutes`)), String(doc.cooldown_s || 0), value => { doc.cooldown_s = Number(value); changed(); })) : el('span'),
        note(),
        doc.when.on === 'button' && doc.id && doc.places.includes('phone') ? node('div', 'pg-actions', el('span', 'hint', `${location.origin}/s/${doc.id}`), button(tr('Copiar la dirección', 'Copy the address'), async () => { try { await navigator.clipboard.writeText(`${location.origin}/s/${doc.id}`); notice(tr('Copiada', 'Copied')); } catch (_) { notice(`${location.origin}/s/${doc.id}`); } }, 'ghost small')) : el('span'),
        doc.when.on === 'button' ? node('div', 'pg-actions', PLACES.map(([id, es, en]) => ticked(tr(es, en), doc.places.includes(id), yes => { doc.places = yes ? [...doc.places, id] : doc.places.filter(place => place !== id); }))) : el('span'),
        says, problems, look,
        node('div', 'pg-actions', el('button', 'primary small', fresh ? tr('Guardar y encender', 'Save and turn on') : tr('Guardar', 'Save')),
          fresh ? button(tr('Guardar apagado', 'Save turned off'), () => save(false)) : null,
          button(tr('Probar sin hacerlo', 'Try without doing it'), tryIt, 'ghost small'), button(tr('Qué habría hecho esta semana', 'What it would have done this week'), pastWeek, 'ghost small'), button(tr('Cancelar', 'Cancel'), close, 'ghost small')));
    };
    const wide = made => { made.classList.add('wide'); return made; };
    const note = () => { const box = input('textarea', doc.note || '', {rows: 2, maxLength: 2000}), more = el('details', 'examples'); box.onchange = () => { doc.note = box.value; }; more.open = Boolean(doc.note); more.append(el('summary', '', tr('Una nota', 'A note')), field(tr('Nota', 'Note'), box)); return more; };
    const ticked = (label, yes, change) => { const box = input('checkbox', yes); box.onchange = () => { change(box.checked); changed(); }; return node('label', 'pg-check', box, label); };
    const bound = (label, holder, key, type = 'text', more = {}) => { const made = input(type, holder[key] ?? '', more); made.onchange = () => { if (made.value === '') delete holder[key]; else holder[key] = type === 'number' ? Number(made.value) : made.value; changed(); }; return field(label, made); };

    function whenFields() {
      const w = doc.when;
      if (w.on === 'time') {
        const kind = w.every ? 'every' : w.month_day ? 'month' : w.date ? 'date' : w.days?.length ? 'days' : 'daily';
        const parts = [field(tr('Con qué frecuencia', 'How often'), choice(tr('Con qué frecuencia', 'How often'), [['daily', tr('Cada día', 'Every day')], ['days', tr('Algunos días', 'Some days')], ['month', tr('Cada mes', 'Every month')], ['date', tr('Un solo día', 'A single day')], ['every', tr('Cada cierto tiempo', 'Every so often')]], kind,
          value => { doc.when = {on: 'time', ...(value === 'every' ? {every: '6h'} : {at: w.at || '09:00'}), ...(value === 'days' ? {days: ['mon']} : value === 'month' ? {month_day: 1} : value === 'date' ? {date: new Date(Date.now() + 864e5).toISOString().slice(0, 10)} : {})}; paint(); changed(); }))];
        if (kind === 'every') parts.push(bound(tr('Cada (6h, 30m)', 'Every (6h, 30m)'), w, 'every')); else parts.push(bound(tr('A las', 'At'), w, 'at', 'time'));
        if (kind === 'month') parts.push(bound(tr('Día del mes (o last)', 'Day of the month (or last)'), w, 'month_day'));
        if (kind === 'date') parts.push(bound(tr('Día', 'Day'), w, 'date', 'date'));
        if (kind === 'days') parts.push(wide(node('div', 'pg-actions', [['mon', 'lunes', 'Monday'], ['tue', 'martes', 'Tuesday'], ['wed', 'miércoles', 'Wednesday'], ['thu', 'jueves', 'Thursday'], ['fri', 'viernes', 'Friday'], ['sat', 'sábado', 'Saturday'], ['sun', 'domingo', 'Sunday']]
          .map(([id, es, en]) => ticked(tr(es, en), w.days.includes(id), yes => { w.days = yes ? [...w.days, id] : w.days.filter(day => day !== id); })))));
        return parts;
      }
      if (w.on === 'thing') return [field(tr('Qué', 'What'), things(w, value => { Object.assign(w, value); changed(); })), field(tr('Cuando', 'When it is'), choice(tr('Cuando', 'When it is'), [['new', tr('sea nuevo', 'new')], ['changed', tr('cambie', 'changed')], ['any', tr('las dos cosas', 'either')]], w.change || 'new', value => { w.change = value; changed(); }))];
      if (w.on === 'event') return [field(tr('Qué pasa', 'What happens'), choice(tr('Qué pasa', 'What happens'), known(catalogue.events.map(one => [one.type, `${text(one.label) || one.type}${one.app_name && one.app !== 'hub' ? ` · ${one.app_name}` : ''}`]), w.type, String(w.type || '').split('|').map(type => text(catalogue.events.find(one => one.type === type)?.label)).find(Boolean)), w.type, value => { w.type = value; changed(); }))];
      return [];
    }
    const known = (rows, value, name = '') => value && !rows.some(([id]) => id === value) ? [[value, name || value], ...rows] : rows;
    /** What the data of an event is called, and its values: «clase», «factura». They are kept as the app says them. */
    const dataName = path => { const last = String(path).split('.').at(-1), said = catalogue.words?.[last]; return said ? tr(...said).replace(/^./, first => first.toUpperCase()) : last; };
    const valueName = value => tr(...(catalogue.values?.[value] || [value, value]));
    const valueOf = said => Object.keys(catalogue.values || {}).find(key => catalogue.values[key].includes(said.trim().toLowerCase())) || said;
    const things = (holder, change) => choice(tr('Qué', 'What'), known(catalogue.things.map(one => [`${one.app}/${one.kind}`, `${text(one.label)} · ${one.app_name}`]), holder.app ? `${holder.app}/${holder.kind}` : ''), holder.app ? `${holder.app}/${holder.kind}` : '', value => { const one = catalogue.things.find(row => `${row.app}/${row.kind}` === value); if (one) change({app: one.app, kind: one.kind, type: one.type}); });
    function withFields() {
      if (doc.when.on === 'thing') return [];
      const from = doc.with?.from || '', rows = [['', tr('Con nada', 'With nothing')], ['things', tr('Con cosas de una app', 'With things of an app')]];
      if (doc.when.on === 'button') rows.push(['selected', tr('Con lo que elija', 'With what I choose')], ['text', tr('Con un texto que escriba', 'With a text I write')]);
      if (doc.when.on === 'event') rows.push(['event', tr('Con lo que trae', 'With what it brings')]);
      rows.push(['one', tr('Con una cosa concreta', 'With one given thing')]);
      const first = catalogue.things[0] || {};
      const parts = [field(tr('Con qué', 'With what'), choice(tr('Con qué', 'With what'), rows, from, value => { doc.with = value ? {from: value, ...(value === 'things' ? {app: first.app, kind: first.kind, type: first.type, since: '7d', as: 'together'} : value === 'selected' ? {type: catalogue.types[0]?.type} : {})} : null; paint(); changed(); }))];
      if (from === 'things') parts.push(field(tr('Cuáles', 'Which'), things(doc.with, value => { Object.assign(doc.with, value); changed(); })),
        field(tr('De cuándo', 'Since when'), choice(tr('De cuándo', 'Since when'), [['', tr('Todas', 'All')], ['last', tr('Desde la última vez', 'Since the last time')], ['1d', tr('Un día', 'One day')], ['7d', tr('Siete días', 'Seven days')], ['30d', tr('Treinta días', 'Thirty days')]], doc.with.since || '', value => { doc.with.since = value; changed(); })),
        field(tr('Cómo', 'How'), choice(tr('Cómo', 'How'), [['together', tr('Todas juntas', 'All together')], ['each', tr('Una a una', 'One by one')]], doc.with.as || 'together', value => { doc.with.as = value; changed(); })));
      if (from === 'one') parts.push(wide(node('div', 'pg-line', el('span', '', doc.with.title || doc.with.uri || tr('Elige la cosa', 'Choose the thing')), button(tr('Elegir', 'Choose'), pickThing, 'small'))));
      if (from === 'selected') parts.push(field(tr('De qué tipo', 'Of what kind'), choice(tr('De qué tipo', 'Of what kind'), catalogue.types.map(one => [one.type, text(one.label)]), doc.with.type, value => { doc.with.type = value; changed(); })));
      return parts;
    }
    /** One thing of any app, by its title. */
    function pickThing() {
      dialog(tr('Elige la cosa', 'Choose the thing'), (body, done) => {
        const find = input('search', '', {placeholder: tr('Buscar por el título', 'Search by title')}), found = el('div'); let turn_ = 0; find.setAttribute('aria-label', find.placeholder);
        const look = async () => {
          const mine = ++turn_, answer = await api(`${ROUTE}/things?` + new URLSearchParams({limit: 24, ...(find.value.trim() ? {q: find.value.trim()} : {})})).catch(() => null); if (mine !== turn_) return;
          const rows = answer?.things || []; found.replaceChildren(rows.length ? node('ul', 'pg-lines', rows.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.title), el('small', '', [text(one.type_label), one.app_name].filter(Boolean).join(' · '))), button(tr('Con esto', 'With this'), () => { doc.with = {from: 'one', uri: one.uri, title: one.title, type: one.type}; done(); paint(); changed(); }, 'small'))))) : empty(tr('Nada con esas palabras.', 'Nothing with those words.')));
        };
        find.oninput = () => { clearTimeout(find.wait); find.wait = setTimeout(look, 220); }; body.append(node('label', 'pg-field', find), found); look();
      });
    }
    function conditions() {
      const box = el('div', 'pg-list');
      const fields = known([['thing.title', tr('El título', 'The title')], ['thing.summary', tr('El resumen', 'The summary')], ['thing.text', tr('El texto', 'The text')], ['thing.app', tr('La app', 'The app')]], '');
      doc.only.forEach((rule, i) => {
        const ofEvent = String(rule.field).startsWith('event.') && ['is', 'not'].includes(rule.op), value = input('text', ofEvent ? valueName(rule.value ?? '') : rule.value ?? '');
        value.onchange = () => { rule.value = ofEvent ? valueOf(value.value) : value.value; changed(); };
        box.append(node('div', 'pg-fields', field(tr('Solo si', 'Only if'), choice(tr('Solo si', 'Only if'), known(fields, rule.field, String(rule.field).startsWith('event.') ? dataName(rule.field) : ''), rule.field, chosen => { rule.field = chosen; changed(); })), field(tr('Condición', 'Condition'), choice(tr('Condición', 'Condition'), options(OP), rule.op, chosen => { rule.op = chosen; changed(); })),
          field(tr('Qué (con comas, cualquiera)', 'What (commas: any of them)'), value), node('div', 'pg-actions', button(tr('Quitar', 'Remove'), () => { doc.only.splice(i, 1); paint(); changed(); }, 'ghost small'))));
      });
      box.append(node('div', 'pg-actions', button(tr('Añadir una condición', 'Add a condition'), () => { doc.only.push({field: 'thing.title', op: 'contains', value: ''}); paint(); }, 'ghost small')));
      return box;
    }
    const WORDS = {write: [['text', 'Qué escribir', 'What to write', 'textarea']], notify: [['title', 'Título', 'Title', 'text'], ['body', 'Texto', 'Text', 'textarea']], faustus: [['text', 'Qué le pides', 'What you ask', 'textarea']], order: [['text', 'Qué encargas', 'What you order', 'textarea']], save: [['folder', 'Carpeta', 'Folder', 'text']], procedure: [['procedure', 'Procedimiento', 'Procedure', 'text']], open: [], tray: []};
    /** A field that only carries on what comes from before says so in words; left empty it means the same. */
    const COMES = {'${result.title}': ['El título de lo que llegue', 'The title of what arrives'], '${result.text}': ['El texto de lo que llegue', 'The text of what arrives']};
    const plain = (label, value) => { const box = COMES[value] && label.querySelector('input, textarea'); if (box) { box.value = ''; box.placeholder = tr(...COMES[value]); } return label; };
    function steps() {
      const box = el('ol', 'pg-lines');
      doc.steps.forEach((step, i) => {
        const about = el('b', '', text(stepNames[i])); about.dataset.step = i;
        const parts = (WORDS[step.do] || []).map(([key, es, en, type]) => wide(plain(bound(tr(es, en), step, key, type), step[key])));
        if (['tool', 'hub'].includes(step.do)) parts.push(...toolFields(step));
        for (const rule of step.do === 'if' ? step.all || [] : []) parts.push(bound(tr('Si el resultado contiene', 'If the result contains'), rule, 'value'));
        box.append(node('li', '', node('div', 'pg-line', about, node('div', 'pg-actions',
          ['make', 'write', 'tool', 'hub', 'procedure'].includes(step.do) ? button(tr('Probar hasta aquí', 'Try up to here'), () => attempt(step), 'ghost small') : null,
          i ? button(tr('Subir', 'Move up'), () => { doc.steps.splice(i - 1, 0, doc.steps.splice(i, 1)[0]); stepNames = []; paint(); changed(); }, 'ghost small') : null,
          button(tr('Quitar', 'Remove'), () => { doc.steps.splice(i, 1); stepNames = []; paint(); changed(); }, 'ghost small'))), parts.length ? node('div', 'pg-fields', parts) : null));
      });
      return node('div', 'pg-list', el('b', '', tr('Qué hace', 'What it does')), box, node('div', 'pg-actions', button(tr('Añadir un paso', 'Add a step'), addStep)));
    }
    /** The data a tool takes, each with its field; a tool of an app may be changed for another of the same. */
    const tools = new Map();
    const toolsOf = owner => { if (!tools.has(owner)) tools.set(owner, api(`${ROUTE}/tools?app=${encodeURIComponent(owner)}`).catch(() => null)); return tools.get(owner); };
    function toolFields(step) {
      const box = el('div', 'pg-fields wide'), owner = step.do === 'hub' ? 'hub' : step.app; step.args ||= {};
      toolsOf(owner).then(answer => {
        const tool = answer?.tools?.find(row => row.name === step.tool), props = tool?.schema?.properties || {}, must = new Set(tool?.schema?.required || []);
        const shown = [...new Set([...Object.keys(props).filter(key => must.has(key) || key in step.args), ...Object.keys(step.args)])], left = Object.keys(props).filter(key => !shown.includes(key));
        const spoken = key => { const words = dataName(key); return words === key ? key.replace(/_/g, ' ').replace(/^./, first => first.toUpperCase()) : words; };
        box.replaceChildren(...shown.map(key => {
          const kind = [props[key]?.type].flat()[0], value = step.args[key];
          if (kind === 'boolean') return ticked(spoken(key), value === true, yes => { step.args[key] = yes; });
          if (props[key]?.enum) return field(spoken(key), choice(spoken(key), [...must.has(key) ? [] : [['', '—']], ...props[key].enum.map(one => [String(one), String(one)])], String(value ?? ''), chosen => { if (chosen === '') delete step.args[key]; else step.args[key] = chosen; changed(); }));
          const made = input(kind === 'number' || kind === 'integer' ? 'text' : 'text', typeof value === 'object' && value !== null ? JSON.stringify(value) : value ?? '');
          made.onchange = () => { const said_ = made.value.trim(); if (!said_) delete step.args[key]; else if (['number', 'integer'].includes(kind) && !isNaN(said_)) step.args[key] = Number(said_); else if (['array', 'object'].includes(kind) && /^[[{]/.test(said_)) { try { step.args[key] = JSON.parse(said_); } catch (_) { step.args[key] = said_; } } else step.args[key] = said_; changed(); };
          return field(spoken(key), made, props[key]?.description?.split('\n')[0].slice(0, 140));
        }), left.length ? field(tr('Otro dato', 'Another field'), choice(tr('Otro dato', 'Another field'), [['', '—'], ...left.map(key => [key, spoken(key)])], '', key => { if (!key) return; step.args[key] = props[key].type === 'boolean' ? true : props[key].default ?? ''; paint(); changed(); })) : '');
      });
      return [box];
    }
    /** Any tool of an app or of the Hub as a step. */
    function addTool(done) {
      dialog(tr('Una herramienta de una app', 'A tool of an app'), (body, close) => {
        const found = el('div'), find = input('search', '', {placeholder: tr('Filtrar', 'Filter')}); let owner = catalogue.apps[0]?.id || 'hub'; find.setAttribute('aria-label', find.placeholder);
        const show = async () => {
          const mine = owner, answer = await toolsOf(mine); if (mine !== owner) return;
          if (!answer?.ok) { found.replaceChildren(empty(said(answer))); return; }
          const wanted = find.value.trim().toLowerCase(), rows = answer.tools.filter(one => !wanted || `${one.name} ${one.description}`.toLowerCase().includes(wanted)).slice(0, 60);
          found.replaceChildren(rows.length ? node('ul', 'pg-lines', rows.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name.replace(/_/g, ' ')), el('small', '', one.description)), button(tr('Añadir', 'Add'), () => { push(owner === 'hub' ? {do: 'hub', tool: one.name, args: {}} : {do: 'tool', app: owner, tool: one.name, args: {}}); close(); done(); }))))) : empty(tr('Nada con esas palabras.', 'Nothing with those words.')));
        };
        find.oninput = show; body.append(node('div', 'pg-fields', field(tr('App', 'App'), choice(tr('App', 'App'), [...catalogue.apps.filter(one => one.id !== 'hub').map(one => [one.id, one.name]), ['hub', 'Hub']], owner, value => { owner = value; found.replaceChildren(empty(tr('Cargando…', 'Loading…'))); show(); })), field(tr('Filtrar', 'Filter'), find)), found); show();
      });
    }
    const push = step => { doc.steps.push({...structuredClone(step), id: 's' + (Math.max(0, ...doc.steps.map(one => Number(String(one.id).slice(1)) || 0)) + 1)}); paint(); changed(); };
    /** Does it for real up to a step, with the last thing that fits, and shows what came out. */
    async function attempt(step) {
      look.replaceChildren(el('p', 'hint', tr('Probando…', 'Trying…'))); look.scrollIntoView({block: 'nearest'});
      const seen = await api(ROUTE + '/preview', {doc}).catch(() => null), given = seen?.input, answer = await api(ROUTE + '/try', {doc, upto: step.id, ...(given?.held?.uri ? {uri: given.held.uri} : given?.trigger?.event_id ? {event_id: given.trigger.event_id} : {})}).catch(() => null);
      if (!answer?.ok || !answer.run) { look.replaceChildren(el('p', answer?.ok ? 'hint' : 'err', answer?.ok ? text(answer.says) || tr('No hay con qué probarlo.', 'There is nothing to try it with.') : said(answer))); return; }
      let made = answer.run; for (let n = 0; n < 150 && ['queued', 'running'].includes(made.state) && look.isConnected; n++) { const next = await api(`${ROUTE}/run?wait=4&id=${encodeURIComponent(made.id)}`).catch(() => null); if (!next?.run) break; made = next.run; }
      const left = made.result?.uri ? made.result : [...made.steps || []].reverse().find(one => one.held?.uri)?.held || made.held;
      look.replaceChildren(node('div', 'pg-card', el('b', '', left?.title && made.state !== 'failed' ? `${tr('Así salió: ', 'How it came out: ')}${text(left.title)}` : tr(...(STATE[made.state] || STATE.done))), node('ol', 'pg-steps', (made.steps || []).map(one => el('li', one.state === 'failed' ? 'err' : '', [text(one), text(one.error)].filter(Boolean).join(': ')))), left?.uri ? button(tr('Abrir', 'Open'), () => openThing(left.uri, text(left.title)), 'small') : null));
    }
    async function addStep() {
      const answer = await api(ROUTE + '/options', {doc, after: doc.steps.at(-1)?.id || ''});
      if (!answer.ok) { notice(said(answer), {bad: true}); return; }
      dialog(tr('Añadir un paso', 'Add a step'), (pick, done) => pick.append(node('div', 'pg-actions', button(tr('Una herramienta de una app…', 'A tool of an app…'), () => addTool(done), 'ghost small')), ...answer.groups.map(group => node('section', 'pg-list', el('b', '', text(group.name)), node('ul', 'pg-lines', group.options.map(one => node('li', '', node('div', 'pg-line',
        node('div', 'pg-title', el('b', '', [text(one.title), one.app ? `· ${catalogue.apps.find(app => app.id === one.app)?.name || one.app}` : ''].filter(Boolean).join(' ')), el('small', '', text(one.detail))),
        button(tr('Añadir', 'Add'), () => { doc.steps.push({...structuredClone(one.step), id: 's' + (Math.max(0, ...doc.steps.map(step => Number(String(step.id).slice(1)) || 0)) + 1)}); done(); paint(); changed(); })))))))));
    }
    async function tryIt() {
      const answer = await api(ROUTE + '/preview', {doc});
      if (!answer.ok) { look.replaceChildren(el('p', 'err', said(answer))); return; }
      const held = answer.input?.held;
      look.replaceChildren(node('div', 'pg-card', el('b', '', held ? tr('Con: ', 'With: ') + text(held.title) : tr('Lo que haría', 'What it would do')), text(answer.stops) ? el('p', 'hint', text(answer.stops)) : null,
        node('ol', 'pg-steps', (answer.steps || []).map((step, i) => el('li', '', [text(stepNames[i]), text(step.says?.title) || text(step.out?.title) || (step.args || []).map(one => text(one.value)).filter(Boolean).join(', '), text(step.note)].filter(Boolean).join(' · '))))));
    }
    async function pastWeek() {
      const answer = await api(ROUTE + '/past', {doc, days: 7});
      look.replaceChildren(node('div', 'pg-card', el('b', '', answer.ok ? text(answer.says) : said(answer)), node('ul', 'pg-steps', (answer.runs || []).slice(0, 10).map(one => el('li', '', [text(one.title || one.trigger?.title), when(one.ts || one.at)].filter(Boolean).join(' · '))))));
    }
    async function save(on) {
      const answer = await api(ROUTE + '/save', {doc: {...doc, on}});
      if (!answer.ok) { problems.hidden = false; problems.textContent = (answer.problems || []).map(text).join('. ') || said(answer); return; }
      close(); notice(tr('Guardado', 'Saved')); was = ''; load();
    }
    form.onsubmit = event => { event.preventDefault(); save(fresh ? true : doc.on); };
    if (written?.missing?.length) body.append(el('p', 'err', tr('No sé hacer: ', 'I cannot do: ') + written.missing.map(text).join(', ')));
    for (const said of written?.notes || []) body.append(el('p', 'err', text(said)));
    body.append(form); paint(); check();
  });
}
