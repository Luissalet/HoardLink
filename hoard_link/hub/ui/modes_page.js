// «Modos»: one name for which apps open or rest, the sphere and who may interrupt (GET /api/modes, docs/facets/modes.md).
import {api, button, choice, dialog, el, empty, field, input, keep, node, notice, said, sure, text, tr, when} from '/ui/page_parts.js';

let list = null, data = null, was = '';
export function mount(root) {
  list = el('div', 'pg-list'); was = '';
  root.replaceChildren(node('div', 'tab-tools', button(tr('Nuevo modo', 'New mode'), () => edit(null), 'primary small')), list);
  keep(root, load, 5);
}
const shown = id => id.charAt(0).toUpperCase() + id.slice(1);   // an app that is not here is known by its id
async function read() {
  const answer = await api('/api/modes').catch(() => null);
  if (!answer?.ok) return answer;
  const known = new Map((window.hubApplications?.() || []).map(app => [app.id, app.name]));
  data = {...answer, apps: answer.apps.map(id => ({id, name: known.get(id) || shown(id)}))};
  return answer;
}
export async function load() {
  const answer = await read();
  if (!list?.isConnected) return;
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  const signature = JSON.stringify([answer.active, answer.applying, answer.since, answer.modes, tr('es', 'en')]);
  if (signature !== was) { was = signature; list.replaceChildren(...answer.modes.map(card)); }
}
/** From the palette, on any page: the same as its button here. */
export async function pick(id) {
  const answer = await read(), mode = answer?.modes?.find(one => one.id === id);
  if (!mode) { notice(said(answer), {bad: true}); return; }
  if (id === 'todo') await set(id); else await enter(mode);
  if (data.active === id) notice(id === 'todo' ? tr('Sin modo', 'No mode') : tr(`Modo ${text(mode.name)}`, `Mode ${text(mode.name)}`));
}
const names = ids => ids.map(id => id === '*' ? tr('todas las demás', 'all the others') : data.apps.find(app => app.id === id)?.name || shown(id)).join(', ');
function facts(mode) {
  const who = {all: tr('Interrumpe cualquiera', 'Anyone may interrupt'), none: tr('No interrumpe nadie', 'Nobody may interrupt'), apps: tr('Solo interrumpen: ', 'Only these interrupt: ') + [names(mode.interrupt.apps), ...mode.interrupt.topics.map(id => text(data.topics.find(topic => topic.id === id)?.name) || id)].filter(Boolean).join(', ')}[mode.interrupt.who];
  return [mode.apps.open.length ? tr('Abre: ', 'Opens: ') + names(mode.apps.open) : '', mode.apps.prepare.length ? tr('Arranca: ', 'Starts: ') + names(mode.apps.prepare) : '', mode.apps.sleep.length ? tr('Para: ', 'Stops: ') + names(mode.apps.sleep) : '', mode.enter?.hours?.length || mode.enter?.apps?.length ? tr('Entra solo: ', 'Goes in by itself: ') + [...(mode.enter.hours || []).map(one => `${one.start}–${one.end}`), mode.enter.apps?.length ? tr('al abrir ', 'when opening ') + names(mode.enter.apps) : ''].filter(Boolean).join(', ') : '', who].filter(Boolean);
}
function card(mode) {
  const on = mode.id === data.active, plain = mode.id === 'todo';
  return node('article', 'pg-card', node('div', 'pg-head', node('div', 'pg-title', el('h3', '', text(mode.name)), el('small', '', plain ? tr('Todo como siempre', 'Everything as usual') : facts(mode).join(' · '))),
      on ? el('span', 'chip on', data.applying ? tr('Preparándolo…', 'Getting ready…') : plain || !data.since ? tr('Puesto', 'On') : tr('Puesto desde ', 'On since ') + when(data.since)) : null),
    mode.missing?.length ? el('p', 'hint', tr('No están instaladas: ', 'Not installed: ') + mode.missing.join(', ')) : null,
    node('div', 'pg-actions', on ? plain ? null : button(tr('Salir del modo', 'Leave the mode'), () => set('todo')) : button(plain ? tr('Volver a todo', 'Back to everything') : tr('Entrar', 'Enter'), () => enter(mode)), plain ? null : button(tr('Editar', 'Edit'), () => edit(mode), 'ghost small'), plain || on ? null : button(tr('Qué haría ahora', 'What it would do now'), () => would(mode), 'ghost small'), el('span', 'spacer'),
      mode.removable ? button(tr('Borrar', 'Delete'), async () => { if (await sure(tr(`¿Borrar el modo ${text(mode.name)}?`, `Delete the mode ${text(mode.name)}?`), tr('Borrar', 'Delete'))) { const answer = await api('/api/modes/remove', {id: mode.id}); if (!answer.ok) notice(said(answer), {bad: true}); load(); } }, 'ghost danger small') : null));
}
async function set(id) { const answer = await api('/api/modes/set', {id}); if (!answer.ok) notice(said(answer), {bad: true}); await load(); }
const WHY = {window: ['tiene una ventana abierta', 'it has an open window'], working: ['está trabajando', 'it is working'], gpu: ['usa la gráfica', 'it uses the GPU'], calls: ['la están usando', 'someone is using it'], keep_alive: ['siempre en marcha', 'always running'], service: ['da servicio a otras', 'other apps lean on it'],
  cannot_come_back: ['no se puede volver a arrancar desde aquí', 'it cannot be started from here'], unknown: ['no se sabe si se usa', 'it is not known whether it is used']};
