// «Calendarios y horario»: the calendars that come from outside, the subscriptions that carry this agenda to a phone, and the hours of
// each part of life, where free time is looked for (docs/facets/agenda.md).
import {api, appName, button, choice, dialog, el, empty, field, input, node, notice, said, sure, text, tr, when} from '/ui/page_parts.js';

const ROUTE = '/api/agenda';
const KINDS = [['appointment', 'Citas', 'Appointments'], ['deadline', 'Plazos', 'Deadlines'], ['task', 'Tareas', 'Tasks'], ['block', 'Ratos reservados', 'Reserved time'], ['travel', 'Vuelos y trenes', 'Flights and trains'], ['stay', 'Hoteles', 'Hotels'], ['trip', 'Viajes', 'Trips'], ['birthday', 'Cumpleaños', 'Birthdays'],
  ['delivery', 'Paquetes', 'Parcels'], ['meal', 'Comidas', 'Meals'], ['print', 'Impresiones', 'Prints'], ['renewal', 'Renovaciones', 'Renewals'], ['maintenance', 'Mantenimiento', 'Upkeep'], ['followup', 'Recordatorios', 'Reminders']];
const DAYS = [['daily', 'Cada día', 'Every day'], ['weekdays', 'De lunes a viernes', 'Monday to Friday'], ['weekends', 'Sábado y domingo', 'Saturday and Sunday'], ['mon', 'Lunes', 'Monday'], ['tue', 'Martes', 'Tuesday'], ['wed', 'Miércoles', 'Wednesday'], ['thu', 'Jueves', 'Thursday'], ['fri', 'Viernes', 'Friday'], ['sat', 'Sábado', 'Saturday'], ['sun', 'Domingo', 'Sunday']];
const copy = async value => { try { await navigator.clipboard.writeText(value); notice(tr('Copiada', 'Copied')); } catch (_) { notice(value); } };

/** `page`: {sources, items, changed(prefs)}: what the agenda has now, and what to do when something here changes. */
export function open(page) {
  dialog(tr('Calendarios y horario', 'Calendars and hours'), async body => {
    const outside = el('div', 'pg-list'), phone = el('div', 'pg-list'), hours = el('div', 'pg-list');
    body.append(outside, phone, hours);
    await Promise.all([calendars(outside, page), feeds(phone, page), prefs(hours, page)]);
  });
}
const settled = async (answer, message, again, page) => { if (!answer?.ok) { notice(said(answer), {bad: true}); return false; } if (message) notice(message); page.changed(); await again(); return true; };

