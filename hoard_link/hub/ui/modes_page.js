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
  return [mode.apps.open.length ? tr('Abre: ', 'Opens: ') + names(mode.apps.open) : '', mode.apps.prepare.length ? tr('Arranca: ', 'Starts: ') + names(mode.apps.prepare) : '', mode.apps.sleep.length ? tr('Para: ', 'Stops: ') + names(mode.apps.sleep) : '', who].filter(Boolean);
}
function card(mode) {
  const on = mode.id === data.active, plain = mode.id === 'todo';
  return node('article', 'pg-card', node('div', 'pg-head', node('div', 'pg-title', el('h3', '', text(mode.name)), el('small', '', plain ? tr('Todo como siempre', 'Everything as usual') : facts(mode).join(' · '))),
      on ? el('span', 'chip on', data.applying ? tr('Preparándolo…', 'Getting ready…') : plain || !data.since ? tr('Puesto', 'On') : tr('Puesto desde ', 'On since ') + when(data.since)) : null),
    mode.missing?.length ? el('p', 'hint', tr('No están instaladas: ', 'Not installed: ') + mode.missing.join(', ')) : null,
    node('div', 'pg-actions', on ? plain ? null : button(tr('Salir del modo', 'Leave the mode'), () => set('todo')) : button(plain ? tr('Volver a todo', 'Back to everything') : tr('Entrar', 'Enter'), () => enter(mode)), plain ? null : button(tr('Editar', 'Edit'), () => edit(mode), 'ghost small'), el('span', 'spacer'),
      mode.removable ? button(tr('Borrar', 'Delete'), async () => { if (await sure(tr(`¿Borrar el modo ${text(mode.name)}?`, `Delete the mode ${text(mode.name)}?`), tr('Borrar', 'Delete'))) { const answer = await api('/api/modes/remove', {id: mode.id}); if (!answer.ok) notice(said(answer), {bad: true}); load(); } }, 'ghost danger small') : null));
}
async function set(id) { const answer = await api('/api/modes/set', {id}); if (!answer.ok) notice(said(answer), {bad: true}); await load(); }
/** What it opens and what it stops is said before it does. */
async function enter(mode) {
  const plan = await api('/api/modes/plan?id=' + encodeURIComponent(mode.id));
  const stops = plan.ok ? [...plan.sleep || [], ...plan.stop || []].map(one => typeof one === 'string' ? one : one.app || one.id) : [];
  if (stops.length && !await sure(tr(`Se pararán: ${names(stops)}`, `These will stop: ${names(stops)}`), tr('Entrar', 'Enter'), {danger: false})) return;
  await set(mode.id);
}
function edit(mode) {
  dialog(mode ? tr('Editar el modo', 'Edit the mode') : tr('Nuevo modo', 'New mode'), (body, close) => {
    const from = mode ? structuredClone(mode) : {name: {es: '', en: ''}, home: {}, apps: {open: [], prepare: [], sleep: [], groups: [], keep: []}, models: {}, interrupt: {who: 'all', apps: [], topics: [], urgent: true}, sphere: '', enter: {}};
    const name = input('text', text(from.name), {required: true, maxLength: 60}), role = new Map();
    for (const app of data.apps) role.set(app.id, choice(app.name, [['', '—'], ['open', tr('Abrir', 'Open')], ['prepare', tr('Arrancar', 'Start')], ['sleep', tr('Parar', 'Stop')]], ['open', 'prepare', 'sleep'].find(key => from.apps[key].includes(app.id)) || '', () => {}));
    const rest = input('checkbox', from.apps.sleep.includes('*')), urgent = input('checkbox', from.interrupt.urgent !== false);
    const sphere = choice(tr('Esfera', 'Sphere'), [['', tr('La que haya', 'As it is')], ...(data.spheres || []).map(one => [one.id, text(one.name)])], from.sphere || '', () => {});
    const who = choice(tr('Quién interrumpe', 'Who may interrupt'), [['all', tr('Cualquiera', 'Anyone')], ['apps', tr('Solo lo elegido', 'Only what is chosen')], ['none', tr('Nadie', 'Nobody')]], from.interrupt.who, value => { chosen.hidden = value !== 'apps'; });
    const ticks = [...data.apps.map(app => ['apps', app.id, app.name]), ...data.topics.map(topic => ['topics', topic.id, text(topic.name)])].map(([key, id, label]) => { const box = input('checkbox', from.interrupt[key].includes(id)); Object.assign(box.dataset, {key, id}); return node('label', 'pg-check', box, label); });
    const chosen = node('div', 'pg-actions', ticks); chosen.hidden = from.interrupt.who !== 'apps';
    const form = el('form', 'pg-list');
    form.append(field(tr('Nombre', 'Name'), name), el('b', '', tr('Aplicaciones', 'Applications')), node('div', 'pg-fields', data.apps.map(app => field(app.name, role.get(app.id)))), node('label', 'pg-check', rest, tr('Parar todas las demás', 'Stop all the others')),
      node('div', 'pg-fields', field(tr('Esfera', 'Sphere'), sphere), field(tr('Quién interrumpe', 'Who may interrupt'), who)), chosen, node('label', 'pg-check', urgent, tr('Lo urgente pasa siempre', 'What is urgent always gets through')), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
    form.onsubmit = async event => {
      event.preventDefault();
      const of = key => data.apps.filter(app => role.get(app.id).value === key).map(app => app.id), picked = key => ticks.map(tick => tick.querySelector('input')).filter(box => box.checked && box.dataset.key === key).map(box => box.dataset.id);
      const named = name.value.trim() === text(from.name) ? from.name : {es: name.value.trim(), en: name.value.trim()};
      const answer = await api('/api/modes/save', {mode: {...from, name: named, sphere: sphere.value, apps: {...from.apps, open: of('open'), prepare: of('prepare'), sleep: [...of('sleep'), ...(rest.checked ? ['*'] : [])]}, interrupt: {who: who.value, apps: picked('apps'), topics: picked('topics'), urgent: urgent.checked}}});
      if (!answer.ok) { notice(said(answer), {bad: true}); return; }
      close(); was = ''; load();
    };
    body.append(form);
  });
}