async function would(mode) {
  const plan = await api('/api/modes/plan?id=' + encodeURIComponent(mode.id)).catch(() => null); if (!plan?.ok) { notice(said(plan), {bad: true}); return; }
  const lines = [plan.start?.length ? tr('Arranca: ', 'Starts: ') + names(plan.start) : '', plan.sleep?.length ? tr('Para: ', 'Stops: ') + names(plan.sleep) : '', plan.wake?.length ? tr('Despierta: ', 'Wakes: ') + names(plan.wake) : '', plan.missing?.length ? tr('No están instaladas: ', 'Not installed: ') + plan.missing.join(', ') : '',
    ...(plan.stay || []).map(one => `${names([one.app])}: ${tr('se queda, ', 'it stays, ')}${tr(...(WHY[one.why] || WHY.unknown))}`)].filter(Boolean);
  dialog(text(mode.name), body => body.append(lines.length ? node('ul', 'pg-steps', lines.map(line => el('li', '', line))) : empty(tr('No cambia ninguna aplicación.', 'It changes no application.'))));
}
/** What it opens and what it stops is said before it does. */
async function enter(mode) {
  const plan = await api('/api/modes/plan?id=' + encodeURIComponent(mode.id));
  const stops = plan.ok ? [...plan.sleep || [], ...plan.stop || []].map(one => typeof one === 'string' ? one : one.app || one.id) : [];
  if (stops.length && !await sure(tr(`Se pararán: ${names(stops)}`, `These will stop: ${names(stops)}`), tr('Entrar', 'Enter'), {danger: false})) return;
  await set(mode.id);
}
async function edit(mode) {
  const [kept, things] = await Promise.all([api('/api/desk'), api('/api/things?limit=20000')].map(one => one.catch(() => null))), rows = things?.things || [];
  const desk = {types: [...new Map(rows.map(one => [one.type, text(one.type_label) || one.type]))].sort((a, b) => a[1].localeCompare(b[1])), projects: (kept?.projects || []).filter(one => !one.archived).map(one => ['p:' + one.id, one.title])};
  dialog(mode ? tr('Editar el modo', 'Edit the mode') : tr('Nuevo modo', 'New mode'), (body, close) => {
    const from = mode ? structuredClone(mode) : {name: {es: '', en: ''}, home: {}, apps: {open: [], prepare: [], sleep: [], groups: [], keep: []}, models: {}, interrupt: {who: 'all', apps: [], topics: [], urgent: true}, sphere: '', enter: {}};
    const name = input('text', text(from.name), {required: true, maxLength: 60}), role = new Map();
    for (const app of data.apps) role.set(app.id, choice(app.name, [['', '—'], ['open', tr('Abrir', 'Open')], ['prepare', tr('Arrancar', 'Start')], ['sleep', tr('Parar', 'Stop')], ['keep', tr('No parar nunca', 'Never stop')]], ['open', 'prepare', 'sleep', 'keep'].find(key => from.apps[key]?.includes(app.id)) || '', () => {}));
    const never = new Set(from.apps.keep || []), groups = (data.groups || []).map(id => { const box = input('checkbox', (from.apps.groups || []).includes(id)); box.dataset.id = id; return node('label', 'pg-check', box, id); });
    const rest = input('checkbox', from.apps.sleep.includes('*')), urgent = input('checkbox', from.interrupt.urgent !== false);
    const sphere = choice(tr('Esfera', 'Sphere'), [['', tr('La que haya', 'As it is')], ...(data.spheres || []).map(one => [one.id, text(one.name)])], from.sphere || '', () => {});
    const who = choice(tr('Quién interrumpe', 'Who may interrupt'), [['all', tr('Cualquiera', 'Anyone')], ['apps', tr('Solo lo elegido', 'Only what is chosen')], ['none', tr('Nadie', 'Nobody')]], from.interrupt.who, value => { chosen.hidden = value !== 'apps'; });
    const ticks = [...data.apps.map(app => ['apps', app.id, app.name]), ...data.topics.map(topic => ['topics', topic.id, text(topic.name)])].map(([key, id, label]) => { const box = input('checkbox', from.interrupt[key].includes(id)); Object.assign(box.dataset, {key, id}); return node('label', 'pg-check', box, label); });
    const chosen = node('div', 'pg-actions', ticks); chosen.hidden = from.interrupt.who !== 'apps';
    // What is on the Desk with it: kinds, apps and projects. None ticked: everything.
    const home = {types: [], apps: [], projects: [], ...from.home}, ticked = (rows, on) => rows.map(([id, label]) => { const box = input('checkbox', on.includes(id)); box.dataset.id = id; return node('label', 'pg-check', box, label); }), chosenOf = rows => rows.map(row => row.querySelector('input')).filter(box => box.checked).map(box => box.dataset.id);
    const withKept = (rows, on) => [...rows, ...on.filter(id => !rows.some(([one]) => one === id)).map(id => [id, id])];
    const kinds = ticked(withKept(desk.types, home.types), home.types), fromApps = ticked(withKept(data.apps.map(app => [app.id, app.name]), home.apps), home.apps), projects = ticked(withKept(desk.projects, home.projects), home.projects);
    // When it goes in by itself.
    const enter = {hours: [], apps: [], leave_with_app: true, ...from.enter}, hours = el('div', 'pg-list'), spans = [], opening = ticked(withKept(data.apps.map(app => [app.id, app.name]), enter.apps), enter.apps), leaves = input('checkbox', enter.leave_with_app !== false);
    const span = one => {
      const plain = ['daily', 'weekdays', 'weekends'].includes(one.days), from_ = input('time', one.start), to = input('time', one.end), days = choice(tr('Días', 'Days'), [['daily', tr('Todos los días', 'Every day')], ['weekdays', tr('De lunes a viernes', 'Monday to Friday')], ['weekends', tr('Fines de semana', 'Weekends')], ...(plain ? [] : [['own', [].concat(one.days).join(', ')]])], plain ? one.days : 'own', () => {});
      const entry = {value: () => ({start: from_.value, end: to.value, days: days.value === 'own' ? one.days : days.value})}; from_.setAttribute('aria-label', tr('Desde', 'From')); to.setAttribute('aria-label', tr('Hasta', 'Until'));
      const line = node('div', 'pg-actions', days, from_, to, button(tr('Quitar', 'Remove'), () => { spans.splice(spans.indexOf(entry), 1); line.remove(); }, 'ghost small')); spans.push(entry); hours.append(line);
    };
    enter.hours.forEach(span);
    const models = {services: [], ollama: [], free: [], ...from.models}, services = input('text', models.services.map(one => one.id + (one.gpu === null || one.gpu === undefined ? '' : `=${one.gpu}`)).join(', '), {placeholder: 'comfyui=1'}), ollama = input('text', models.ollama.join(', ')), free = input('text', models.free.join(', '));
    const more = (title, ...parts) => { const box = el('details', 'examples'); box.append(el('summary', '', title), node('div', 'pg-list', parts)); return box; }, texts = box => box.value.split(',').map(one => one.trim()).filter(Boolean);
    const form = el('form', 'pg-list');
    form.append(field(tr('Nombre', 'Name'), name), el('b', '', tr('Aplicaciones', 'Applications')), node('div', 'pg-fields', data.apps.map(app => field(app.name, role.get(app.id)))), node('label', 'pg-check', rest, tr('Parar todas las demás', 'Stop all the others')),
      node('div', 'pg-fields', field(tr('Esfera', 'Sphere'), sphere), field(tr('Quién interrumpe', 'Who may interrupt'), who)), chosen, node('label', 'pg-check', urgent, tr('Lo urgente pasa siempre', 'What is urgent always gets through')), ...groups.length ? [el('b', '', tr('Grupos de arranque', 'Launch groups')), node('div', 'pg-actions', groups)] : [],
      more(tr('Entrar solo', 'Going in by itself'), hours, node('div', 'pg-actions', button(tr('Añadir horario', 'Add hours'), () => span({start: '09:00', end: '11:00', days: 'daily'}), 'ghost small')), el('b', '', tr('Al abrir', 'When this opens')), node('div', 'pg-actions', opening), node('label', 'pg-check', leaves, tr('Y salir al cerrarla', 'And leave when it closes'))),
      more(tr('Qué se ve en la Mesa', 'What the Desk shows'), el('p', 'hint', tr('Sin marcar nada, todo.', 'With nothing ticked, everything.')), kinds.length ? node('div', 'pg-actions', kinds) : '', el('b', '', tr('Solo de estas apps', 'Only from these apps')), node('div', 'pg-actions', fromApps), ...projects.length ? [el('b', '', tr('Solo de estos proyectos', 'Only from these projects')), node('div', 'pg-actions', projects)] : []),
      more(tr('Modelos y gráficas', 'Models and GPUs'), node('div', 'pg-fields', field(tr('Servidores en marcha (servidor=gráfica)', 'Servers running (server=GPU)'), services), field(tr('Modelos de Ollama cargados', 'Ollama models loaded'), ollama), field(tr('Servidores que se liberan', 'Servers to free'), free))), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
    form.onsubmit = async event => {
      event.preventDefault();
      const of = key => data.apps.filter(app => role.get(app.id).value === key).map(app => app.id), picked = key => ticks.map(tick => tick.querySelector('input')).filter(box => box.checked && box.dataset.key === key).map(box => box.dataset.id);
      const named = name.value.trim() === text(from.name) ? from.name : {es: name.value.trim(), en: name.value.trim()};
      const answer = await api('/api/modes/save', {mode: {...from, name: named, sphere: sphere.value, apps: {...from.apps, open: of('open'), prepare: of('prepare'), sleep: [...of('sleep'), ...(rest.checked ? ['*'] : [])], keep: [...of('keep'), ...[...never].filter(id => !data.apps.some(app => app.id === id))], groups: groups.length ? chosenOf(groups) : from.apps.groups || []},
        home: {...from.home, types: chosenOf(kinds), apps: chosenOf(fromApps), projects: chosenOf(projects)}, enter: {hours: spans.map(one => one.value()).filter(one => one.start && one.end), apps: chosenOf(opening), leave_with_app: leaves.checked},
        models: {services: texts(services).map(one => { const [id, gpu] = one.split('='); return {id: id.trim(), gpu: gpu === undefined ? null : /^\d+$/.test(gpu.trim()) ? Number(gpu) : gpu.trim()}; }), ollama: texts(ollama), free: texts(free)}, interrupt: {who: who.value, apps: picked('apps'), topics: picked('topics'), urgent: urgent.checked}}});
      if (!answer.ok) { notice(said(answer), {bad: true}); return; }
      close(); was = ''; load();
    };
    body.append(form);
  });
}
