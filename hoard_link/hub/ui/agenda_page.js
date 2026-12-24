// The agenda of «Agenda y resumen»: the dates of every app, of the calendar and of the calendars from outside in one place, and
// what is done with them: write one down, move it, finish it, find time for it (GET /api/agenda, docs/facets/agenda.md).
// Hours are drawn as the Hub gives them (`wall`): the browser converts no zone.
import {api, appIcon, appName, bus, button, choice, dialog, el, empty, field, heading, input, keep, node, notice, openThing, said, segment, sure, text, tr} from '/ui/page_parts.js';
import * as Away from '/ui/agenda_away.js';
import {between, dateOf, dayOf, lastDay, later, local, long as lasts, monday, plus, short} from '/ui/agenda_days.js';
import * as Hours from '/ui/agenda_hours.js';

const ROUTE = '/api/agenda';
const VIEWS = ['list', 'hours', 'week', 'month', 'todo'], phone = matchMedia('(max-width: 720px)');
const S = {view: 'list', day: '', today: '', now: '', items: [], holidays: {}, zones: [], sources: [], late: [], errors: [], prefs: null, off: new Set(), clock: 'auto', until: ''};
let box = null, tools = null, sheet = null, note = null, turn = 0, was = '', asked = '';
try { const kept = localStorage.getItem('hub.agenda.view'); if (VIEWS.includes(kept)) S.view = kept; S.off = new Set(JSON.parse(localStorage.getItem('hub.agenda.off') || '[]')); } catch (_) { /* the list */ }

const long = day => { const name = day === S.today ? tr('Hoy', 'Today') : day === plus(S.today, 1) ? tr('Mañana', 'Tomorrow') : ''; const date = dateOf(day).toLocaleDateString(local(), {weekday: 'long', day: 'numeric', month: 'long'}); return name ? `${name}, ${date}` : date[0].toUpperCase() + date.slice(1); };
const hours = item => item.all_day ? tr('todo el día', 'all day') : [item.wall.start, item.wall.end].filter(Boolean).map(value => value.slice(11, 16)).join('–');
const spoken = start => start.length > 10 ? `${long(start.slice(0, 10))}, ${start.slice(11, 16)}` : long(start);
const range = () => {
  const day = S.day || S.today || dayOf(new Date());
  if (S.view === 'hours' && phone.matches) return [day, plus(day, 2)];
  if (S.view === 'week' || S.view === 'hours') return [monday(day), plus(monday(day), 6)];
  if (S.view === 'month') { const from = monday(day.slice(0, 8) + '01'); return [from, plus(from, 41)]; }
  if (S.view === 'todo') { const today = S.today || dayOf(new Date()); return [plus(today, -14), plus(today, 30)]; }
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
    if (Away.away(read)) { create({title: words.value.trim(), start: S.today || dayOf(new Date()), places: []}); words.value = ''; return; }      // nobody to read the sentence: its fields are filled in by hand, and it is sent later
    if (!read?.ok) { notice(said(read), {bad: true}); return; }
    words.value = '';
    create(read);
  };
  sheet.append(empty(tr('Cargando…', 'Loading…')));
  box.append(heading(tr('Agenda', 'Agenda')), form, tools, note, sheet);
  root.append(box);
  arrive(words); load();
  keep(box, () => Hours.busy ? null : load(), 60);
  const quiet = Away.listen(() => { if (box?.isConnected && root.isConnected) { was = ''; load(); } else quiet(); });
  void Away.tidy();
  api(ROUTE + '/settings').then(answer => { if (answer.ok) { S.prefs = answer; if (S.view === 'hours') { was = ''; load(); } } }).catch(() => {});
  const moved = () => { if (!box?.isConnected || !root.isConnected) removeEventListener('hashchange', moved); else if (location.hash.startsWith('#hub/today?')) { arrive(words); load(); } };
  addEventListener('hashchange', moved);
  const again = () => { if (box !== null && box.isConnected) { was = ''; load(); } else { bus.removeEventListener('lang', again); bus.removeEventListener('sphere', again); } };
  bus.addEventListener('lang', again); bus.addEventListener('sphere', again);
}