// -- from outside -------------------------------------------------------------------------------------------------------------
async function calendars(box, page) {
  const got = await api(ROUTE + '/calendars').catch(() => null), again = () => calendars(box, page), rows = got?.calendars || [];
  const edit = async (one, change) => settled(await api(ROUTE + '/calendars/edit', {id: one.id, ...change}), '', again, page);
  const remove = async one => {
    const answer = await api(ROUTE + '/calendars/remove', {id: one.id}); if (!answer.ok) { notice(said(answer), {bad: true}); return; }
    page.changed(); await again();
    notice(tr('Quitado', 'Removed'), answer.undo ? {label: tr('Deshacer', 'Undo'), run: async () => settled(await api(ROUTE + '/undo', {undo: answer.undo}), '', again, page)} : {});
  };
  const address = input('text', '', {placeholder: 'https://… .ics'}), file = input('file', '', {accept: '.ics,.ical,.ifb,text/calendar'}), name = input('text', '');
  const add = el('form', 'pg-list');
  add.append(node('div', 'pg-fields', field(tr('Dirección', 'Address'), address), field(tr('O un archivo .ics', 'Or an .ics file'), file), field(tr('Nombre', 'Name'), name)), node('div', 'pg-actions', el('button', 'small', tr('Añadir calendario', 'Add calendar'))));
  add.onsubmit = async event => {
    event.preventDefault(); const chosen = file.files[0]; if (!chosen && !address.value.trim()) return;
    const words = chosen ? await chosen.text() : '', own = /^X-WR-CALNAME:./im.test(words) ? '' : chosen?.name.replace(/\.\w+$/, '') || '';
    await settled(await api(ROUTE + '/calendars/import', {name: name.value.trim() || own, ...(chosen ? {text: words} : {url: address.value.trim()})}), tr('Añadido', 'Added'), again, page);
  };
  box.replaceChildren(el('b', '', tr('Calendarios de fuera', 'Calendars from outside')), rows.length ? node('ul', 'pg-lines', rows.map(one => {
    const title = input('text', one.name, {maxLength: 80}), seen = input('checkbox', one.shown !== false), takes = input('checkbox', one.busy !== false && one.busy !== 0);
    title.setAttribute('aria-label', tr('Nombre', 'Name')); title.onchange = () => title.value.trim() && edit(one, {name: title.value.trim()});
    seen.onchange = () => edit(one, {shown: seen.checked}); takes.onchange = () => edit(one, {busy: takes.checked});
    return node('li', '', node('div', 'pg-title', title, el('small', '', [one.events !== undefined ? tr(`${one.events} citas`, `${one.events} events`) : '', one.error ? `${tr('No se lee', 'Not read')}: ${text(one.error)}` : one.url && one.checked ? tr('leído ', 'read ') + when(one.checked) : one.url ? '' : tr('de un archivo', 'from a file')].filter(Boolean).join(' · '))),
      node('div', 'pg-actions', node('label', 'pg-check', seen, tr('Se ve', 'Shown')), node('label', 'pg-check', takes, tr('Ocupa mi tiempo', 'Takes my time')), el('span', 'spacer'),
        one.url ? button(tr('Leer otra vez', 'Read again'), async () => settled(await api(ROUTE + '/calendars/refresh', {id: one.id}), tr('Leído', 'Read'), again, page), 'ghost small') : null, button(tr('Quitar', 'Remove'), () => remove(one), 'ghost danger small')));
  })) : empty(tr('Ninguno.', 'None.')), add);
}

