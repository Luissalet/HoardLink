// «Mesa» (Inbox): the things of every app, by project or by day, and how they were another day.
// The arrangement is the Hub's (/api/desk*, docs/facets/desk.md); nothing here changes a thing in its app but its title.
import {api, appIcon, appName, button, choice, dialog, el, empty, field, input, keep, many, node, notice, openThing, said, segment, sure, text, tr, when} from '/ui/page_parts.js';
import * as Matters from '/ui/desk_matters.js';
import * as Thing from '/ui/desk_thing.js';

const ROUTE = '/api/desk', SHOWN = 8, SPAN = 14;
const S = {by: 'project', q: '', app: '', type: '', matter: '', matters: {matters: [], closed: []}, late: new Map(), mode: null, shortcuts: [], wide: false, picking: false, picked: new Set(), things: [], desk: {projects: [], placements: {}, hidden: [], quiet: []}, days: [], until: '', day: '', past: null, ideas: [], open: new Set()};
let box = null, bar = null, tools = null, list = null, tips = null, hand = null, turn = 0, was = '';
try { if (localStorage.getItem('hub.desk.by') === 'day') S.by = 'day'; } catch (_) { /* by project */ }

const plain = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
const local = () => tr('es-ES', 'en-GB');
const dayOf = value => { const date = new Date(value); return isNaN(date) ? '' : `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`; };
const dateOf = day => { const [y, m, d] = day.split('-').map(Number); return new Date(y, m - 1, d); };
const long = day => { if (!day) return tr('Sin fecha', 'No date'); if (day === dayOf(Date.now())) return tr('Hoy', 'Today'); const name = dateOf(day).toLocaleDateString(local(), {weekday: 'long', day: 'numeric', month: 'long'}); return name[0].toUpperCase() + name.slice(1); };
const all = () => S.day ? S.past || [] : S.things;
const off = thing => S.desk.hidden.includes(thing.uri) || S.desk.quiet.includes(`${thing.app}/${thing.kind}`);

/** The projects made here and the ones the apps already use, joined by name; each thing says in which one it is. */
function group() {
  const by = new Map(), names = new Map();
  for (const one of S.desk.projects) { const row = {...one, own: true, things: []}; by.set(one.id, row); for (const name of [one.title, ...one.aliases || []]) names.set(plain(name), row); }
  for (const thing of [...S.things, ...S.past || []]) {
    let row = null;
    if (thing.uri in S.desk.placements) row = by.get(S.desk.placements[thing.uri]) || null;
    else if (thing.project?.title) {
      const key = plain(thing.project.title); row = names.get(key);
      if (!row) { row = {id: 'n:' + key, title: thing.project.title, uri: thing.project.uri || null, own: false, things: []}; by.set(row.id, row); names.set(key, row); }
    }
    thing.in = row && !row.archived ? row : null;
  }
  return [...by.values()].filter(row => !row.archived);
}

export function mount(root) {
  box = root; was = '';
  bar = el('nav', 'pg-days'); bar.setAttribute('aria-label', tr('Días', 'Days')); tools = el('div', 'tab-tools'); tips = el('div', 'pg-tips'); list = el('div', 'pg-list'); hand = el('div', 'pg-hand'); hand.hidden = true;
  box.replaceChildren(tools, bar, tips, hand, list);
  paintTools(); list.append(empty(tr('Cargando…', 'Loading…')));
  keep(bar, load, 60);
  load();
}

export async function load() {
  const mine = ++turn;
  const [things, desk, days, ideas, matters, late, modes, shortcuts] = await Promise.all([api('/api/things?limit=20000'), api(ROUTE), api(`${ROUTE}/timeline?days=${SPAN}${S.until ? '&until=' + S.until : ''}`), api(ROUTE + '/ideas'), api('/api/matters'), api('/api/materials/stale'), api('/api/modes'), api('/api/shortcuts/buttons?place=home')].map(one => one.catch(() => null)));
  if (mine !== turn) return;
  if (!things?.ok || !desk?.ok) { list.replaceChildren(empty(said(things?.ok ? desk : things))); return; }
  const mark = JSON.stringify([things.version, desk, days?.days, ideas?.ideas, S.day, matters?.matters, matters?.closed, late?.items, modes?.active, shortcuts?.buttons, [...Thing.running.keys()], tr('es', 'en')]);
  if (mark === was) return;
  was = mark;
  Object.assign(S, {things: things.things, desk, days: days?.days || S.days, ideas: ideas?.ideas || [], late: new Map((late?.items || []).map(one => [one.result?.uri, one])), mode: modes?.modes?.find(one => one.id === modes.active) || null, shortcuts: shortcuts?.buttons || []});
  if (matters?.ok) S.matters = {matters: matters.matters || [], closed: matters.closed || []};
  if (S.matter && !S.matters.matters.some(one => one.id === S.matter)) S.matter = '';
  paintDays(); paintTips(); paint();
}