export async function load({fresh = false} = {}) {
  const mine = ++turn, [from, to] = range(), sphere = document.documentElement.dataset.sphere || '';
  const asked_ = new URLSearchParams({from, to, clock: S.clock, ...(sphere ? {sphere} : {}), ...(fresh ? {refresh: 1} : {})});
  let [answer, plan] = await Promise.all([api(`${ROUTE}?${asked_}`).catch(() => null), S.view === 'todo' ? api(ROUTE + '/plan').catch(() => null) : null]);
  if (Away.away(answer)) answer = await Away.kept(from, to, sphere) || answer; else void Away.ahead(sphere);
  if (mine !== turn || !box?.isConnected || Hours.busy) return;
  if (!answer?.ok) { was = ''; S.items = []; paintTools(); sheet.replaceChildren(empty(said(answer))); return; }
  answer = Away.over(answer);
  Object.assign(S, {today: answer.today, now: answer.now || '', items: answer.items, holidays: answer.holidays || {}, zones: answer.zones || [], sources: answer.sources || [], errors: answer.errors || [], until: answer.until || '', late: plan?.late || []});
  const signature = JSON.stringify([S.view, S.day, S.clock, answer.items, S.holidays, S.zones, S.late, [...S.off], S.view === 'hours' ? [S.now, phone.matches] : '', tr('es', 'en')]);
  if (signature !== was) { was = signature; paint(); }
  if (asked) { const item = S.items.find(one => String(one.id) === asked); asked = ''; if (item) show(item); }
}
/** #hub/today?d=2026-12-24&v=week&i=<id> opens a day, a view and one of its things; &new=<sentence> leaves it written. */
function arrive(words) {
  const q = new URLSearchParams((/^#hub\/today\?(.*)$/.exec(location.hash) || [])[1] || '');
  if (![...q].length) return;
  if (/^\d{4}-\d\d-\d\d$/.test(q.get('d') || '')) S.day = q.get('d');
  if (VIEWS.includes(q.get('v'))) S.view = q.get('v');
  asked = q.get('i') || '';
  if (q.get('new')) { words.value = q.get('new'); words.focus(); }
  was = '';
}
function step(n) {
  const day = S.day || S.today;
  if (S.view === 'month') { const date = dateOf(day.slice(0, 8) + '01'); date.setMonth(date.getMonth() + n); S.day = dayOf(date); } else S.day = plus(day, n * (S.view === 'week' || S.view === 'hours' && !phone.matches ? 7 : S.view === 'hours' ? 3 : 30));
  load();
}
const shown = () => S.items.filter(item => item.sources.some(one => !S.off.has(one.app)));
function paintTools() {
  const [from, to] = range(), month = dateOf(S.day || S.today || dayOf(new Date())).toLocaleDateString(local(), {month: 'long', year: 'numeric'});
  const brief = day => dateOf(day).toLocaleDateString(local(), {day: 'numeric', month: 'short'}), moves = S.view !== 'todo';
  tools.replaceChildren(segment(tr('Vista', 'View'), [['list', tr('Lista', 'List')], ['hours', tr('Horas', 'Hours')], ['week', tr('Semana', 'Week')], ['month', tr('Mes', 'Month')], ['todo', tr('Por hacer', 'To do')]], S.view, view => { S.view = view; try { localStorage.setItem('hub.agenda.view', view); } catch (_) { /* this visit */ } load(); }),
    ...moves ? [named(button('‹', () => step(-1), 'ghost small'), tr('Antes', 'Before')), button(tr('Hoy', 'Today'), () => { S.day = ''; load(); }, 'ghost small'), named(button('›', () => step(1), 'ghost small'), tr('Después', 'After')),
      el('b', '', S.view === 'month' ? month[0].toUpperCase() + month.slice(1) : `${brief(from)} – ${brief(to)}`)] : [], el('span', 'spacer'),
    ...S.zones.length || S.clock === 'home' ? [button(S.clock === 'home' ? tr('Ver la hora de allí', 'Show the time there') : tr('Ver la hora de casa', 'Show the time at home'), () => { S.clock = S.clock === 'home' ? 'auto' : 'home'; return load(); }, 'ghost small')] : [],
    button(S.off.size ? tr(`Qué se ve (${S.off.size} sin ver)`, `What is shown (${S.off.size} hidden)`) : tr('Qué se ve', 'What is shown'), sources, 'ghost small'),
    button(tr('Anuario', 'Yearbook'), () => { location.href = '/yearbook'; }, 'ghost small'), button(tr('Calendarios y horario', 'Calendars and hours'), settings, 'ghost small'));
}
function paint() {
  const [from, to] = range();
  paintTools();
  const quiet = S.errors.map(one => one.name || one.app || one.id).filter(Boolean);
  note.replaceChildren(...quiet.length ? [empty(tr('Sin respuesta de: ', 'No answer from: ') + quiet.join(', '))] : [], ...S.until ? [empty(tr(`Guardado hasta el ${short(S.until)}`, `Kept until ${short(S.until)}`))] : []);
  if (S.view === 'todo') { sheet.replaceChildren(todo()); return; }
  if (S.view === 'hours') {
    sheet.replaceChildren(Hours.hours({days: Array.from({length: between(from, to) + 1}, (_, n) => plus(from, n)), items: shown(), today: S.today, now: S.now, holidays: S.holidays, zones: S.zones, open: day => Hours.openHours(S.prefs, day)}, acts));
    return;
  }
  const days = new Map();
  for (const item of shown()) {
    let day = item.wall.start.slice(0, 10); const end = lastDay(item);
    for (let n = 0; n < 60 && day <= end; n++, day = plus(day, 1)) if (day >= from && day <= to) days.set(day, [...days.get(day) || [], item]);
  }
  sheet.replaceChildren(S.view === 'month' && matchMedia('(min-width: 721px)').matches ? grid(from, days) : byDay(from, to, days));
}
/** What the pointer does over the hours and the month. */
const acts = {show: item => show(item), day: day => { S.day = day; S.view = 'list'; load(); }, make: at => create({title: '', places: null, ...at}),
  move: async (item, to) => { const scope = await which(item); if (!scope) { was = ''; return load(); } return change(item, {action: 'move', start: to.start, ...(to.end ? {end: to.end} : {}), all_day: to.all_day, clock: S.clock, scope}, tr('Movido: ', 'Moved: ') + spoken(to.start)); },
  reserve: (item, start, size) => reserve(item, {start, minutes: size, clock: S.clock})};
/** Which ones of a repetition. */
const which = item => !item.rule && !item.series ? Promise.resolve('one') : new Promise(done => {
  let answer = '';
  dialog(tr('Se repite. ¿Qué cambias?', 'It repeats. What do you change?'), (body, close) => body.append(node('div', 'pg-actions', [['one', tr('Solo esta vez', 'Only this time')], ['after', tr('Esta y las siguientes', 'This and the next ones')], ['all', tr('Todas', 'All of them')]].map(([id, label]) => button(label, () => { answer = id; close(); }))))).addEventListener('close', () => done(answer));
});
/** Which apps and calendars are on the page, and reading them all again. */
function sources() {
  dialog(tr('Qué se ve en la agenda', 'What the agenda shows'), body => {
    const rows = S.sources.filter(one => one.items || one.error || S.off.has(one.id) || one.id === 'hub').sort((a, b) => appName(a.name).localeCompare(appName(b.name)));
    body.append(rows.length ? node('ul', 'pg-lines', rows.map(one => {
      const seen = input('checkbox', !S.off.has(one.id));
      seen.onchange = () => { if (seen.checked) S.off.delete(one.id); else S.off.add(one.id); try { localStorage.setItem('hub.agenda.off', JSON.stringify([...S.off])); } catch (_) { /* this visit */ } was = ''; load(); };
      return node('li', '', node('div', 'pg-line', node('label', 'pg-check', seen, one.kind === 'calendar' ? null : appIcon(one.id), appName(one.name) || one.id), el('small', 'hint', one.error ? text(one.error) || tr('No se lee', 'Not read') : one.items ? String(one.items) : '')));
    })) : empty(tr('Nada estos días.', 'Nothing these days.')), node('div', 'pg-actions', button(tr('Volver a leer las apps', 'Read the apps again'), async () => { was = ''; await load({fresh: true}); notice(tr('Leídas', 'Read')); })));
  });
}
// -- what has a date and nobody has done yet ----------------------------------------------------------------------------
const WORK = new Set(['deadline', 'task', 'renewal', 'maintenance', 'followup', 'review', 'exam', 'publish', 'other']);
function todo() {
  const rows = shown().filter(item => WORK.has(item.kind) && item.all_day && !item.done && (item.can?.length || item.minutes)).sort((a, b) => a.wall.start.localeCompare(b.wall.start)), list = el('div', 'pg-list');
  if (S.late.length) list.append(node('section', 'pg-card', el('b', '', tr('No cabe antes de su fecha', 'It does not fit before its date')), node('ul', 'pg-lines', S.late.map(one => node('li', '', node('div', 'pg-line',
    node('div', 'pg-title', el('b', '', one.title), el('small', '', tr(`Faltan ${lasts(one.short)} libres hasta el ${short(one.start)}`, `${lasts(one.short)} free are missing until ${short(one.start)}`))), button(tr('Ver qué mover', 'See what to move'), () => { const item = S.items.find(row => row.id === one.id); dialog(one.title, (body, close) => { const gaps = el('div', 'pg-list'); body.append(gaps); return timeFor(item || {id: one.id, start: one.start, title: one.title}, gaps, close, one.minutes); }); })))))));
  const next = plus(S.today, 7);
  for (const [name, some] of [[tr('Vencido', 'Overdue'), rows.filter(item => lastDay(item) < S.today)], [tr('Estos siete días', 'These seven days'), rows.filter(item => lastDay(item) >= S.today && lastDay(item) < next)], [tr('Más adelante', 'Later'), rows.filter(item => lastDay(item) >= next)]])
    if (some.length) list.append(node('section', 'pg-card', el('b', '', name), node('ul', 'pg-lines', some.map(item => line(item, true)))));
  return list.children.length ? list : empty(tr('No hay nada pendiente con fecha.', 'Nothing with a date is left to do.'));
}
const named = (made, label) => { made.setAttribute('aria-label', label); return made; };
/** The hour of another place, when a thing starts or ends there. */
const there = item => [item.wall.start_there && `${item.wall.start_there.slice(11, 16)} ${tr('en', 'in')} ${item.wall.start_place}`, item.wall.end_there && `${tr('llega', 'arrives')} ${item.wall.end_there.slice(11, 16)} ${tr('en', 'in')} ${item.wall.end_place}`].filter(Boolean).join(', ');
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
function line(item, dated = false) {
  const title = el('a', '', item.title); title.href = '#'; title.onclick = event => { event.preventDefault(); show(item); };
  const facts = [dated ? short(item.wall.start) : hours(item), there(item), item.minutes ? lasts(item.minutes) : '', appName(item.app_name), item.place, item.detail, item.waits ? tr('sin enviar', 'not sent yet') : ''].filter(Boolean).join(' · ');
  return node('li', item.done ? 'is-over' : '', node('div', 'pg-line', node('div', 'pg-title', node('b', '', title), el('small', '', facts)),
    node('div', 'pg-actions', item.clash?.length ? el('span', 'chip warn', tr('Coincide con otra', 'Clashes')) : null,
      dated ? button(tr('¿Cuándo?', 'When?'), () => show(item, true), 'ghost small') : null, dated && item.can?.includes('move') && !item.rule ? button(tr('Mañana', 'Tomorrow'), () => change(item, {action: 'move', start: plus(S.today, 1), all_day: true, clock: S.clock}, tr('Para mañana', 'For tomorrow')), 'ghost small') : null,
      item.can?.includes('done') ? button(item.done ? tr('Reabrir', 'Reopen') : tr('Hecho', 'Done'), () => change(item, {action: item.done ? 'reopen' : 'done'}, item.done ? tr('Reabierto', 'Reopened') : tr('Hecho', 'Done'))) : null)));
}
function grid(from, days) {
  const table = el('div', 'pg-month'), month = (S.day || S.today).slice(0, 7);
  for (let i = 0; i < 7; i++) table.append(el('div', 'pg-weekday', dateOf(plus(from, i)).toLocaleDateString(local(), {weekday: 'short'})));
  for (let i = 0, day = from; i < 42; i++, day = plus(day, 1)) {
    const items = days.get(day) || [], cell = el('div', 'pg-day' + (day === S.today ? ' is-today' : '') + (day.slice(0, 7) === month ? '' : ' is-other'));
    const number = button(String(Number(day.slice(8))), () => create({title: '', start: day, all_day: false, places: null}), 'ghost small');
    cell.dataset.cell = day;
    named(number, tr(`Apuntar el ${long(day)}`, `Write down on ${long(day)}`)); if (free(day)) number.title = free(day);
    cell.append(number, ...items.slice(0, 3).map(item => { const made = button((item.all_day ? '' : item.wall.start.slice(11, 16) + ' ') + item.title, () => show(item), 'ghost small'); made.title = `${item.title} · ${appName(item.app_name)}`; made.dataset.id = item.id; return made; }));
    if (items.length > 3) cell.append(button(tr(`y ${items.length - 3} más`, `and ${items.length - 3} more`), () => dialog(long(day), body => body.append(node('ul', 'pg-lines', items.map(line)))), 'ghost small'));
    table.append(cell);
  }
  Hours.month(table, S.items, acts);
  return table;
}

// -- what is done with a date ------------------------------------------------------------------------------------------
const DRAWN = {move: body => ({what: 'move', start: body.start, end: body.end, all_day: body.all_day}), done: () => ({what: 'done', done: true}), reopen: () => ({what: 'done', done: false}), remove: () => ({what: 'remove'}), rename: body => ({what: 'rename', title: body.title})};
async function change(item, body, done, close) {
  if (item.waits && String(item.id).startsWith('later:')) { await Away.drop(item.id.slice(6)); close?.(); was = ''; await load(); notice(tr('Quitado', 'Removed')); return true; }      // it never left
  const answer = await api(ROUTE + '/change', {id: item.id, near: item.start, ...body}).catch(() => null);
  if (!answer?.ok) {
    was = ''; load();
    if (answer?.code === 'fixed' && body.start?.length > 10) notice(said(answer), {bad: true, label: tr('Reservar ese rato', 'Reserve that time'), run: () => reserve(item, {start: body.start, minutes: item.minutes || 60, clock: S.clock})}); else notice(said(answer), {bad: true});
    return false;
  }
  Away.waits(answer, DRAWN[body.action] && {id: item.id, ...DRAWN[body.action](body)});
  close?.(); was = ''; await load();
  notice(done + (answer.queued ? tr(', sin enviar', ', not sent yet') : ''), answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : answer.queued ? {label: tr('Deshacer', 'Undo'), run: async () => { await Away.drop(answer.id); was = ''; await load(); }} : {});
  return true;
}
async function undo(token) { const answer = await api(ROUTE + '/undo', {undo: token}); if (!answer.ok) notice(said(answer), {bad: true}); was = ''; await load(); }
/** Keeps a stretch for a thing. Hours of gaps are the ones of home; the ones pointed at are the ones of the page. */
async function reserve(item, body, close) {
  const answer = await api(ROUTE + '/place', {...(item.id ? {id: item.id, near: item.start} : {}), title: item.title, ...body}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
  Away.waits(answer, body.start && {what: 'new', title: item.title, kind: 'block', start: body.start, end: later(body.start, body.minutes || 60)});
  close?.(); was = ''; await load(); notice(tr('Reservado', 'Reserved'), answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : {});
}
const ALARMS = [['', 'Sin aviso', 'No reminder'], ['0', 'A la hora', 'On time'], ['10', '10 min antes', '10 min before'], ['30', '30 min antes', '30 min before'], ['60', '1 h antes', '1 h before'], ['1440', 'Un día antes', 'One day before']];
const reminder = value => { const rows = ALARMS.map(([id, es, en]) => [id, tr(es, en)]), at = value?.length ? String(value[0]) : ''; if (!rows.some(([id]) => id === at)) rows.push([at, lasts(Number(at)) + tr(' antes', ' before')]); return choice(tr('Avisar', 'Remind'), rows, at, () => {}); };
const alarms = made => made.value === '' ? [] : [Number(made.value)];
const REPEATS = [['', 'No se repite', 'Does not repeat'], ['FREQ=DAILY', 'Cada día', 'Every day'], ['FREQ=WEEKLY', 'Cada semana', 'Every week'], ['FREQ=WEEKLY;INTERVAL=2', 'Cada dos semanas', 'Every two weeks'], ['FREQ=MONTHLY', 'Cada mes', 'Every month'], ['FREQ=YEARLY', 'Cada año', 'Every year']];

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
    const place = input('text', read.place || ''), person = input('text', read.person || ''), notes = input('textarea', ''), remind = reminder([]), gaps = el('div', 'pg-list');
    const places = read.places || (await api(ROUTE + '/parse', {text: tr('cita mañana', 'appointment tomorrow')}).catch(() => null))?.places || [];
    const where = choice(tr('Dónde se guarda', 'Where it is kept'), places.map(one => [one.id, text(one.label)]), read.where || places[0]?.id || '', () => {});
    const rules = REPEATS.map(([id, es, en]) => [id, tr(es, en)]); if (read.rule && !rules.some(([id]) => id === read.rule)) rules.push([read.rule, text(read.repeats) || read.rule]);
    const rule = choice(tr('Se repite', 'Repeats'), rules, read.rule || '', () => {});
    const form = el('form', 'pg-list'), save = el('button', 'primary small', tr('Guardar', 'Save'));
    const wide = made => { made.classList.add('wide'); return made; };
    form.append(node('div', 'pg-fields', wide(field(tr('Qué', 'What'), title)), at.fields, field(tr('Se repite', 'Repeats'), rule), field(tr('Lugar', 'Place'), place), field(tr('Con quién', 'With whom'), person), field(tr('Avisar', 'Remind'), remind), places.length ? field(tr('Dónde se guarda', 'Where it is kept'), where) : null, wide(field(tr('Notas', 'Notes'), notes))),
      (read.clash || []).length ? el('p', 'hint', tr('A esa hora ya hay: ', 'At that time there is already: ') + read.clash.map(one => one.title).join(', ')) : '', node('div', 'pg-actions', save, button(tr('Buscar un rato', 'Find a time'), () => { if (!title.value.trim()) { title.focus(); return; } return timeFor({title: title.value.trim(), due: read.due ? read.start : null}, gaps, close, read.minutes || undefined); }, 'ghost small'), button(tr('Cancelar', 'Cancel'), close, 'ghost small')), gaps);
    form.onsubmit = async event => {
      event.preventDefault(); save.disabled = true;
      const when = at.value(), answer = await api(ROUTE + '/add', {title: title.value.trim(), ...when, rule: rule.value, place: place.value.trim(), person: person.value.trim(), notes: notes.value.trim(), alarms: alarms(remind), where: where.value, clock: S.clock}).catch(() => null);
      save.disabled = false;
      if (answer?.ok) Away.waits(answer, {what: 'new', title: title.value.trim(), ...when});
      if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
      close(); was = ''; await load();
      notice(tr('Apuntado: ', 'Written down: ') + spoken(answer.start || at.value().start) + (answer.queued ? tr(', sin enviar', ', not sent yet') : ''), answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => undo(answer.undo)} : {});
    };
    body.append(form); if (!read.title) title.focus();
  });
}
function show(item, gapsNow = false) {
  dialog(item.title, async (body, close) => {
    const can = new Set(item.can || []), own = item.id.startsWith('hub:event:');
    const facts = [[tr('Cuándo', 'When'), [spoken(item.wall.start.slice(0, 10)), hours(item)].join(', ')], [tr('Allí', 'There'), there(item)], [tr('Con', 'With'), item.person], [tr('Lugar', 'Place'), item.place], [tr('De', 'From'), item.sources.map(one => appName(one.app_name)).filter((name, i, all) => all.indexOf(name) === i).join(', ')], ['', item.detail], [tr('Coincide con', 'Clashes with'), (item.clash || []).map(id => S.items.find(one => one.id === id)).filter(Boolean).map(one => `${one.title} (${hours(one)})`).join(', ')]];
    body.append(node('dl', 'pg-facts', facts.filter(([, value]) => value).flatMap(([name, value]) => [el('dt', '', name), el('dd', '', value)])));
    if (item.fixed) body.append(el('p', 'hint', text(item.fixed)));
    const whole = own ? (await api(`${ROUTE}/event?id=${encodeURIComponent(item.id)}`)).event : null;
    const scope = item.series || item.rule || whole?.rule ? choice(tr('Cambiar', 'Change'), [['one', tr('Solo esta vez', 'Only this time')], ['after', tr('Esta y las siguientes', 'This and the next ones')], ['all', tr('Todas', 'All of them')]], 'one', () => {}) : null;
    const scoped = () => scope ? {scope: scope.value} : {};
    if (can.has('rename') || can.has('move')) {
      const title = input('text', item.title, {required: true, maxLength: 300, disabled: !can.has('rename')}), at = moment(item.wall.start, item.wall.end, item.all_day);
      const place = whole ? input('text', whole.place) : null, notes = whole ? input('textarea', whole.notes) : null, person = whole ? input('text', whole.person || '') : null, remind = whole ? reminder(whole.alarms) : null;
      const rules = REPEATS.map(([id, es, en]) => [id, tr(es, en)]); if (whole?.rule && !rules.some(([id]) => id === whole.rule)) rules.push([whole.rule, tr('A su manera', 'In its own way')]);
      const rule = whole ? choice(tr('Se repite', 'Repeats'), rules, whole.rule || '', () => {}) : null;
      const form = el('form', 'pg-list'), before = JSON.stringify(at.value());
      form.append(node('div', 'pg-fields', field(tr('Qué', 'What'), title), can.has('move') ? at.fields : null, place ? field(tr('Lugar', 'Place'), place) : null, person ? field(tr('Con quién', 'With whom'), person) : null, rule ? field(tr('Se repite', 'Repeats'), rule) : null, remind ? field(tr('Avisar', 'Remind'), remind) : null, notes ? field(tr('Notas', 'Notes'), notes) : null, scope ? field(tr('Cambiar', 'Change'), scope) : null), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
      form.onsubmit = async event => {
        event.preventDefault();
        const moved = JSON.stringify(at.value()) !== before;
        if (whole) { const again = rule.value !== (whole.rule || ''); await change(item, {action: 'edit', title: title.value.trim(), place: place.value.trim(), person: person.value.trim(), notes: notes.value.trim(), alarms: alarms(remind), ...(moved ? {...at.value(), clock: S.clock} : {}), ...(again ? {rule: rule.value, scope: 'all'} : scoped())}, tr('Guardado', 'Saved'), close); return; }
        if (title.value.trim() !== item.title && !await change(item, {action: 'rename', title: title.value.trim(), ...scoped()}, tr('Guardado', 'Saved'), moved ? undefined : close)) return;
        if (moved) await change(item, {action: 'move', ...at.value(), clock: S.clock, ...scoped()}, tr('Movido', 'Moved'), close);
      };
      body.append(form);
      const base = item.wall.start.slice(0, 10) > S.today ? item.wall.start.slice(0, 10) : S.today, jump = day => { const n = between(item.wall.start, day), to = value => value ? plus(value, n) + value.slice(10) : ''; return change(item, {action: 'move', start: to(item.wall.start), ...(item.all_day && lastDay(item) === item.wall.start || !item.wall.end ? {} : {end: to(item.wall.end)}), all_day: item.all_day, clock: S.clock, ...scoped()}, tr('Movido: ', 'Moved: ') + spoken(to(item.wall.start)), close); };
      if (can.has('move')) body.append(node('div', 'pg-actions', el('span', 'hint', tr('Pasar a:', 'Move to:')), [[tr('Mañana', 'Tomorrow'), plus(S.today, 1)], [tr('El lunes', 'Monday'), plus(monday(base), 7)], [tr('Una semana más', 'A week later'), plus(base, 7)]].filter(([, day], n, all) => day !== item.wall.start.slice(0, 10) && all.findIndex(one => one[1] === day) === n).map(([label, day]) => button(label, () => jump(day), 'ghost small'))));
    }
    const gaps = el('div', 'pg-list');
    body.append(node('div', 'pg-actions',
      can.has('done') ? button(item.done ? tr('Reabrir', 'Reopen') : tr('Hecho', 'Done'), () => change(item, {action: item.done ? 'reopen' : 'done', ...scoped()}, tr('Hecho', 'Done'), close)) : null,
      item.uri && !own ? button(tr(`Abrir en ${appName(item.app_name)}`, `Open in ${appName(item.app_name)}`), () => openThing(item.uri, item.title)) : null,
      item.kind === 'block' ? null : button(tr('Buscar un rato para ello', 'Find time for it'), () => timeFor(item, gaps, close), 'ghost small'),
      item.sources.some(one => one.sure === false) ? button(tr('Son dos cosas distintas', 'They are two things'), async () => { const other = item.sources.find(one => one.sure === false); const answer = await api(ROUTE + '/apart', {a: item.id, b: other.id, apart: true}); if (!answer.ok) notice(said(answer), {bad: true}); else { close(); was = ''; load(); } }, 'ghost small') : null,
      el('span', 'spacer'), can.has('remove') ? button(tr('Quitar', 'Remove'), async () => { if (own || await sure(tr(`¿Quitar «${item.title}» de ${appName(item.app_name)}?`, `Remove “${item.title}” from ${appName(item.app_name)}?`), tr('Quitar', 'Remove'))) await change(item, {action: 'remove', ...scoped()}, tr('Quitado', 'Removed'), close); }, 'ghost danger small') : null), gaps);
    if (gapsNow) timeFor(item, gaps, close, item.minutes || undefined);
  });
}
/** Free time for a thing before its date: in one go, in pieces, after it, or by moving what is in the way. What it takes is remembered. */
async function timeFor(item, gaps, close, wanted, again = false) {
  const form = el('form', 'pg-actions'), size = input('number', wanted || item.minutes || item.lasts || 60, {min: 5, max: 2400, step: 5});
  size.setAttribute('aria-label', tr('Minutos', 'Minutes'));
  form.append(tr('Me llevará', 'It will take'), size, tr('minutos', 'minutes'), el('button', 'small', tr('Buscar', 'Find')), ...[15, 30, 60, 120, 240].map(n => button(lasts(n), () => find(n), 'ghost small')));
  const find = async n => {
    if (item.id && n !== item.minutes) { const key = await api(ROUTE + '/lasts', {id: String(item.id).split('@')[0], minutes: n}).catch(() => null); if (key?.ok) item.minutes = n; }
    return timeFor(item, gaps, close, n, again);
  };
  form.onsubmit = event => { event.preventDefault(); find(Number(size.value)); };
  gaps.replaceChildren(form);
  if (!wanted) return;
  const asked_ = {...(item.id ? {id: item.id, near: item.start} : {}), title: item.title, minutes: wanted, ...(item.due ? {due: item.due} : {}), ...(again ? {again} : {})};
  const found = await api(ROUTE + '/when', asked_).catch(() => null);
  if (!found?.ok) { gaps.append(el('p', 'err', said(found))); return; }
  const place = body => reserve(item, {minutes: wanted, clock: 'home', ...(again ? {again} : {}), ...body}, close);
  const at = slot => slot.wall || slot, spell = slot => `${spoken(at(slot).start)}–${at(slot).end.slice(11, 16)}`;
  const kept = (found.placed || []).filter(one => !one.done);
  if (kept.length) gaps.append(el('p', 'hint', tr('Ya reservado: ', 'Already reserved: ') + kept.map(spell).join('; ')));
  if (kept.length && found.left === 0 && !again) { gaps.append(node('div', 'pg-actions', button(tr('Buscar otro rato más', 'Find another time too'), () => timeFor(item, gaps, close, wanted, true)))); return; }
  const row = (words, label, run, best, more) => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('span', '', words), more ? el('small', '', more) : null), button(label, run, best ? 'primary small' : 'small')));
  const rows = (found.slots || []).slice(0, 6).map(slot => row(spell(slot), tr('Reservar', 'Reserve'), () => place({start: slot.start, minutes: slot.minutes || wanted}), slot.best, slot.mode ? text(slot.mode.name || slot.mode) : slot.away || ''));
  if (!rows.length && found.pieces?.length) rows.push(row(found.pieces.map(spell).join('; '), found.short ? tr('Reservar lo que hay', 'Reserve what there is') : tr('Reservar los ratos', 'Reserve them'), () => place({pieces: found.pieces.map(slot => ({start: slot.start, minutes: slot.minutes}))}), true, found.short ? '' : tr('Entero no cabe en ningún hueco, a trozos sí', 'It fits in no single gap, but it does in pieces')));
  if (found.short) gaps.append(el('p', 'hint', found.free ? tr(`Hay ${lasts(found.free)} libres y faltan ${lasts(found.short)} antes de la fecha.`, `${lasts(found.free)} are free and ${lasts(found.short)} are missing before the date.`) : tr('No queda ningún rato antes de la fecha.', 'There is no time left before the date.')));
  if (!found.slots?.length && found.after) rows.push(row(tr('Después: ', 'After: ') + spell(found.after), tr('Reservar', 'Reserve'), () => place({start: found.after.start, minutes: found.after.minutes || wanted})));
  gaps.append(rows.length ? node('ul', 'pg-lines', rows) : empty(tr('No queda ningún rato libre.', 'There is no free time left.')));
  if (found.could_move?.length) gaps.append(el('b', '', tr('Se puede mover', 'This could move')), node('ul', 'pg-lines', found.could_move.map(one => row(one.title, tr('Moverlo', 'Move it'), async () => { if (await change({id: one.id, start: one.start}, {action: 'move', start: one.to.start, end: one.to.end, all_day: false, clock: 'home'}, tr('Movido: ', 'Moved: ') + spoken(one.to.start))) await timeFor(item, gaps, close, wanted, again); }, false, `${spoken(one.start)} → ${spoken(one.to.start)}`))));
}

// -- calendars from outside, subscriptions and hours ----------------------------------------------------------------------
const settings = async () => (await import('/ui/agenda_share.js')).open({sources: S.sources, items: S.items, changed: prefs => { if (prefs) S.prefs = prefs; was = ''; return load(); }});
