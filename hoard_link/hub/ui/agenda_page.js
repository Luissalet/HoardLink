// The agenda of «Agenda y resumen»: the dates of every app, of the calendar and of the calendars from outside in one place, and
// what is done with them: write one down, move it, finish it, find time for it (GET /api/agenda, docs/facets/agenda.md).
// Hours are drawn as the Hub gives them (`wall`): the browser converts no zone.
import {api, appName, bus, button, choice, dialog, el, empty, field, heading, input, keep, node, notice, openThing, said, segment, sure, text, tr} from '/ui/page_parts.js';

const ROUTE = '/api/agenda';
const S = {view: 'list', day: '', today: '', items: [], holidays: {}, errors: []};
let box = null, tools = null, sheet = null, note = null, turn = 0, was = '', asked = '';
try { const kept = localStorage.getItem('hub.agenda.view'); if (['list', 'week', 'month'].includes(kept)) S.view = kept; } catch (_) { /* the list */ }

const dateOf = day => { const [y, m, d] = day.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
const dayOf = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const plus = (day, n) => { const date = dateOf(day); date.setDate(date.getDate() + n); return dayOf(date); };
const local = () => tr('es-ES', 'en-GB');
const long = day => { const name = day === S.today ? tr('Hoy', 'Today') : day === plus(S.today, 1) ? tr('Mañana', 'Tomorrow') : ''; const date = dateOf(day).toLocaleDateString(local(), {weekday: 'long', day: 'numeric', month: 'long'}); return name ? `${name}, ${date}` : date[0].toUpperCase() + date.slice(1); };
const hours = item => item.all_day ? tr('todo el día', 'all day') : [item.wall.start, item.wall.end].filter(Boolean).map(value => value.slice(11, 16)).join('–');
const spoken = start => start.length > 10 ? `${long(start.slice(0, 10))}, ${start.slice(11, 16)}` : long(start);
const range = () => {
  const day = S.day || S.today || dayOf(new Date());
  if (S.view === 'week') { const from = plus(day, -((dateOf(day).getDay() + 6) % 7)); return [from, plus(from, 6)]; }
  if (S.view === 'month') { const first = day.slice(0, 8) + '01', from = plus(first, -((dateOf(first).getDay() + 6) % 7)); return [from, plus(from, 41)]; }
  return [day, plus(day, 29)];
};

export function mount(root) {
  box = el('section', 'pg-section'); tools = el('div', 'tab-tools'); note = el('div'); sheet = el('div'); was = '';
  const words = input('text', '', {placeholder: tr('Dentista el 29 a las 17:30', 'Dentist on the 29th at 17:30'), maxLength: 300, required: true});
  words.setAttribute('aria-label', tr('Qué y cuándo', 'What and when'));
  const form = el('form', 'tab-tools pg-sentence'), add = el('button', 'primary small', tr('Apuntar', 'Write down'));
  form.append(words, add);
  form.onsubmit = async event => {
    event.preventDefault(); add.disabled = true;
    const read = await api(ROUTE + '/parse', {text: words.value.trim()}).catch(() => null);
    add.disabled = false;
    if (away(read)) { create({title: words.value.trim(), start: S.today || dayOf(new Date()), places: []}); words.value = ''; return; }      // nobody to read the sentence: its fields are filled in by hand, and it is sent later
    if (!read?.ok) { notice(said(read), {bad: true}); return; }
    words.value = '';
    create(read);
  };
  sheet.append(empty(tr('Cargando…', 'Loading…')));
  box.append(heading(tr('Agenda', 'Agenda')), form, tools, note, sheet);
  root.append(box);
  arrive(words); load();
  keep(box, load, 60);
  const moved = () => { if (!box?.isConnected || !root.isConnected) removeEventListener('hashchange', moved); else if (location.hash.startsWith('#hub/today?')) { arrive(words); load(); } };
  addEventListener('hashchange', moved);
  const again = () => { if (box !== null && box.isConnected) { was = ''; load(); } else { bus.removeEventListener('lang', again); bus.removeEventListener('sphere', again); } };
  bus.addEventListener('lang', again); bus.addEventListener('sphere', again);
}

export async function load() {
  const mine = ++turn, [from, to] = range(), sphere = document.documentElement.dataset.sphere || '';
  const answer = await api(`${ROUTE}?` + new URLSearchParams({from, to, ...(sphere ? {sphere} : {})})).catch(() => null);
  if (mine !== turn || !box?.isConnected) return;
  if (!answer?.ok) { sheet.replaceChildren(empty(said(answer))); return; }
  S.today = answer.today; S.items = answer.items; S.holidays = answer.holidays || {}; S.errors = answer.errors || [];
  const signature = JSON.stringify([S.view, S.day, answer.items, S.holidays, tr('es', 'en')]);
  if (signature === was) return;
  was = signature;
  paint();
  if (asked) { const item = S.items.find(one => String(one.id) === asked); asked = ''; if (item) show(item); }
}
/** #hub/today?d=2026-12-24&v=week&i=<id> opens a day, a view and one of its things; &new=<sentence> leaves it written. */
function arrive(words) {
  const q = new URLSearchParams((/^#hub\/today\?(.*)$/.exec(location.hash) || [])[1] || '');
  if (![...q].length) return;
  if (/^\d{4}-\d\d-\d\d$/.test(q.get('d') || '')) S.day = q.get('d');
  if (['list', 'week', 'month'].includes(q.get('v'))) S.view = q.get('v');
  asked = q.get('i') || '';
  if (q.get('new')) { words.value = q.get('new'); words.focus(); }
  was = '';
}
function step(n) {
  const day = S.day || S.today;
  if (S.view === 'month') { const date = dateOf(day.slice(0, 8) + '01'); date.setMonth(date.getMonth() + n); S.day = dayOf(date); } else S.day = plus(day, n * (S.view === 'week' ? 7 : 30));
  load();
}
function paint() {
  const [from, to] = range(), month = dateOf(S.day || S.today).toLocaleDateString(local(), {month: 'long', year: 'numeric'});
  const short = day => dateOf(day).toLocaleDateString(local(), {day: 'numeric', month: 'short'});
  tools.replaceChildren(segment(tr('Vista', 'View'), [['list', tr('Lista', 'List')], ['week', tr('Semana', 'Week')], ['month', tr('Mes', 'Month')]], S.view, view => { S.view = view; try { localStorage.setItem('hub.agenda.view', view); } catch (_) { /* this visit */ } load(); }),
    named(button('‹', () => step(-1), 'ghost small'), tr('Antes', 'Before')), button(tr('Hoy', 'Today'), () => { S.day = ''; load(); }, 'ghost small'), named(button('›', () => step(1), 'ghost small'), tr('Después', 'After')),
    el('b', '', S.view === 'month' ? month[0].toUpperCase() + month.slice(1) : `${short(from)} – ${short(to)}`), el('span', 'spacer'),
    button(tr('Anuario', 'Yearbook'), () => { location.href = '/yearbook'; }, 'ghost small'), button(tr('Calendarios y horario', 'Calendars and hours'), settings, 'ghost small'));
  const quiet = S.errors.map(one => one.name || one.app || one.id).filter(Boolean);
  note.replaceChildren(...quiet.length ? [empty(tr('Sin respuesta de: ', 'No answer from: ') + quiet.join(', '))] : []);
  const days = new Map();
  for (const item of S.items) {
    let day = item.wall.start.slice(0, 10); const end = (item.wall.end || item.wall.start).slice(0, 10);
    for (let n = 0; n < 60 && day <= end; n++, day = plus(day, 1)) if (day >= from && day <= to) days.set(day, [...days.get(day) || [], item]);
  }
  sheet.replaceChildren(S.view === 'month' && matchMedia('(min-width: 721px)').matches ? grid(from, days) : byDay(from, to, days));
}
const away = answer => !answer?.ok && Boolean(window.hoardOffline) && !window.hoardOffline.online;
const named = (made, label) => { made.setAttribute('aria-label', label); return made; };
const free = day => text(S.holidays[day]?.name || S.holidays[day]);

function byDay(from, to, days) {
  const list = el('div', 'pg-list');
  for (let day = from; day <= to; day = plus(day, 1)) {
    const items = days.get(day) || [], holiday = free(day);
    if (!items.length && S.view !== 'week') continue;
    list.append(node('section', 'pg-card', node('div', 'pg-line', node('div', '', el('b', '', long(day)), holiday ? el('span', 'hint', holiday) : null), named(button('+', () => create({title: '', start: day, all_day: false, places: null}), 'ghost small'), tr(`Apuntar el ${long(day)}`, `Write down on ${long(day)}`))),
      items.length ? node('ul', 'pg-lines', items.map(line)) : null));
  }
  return list.children.length ? list : empty(tr('No hay nada en esos días.', 'There is nothing on those days.'));
}
function line(item) {
  const title = el('a', '', item.title); title.href = '#'; title.onclick = event => { event.preventDefault(); show(item); };
  const facts = [hours(item), appName(item.app_name), item.place, item.detail].filter(Boolean).join(' · ');
  return node('li', item.done ? 'is-over' : '', node('div', 'pg-line', node('div', 'pg-title', node('b', '', title), el('small', '', facts)),
    node('div', 'pg-actions', item.clash ? el('span', 'chip warn', tr('Coincide con otra', 'Clashes')) : null,
      item.can?.includes('done') ? button(item.done ? tr('Reabrir', 'Reopen') : tr('Hecho', 'Done'), () => change(item, {action: item.done ? 'reopen' : 'done'}, item.done ? tr('Reabierto', 'Reopened') : tr('Hecho', 'Done'))) : null)));
}
function grid(from, days) {
  const table = el('div', 'pg-month'), month = (S.day || S.today).slice(0, 7);
  for (let i = 0; i < 7; i++) table.append(el('div', 'pg-weekday', dateOf(plus(from, i)).toLocaleDateString(local(), {weekday: 'short'})));
  for (let i = 0, day = from; i < 42; i++, day = plus(day, 1)) {
    const items = days.get(day) || [], cell = el('div', 'pg-day' + (day === S.today ? ' is-today' : '') + (day.slice(0, 7) === month ? '' : ' is-other'));
    const number = button(String(Number(day.slice(8))), () => create({title: '', start: day, all_day: false, places: null}), 'ghost small');
    named(number, tr(`Apuntar el ${long(day)}`, `Write down on ${long(day)}`)); if (free(day)) number.title = free(day);
    cell.append(number, ...items.slice(0, 3).map(item => { const made = button((item.all_day ? '' : item.wall.start.slice(11, 16) + ' ') + item.title, () => show(item), 'ghost small'); made.title = `${item.title} · ${appName(item.app_name)}`; return made; }));
    if (items.length > 3) cell.append(button(tr(`y ${items.length - 3} más`, `and ${items.length - 3} more`), () => dialog(long(day), body => body.append(node('ul', 'pg-lines', items.map(line)))), 'ghost small'));
    table.append(cell);
  }
  return table;
}

// -- what is done with a date ------------------------------------------------------------------------------------------
async function change(item, body, done, close) {
  const answer = await api(ROUTE + '/change', {id: item.id, near: item.start, ...body});
  if (!answer.ok) { notice(said(answer), {bad: true}); return false; }
  close?.(); was = ''; await load();
  notice(done, answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : {});
  return true;
}
async function undo(token) { const answer = await api(ROUTE + '/undo', {undo: token}); if (!answer.ok) notice(said(answer), {bad: true}); was = ''; await load(); }
const REPEATS = [['', 'No se repite', 'Does not repeat'], ['FREQ=DAILY', 'Cada día', 'Every day'], ['FREQ=WEEKLY', 'Cada semana', 'Every week'], ['FREQ=MONTHLY', 'Cada mes', 'Every month'], ['FREQ=YEARLY', 'Cada año', 'Every year']];

/** Day, hours and whole day, as four fields that read one value. */
function moment(start, end, whole) {
  const day = input('date', start.slice(0, 10), {required: true}), from = input('time', start.slice(11, 16)), to = input('time', (end || '').slice(11, 16)), all = input('checkbox', whole);
  const turnOff = () => { from.disabled = to.disabled = all.checked; }; all.onchange = turnOff; turnOff();
  return {fields: [field(tr('Día', 'Day'), day), field(tr('Empieza', 'Starts'), from), field(tr('Acaba', 'Ends'), to), node('label', 'pg-check', all, tr('Todo el día', 'All day'))],
    value: () => all.checked || !from.value ? {start: day.value, all_day: true} : {start: `${day.value}T${from.value}`, all_day: false, ...(to.value ? {end: `${to.value < from.value ? plus(day.value, 1) : day.value}T${to.value}`} : {})}};
}
function create(read) {
  dialog(tr('Apuntar en la agenda', 'Write down in the agenda'), async (body, close) => {
    const title = input('text', read.title, {required: true, maxLength: 300}), at = moment(read.start || S.today, read.end, Boolean(read.all_day) || !(read.start || '').includes('T') && Boolean(read.title));
    const place = input('text', read.place || ''), notes = input('textarea', '');
    const places = read.places || (await api(ROUTE + '/parse', {text: tr('cita mañana', 'appointment tomorrow')}).catch(() => null))?.places || [];
    const where = choice(tr('Dónde se guarda', 'Where it is kept'), places.map(one => [one.id, text(one.label)]), read.where || places[0]?.id || '', () => {});
    const rules = REPEATS.map(([id, es, en]) => [id, tr(es, en)]); if (read.rule && !rules.some(([id]) => id === read.rule)) rules.push([read.rule, text(read.repeats) || read.rule]);
    const rule = choice(tr('Se repite', 'Repeats'), rules, read.rule || '', () => {});
    const form = el('form', 'pg-list'), save = el('button', 'primary small', tr('Guardar', 'Save'));
    const wide = made => { made.classList.add('wide'); return made; };
    form.append(node('div', 'pg-fields', wide(field(tr('Qué', 'What'), title)), at.fields, field(tr('Se repite', 'Repeats'), rule), field(tr('Lugar', 'Place'), place), places.length ? field(tr('Dónde se guarda', 'Where it is kept'), where) : null, wide(field(tr('Notas', 'Notes'), notes))),
      (read.clash || []).length ? el('p', 'hint', tr('A esa hora ya hay: ', 'At that time there is already: ') + read.clash.map(one => one.title).join(', ')) : '', node('div', 'pg-actions', save, button(tr('Cancelar', 'Cancel'), close, 'ghost small')));
    form.onsubmit = async event => {
      event.preventDefault(); save.disabled = true;
      const answer = await api(ROUTE + '/add', {title: title.value.trim(), ...at.value(), rule: rule.value, place: place.value.trim(), notes: notes.value.trim(), where: where.value});
      save.disabled = false;
      if (!answer.ok) { notice(said(answer), {bad: true}); return; }
      close(); was = ''; await load();
      notice(tr('Apuntado: ', 'Written down: ') + spoken(answer.start || at.value().start), answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : {});
    };
    body.append(form); if (!read.title) title.focus();
  });
}
function show(item) {
  dialog(item.title, async (body, close) => {
    const can = new Set(item.can || []), own = item.id.startsWith('hub:event:');
    const facts = [[tr('Cuándo', 'When'), [spoken(item.wall.start.slice(0, 10)), hours(item)].join(', ')], [tr('Lugar', 'Place'), item.place], [tr('De', 'From'), item.sources.map(one => appName(one.app_name)).filter((name, i, all) => all.indexOf(name) === i).join(', ')], ['', item.detail]];
    body.append(node('dl', 'pg-facts', facts.filter(([, value]) => value).flatMap(([name, value]) => [el('dt', '', name), el('dd', '', value)])));
    if (item.fixed) body.append(el('p', 'hint', text(item.fixed)));
    const whole = own ? (await api(`${ROUTE}/event?id=${encodeURIComponent(item.id)}`)).event : null;
    const scope = item.series || whole?.rule ? choice(tr('Cambiar', 'Change'), [['one', tr('Solo esta vez', 'Only this time')], ['after', tr('Esta y las siguientes', 'This and the next ones')], ['all', tr('Todas', 'All of them')]], 'one', () => {}) : null;
    const scoped = () => scope ? {scope: scope.value} : {};
    if (can.has('rename') || can.has('move')) {
      const title = input('text', item.title, {required: true, maxLength: 300, disabled: !can.has('rename')}), at = moment(item.wall.start, item.wall.end, item.all_day);
      const place = whole ? input('text', whole.place) : null, notes = whole ? input('textarea', whole.notes) : null;
      const form = el('form', 'pg-list'), before = JSON.stringify(at.value());
      form.append(node('div', 'pg-fields', field(tr('Qué', 'What'), title), can.has('move') ? at.fields : null, place ? field(tr('Lugar', 'Place'), place) : null, notes ? field(tr('Notas', 'Notes'), notes) : null, scope ? field(tr('Cambiar', 'Change'), scope) : null), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
      form.onsubmit = async event => {
        event.preventDefault();
        const moved = JSON.stringify(at.value()) !== before;
        if (whole) { await change(item, {action: 'edit', title: title.value.trim(), place: place.value.trim(), notes: notes.value.trim(), ...(moved ? at.value() : {}), ...scoped()}, tr('Guardado', 'Saved'), close); return; }
        if (title.value.trim() !== item.title && !await change(item, {action: 'rename', title: title.value.trim(), ...scoped()}, tr('Guardado', 'Saved'), moved ? undefined : close)) return;
        if (moved) await change(item, {action: 'move', ...at.value(), ...scoped()}, tr('Movido', 'Moved'), close);
      };
      body.append(form);
    }
    const gaps = el('div', 'pg-list');
    body.append(node('div', 'pg-actions',
      can.has('done') ? button(item.done ? tr('Reabrir', 'Reopen') : tr('Hecho', 'Done'), () => change(item, {action: item.done ? 'reopen' : 'done', ...scoped()}, tr('Hecho', 'Done'), close)) : null,
      item.uri && !own ? button(tr(`Abrir en ${appName(item.app_name)}`, `Open in ${appName(item.app_name)}`), () => openThing(item.uri, item.title)) : null,
      item.kind === 'block' ? null : button(tr('Buscar un rato para ello', 'Find time for it'), () => timeFor(item, gaps, close), 'ghost small'),
      item.sources.some(one => one.sure === false) ? button(tr('Son dos cosas distintas', 'They are two things'), async () => { const other = item.sources.find(one => one.sure === false); const answer = await api(ROUTE + '/apart', {a: item.id, b: other.id, apart: true}); if (!answer.ok) notice(said(answer), {bad: true}); else { close(); was = ''; load(); } }, 'ghost small') : null,
      el('span', 'spacer'), can.has('remove') ? button(tr('Quitar', 'Remove'), async () => { if (own || await sure(tr(`¿Quitar «${item.title}» de ${appName(item.app_name)}?`, `Remove “${item.title}” from ${appName(item.app_name)}?`), tr('Quitar', 'Remove'))) await change(item, {action: 'remove', ...scoped()}, tr('Quitado', 'Removed'), close); }, 'ghost danger small') : null), gaps);
  });
}
async function timeFor(item, gaps, close, minutes, again = false) {
  const form = el('form', 'pg-actions'), lasts = input('number', minutes || item.lasts || 60, {min: 5, max: 2400, step: 5});
  lasts.setAttribute('aria-label', tr('Minutos', 'Minutes'));
  form.append(tr('Me llevará', 'It will take'), lasts, tr('minutos', 'minutes'), el('button', 'small', tr('Buscar', 'Find')));
  form.onsubmit = event => { event.preventDefault(); timeFor(item, gaps, close, Number(lasts.value), again); };
  gaps.replaceChildren(form);
  if (!minutes) return;
  const found = await api(ROUTE + '/when', {id: item.id, near: item.start, title: item.title, minutes, ...(again ? {again} : {})});
  if (!found.ok) { gaps.append(el('p', 'err', said(found))); return; }
  const reserve = async body => {
    const answer = await api(ROUTE + '/place', {id: item.id, near: item.start, title: item.title, minutes, ...(again ? {again} : {}), ...body});
    if (!answer.ok) { notice(said(answer), {bad: true}); return; }
    close(); was = ''; await load(); notice(tr('Reservado', 'Reserved'), answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : {});
  };
  if (found.placed?.length) {
    gaps.append(el('p', 'hint', tr('Ya reservado: ', 'Already reserved: ') + found.placed.map(one => `${spoken(one.start)}–${one.end.slice(11, 16)}`).join('; ')));
    if (!again) { gaps.append(node('div', 'pg-actions', button(tr('Buscar otro rato más', 'Find another time too'), () => timeFor(item, gaps, close, minutes, true)))); return; }
  }
  const rows = (found.slots || []).slice(0, 6).map(slot => node('li', '', node('div', 'pg-line', el('span', '', `${spoken(slot.start)}–${slot.end.slice(11, 16)}`), button(tr('Reservar', 'Reserve'), () => reserve({start: slot.start}), slot.best ? 'primary small' : 'small'))));
  if (!rows.length && found.pieces?.length) rows.push(node('li', '', node('div', 'pg-line', el('span', '', found.pieces.map(slot => `${spoken(slot.start)}–${slot.end.slice(11, 16)}`).join('; ')), button(tr('Reservar los ratos', 'Reserve them'), () => reserve({pieces: found.pieces}), 'primary small'))));
  if (found.short) gaps.append(el('p', 'hint', tr(`Faltan ${found.short} minutos antes de la fecha.`, `${found.short} minutes are missing before the date.`)));
  gaps.append(rows.length ? node('ul', 'pg-lines', rows) : empty(tr('No queda ningún rato libre.', 'There is no free time left.')));
}

// -- calendars from outside, subscriptions and hours ----------------------------------------------------------------------
function settings() {
  dialog(tr('Calendarios y horario', 'Calendars and hours'), async body => {
    const paint = async () => {
      const [outside, feeds, prefs] = await Promise.all([api(ROUTE + '/calendars'), api(ROUTE + '/feeds'), api(ROUTE + '/settings')]);
      const done = async (answer, message) => { if (!answer.ok) { notice(said(answer), {bad: true}); return; } if (message) notice(message); was = ''; load(); await paint(); };
      const address = input('text', '', {placeholder: 'https://… .ics'}), file = input('file', '', {accept: '.ics,text/calendar'}), name = input('text', '');
      const add = el('form', 'pg-list');
      add.append(node('div', 'pg-fields', field(tr('Dirección', 'Address'), address), field(tr('O un archivo .ics', 'Or an .ics file'), file), field(tr('Nombre', 'Name'), name)), node('div', 'pg-actions', el('button', 'small', tr('Añadir calendario', 'Add calendar'))));
      add.onsubmit = async event => { event.preventDefault(); const chosen = file.files[0]; if (!chosen && !address.value.trim()) return; await done(await api(ROUTE + '/calendars/import', {name: name.value.trim(), ...(chosen ? {text: await chosen.text(), name: name.value.trim() || chosen.name.replace(/\.ics$/i, '')} : {url: address.value.trim()})}), tr('Añadido', 'Added')); };
      const share = el('form', 'pg-actions'), title = input('text', '', {placeholder: tr('Mi agenda', 'My calendar'), required: true}); title.setAttribute('aria-label', tr('Nombre de la suscripción', 'Name of the subscription'));
      share.append(title, el('button', 'small', tr('Crear suscripción', 'Create subscription')));
      share.onsubmit = async event => { event.preventDefault(); await done(await api(ROUTE + '/feeds/save', {name: title.value.trim()}), tr('Creada', 'Created')); };
      const region = choice(tr('Festivos de', 'Holidays of'), [['ES', tr('Solo los nacionales', 'Only the national ones')], ...Object.entries(prefs.regions || {})], prefs.region, async value => done(await api(ROUTE + '/settings', {region: value}), tr('Guardado', 'Saved')));
      const times = Object.entries(prefs.hours || {}).flatMap(([sphere, spans]) => spans.map((span, i) => {
        const from = input('time', span.start), to = input('time', span.end), save = async () => { const next = structuredClone(prefs.hours); Object.assign(next[sphere][i], {start: from.value, end: to.value}); await done(await api(ROUTE + '/settings', {hours: next}), tr('Guardado', 'Saved')); };
        from.onchange = to.onchange = save;
        const days = {weekdays: tr('de lunes a viernes', 'Monday to Friday'), weekends: tr('sábado y domingo', 'Saturday and Sunday')}[span.days] || String(span.days);
        for (const [one, label] of [[from, tr('Desde', 'From')], [to, tr('Hasta', 'Until')]]) one.setAttribute('aria-label', `${text(prefs.names?.[sphere]) || sphere}, ${days}: ${label}`);
        return node('li', '', node('div', 'pg-line', el('span', '', `${text(prefs.names?.[sphere]) || sphere}, ${days}`), node('div', 'pg-actions', from, to)));
      }));
      body.replaceChildren(
        el('b', '', tr('Calendarios de fuera', 'Calendars from outside')),
        outside.calendars?.length ? node('ul', 'pg-lines', outside.calendars.map(one => { const seen = input('checkbox', one.shown !== false); seen.onchange = async () => done(await api(ROUTE + '/calendars/edit', {id: one.id, shown: seen.checked}));
          return node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name), el('small', '', [one.events !== undefined ? tr(`${one.events} citas`, `${one.events} events`) : '', text(one.error)].filter(Boolean).join(' · '))), node('div', 'pg-actions', node('label', 'pg-check', seen, tr('Se ve', 'Shown')),
            one.url ? button(tr('Leer otra vez', 'Read again'), async () => done(await api(ROUTE + '/calendars/refresh', {id: one.id}), tr('Leído', 'Read')), 'ghost small') : null, button(tr('Quitar', 'Remove'), async () => done(await api(ROUTE + '/calendars/remove', {id: one.id}), tr('Quitado', 'Removed')), 'ghost danger small')))); })) : empty(tr('Ninguno.', 'None.')), add,
        el('b', '', tr('Ver esta agenda en otro calendario', 'See this agenda in another calendar')),
        feeds.feeds?.length ? node('ul', 'pg-lines', feeds.feeds.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name), el('small', '', one.url)), node('div', 'pg-actions',
          button(tr('Copiar la dirección', 'Copy the address'), async () => { try { await navigator.clipboard.writeText(one.url); notice(tr('Copiada', 'Copied')); } catch (_) { notice(one.url); } }), button(tr('Quitar', 'Remove'), async () => done(await api(ROUTE + '/feeds/remove', {id: one.id}), tr('Quitada', 'Removed')), 'ghost danger small')))))) : '', share,
        el('b', '', tr('Horario en el que buscar ratos libres', 'Hours in which to look for free time')), node('ul', 'pg-lines', times), field(tr('Festivos de', 'Holidays of'), region));
    };
    await paint();
  });
}