// -- the days --------------------------------------------------------------------------------------------------------
function paintDays() {
  const top = Math.max(1, ...S.days.map(one => one.n)), today = dayOf(Date.now());
  const shift = async n => { const last = S.until || today, date = dateOf(last); date.setDate(date.getDate() + n); S.until = dayOf(date) >= today ? '' : dayOf(date); was = ''; await load(); };
  const arrow = (sign, label, n) => { const made = button(sign, () => shift(n), 'ghost small'); made.setAttribute('aria-label', label); return made; };
  const later = arrow('›', tr('Después', 'Later'), SPAN); later.disabled = !S.until;
  bar.replaceChildren(arrow('‹', tr('Antes', 'Before'), -SPAN), ...S.days.map(one => {
    const made = button('', () => goTo(one.day === today ? '' : one.day), 'ghost small'), date = dateOf(one.day);
    const line = el('i', 'pg-day-line'); line.style.setProperty('--v', String(Math.sqrt(one.n / top)));
    made.append(el('small', '', date.toLocaleDateString(local(), {weekday: 'short'})), el('b', '', String(date.getDate())), line);
    made.title = `${long(one.day)}: ${many(one.n, 'cambio', 'cambios', 'change', 'changes')}${one.copy ? tr(', con copia', ', with a backup') : ''}`; made.setAttribute('aria-label', made.title);
    made.setAttribute('aria-pressed', String(one.day === (S.day || today)));
    return made;
  }), later);
  const on = bar.querySelector('[aria-pressed=true]') || later; bar.scrollLeft = on.offsetLeft - bar.offsetLeft - bar.clientWidth / 2 + on.offsetWidth / 2;
}
async function goTo(day) {
  const mine = ++turn;
  if (!day) { S.day = ''; S.past = null; }
  else {
    const answer = await api(`${ROUTE}/at?day=${day}`).catch(() => null);
    if (mine !== turn) return;
    if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
    const now = new Map(S.things.map(one => [one.uri, one]));
    S.day = day; S.past = answer.things.map(one => ({...one, app_name: now.get(one.uri)?.app_name || one.app, type_label: now.get(one.uri)?.type_label}));
  }
  paintDays(); paintTips(); paint();
}

