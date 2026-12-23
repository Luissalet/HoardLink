// «Desde que te fuiste», in Summary (Inbox): what arrived, was done or waits since the person was last here, by matter
// (/api/comeback, docs/commons/coming-back.md). Every line is settled in its owner and can be undone.
import {api, appName, button, dialog, el, empty, input, many, node, notice, openThing, said, text, tr} from '/ui/page_parts.js';

const HEAD = {decide: ['Por decidir', 'To decide'], broken: ['Sigue sin salir', 'Still failing'], arrived: ['Ha llegado', 'Arrived'], done: ['Se ha hecho', 'Done'], fixed: ['Falló y ya está bien', 'Failed and is fine now'], missed: ['Se pasó', 'Went by']};
const INFO = new Set(['arrived', 'done', 'fixed', 'missed']);
let box = null, data = null, since = '', open = new Set(), was = '';

export function mount(root) { box = root; was = ''; load(); }
export async function load(fresh = false) {
  const answer = await api('/api/comeback?' + new URLSearchParams({...(since ? {since} : {}), ...(fresh ? {fresh: '1'} : {})})).catch(() => null);
  if (!box?.isConnected || !answer?.ok) { if (answer && !answer.ok && since) { notice(said(answer), {bad: true}); since = ''; } return; }
  const mark = JSON.stringify([answer, tr('es', 'en'), [...open]]); if (mark === was) return; was = mark;
  data = answer; paint();
}
function paint() {
  const items = new Map(data.matters.flatMap(matter => matter.items.map(item => [item.id, [item, matter]]))), first = data.first.filter(id => items.has(id));
  const from = button(since || data.away ? tr('Desde otro momento', 'Since another moment') : tr('Desde un momento', 'Since a moment'), ask, 'ghost small');
  const rows = [node('div', 'hub-section-heading', el('h2', '', tr('Desde que te fuiste', 'Since you left')), node('div', 'pg-actions', from,
    since ? button(tr('Quitar', 'Clear'), () => { since = ''; return load(true); }, 'ghost small') : null, items.size && !since ? button(tr('Ya estoy al día', 'I am up to date'), close, 'small') : null))];
  if (!items.size) rows.push(empty(since ? tr('Desde entonces no hay nada.', 'Nothing since then.') : tr('No hay nada de una ausencia.', 'Nothing from an absence.')));
  else {
    rows.push(el('p', 'hint', text(data.headline)));
    const list = el('div', 'pg-list'); rows.push(list);
    if (first.length) list.append(card(tr('Vence antes', 'Due first'), first.map(id => items.get(id)[0])));
    for (const matter of data.matters) {
      const mine = matter.items.filter(item => !first.includes(item.id)); if (!mine.length) continue;
      const cut = open.has(matter.id) ? mine : mine.filter(item => matter.items.indexOf(item) < matter.shown), info = mine.filter(item => INFO.has(item.what));
      const made = card(matter.name || tr('Lo demás', 'Everything else'), cut, info.length > 1 ? button(tr('Dar por visto', 'Mark as seen'), () => settle(info, 'seen'), 'ghost small') : null);
      if (mine.length > cut.length) made.append(button(tr(`Ver ${mine.length - cut.length} más`, `See ${mine.length - cut.length} more`), () => { open.add(matter.id); paint(); }, 'ghost small'));
      list.append(made);
    }
  }
  box.replaceChildren(...rows);
}
function card(title, items, action) {
  let what = ''; const lines = [];
  for (const item of items) { if (item.what !== what) { what = item.what; lines.push(node('li', '', el('span', 'hint', tr(...HEAD[what] || ['', ''])))); lines.at(-1).classList.add('pg-kind'); } lines.push(line(item)); }
  return node('article', 'pg-card', node('div', 'pg-head', node('div', 'pg-title', el('h3', '', title)), action), node('ul', 'pg-lines', lines));
}
function line(item) {
  const uri = item.things?.[0] || item.url, name = text(item.title_i18n) || item.title, title = uri ? el('a', '', name) : el('b', '', name);
  if (uri) { title.href = '#'; title.onclick = event => { event.preventDefault(); if (/^https?:/.test(uri)) window.open(uri, '_blank', 'noopener'); else openThing(uri, name); }; }
  const date = text(item.when), about = item.expires ? (item.what === 'missed' ? tr('caducó ', 'ran out ') : item.late ? tr('venció ', 'was due ') : tr('vence ', 'due ')) + date : date;
  const can = new Set(item.actions || []), one = (id, es, en, kind = 'ghost small') => can.has(id) ? button(tr(es, en), () => settle([item], id), kind) : null;
  const write = item.ref?.kind === 'write';
  return node('li', '', node('div', 'pg-line', node('div', 'pg-title', node('b', '', title), el('span', '', text(item.text)), el('small', '', [item.app === 'hub' || item.app_name === 'hub' ? 'Hub' : appName(item.app_name), about].filter(Boolean).join(' · '))),
    node('div', 'pg-actions', one('keep', 'Conservar', 'Keep', 'small'), write ? one('discard', 'Deshacer', 'Undo') : one('discard', 'Descartar', 'Discard'), one('done', 'Hecho', 'Done', 'small'), one('retry', 'Reintentar', 'Try again', 'small'),
      can.has('snooze') ? button(tr('Aplazar', 'Put off'), () => later(item), 'ghost small') : null, can.has('seen') && !can.has('keep') && !can.has('done') ? one('seen', 'Visto', 'Seen') : null,
      can.has('review') || can.has('answer') ? button(tr('Ver', 'See'), () => { location.hash = '#hub/pending_decisions'; }, 'ghost small') : null)));
}
const SAID = {keep: ['Conservado', 'Kept'], discard: ['Descartado', 'Discarded'], done: ['Hecho', 'Done'], snooze: ['Aplazado', 'Put off'], seen: ['Visto', 'Seen'], retry: ['En marcha', 'Under way']};
async function settle(items, action, extra = {}) {
  const ids = items.map(item => item.id), answer = await api('/api/comeback/settle', {ids, action, ...(since ? {since} : {}), ...extra}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
  notice(items.length > 1 ? many(items.length, 'cosa vista', 'cosas vistas', 'thing seen', 'things seen') : tr(...SAID[action]), items[0].ref?.kind === 'write' && action === 'discard' ? {} : {label: tr('Deshacer', 'Undo'), run: async () => { const back = await api('/api/comeback/settle', {ids, action: 'undo'}).catch(() => null); if (!back?.ok) notice(said(back), {bad: true}); await load(true); }});
  await load(true);
}
function later(item) {
  dialog(tr('Aplazar', 'Put off'), (body, close) => body.append(node('div', 'pg-actions', [['evening', 'Esta tarde', 'This evening'], ['tomorrow', 'Mañana', 'Tomorrow'], ['week', 'La semana que viene', 'Next week']].map(([until, es, en]) => button(tr(es, en), async () => { close(); await settle([item], 'snooze', {until}); }, 'small')))));
}
function ask() {
  dialog(tr('Desde cuándo', 'Since when'), (body, close) => {
    const words = input('text', since, {placeholder: tr('ayer, el viernes, hace 3 días', 'yesterday, friday, 3d'), required: true}), form = el('form', 'pg-actions');
    words.setAttribute('aria-label', tr('Desde cuándo', 'Since when')); form.append(words, el('button', 'primary small', tr('Ver', 'See')));
    form.onsubmit = async event => { event.preventDefault(); since = words.value.trim(); close(); await load(true); };
    body.append(form);
  });
}
async function close() {
  const answer = await api('/api/comeback/close', {}).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
  if (answer.waiting) notice(tr(answer.waiting === 1 ? 'Una cosa sigue esperando en su sitio' : `${answer.waiting} cosas siguen esperando en su sitio`, answer.waiting === 1 ? 'One thing still waits in its place' : `${answer.waiting} things still wait in their place`));
  await load(true);
}
