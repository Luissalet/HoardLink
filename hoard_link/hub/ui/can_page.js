// «Qué se puede hacer»: say what you want and the Hub answers which app does it, with your own things already in it; trying it
// takes it back without a trace (GET /api/can, docs/commons/can.md).
import {api, appName, button, choice, el, empty, field, input, node, notice, openThing, said, text, tr} from '/ui/page_parts.js';

let list = null, trials = null, fresh = null, words = null;
export function mount(root) {
  words = input('search', '', {placeholder: tr('Quiero apuntar un gasto de una factura', 'I want to note an expense from an invoice'), required: true}); words.setAttribute('aria-label', tr('Qué quieres hacer', 'What you want to do'));
  const form = el('form', 'tab-tools pg-sentence'); form.append(words, el('button', 'primary small', tr('Buscar cómo', 'Find how')));
  form.onsubmit = event => { event.preventDefault(); ask(); };
  list = el('div', 'pg-list'); trials = el('div', 'pg-section'); fresh = el('details', 'examples');
  fresh.append(el('summary', '', tr('Lo nuevo que se puede hacer', 'What is new')));
  fresh.addEventListener('toggle', async () => {
    if (!fresh.open) return;
    const answer = await api('/api/can/news?all=1&limit=60'); fresh.querySelector('ul')?.remove();
    fresh.append(node('ul', 'pg-lines', (answer.news || []).map(one => node('li', '', el('span', '', text(one.says)), el('small', 'hint', appName(one.app_name))))));
  });
  root.replaceChildren(form, trials, list, fresh);
  load();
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
  const answer = await api('/api/can', {q: words.value.trim(), limit: 6});
  if (!answer.ok) { list.replaceChildren(empty(said(answer))); return; }
  list.replaceChildren(...answer.plans.length ? answer.plans.map(plan) : [empty(tr('Ninguna aplicación sabe hacer eso.', 'No application knows how to do that.'))]);
}
function plan(one) {
  const things = [one.with, ...(one.others || [])].filter(Boolean), out = el('div'), given = {};
  let uri = one.with?.uri || '';
  const box = node('article', 'pg-card', node('div', 'pg-title', el('h3', '', text(one.does)), el('small', '', [one.apps.map(app => appName(app.name)).join(', '), text(one.gives_label), one.needs?.includes('model') ? tr('necesita el modelo', 'needs the model') : ''].filter(Boolean).join(' · '))));
  const fields = [];
  if (things.length) fields.push(field(tr('Con', 'With'), choice(tr('Con', 'With'), things.map(thing => [thing.uri, [thing.title, appName(thing.app_name)].join(' · ')]), uri, value => { uri = value; })));
  for (const asked of one.asks || []) { const made = input('text', '', {required: asked.required}); made.onchange = () => { given[asked.arg] = made.value.trim(); }; fields.push(field(text(asked.label), made)); }
  if (fields.length) box.append(node('div', 'pg-fields', fields));
  const go = async trial => {
    out.replaceChildren(el('p', 'hint', tr('En marcha…', 'Under way…')));
    if (one.act === 'open') { const place = one.spot || one.with?.uri || one.path || ''; if (place) { out.replaceChildren(); return openThing(place, text(one.does)); } }
    const answer = await api('/api/can/start', {id: one.id, ...(uri ? {uri} : {}), args: Object.fromEntries(Object.entries(given).filter(([, value]) => value)), ...(one.text ? {text: one.text} : {}), lang: tr('es', 'en'), ...(trial ? {trial: true} : {})});
    api('/api/can/chose', {q: words.value.trim(), key: one.key}).catch(() => {});
    if (!answer.ok) { out.replaceChildren(el('p', 'err', said(answer))); return; }
    await follow(answer, out, trial);
  };
  box.append(node('div', 'pg-actions', button(one.act === 'open' ? tr('Abrir', 'Open') : tr('Hacerlo', 'Do it'), () => go(false), 'primary small'), one.trial ? button(tr('Probar', 'Try it'), () => go(true)) : null), out);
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
