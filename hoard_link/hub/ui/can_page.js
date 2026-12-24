// «Qué se puede hacer»: say what you want and the Hub answers which app does it, with your own things already in it; trying it
// takes it back without a trace (GET /api/can, docs/commons/can.md).
import {api, appName, button, choice, el, empty, field, input, node, notice, openThing, said, text, tr} from '/ui/page_parts.js';

let list = null, trials = null, fresh = null, whole = null, words = null, goal = '';
export function mount(root) {
  words = input('search', '', {placeholder: tr('Quiero apuntar un gasto de una factura', 'I want to note an expense from an invoice'), required: true}); words.setAttribute('aria-label', tr('Qué quieres hacer', 'What you want to do'));
  const form = el('form', 'tab-tools pg-sentence'); form.append(words, el('button', 'primary small', tr('Buscar cómo', 'Find how')));
  form.onsubmit = event => { event.preventDefault(); ask(); };
  list = el('div', 'pg-list'); trials = el('div', 'pg-section'); fresh = el('details', 'examples');
  fresh.append(el('summary', '', tr('Lo nuevo que se puede hacer', 'What is new')), el('div', 'pg-list'));
  fresh.addEventListener('toggle', () => { if (fresh.open) news(false); });
  whole = el('details', 'examples'); goal = '';
  whole.append(el('summary', '', tr('Todo lo que se puede hacer', 'Everything that can be done')), el('div', 'pg-list'));
  whole.addEventListener('toggle', () => { if (whole.open) everything(); });
  root.replaceChildren(form, trials, list, fresh, whole);
  load();
  const said_ = new URLSearchParams((/^#hub\/can\?(.*)$/.exec(location.hash) || [])[1] || '').get('q'); if (said_) { words.value = said_; ask(); }
}
/** What is new and can be tried where it is told. Once looked at, it makes way for the rest. */
async function news(all) {
  const answer = await api('/api/can/news?' + (all ? 'all=1&limit=60' : 'stay=1')).catch(() => null), box = fresh.lastElementChild;
  if (!answer?.ok) { box.replaceChildren(empty(said(answer))); return; }
  const rows = answer.news || [];
  box.replaceChildren(rows.length ? node('ul', 'pg-lines', rows.map(one => lazy(text(one.says), appName(one.app_name), one.example ? async () => ({ok: true, plan: one.example}) : null))) : empty(answer.total ? tr('Ya lo has visto todo.', 'You have seen it all.') : tr('Nada nuevo estos días.', 'Nothing new these days.')),
    all || answer.total > rows.length ? node('div', 'pg-actions', button(all ? tr('Ver menos', 'See less') : tr(`Ver todo lo nuevo (${answer.total})`, `See everything new (${answer.total})`), () => news(!all), 'ghost small')) : '');
  if (!all && rows.length) setTimeout(() => { if (fresh.open && !document.hidden && fresh.offsetParent) api('/api/can/news/seen', {ids: rows.map(one => one.id)}).catch(() => {}); }, 2500);
}
/** A line that opens into its plan, with the last thing of the person that fits. */
function lazy(title, more, read) {
  const place = el('div'), line = node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', title), more ? el('small', '', more) : null), read ? button(tr('Ver cómo', 'See how'), async made => {
    if (place.children.length) { place.replaceChildren(); made.textContent = tr('Ver cómo', 'See how'); return; }
    const answer = await read(); place.replaceChildren(answer.ok ? plan(answer.plan) : el('p', 'err', said(answer))); made.textContent = tr('Cerrar', 'Close');
  }, 'ghost small') : null), place);
  return line;
}
const rowOf = one => lazy(text(one.does), [appName(one.app_name), one.takes.length ? tr('con ', 'with ') + one.takes.map(text).join(', ').toLowerCase() : '', one.used ? tr(one.used === 1 ? 'hecho 1 vez' : `hecho ${one.used} veces`, one.used === 1 ? 'done once' : `done ${one.used} times`) : ''].filter(Boolean).join(' · '), () => api('/api/can/one?id=' + encodeURIComponent(one.id)));
async function everything() {
  const box = whole.lastElementChild, answer = await api('/api/can/all?goal=' + encodeURIComponent(goal)).catch(() => null);
  if (!answer?.ok) { box.replaceChildren(empty(said(answer))); return; }
  const count = answer.goals.reduce((sum, one) => sum + one.count, 0);
  box.replaceChildren(node('div', 'tab-tools', choice(tr('Para qué', 'What for'), [['', `${tr('Todo', 'Everything')} (${count})`], ...answer.goals.map(one => [one.id, `${text(one.name)} (${one.count})`])], goal, id => { goal = id; everything(); })), node('ul', 'pg-lines', answer.rows.map(rowOf)));
}
export async function load() {
  const answer = await api('/api/can/trials').catch(() => null), rows = (answer?.trials || []).filter(one => one.state !== 'failed');
  trials.hidden = !rows.length;
  trials.replaceChildren(node('div', 'pg-card', node('ul', 'pg-lines', rows.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(one.title)), el('small', '', tr('Prueba: se queda o desaparece', 'A trial: it stays or it goes'))), settle(one.id, one.result)))))));
}
function settle(id, result) {
  const done = async keep => { const answer = await api('/api/can/settle', {id, keep}); if (!answer.ok) notice(said(answer), {bad: true}); else notice(keep ? tr('Conservado', 'Kept') : tr('Descartado', 'Discarded')); load(); return answer.ok; };
  const box = node('div', 'pg-actions', result?.uri ? button(tr('Abrir', 'Open'), () => openThing(result.uri, text(result.title)), 'ghost small') : null, button(tr('Conservar', 'Keep'), async () => { if (await done(true)) box.replaceChildren(el('span', 'chip on', tr('Conservado', 'Kept'))); }), button(tr('Descartar', 'Discard'), async () => { if (await done(false)) box.replaceChildren(el('span', 'chip', tr('Descartado', 'Discarded'))); }, 'ghost small'));
  return box;
}
async function ask() {
  list.replaceChildren(empty(tr('Buscando…', 'Looking…')));
  const q = words.value.trim(), [answer, found, all] = await Promise.all([api('/api/can', {q, limit: 6}), api('/api/can/news?limit=4&q=' + encodeURIComponent(q)), api('/api/can/all?q=' + encodeURIComponent(q))].map(one => one.catch(() => null)));
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  const told = new Set(answer.plans.map(one => one.key)), recent = (found?.news || []).filter(one => one.told && one.example && !told.has(one.example.key)), rest = (all?.rows || []).filter(one => !told.has(one.id)).slice(0, 12);
  const card = (title, rows) => node('section', 'pg-card', el('b', '', title), node('ul', 'pg-lines', rows));
  list.replaceChildren(...answer.plans.length ? answer.plans.map(plan) : [node('div', 'pg-card', node('div', 'pg-line', el('span', '', tr('Ninguna aplicación dice que sepa hacer eso.', 'No application says it knows how to do that.')), button(tr('Preguntar a Faustus', 'Ask Faustus'), () => faustus(q), 'small')))],
    recent.length ? card(tr('Nuevo', 'New'), recent.map(one => lazy(text(one.says), appName(one.app_name), async () => ({ok: true, plan: one.example})))) : '', rest.length ? card(tr('También', 'Also'), rest.map(rowOf)) : '');
}
function faustus(words_, things = []) {
  const event = new CustomEvent('hoard:copilot-ask', {cancelable: true, detail: {text: words_, things: things.map(one => ({uri: one.uri, title: one.title, type: one.type, app: one.app}))}});
  dispatchEvent(event); if (!event.defaultPrevented) window.hubOpenApplication?.('faustus');
}
function plan(one) {
  const things = [one.with, ...(one.others || [])].filter(Boolean), out = el('div'), given = {};
  let uri = one.with?.uri || '', into = one.into?.uri || one.targets?.[0]?.uri || '';
  const box = node('article', 'pg-card', node('div', 'pg-title', el('h3', '', text(one.does)), el('small', '', [one.apps.map(app => appName(app.name)).join(', '), text(one.gives_label), one.needs?.includes('model') ? tr('necesita el modelo', 'needs the model') : ''].filter(Boolean).join(' · '))));
  const fields = [];
  if (things.length) fields.push(field(tr('Con', 'With'), choice(tr('Con', 'With'), things.map(thing => [thing.uri, [thing.title, appName(thing.app_name)].join(' · ')]), uri, value => { uri = value; })));
  if (one.targets?.length > 1) fields.push(field(tr('A cuál', 'To which'), choice(tr('A cuál', 'To which'), one.targets.map(thing => [thing.uri, thing.title]), into, value => { into = value; })));
  const boxes = [];
  for (const asked of one.asks || []) {
    const options = (asked.options || []).map(row => [row?.value ?? row?.id ?? row, text(row?.label ?? row?.name ?? row)]), made = options.length ? choice(text(asked.label), asked.required ? options : [['', '—'], ...options], one.args?.[asked.arg] ?? (asked.required ? options[0][0] : ''), () => {}) : input('text', one.args?.[asked.arg] ?? '');
    boxes.push([asked, made]); fields.push(field(text(asked.label), made));
  }
  if (fields.length) box.append(node('div', 'pg-fields', fields));
  const go = async trial => {
    const missing = boxes.find(([asked, made]) => asked.required && !made.value.trim()); if (missing) { missing[1].focus(); return; }
    for (const [asked, made] of boxes) if (made.value.trim()) given[asked.arg] = made.value.trim(); else delete given[asked.arg];
    if (words.value.trim()) api('/api/can/chose', {q: words.value.trim(), key: one.key}).catch(() => {});      // the next time it is said, this goes first
    if (one.act === 'ask') { faustus(text(one.text || one.does), things.filter(thing => thing.uri === uri)); return; }
    if (one.act === 'open') {
      const place = one.places?.[uri] || one.path || one.uri || uri;
      if (place.startsWith('#') && (!one.app || one.app === 'hub')) { location.hash = place; return; }
      if (place.startsWith('hoard:')) return openThing(place, text(one.does));
      const there = await api('/api/can/start', {id: 'open', app: one.app, path: place, mode: window.hubPlace?.mode?.()}).catch(() => null);
      if (!there?.ok) out.replaceChildren(el('p', 'err', said(there))); else window.hubPlace?.go(there);
      return;
    }
    out.replaceChildren(el('p', 'hint', tr('En marcha…', 'Under way…')));
    const answer = await api('/api/can/start', {id: one.id, ...(uri ? {uri} : one.loose || {}), ...(into ? {into} : {}), args: {...one.args, ...given}, ...(one.text ? {text: one.text} : {}), lang: tr('es', 'en'), ...(trial ? {trial: true} : {})});
    if (!answer.ok) { out.replaceChildren(el('p', 'err', said(answer))); return; }
    if (!answer.id && !answer.state) { out.replaceChildren(); notice(text(answer.said) || tr('Hecho', 'Done'), answer.undo?.path ? {label: tr('Deshacer', 'Undo'), run: async () => { const back = await api(answer.undo.path, answer.undo.body); if (!back.ok) notice(said(back), {bad: true}); }} : {}); if (answer.url || answer.open) window.hubPlace?.go({...answer, url: answer.url || answer.open}); return; }
    await follow(answer, out, trial);
  };
  box.append(node('div', 'pg-actions', button({open: tr('Abrir', 'Open'), ask: tr('Preguntar a Faustus', 'Ask Faustus'), mode: tr('Entrar', 'Go in')}[one.act] || tr('Hacerlo', 'Do it'), () => go(false), 'primary small'), one.trial ? button(tr('Probar', 'Try it'), () => go(true)) : null), out);
  return box;
}
async function follow(job, out, trial) {
  for (let n = 0; n < 400 && ['running', 'queued', 'waiting'].includes(job.state) && out.isConnected; n++) {
    await new Promise(done => setTimeout(done, 1200));
    const next = await api('/api/materials/convert?id=' + encodeURIComponent(job.id)).catch(() => null); if (next?.id) job = next;
  }
  if (job.state === 'needs_input') {
    const form = el('form', 'pg-list'), made = (job.asks || []).map(asked => [asked.arg, asked.options?.length ? choice(text(asked.label), asked.options.map(one => [one.value ?? one.id ?? one, text(one.label ?? one.name ?? one)]), asked.options[0].value ?? asked.options[0].id ?? asked.options[0], () => {}) : input('text', '', {required: true}), text(asked.label)]);
    form.append(node('div', 'pg-fields', made.map(([, box, label]) => field(label, box))), node('div', 'pg-actions', el('button', 'primary small', tr('Seguir', 'Go on'))));
    form.onsubmit = async event => { event.preventDefault(); const answer = await api('/api/materials/convert/resume', {id: job.id, args: Object.fromEntries(made.map(([arg, box]) => [arg, box.value]))}); if (!answer.ok) { notice(said(answer), {bad: true}); return; } follow(answer.id ? answer : {...job, state: 'running'}, out, trial); };
    out.replaceChildren(form); return;
  }
  const result = job.result;
  if (job.state === 'done' || result) out.replaceChildren(node('div', 'pg-line', el('b', '', text(result?.title) || text(job.title) || tr('Hecho', 'Done')), trial ? settle(job.id, result) : result?.uri ? button(tr('Abrir', 'Open'), () => openThing(result.uri, text(result.title))) : null));
  else out.replaceChildren(el('p', job.state === 'failed' ? 'err' : 'hint', text(job.error) || text((job.steps || []).find(step => step.error)?.error) || tr('No se ha podido hacer.', 'It could not be done.')));
}