// -- to the phone --------------------------------------------------------------------------------------------------------------
let chosen = '';
async function feeds(box, page) {
  const got = await api(ROUTE + '/feeds').catch(() => null), again = () => feeds(box, page), rows = got?.feeds || [];
  const make = el('form', 'pg-actions'), title = input('text', '', {placeholder: rows.length ? tr('Otra suscripción', 'Another subscription') : tr('Mi agenda', 'My calendar'), required: true, maxLength: 80});
  title.setAttribute('aria-label', tr('Nombre de la suscripción', 'Name of the subscription')); make.append(title, el('button', 'small', tr('Crear suscripción', 'Create subscription')));
  make.onsubmit = async event => { event.preventDefault(); const answer = await api(ROUTE + '/feeds/save', {name: title.value.trim()}); if (answer.ok) chosen = answer.feeds?.at(-1)?.id || chosen; await settled(answer, tr('Creada', 'Created'), again, page); };
  box.replaceChildren(el('b', '', tr('Ver esta agenda en el móvil o en otro calendario', 'See this agenda on the phone or in another calendar')), rows.length ? node('ul', 'pg-lines', rows.map(one => feed(one, page, again))) : '', make,
    ...rows.length ? [] : [node('div', 'pg-actions', link(tr('Descargar .ics', 'Download .ics'), ROUTE + '/export'))]);
}
function link(label, href) { const made = el('a', 'btn-link', label); made.href = href; made.download = 'agenda.ics'; return made; }
function feed(one, page, again) {
  const more = el('details'), rest = el('div', 'pg-list'); more.open = chosen === one.id;
  more.append(el('summary', '', tr('Código para el móvil y lo que lleva', 'Code for the phone and what it carries')), rest);
  const fill = () => { if (more.open) chosen = one.id; else if (chosen === one.id) chosen = ''; if (more.open && !rest.children.length) rest.append(...inside(one, page, again)); };
  more.addEventListener('toggle', fill); if (more.open) fill();
  return node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name), el('small', '', one.url), el('small', '', one.read ? tr('leída ', 'read ') + when(one.read) : tr('sin leer aún', 'not read yet'))), button(tr('Copiar la dirección', 'Copy the address'), () => copy(one.url))), more);
}
function inside(one, page, again) {
  const what = one.what || {}, off = new Set(what.not_apps || []), offKinds = new Set(what.not_kinds || []), here = new Set(page.items.map(item => item.kind));
  const apps = page.sources.filter(row => row.items || (what.apps || []).includes(row.id) || off.has(row.id)), kinds = KINDS.filter(([id]) => here.has(id) || offKinds.has(id));
  const name = input('text', one.name, {maxLength: 80}), ticks = [], tick = (set, id, on, label) => { const made = input('checkbox', on); ticks.push([set, id, made]); made.onchange = save; return node('label', 'pg-check', made, label); };
  const detail = choice(tr('Qué cuenta', 'What it tells'), [['full', tr('Todo', 'Everything')], ['title', tr('Solo el nombre y la hora', 'Only the name and the time')], ['busy', tr('Solo que está ocupado', 'Only that it is busy')]], what.detail || 'full', () => save()), alarms = input('checkbox', what.alarms);
  async function save() {
    const left = (set, before) => { const known = new Set(ticks.filter(row => row[0] === set).map(row => row[1])); return [...[...before].filter(id => !known.has(id)), ...ticks.filter(row => row[0] === set && !row[2].checked).map(row => row[1])]; };
    const answer = await api(ROUTE + '/feeds/save', {id: one.id, name: name.value.trim() || one.name, what: {spheres: what.spheres, not_apps: left('app', off), not_kinds: left('kind', offKinds), detail: detail.value, alarms: alarms.checked}});
    if (!answer.ok) notice(said(answer), {bad: true}); else notice(tr('Guardado', 'Saved'));
  }
  name.onchange = async () => { await save(); await again(); }; alarms.onchange = save;
  const reach = async () => {
    const answer = await api(ROUTE + '/feeds/reach', {open: true}).catch(() => null);
    if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
    notice(answer.feeds.find(row => row.id === one.id)?.urls?.private ? tr('Vale en casa y fuera', 'It works at home and away') : text(answer.error) || tr('Vale en la red de casa', 'It works on the home network')); await again();
  };
  const code = el('img', 'pg-code'); code.alt = tr('Código para abrirla en el móvil', 'Code to open it on the phone'); if (one.phone) code.src = `${ROUTE}/feeds/qr?id=${encodeURIComponent(one.id)}&t=${Date.now()}`;
  const away = Boolean(one.urls?.private);
  return [one.phone ? node('div', 'pg-line pg-qr', code, node('div', 'pg-title', el('b', '', away ? tr('Vale en casa y fuera', 'It works at home and away') : tr('Vale en la red de casa', 'It works on the home network')),
      el('small', '', tr('iPhone: abre la dirección y acepta. Android: añádela en una app que se suscriba desde el móvil; Google Calendar solo lee direcciones públicas.', 'iPhone: open the address and accept. Android: add it in an app that subscribes from the phone; Google Calendar only reads public addresses.')),
      node('div', 'pg-actions', away ? null : button(tr('Que valga también fuera de casa', 'Make it work away from home too'), reach), button(tr('Cerrar el paso al móvil', 'Close the way for phones'), async () => settled(await api(ROUTE + '/feeds/reach', {open: false}), tr('Cerrado', 'Closed'), again, page), 'ghost small'))))
    : node('div', 'pg-line', el('span', '', tr('Esta dirección solo vale en este equipo.', 'This address only works on this computer.')), button(tr('Abrir al móvil', 'Open to the phone'), reach, 'primary small')),
    field(tr('Nombre', 'Name'), name), apps.length ? el('b', '', tr('Lo que lleva', 'What it carries')) : '', node('div', 'pg-actions', apps.map(row => tick('app', row.id, !off.has(row.id) && (!what.apps?.length || what.apps.includes(row.id)), appName(row.name)))),
    node('div', 'pg-actions', kinds.map(([id, es, en]) => tick('kind', id, !offKinds.has(id) && (!what.kinds?.length || what.kinds.includes(id)), tr(es, en)))),
    node('div', 'pg-fields', field(tr('Qué cuenta', 'What it tells'), detail), node('label', 'pg-check', alarms, tr('Con avisos', 'With reminders'))),
    node('div', 'pg-actions', link(tr('Descargar .ics', 'Download .ics'), `${ROUTE}/export?id=${encodeURIComponent(one.id)}`),
      button(tr('Cambiar la dirección', 'Change the address'), async () => { if (await sure(tr('¿Cambiar la dirección? El móvil tendrá que suscribirse otra vez.', 'Change the address? The phone will have to subscribe again.'), tr('Cambiar', 'Change'))) await settled(await api(ROUTE + '/feeds/renew', {id: one.id}), tr('Cambiada', 'Changed'), again, page); }, 'ghost small'), el('span', 'spacer'),
      button(tr('Quitar', 'Remove'), async () => { if (await sure(tr(`¿Quitar «${one.name}»? El móvil dejará de ponerse al día.`, `Remove “${one.name}”? The phone will stop updating.`), tr('Quitar', 'Remove'))) await settled(await api(ROUTE + '/feeds/remove', {id: one.id}), tr('Quitada', 'Removed'), again, page); }, 'ghost danger small'))].filter(Boolean);
}
// -- hours ----------------------------------------------------------------------------------------------------------------------
async function prefs(box, page) {
  const got = await api(ROUTE + '/settings').catch(() => null); if (!got?.ok) { box.replaceChildren(empty(said(got))); return; }
  const save = async change => { const answer = await api(ROUTE + '/settings', change).catch(() => null); if (!answer?.ok) notice(said(answer), {bad: true}); else { notice(tr('Guardado', 'Saved')); page.changed(answer); } await prefs(box, page); };
  const spheres = Object.entries(got.hours || {}).map(([id, spans]) => {
    const name = text(got.names?.[id]) || id, store = next => save({hours: {...got.hours, [id]: next}});
    return node('li', '', node('div', 'pg-line', el('b', '', name), button(tr('Otras horas', 'More hours'), () => store([...spans, {days: 'daily', start: '18:00', end: '20:00'}]), 'ghost small')), ...spans.map((span, n) => {
      const days = choice(`${name}: ${tr('Días', 'Days')}`, [...(DAYS.some(([key]) => key === span.days) ? [] : [[span.days, String(span.days)]]), ...DAYS.map(([key, es, en]) => [key, tr(es, en)])], span.days, () => changed()), from = input('time', span.start), to = input('time', span.end);
      const label = days.selectedOptions[0]?.textContent || ''; from.setAttribute('aria-label', `${name}, ${label}: ${tr('Desde', 'From')}`); to.setAttribute('aria-label', `${name}, ${label}: ${tr('Hasta', 'Until')}`);
      const changed = () => { if (from.value && to.value && from.value < to.value) store(spans.map((one, i) => i === n ? {...one, days: days.value, start: from.value, end: to.value} : one)); }; from.onchange = to.onchange = changed;
      return node('div', 'pg-actions', days, from, to, spans.length > 1 ? button(tr('Quitar', 'Remove'), () => store(spans.filter((_, i) => i !== n)), 'ghost small') : null);
    }));
  });
  const zone = input('text', got.tz), list = el('datalist'); list.id = 'pg-zones'; zone.setAttribute('list', list.id); zone.onchange = () => zone.value.trim() && save({tz: zone.value.trim()});
  try { for (const name of Intl.supportedValuesOf('timeZone')) { const option = el('option'); option.value = name; list.append(option); } } catch (_) { /* written by hand */ }
  const region = choice(tr('Festivos de', 'Holidays of'), [['ES', tr('Solo los nacionales', 'Only the national ones')], ...Object.entries(got.regions || {}).map(([id, name]) => [id, text(name)]), ['none', tr('Ninguno', 'None')]], got.region, value => save({region: value}));
  box.replaceChildren(el('b', '', tr('Horario en el que buscar ratos libres', 'Hours in which to look for free time')), node('ul', 'pg-lines', spheres), node('div', 'pg-fields', field(tr('Tu zona horaria', 'Your time zone'), zone), field(tr('Festivos de', 'Holidays of'), region)), list);
}
