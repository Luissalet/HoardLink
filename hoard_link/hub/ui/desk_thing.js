// A thing of the Desk, opened: how it looks, where it comes from and what came out of it, what it can become now or tonight, what the
// assistants did to it and how it was before (docs/facets/desk.md).
import {api, appName, button, dialog, el, empty, field, input, node, notice, openThing, said, segment, text, tr, when} from '/ui/page_parts.js';

const TAKES = {seconds: ['unos segundos', 'a few seconds'], minutes: ['unos minutos', 'a few minutes'], hours: ['unas horas', 'some hours']};
const takes = time => TAKES[time] ? tr(...TAKES[time]) : typeof time === 'number' ? time < 90 ? `${Math.max(1, Math.round(time))} s` : `${Math.round(time / 60)} min` : text(time);
export const running = new Map();       // what is being made, by the thing it comes from

// -- how it looks ---------------------------------------------------------------------------------------------------------------
async function look(one, box) {
  const answer = await api('/api/things/preview?uri=' + encodeURIComponent(one.uri)).catch(() => null), blocks = answer?.blocks || [];
  const first = blocks[0], parts = [];
  if (first?.as === 'image' && first.src) parts.push(picture(first.src, one.title));
  else if (first?.as === 'gallery') parts.push(...(first.items || first.images || []).slice(0, 4).map(row => picture(row.src || row, one.title)));
  else if (first?.as === 'audio' || first?.as === 'video') { const made = el(first.as); made.controls = true; made.src = first.src; parts.push(made); }
  else if (first?.as === 'table') { const table = el('table', 'pg-table'), line = (cells, tag) => node('tr', '', cells.map(cell => el(tag, '', text(cell)))); if (first.columns?.length) table.append(line(first.columns.map(cell => cell?.label ?? cell), 'th')); for (const row of (first.rows || []).slice(0, 8)) table.append(line(Array.isArray(row) ? row : Object.values(row), 'td')); parts.push(table); }
  const words = blocks.find(block => (block.as === 'text' || block.as === 'code') && block.text), facts = blocks.find(block => block.as === 'facts');
  if (words && !parts.some(part => part.tagName === 'TABLE')) parts.push(el('div', 'pg-diff', String(words.text).replace(/^#+\s*/gm, '').replace(/\*\*|__/g, '').slice(0, 900)));
  if (facts) parts.push(node('dl', 'pg-facts', (facts.items || []).flatMap(row => [el('dt', '', text(row.label)), el('dd', '', text(row.value))])));
  if (first?.as === 'document' && first.image) parts.unshift(picture(first.image.src || first.image, one.title));
  box.replaceChildren(...parts.length ? parts : [empty(tr('Su app no enseña una vista.', 'Its app gives no view of it.'))]);
  // A document without a picture of its own: the Hub draws its first page.
  if (first && !first.image && (first.as === 'document' || first.as !== 'image' && one.formats?.some?.(type => type === 'document/pdf' || type === 'deck/pdf'))) for (let n = 0; n < 5 && box.isConnected; n++) {
    const page = await api('/api/desk/look?uri=' + encodeURIComponent(one.uri)).catch(() => null);
    if (page?.pending) { await new Promise(next => { setTimeout(next, 1200); }); continue; }
    if (page?.ok && page.image) { if (box.querySelector('.hub-empty, .hint')) box.replaceChildren(); box.prepend(picture(page.image, one.title)); }
    return;
  }
}
function picture(src, alt) { const made = el('img', 'pg-look'); made.src = src; made.alt = alt || ''; made.onerror = () => made.remove(); return made; }

// -- what it can become ------------------------------------------------------------------------------------------------------------
/** Leaves something for Faustus to do with one or several things, now or tonight. */
export async function order(things, words, moment, extra = {}) {
  const [first] = things, several = things.length > 1;
  const answer = await api('/api/night/queue', {uri: first.uri, title: several ? tr(`${things.length} cosas`, `${things.length} things`) : first.title, when: moment,
    instruction: several ? `${words}\n${things.map(one => `${one.title} (${one.uri})`).join('\n')}` : words, ...(several ? {uris: things.map(one => one.uri)} : {}), ...extra}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return false; }
  const mark = answer.mark?.id;
  notice(moment === 'now' ? tr('En marcha. Saldrá entre tus decisiones pendientes al acabar.', 'Under way. It comes to your pending decisions when it is done.') : tr('Queda para esta noche', 'Left for tonight'), mark && moment !== 'now' ? {label: tr('Quitar', 'Remove'), run: async () => { const back = await api(`/api/night/queue/${encodeURIComponent(mark)}/remove`, {}); if (!back.ok) notice(said(back), {bad: true}); }} : {});
  return true;
}
/** What is wanted in words, now or tonight. */
export function asking(things, done) {
  const form = el('form', 'pg-list'), words = input('textarea', '', {required: true, rows: 2, maxLength: 1200, placeholder: things.length > 1 ? tr('Qué hay que hacer con todas', 'What to do with all of them') : tr('Qué hay que hacer con esto', 'What to do with this')}); let moment = 'now';
  form.append(node('label', 'pg-field', el('span', '', tr('Encargárselo a Faustus', 'Ask Faustus for it')), words), node('div', 'pg-actions', segment(tr('Cuándo', 'When'), [['now', tr('Ahora', 'Now')], ['tonight', tr('Esta noche', 'Tonight')]], moment, value => { moment = value; }), el('button', 'small', tr('Encargar', 'Order'))));
  form.onsubmit = async event => { event.preventDefault(); if (await order(things, words.value.trim(), moment)) done(); };
  return form;
}
async function becomes(one, box, act) {
  const answer = await api('/api/materials/routes?' + new URLSearchParams({uri: one.uri, lang: tr('es', 'en')})).catch(() => null), by = new Map();
  for (const route of answer?.routes || []) { const key = `${route.to}|${text(route.to_label)}`; if (by.has(key)) by.get(key).push(route); else by.set(key, [route]); }
  if (!by.size) { box.replaceChildren(empty(tr('Ninguna app sabe seguir desde aquí.', 'No app can take it from here.'))); return; }
  let whole = false; const list = el('ul', 'pg-lines'), rows = [...by.values()];
  const paint = () => list.replaceChildren(...(whole ? rows : rows.slice(0, 6)).map(ways => way(one, ways, act)), ...whole || rows.length <= 6 ? [] : [node('li', '', button(tr(`Ver ${rows.length - 6} más`, `See ${rows.length - 6} more`), () => { whole = true; paint(); }, 'ghost small'))]);
  paint(); box.replaceChildren(list);
}
function way(one, ways, act) {
  const [route] = ways, place = el('div'), names = one_ => one_.steps.map(step => appName(step.app_name || step.app)).filter((name, i, all) => all[i - 1] !== name).join(' → ');
  const line = node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(route.to_label)), el('small', '', [names(route), takes(route.time)].filter(Boolean).join(' · '))), button(tr('Convertir', 'Turn into it'), () => {
    if (place.children.length) { place.replaceChildren(); return; }
    let chosen = route, moment = 'now', made = []; const form = el('form', 'pg-list'), asks = el('div', 'pg-fields');
    const ask = () => { made = (chosen.asks || []).map(row => [row, input('text', row.default ?? '', {required: Boolean(row.required)})]); asks.replaceChildren(...made.map(([row, box]) => field(text(row.label), box))); };
    ask();
    form.append(ways.length > 1 ? field(tr('Con qué app', 'With which app'), pick(ways.map(row => [row.id, [names(row), takes(row.time)].filter(Boolean).join(', ')]), route.id, id => { chosen = ways.find(row => row.id === id); ask(); })) : '', asks,
      node('div', 'pg-actions', segment(tr('Cuándo', 'When'), [['now', tr('Ahora', 'Now')], ['tonight', tr('Esta noche', 'Tonight')]], moment, value => { moment = value; }), el('button', 'primary small', chosen.outside ? tr('Enviar', 'Send') : tr('Hacerlo', 'Do it'))));
    form.onsubmit = async event => {
      event.preventDefault(); const args = Object.fromEntries(made.map(([row, box]) => [row.arg, box.value.trim()]).filter(([, value]) => value));
      if (moment === 'tonight') { if (await order([one], tr('Convertir en ', 'Turn into ') + text(route.to_label).toLowerCase(), 'tonight', {convert: {to: chosen.to, route: chosen.id, args}})) act.close(); return; }
      const job = await api('/api/materials/convert', {uri: one.uri, route: chosen.id, to: chosen.to, args, lang: tr('es', 'en'), ...(one.in?.uri ? {project: one.in.uri} : {})}).catch(() => null);
      if (!job?.ok || !job.id) { notice(said(job), {bad: true}); return; }
      act.close(); follow(job, act.reload);
    };
    place.replaceChildren(form);
  }, 'small')), place);
  return line;
}
function pick(options, value, change) { const made = el('select'); for (const [id, label] of options) { const row = el('option', '', label); row.value = id; made.append(row); } made.value = value; made.onchange = () => change(made.value); return made; }
/** How a conversion goes: it is said when it ends, wherever the person is in the Hub. */
export async function follow(job, reload) {
  notice(tr('En marcha', 'Under way')); running.set(job.id, job); reload?.();
  for (let wait = 700; ['running', 'queued', 'waiting'].includes(job.state || 'running'); wait = Math.min(4000, wait * 1.3)) {
    await new Promise(next => { setTimeout(next, wait); });
    const next = await api('/api/materials/convert?id=' + encodeURIComponent(job.id)).catch(() => null); if (next?.id) job = next; else if (next && next.code !== 'offline') break;
  }
  running.delete(job.id); const made = job.result || {};
  if (job.state === 'done') notice(`${tr('Hecho', 'Done')}: ${text(made.title) || text(job.title) || ''}`, made.uri ? {label: tr('Abrir', 'Open'), run: () => openThing(made.uri, text(made.title))} : made.open ? {label: tr('Abrir', 'Open'), run: () => { window.open(made.open, '_blank', 'noopener'); }} : {});
  else notice(job.state?.startsWith('needs') ? tr('Falta algo para seguir', 'Something is missing to go on') : text(job.error) || tr('No se ha podido hacer.', 'It could not be done.'), {bad: true, label: tr('Verlo', 'See it'), run: () => { location.hash = '#hub/flows'; }});
  reload?.();
}
export async function redo(uri, reload) {
  const answer = await api('/api/materials/redo', {uri}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
  if (answer.state === 'waiting_decision') { notice(tr('Ya hay una versión nueva. Está al lado de esta.', 'There is a new version already. It is beside this one.')); return; }
  if (answer.id) follow(answer, reload);
}

// -- the whole of it ------------------------------------------------------------------------------------------------------------------
/** `act`: {close, reload, go(uri)}; `late`: what the Hub says of it when its origin has changed. */
export function fill(body, one, act, late) {
  const view = node('div', 'pg-list', el('p', 'hint', tr('Cargando…', 'Loading…'))), from = el('div'), into = node('div', 'pg-list', el('p', 'hint', tr('Cargando…', 'Loading…'))), agents = el('div', 'pg-list');
  const link = (uri, title) => { const made = el('a', '', title || uri); made.href = '#'; made.onclick = event => { event.preventDefault(); act.close(); act.go(uri, title); }; return made; };
  look(one, view);
  api('/api/things/one?uri=' + encodeURIComponent(one.uri)).then(answer => {
    const whole = answer.thing || answer, made = whole.made || [], rows = [];
    if (whole.made_from) rows.push(el('dt', '', tr('Viene de', 'Made from')), node('dd', '', whole.made_from.uri ? link(whole.made_from.uri, whole.made_from.title) : whole.made_from.title || ''));
    if (made.length) rows.push(el('dt', '', tr('Ha dado', 'Led to')), node('dd', '', made.flatMap((row, i) => [i ? ', ' : '', link(row.uri, row.title || text(row.type_label))])));
    if (rows.length) from.replaceChildren(node('dl', 'pg-facts', rows));
  }).catch(() => {});
  if (late) from.after(node('div', 'pg-line', el('span', '', tr(`Se ha quedado atrás: «${late.source?.title || ''}» ha cambiado después.`, `Out of date: “${late.source?.title || ''}” has changed since.`) + (late.edited ? tr(' La has tocado a mano: saldrá otra y esta se queda.', ' You edited it by hand: a new one is made and this one stays.') : '')), late.can_redo === false ? null : button(tr('Rehacer', 'Do it again'), () => { act.close(); return redo(one.uri, act.reload); }, 'small')));
  becomes(one, into, act);
  api('/api/changes?limit=4&uri=' + encodeURIComponent(one.uri)).then(answer => {
    const rows = (answer.changes || []).filter(row => row.what !== 'undo').slice(0, 3); if (!rows.length) return;
    const all = el('a', '', tr('Ver y deshacer', 'See and undo')); all.href = '#hub/changes?uri=' + encodeURIComponent(one.uri); all.onclick = () => act.close();
    agents.replaceChildren(el('b', '', tr('Lo que hicieron los asistentes', 'What the assistants did')), node('ul', 'pg-lines', rows.map(row => node('li', '', node('div', 'pg-title', el('span', '', text(row.reason) || text(row.title) || tr('Sin motivo apuntado', 'No reason noted')), el('small', '', [when(row.at), row.agent ? row.agent[0].toUpperCase() + row.agent.slice(1) : '', row.state === 'undone' ? tr('deshecho', 'undone') : ''].filter(Boolean).join(' · ')))))), all);
  }).catch(() => {});
  const convert = el('details'), askFor = el('details');
  convert.append(el('summary', '', tr('Convertir en otra cosa', 'Turn into something else')), into); askFor.append(el('summary', '', tr('Pedir otra cosa', 'Ask for something else')), asking([one], act.close));
  body.append(view, from, convert, askFor, agents);
}
/** Two things, or one with how it was: the family's own comparing. */
export async function compare(before, after, labels, title) {
  if (!customElements.get('hoard-compare')) { window.hoardGestures ||= {off: true}; const family = await import('/api/family/gestures.js'); await family.styled; await customElements.whenDefined('hoard-compare'); }
  dialog(title, body => {
    const made = document.createElement('hoard-compare'), place = el('div', 'pg-compare'); made.style.height = '100%';
    made.setAttribute('before-label', labels[0]); made.setAttribute('after-label', labels[1]); made.setAttribute('before', before); made.setAttribute('after', after); place.append(made); body.append(place);
  }).classList.add('pg-wide');
}