// -- above the list --------------------------------------------------------------------------------------------------
function paintTools() {
  const find = input('search', S.q, {placeholder: tr('Filtrar', 'Filter')}); find.setAttribute('aria-label', tr('Filtrar', 'Filter')); find.oninput = () => { S.q = find.value; paint(); };
  const types = [...new Map(S.things.map(one => [one.type, text(one.type_label) || one.type])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  const apps = [...new Map([...S.things].map(one => [one.app, appName(one.app_name)])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  tools.replaceChildren(
    segment(tr('Orden', 'Order'), [['project', tr('Por proyecto', 'By project')], ['day', tr('Por día', 'By day')]], S.by, by => { S.by = by; try { localStorage.setItem('hub.desk.by', by); } catch (_) { /* until it closes */ } paint(); }),
    find, choice(tr('App', 'App'), [['', tr('Todas las apps', 'All apps')], ...apps], S.app, app => { S.app = app; paint(); }), types.length > 1 ? choice(tr('Clase', 'Kind'), [['', tr('Todas las clases', 'All kinds')], ...types], S.type, type => { S.type = type; paint(); }) : '', el('span', 'spacer'),
    button(S.picking ? tr('Dejar de elegir', 'Stop choosing') : tr('Elegir varias', 'Choose several'), () => { S.picking = !S.picking; S.picked.clear(); paintTools(); paint(); }, 'ghost small'),
    ...S.desk.hidden.length + S.desk.quiet.length ? [button(tr('Quitadas', 'Taken off'), hidden, 'ghost small')] : [], button(tr('Nuevo proyecto', 'New project'), () => name('', title => change('project', {title}, tr('Proyecto creado', 'Project created'))), 'small'));
}
function paintTips() {
  const rows = [];
  if (S.day) rows.push(node('div', 'pg-card', node('div', 'pg-line', el('b', '', tr(`Así estaba al acabar el ${dateOf(S.day).toLocaleDateString('es-ES', {day: 'numeric', month: 'long'})}`, `As it was at the end of ${dateOf(S.day).toLocaleDateString('en-GB', {day: 'numeric', month: 'long'})}`)), button(tr('Volver a hoy', 'Back to today'), () => goTo(''), 'small'))));
  else for (const idea of S.ideas.slice(0, 1)) rows.push(node('div', 'pg-card', node('div', 'pg-line', node('div', 'pg-title', el('b', '', tr(`${idea.uris.length} cosas sueltas parecen de «${idea.title}»`, `${idea.uris.length} loose things look like “${idea.title}”`)), el('small', '', idea.uris.map(uri => S.things.find(one => one.uri === uri)?.title).filter(Boolean).slice(0, 5).join(', '))),
    node('div', 'pg-actions', button(tr('Juntarlas', 'Put together'), () => change('idea', {id: idea.id, accept: true}, tr('Juntas', 'Together')), 'primary small'), button(tr('No', 'No'), () => change('idea', {id: idea.id, accept: false}, tr('No se propondrá más', 'It will not be offered again')), 'ghost small')))));
  if (!S.day) {
    const active = S.mode && limits(S.mode);
    if (active) rows.push(node('div', 'pg-card', node('div', 'pg-line', el('span', '', S.wide ? tr(`Modo ${text(S.mode.name)}: se ve todo`, `Mode ${text(S.mode.name)}: everything is shown`) : tr(`Modo ${text(S.mode.name)}: solo sus cosas`, `Mode ${text(S.mode.name)}: only its things`)), button(S.wide ? tr('Solo las del modo', 'Only the ones of the mode') : tr('Ver todo', 'See everything'), () => { S.wide = !S.wide; paintTips(); paint(); }, 'ghost small'))));
    if (S.shortcuts.length) rows.push(node('div', 'pg-card', node('div', 'pg-actions', el('b', '', tr('Atajos', 'Shortcuts')), S.shortcuts.map(one => { const made = button(text(one.name), () => press(one), 'small'); made.title = text(one.does); return made; }))));
    const making = [...Thing.running.values()]; if (making.length) rows.push(node('div', 'pg-card', el('b', '', tr('En marcha', 'Under way')), node('ul', 'pg-lines', making.map(job => node('li', '', el('span', '', text(job.title) || S.things.find(one => one.uri === job.from?.uri)?.title || ''))))));
    const strip = Matters.strip(S.matters, {on: S.matter, filter: id => { S.matter = id; paintTips(); paint(); }, reload: again, project: (title, uris) => change('project', {title, uris}, tr('Proyecto creado', 'Project created'))}); if (strip) rows.push(strip);
    const late = [...S.late.values()].filter(one => S.things.some(row => row.uri === one.result?.uri));
    if (late.length) rows.push(node('details', 'pg-card', el('summary', '', many(late.length, 'cosa se ha quedado atrás: su origen cambió', 'cosas se han quedado atrás: su origen cambió', 'thing is out of date: its origin changed', 'things are out of date: their origin changed')), node('ul', 'pg-lines', late.slice(0, 20).map(one => node('li', '', node('div', 'pg-line',
      node('div', 'pg-title', el('b', '', one.result.title || one.result.uri), el('small', '', tr('Sale de ', 'It comes from ') + (one.source?.title || ''))), one.can_redo === false ? null : button(tr('Rehacer', 'Do it again'), () => Thing.redo(one.result.uri, again), 'small')))))));
  }
  tips.replaceChildren(...rows);
}
/** A shortcut with a button here, with what is chosen when it takes that, and otherwise with one of the last that fit. */
async function press(one, more = {}) {
  const takes = one.takes, fits = takes ? [...S.picked].map(uri => S.things.find(row => row.uri === uri)).filter(row => row && (!takes.app || row.app === takes.app) && (!takes.kind || row.kind === takes.kind) && (!takes.type || String(row.type).split('/')[0] === takes.type.split('/')[0])) : [];
  const answer = await api('/api/shortcuts/run', {id: one.id, ...(fits.length ? {uri: fits[0].uri} : {}), ...more}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
  if (!answer.needs) { notice(tr('En marcha', 'Under way'), {label: tr('Ver', 'See'), run: () => { location.hash = '#hub/shortcuts?run=' + encodeURIComponent(answer.run?.id || ''); }}); return; }
  dialog(answer.needs === 'thing' ? tr('¿Con qué?', 'With what?') : text(one.name), (body, close) => {
    if (answer.needs !== 'thing') { const words = input('textarea', '', {required: true}), form = el('form', 'pg-list'); form.append(field(tr('Texto', 'Text'), words), node('div', 'pg-actions', el('button', 'primary small', tr('Hacerlo', 'Do it')))); form.onsubmit = event => { event.preventDefault(); close(); press(one, {text: words.value}); }; body.append(form); return; }
    const rows = (answer.recent || []).filter(row => row.held?.uri); body.append(rows.length ? node('ul', 'pg-lines', rows.map(row => node('li', '', node('div', 'pg-line', el('b', '', text(row.held.title)), button(tr('Con esto', 'With this'), () => { close(); return press(one, {uri: row.held.uri}); }))))) : empty(tr('No hay nada con lo que hacerlo.', 'There is nothing to do it with.')));
  });
}
const again = async () => { was = ''; await load(); };
/** What the active mode leaves on the Desk: its kinds, its apps and its projects; without any, everything. */
const limits = mode => mode.home?.types?.length || mode.home?.apps?.length || mode.home?.projects?.length;
const inMode = one => { const home = !S.wide && !S.day && S.mode?.home; return !home || (!home.types?.length || home.types.includes(one.type)) && (!home.apps?.length || home.apps.includes(one.app)) && (!home.projects?.length || home.projects.includes('p:' + one.in?.id) || home.projects.includes(one.in?.id)); };

// -- the things ------------------------------------------------------------------------------------------------------
function paint() {
  const projects = group(), wanted = plain(S.q).split(/\s+/).filter(Boolean), own = new Set(projects.map(row => row.uri).filter(Boolean));
  const matter = !S.day && S.matter ? new Set(S.matters.matters.find(one => one.id === S.matter)?.uris || []) : null;
  const seen = all().filter(one => (wanted.length || matter || !off(one)) && inMode(one) && (!matter || matter.has(one.uri)) && (!S.type || one.type === S.type) && (!S.app || one.app === S.app) && (wanted.length || !own.has(one.uri)) && wanted.every(word => plain(`${one.title} ${one.summary || ''} ${one.app_name}`).includes(word)));
  paintTools.done !== S.things && (paintTools.done = S.things, paintTools());
  const cards = [];
  if (S.by === 'day') {
    const days = new Map(); for (const one of seen) { const day = dayOf(one.touched || one.updated); days.set(day, [...days.get(day) || [], one]); }
    for (const [day, rows] of [...days].sort((a, b) => b[0].localeCompare(a[0]))) cards.push(card('d:' + day, long(day), rows));
  } else {
    const last = row => Math.max(0, ...row.things.map(one => Date.parse(one.touched || one.updated) || 0));
    for (const row of projects) row.things = seen.filter(one => one.in === row);
    for (const row of projects.filter(one => one.things.length || !wanted.length && !S.app && !S.type && !matter && !S.day && !(S.mode && limits(S.mode) && !S.wide)).sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9) || last(b) - last(a))) cards.push(card(row.id, row.title, row.things, row, projects));
    const loose = seen.filter(one => !one.in); if (loose.length) cards.push(card('none', projects.length ? tr('En ningún proyecto', 'In no project') : tr('Tus cosas', 'Your things'), loose));
  }
  handful();
  list.replaceChildren(...cards.length ? cards : [empty(wanted.length || S.app || S.type || matter || S.mode && limits(S.mode) && !S.wide ? tr('Nada con ese filtro.', 'Nothing with that filter.') : S.day ? tr('Ese día no había nada apuntado.', 'Nothing was recorded on that day.') : tr('Aún no hay cosas. Salen aquí cuando se crean en sus apps.', 'There are no things yet. They come out here when they are made in their apps.'))]);
}
function card(id, title, rows, project = null, projects = []) {
  const cut = S.open.has(id) ? rows : rows.slice(0, SHOWN);
  const head = node('div', 'pg-head', node('div', 'pg-title', el('h3', '', title), el('small', '', many(rows.length, 'cosa', 'cosas', 'thing', 'things'))), project && !S.day ? button(tr('Más', 'More'), () => projectMenu(project, projects), 'ghost small') : null);
  return node('article', 'pg-card', head, cut.length ? node('ul', 'pg-lines', cut.map(line)) : null,
    rows.length > cut.length ? button(tr(`Ver ${rows.length - cut.length} más`, `See ${rows.length - cut.length} more`), () => { S.open.add(id); paint(); }, 'ghost small') : null);
}
/** What is done with several at once. */
function handful() {
  const some = [...S.picked].map(uri => S.things.find(one => one.uri === uri)).filter(Boolean), uris = some.map(one => one.uri);
  hand.hidden = !S.picking || Boolean(S.day); if (hand.hidden) return;
  const drop = () => { S.picking = false; S.picked.clear(); paintTools(); paint(); }, projects = group();
  hand.replaceChildren(node('div', 'pg-card', el('b', '', some.length ? many(some.length, 'elegida', 'elegidas', 'chosen', 'chosen') : tr('Marca las cosas que quieras', 'Tick the things you want')), some.length ? node('div', 'pg-actions',
    choice(tr('Proyecto', 'Project'), [['', tr('Pasar a un proyecto…', 'Put in a project…')], ...projects.map(row => [row.id, row.title]), ['+', tr('Uno nuevo…', 'A new one…')], ['-', tr('Ninguno', 'None')]], '', async id => {
      const row = projects.find(item => item.id === id); if (!id) return;
      if (id === '+') { name('', async title => { const done = await change('project', {title, uris}, tr('Proyecto creado', 'Project created')); if (done) drop(); return done; }); return; }
      if (await change('place', {uris, project: row ? row.id : null, title: row && !row.own ? row.title : undefined, uri: row && !row.own ? row.uri : undefined}, row ? tr(`${many(uris.length, 'cosa', 'cosas', 'thing', 'things')} en «${row.title}»`, `${many(uris.length, 'cosa', 'cosas', 'thing', 'things')} in “${row.title}”`) : tr('Fuera del proyecto', 'Out of the project'))) drop();
    }),
    some.length === 2 ? button(tr('Comparar', 'Compare'), () => Thing.compare(some[0].uri, some[1].uri, [some[0].title, some[1].title], tr('Comparar', 'Compare')), 'small') : null,
    button(tr('Asunto', 'Matter'), () => { dialog(tr('Asunto', 'Matter'), (body, close) => body.append(Matters.chooser(S.matters, uris, {reload: again}, () => { close(); drop(); }))); }, 'small'),
    button(tr('Pedir algo con ellas', 'Ask for something with them'), () => { dialog(many(some.length, 'cosa', 'cosas', 'thing', 'things'), (body, close) => body.append(node('p', 'hint', some.map(one => one.title).join(', ')), Thing.asking(some, () => { close(); drop(); }))); }, 'small'),
    button(tr('Quitar de la Mesa', 'Take off the Desk'), async () => { if (await change('hide', {uris}, tr('Quitadas de la Mesa', 'Taken off the Desk'))) drop(); }, 'ghost small')) : null));
}
function line(one) {
  const tick = S.picking && !S.day ? input('checkbox', S.picked.has(one.uri)) : null; if (tick) { tick.setAttribute('aria-label', one.title || one.uri); tick.onchange = () => { if (tick.checked) S.picked.add(one.uri); else S.picked.delete(one.uri); handful(); }; }
  const name = el('a', '', one.title || one.uri); name.href = '#'; name.onclick = event => { event.preventDefault(); openThing(one.uri, one.title); };
  const facts = [text(one.type_label), appName(one.app_name), one.summary, S.by === 'day' ? '' : when(one.touched || one.updated)].filter(Boolean).join(' · ');
  const state = {gone: ['Ya no está', 'It is gone'], changed: ['Ha cambiado después', 'Changed since']}[one.now];
  return node('li', '', node('div', 'pg-line', node('div', 'pg-head', tick, appIcon(one.app), node('div', 'pg-title', one.now === 'gone' ? el('b', '', one.title) : node('b', '', name), el('small', '', facts))),
    node('div', 'pg-actions', state ? el('span', 'chip', tr(...state)) : null, !S.day && S.late.has(one.uri) ? el('span', 'chip warn', tr('Se ha quedado atrás', 'Out of date')) : null, one.now && one.now !== 'same' && one.copy ? button(tr('Recuperar', 'Bring back'), () => recover(one, S.day), 'small') : null,
      S.day ? null : S.picking ? null : button(tr('Más', 'More'), () => menu(one), 'ghost small'))));
}

// -- what is done with them --------------------------------------------------------------------------------------------
async function change(path, body, done) {
  const answer = await api(`${ROUTE}/${path}`, body).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return false; }
  if (done) notice(done, answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => change('undo', {undo: answer.undo})} : {});
  was = ''; await load(); return true;
}
function name(value, then) {
  dialog(value ? tr('Cambiar el nombre', 'Rename') : tr('Nuevo proyecto', 'New project'), (body, close) => {
    const words = input('text', value, {maxLength: 160, required: true}), form = el('form', 'pg-dialog-body');
    form.append(field(tr('Nombre', 'Name'), words), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
    form.onsubmit = async event => { event.preventDefault(); if (await then(words.value.trim()) !== false) close(); };
    body.append(form); setTimeout(() => words.select(), 0);
  });
}
const which = row => row.own ? {id: row.id} : {from: row.title, uri: row.uri || undefined};
function projectMenu(row, projects) {
  dialog(row.title, (body, close) => {
    const go = run => async () => { close(); await run(); }, at = projects.indexOf(row);
    const order = [...projects].sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9)), from = order.indexOf(row);
    const move = n => { const next = [...order]; next.splice(from + n, 0, next.splice(from, 1)[0]); return change('order', {projects: next.map(one => ({...which(one), title: one.title}))}, tr('Cambiado de sitio', 'Moved')); };
    body.append(node('div', 'pg-actions', button(tr('Cambiar el nombre', 'Rename'), go(() => name(row.title, title => change('project', {...which(row), title}, tr('Nombre cambiado', 'Renamed')))), 'small'),
      from > 0 ? button(tr('Subir', 'Move up'), go(() => move(-1)), 'small') : null, from < order.length - 1 && at >= 0 ? button(tr('Bajar', 'Move down'), go(() => move(1)), 'small') : null,
      row.uri ? button(tr('Abrir en su app', 'Open in its app'), go(() => openThing(row.uri, row.title)), 'small') : null,
      button(tr('Quitar el proyecto', 'Remove the project'), go(async () => { if (await sure(tr(`¿Quitar «${row.title}»? Sus cosas se quedan en sus apps, en ningún proyecto.`, `Remove “${row.title}”? Its things stay in their apps, in no project.`), tr('Quitar', 'Remove'))) await change('project', {...which(row), remove: true}, tr('Proyecto quitado', 'Project removed')); }), 'danger small')));
  });
}
async function menu(one) {
  const projects = group(), [answer, past] = await Promise.all([api(`${ROUTE}/versions?uri=${encodeURIComponent(one.uri)}`), api('/api/things/versions?uri=' + encodeURIComponent(one.uri))].map(one_ => one_.catch(() => null)));
  const kept = new Set((past?.versions || []).filter(row => !row.now).map(row => row.revision)), versions = (answer?.versions || []).filter(row => !row.current && !row.gone);
  dialog(one.title, (body, close) => {
    const go = run => async () => { close(); await run(); };
    const pick = choice(tr('Proyecto', 'Project'), [['', tr('Ninguno', 'None')], ...projects.map(row => [row.id, row.title]), ['+', tr('Nuevo…', 'New…')]], one.in?.id || '', async id => {
      close(); const row = projects.find(item => item.id === id);
      if (id === '+') name('', title => change('project', {title, uris: [one.uri]}, tr('Proyecto creado', 'Project created')));
      else await change('place', {uris: [one.uri], project: id || null, title: row && !row.own ? row.title : undefined, uri: row && !row.own ? row.uri : undefined}, row ? tr(`Está en «${row.title}»`, `It is in “${row.title}”`) : tr('Fuera del proyecto', 'Out of the project'));
    });
    const act = {close, reload: again, go: (uri, title) => { const other = S.things.find(row => row.uri === uri); return other ? menu(other) : openThing(uri, title); }};
    body.append(node('div', 'pg-fields', field(tr('Proyecto', 'Project'), pick), Matters.chooser(S.matters, [one.uri], {reload: again}, close, one.title)), node('div', 'pg-actions', button(tr('Abrir', 'Open'), go(() => openThing(one.uri, one.title)), 'primary small'),
      answer?.can_title ? button(tr('Cambiar el título', 'Change the title'), go(() => name(one.title, title => change('title', {uri: one.uri, title}, tr('Título cambiado', 'Title changed')))), 'small') : null,
      button(tr('Quitar de la Mesa', 'Take off the Desk'), go(() => change('hide', {uris: [one.uri]}, tr('Quitada de la Mesa', 'Taken off the Desk'))), 'small'),
      button(tr('No enseñar esta clase', 'Do not show this kind'), go(() => change('hide', {kinds: [`${one.app}/${one.kind}`]}, tr('Esa clase ya no sale', 'That kind no longer shows'))), 'ghost small')));
    Thing.fill(body, one, act, S.late.get(one.uri));
    if (versions.length) body.append(el('strong', '', tr('Como estaba antes', 'As it was before')), node('ul', 'pg-lines', versions.slice(0, 12).map(row => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', when(row.ts)), el('small', '', [row.title !== one.title ? row.title : '', row.summary].filter(Boolean).join(' · '))),
      node('div', 'pg-actions', kept.has(row.revision) ? button(tr('Comparar', 'Compare'), () => Thing.compare(`${one.uri}?revision=${encodeURIComponent(row.revision)}`, one.uri, [when(row.ts), tr('Ahora', 'Now')], one.title), 'ghost small') : null,
        row.copy ? button(tr('Recuperar', 'Bring back'), go(() => recover({...one, can: answer}, row.day)), 'small') : el('span', 'hint', tr('sin copia', 'no backup'))))))));
  });
}
function hidden() {
  const rows = [...S.desk.hidden.map(uri => [{uris: [uri]}, S.things.find(one => one.uri === uri)?.title || uri]),
    ...S.desk.quiet.map(kind => { const one = S.things.find(row => `${row.app}/${row.kind}` === kind); return [{kinds: [kind]}, one ? `${appName(one.app_name)}, ${text(one.type_label)}` : kind]; })];
  dialog(tr('Quitadas de la Mesa', 'Taken off the Desk'), (body, close) => {
    const back = what => async () => { close(); await change('hide', {...what, hidden: false}, tr('De vuelta en la Mesa', 'Back on the Desk')); };
    body.append(node('ul', 'pg-lines', rows.map(([what, label]) => node('li', '', node('div', 'pg-line', el('b', '', label), button(tr('Devolver', 'Put back'), back(what), 'small'))))));
  });
}
/** Never over what there is now: apart, or as changes to keep one by one. */
function recover(one, day) {
  dialog(tr(`Recuperar «${one.title}»`, `Bring back “${one.title}”`), (body, close) => {
    const told = el('p', 'hint', tr('Lo que hay ahora no se toca.', 'What there is now is not touched.')), acts = el('div', 'pg-actions');
    const run = as => async () => {
      acts.replaceChildren(); let job = await api(`${ROUTE}/recover`, {uri: one.uri, day, as}).catch(() => null);
      while (job?.ok && job.state === 'running' && told.isConnected) { told.textContent = text(job.step); await new Promise(next => { setTimeout(next, 700); }); job = await api(`${ROUTE}/recover?id=${job.id}`).catch(() => null); }
      if (!told.isConnected) return;
      if (!job?.ok || job.state === 'failed') { told.className = 'err'; told.textContent = said(job); return; }
      const made = job.result || {}; told.textContent = text(made.note || made.text) || (as === 'proposal' ? tr('Está entre tus decisiones pendientes.', 'It is among your pending decisions.') : tr('Guardada aparte.', 'Saved apart.'));
      if (as === 'proposal') acts.append(button(tr('Ver los cambios', 'See the changes'), () => { close(); location.hash = '#hub/pending_decisions'; }, 'primary small'));
      else if (made.uri) acts.append(button(tr('Abrir', 'Open'), () => openThing(made.uri, one.title), 'primary small'));
      else if (made.folder) acts.append(button(tr('Abrir la carpeta', 'Open the folder'), () => api(`${ROUTE}/recover/open`, {id: job.id}), 'primary small'));
    };
    acts.append(button(tr('Guardarla aparte', 'Save it apart'), run('copy'), 'primary small'), one.now === 'gone' ? '' : button(tr('Proponer volver a como estaba', 'Propose going back'), run('proposal'), 'small'));
    body.append(told, acts);
  });
}
