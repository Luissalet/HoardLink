// «Encargos a las apps»: a sentence becomes pieces that several apps make on their own, to keep, discard or ask again with a
// correction (GET /api/orders, docs/commons/orders.md). The production orders of the Agora are in the tab beside this one.
import {api, appIcon, appName, button, choice, dialog, el, empty, field, input, keep, many, node, notice, openThing, said, text, tr, when} from '/ui/page_parts.js';

const STATE = {working: ['Haciéndose', 'Under way'], deciding: ['Te espera', 'Waits for you'], stopped: ['Parado', 'Stopped'], paused: ['En pausa', 'Paused'], done: ['Terminado', 'Finished'], archived: ['Archivado', 'Archived']};
const PIECE = {waiting: ['Espera su turno', 'Waits its turn'], making: ['Haciéndose', 'Under way'], ready: ['Lista', 'Ready'], kept: ['Conservada', 'Kept'], discarded: ['Descartada', 'Discarded'], stopped: ['Parada', 'Stopped']};
let words = null, planBox = null, front = null, usual = null, things = [], list = null, was = '', turn = 0, archived = false, changing = '';
const open = new Set();
export function mount(root) {
  words = input('textarea', words?.value || '', {rows: 2, maxLength: 2000, required: true, placeholder: tr('Un recordatorio y un gasto a partir de la multa de aparcamiento', 'A reminder and an expense from the parking fine')}); words.setAttribute('aria-label', tr('Qué quieres', 'What you want'));
  planBox = el('div'); list = el('div', 'pg-list'); was = ''; front = el('div'); usual = el('details');
  const form = el('form', 'pg-card pg-drop'), see = el('button', 'primary small', tr('Ver qué se haría', 'See what would be made'));
  form.append(node('label', 'pg-field', words), front, node('div', 'pg-actions', see, button(tr('Con una cosa tuya', 'With a thing of yours'), bring, 'ghost small')), usual);
  form.onsubmit = event => { event.preventDefault(); plan({}); };
  usual.append(el('summary', '', tr('Los que se suelen encargar', 'The usual ones')), el('div'));
  usual.addEventListener('toggle', () => { if (usual.open) kinds(); });
  paintFront();
  const old = input('checkbox', archived); old.onchange = () => { archived = old.checked; was = ''; load(); };
  root.replaceChildren(form, planBox, node('div', 'tab-tools', node('label', 'pg-check', old, tr('Ver también los archivados', 'Show the archived ones too'))), list);
  keep(root, load, 4);
}
/** #hub/app_orders?words=…&u=hoard://…: a sentence and its things, brought from another place. */
async function arrive() {
  const q = new URLSearchParams((/^#hub\/app_orders\?(.*)$/.exec(location.hash) || [])[1] || ''); if (![...q].length) return;
  history.replaceState(null, '', '#hub/app_orders'); if (q.get('id')) { open.add(q.get('id')); return; }
  words.value = q.get('words') || ''; things = await Promise.all(q.getAll('u').map(async uri => { const one = await api('/api/things/one?uri=' + encodeURIComponent(uri)).catch(() => null); return {uri, title: (one?.thing || one)?.title || uri}; }));
  paintFront(); if (words.value) plan({}); else words.focus();
}
/** The orders that are usually given, each with something of the person that fits. */
async function kinds() {
  const answer = await api('/api/orders/kinds').catch(() => null), box = usual.lastElementChild;
  if (!answer?.ok) { box.replaceChildren(empty(said(answer))); return; }
  box.replaceChildren(node('ul', 'pg-lines', answer.kinds.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(one.name)), el('span', '', text(one.words)), one.with[0] ? el('small', '', tr('Con ', 'With ') + (one.things.length > 1 ? many(one.things.length, 'cosa', 'cosas', 'thing', 'things') : one.with[0].title)) : null),
    button(tr('Usar', 'Use'), () => { words.value = text(one.words); things = one.with.filter(row => one.things.includes(row.uri)).map(row => ({uri: row.uri, title: row.title})); usual.open = false; paintFront(); return plan({}); }, 'small'))))));
}
function paintFront() {
  front.replaceChildren(...things.length ? [node('div', 'pg-actions', el('span', 'hint', tr('Con:', 'With:')), things.map(one => button(`${one.title} ×`, () => { things = things.filter(row => row !== one); paintFront(); if (!planBox.hidden && planBox.children.length) return plan({}); }, 'chip btn')))] : []);
  for (const made of front.querySelectorAll('button')) made.setAttribute('aria-label', tr('Quitar ', 'Leave out ') + made.textContent.slice(0, -2));
}
/** Chooses the thing the order is about, by its words. */
function bring() {
  dialog(tr('Con qué', 'With what'), (body, close) => {
    const find = input('search', '', {placeholder: tr('Buscar entre tus cosas', 'Search your things')}), found = el('div'); let turn_ = 0; find.setAttribute('aria-label', find.placeholder);
    const look = async () => {
      const mine = ++turn_, answer = await api('/api/things?' + new URLSearchParams({limit: 20, q: find.value.trim()})).catch(() => null); if (mine !== turn_) return;
      found.replaceChildren(answer?.things?.length ? node('ul', 'pg-lines', answer.things.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-head', appIcon(one.app), node('div', 'pg-title', el('b', '', one.title), el('small', '', [text(one.type_label), appName(one.app_name)].join(' · ')))), button(tr('Poner', 'Add'), () => { if (!things.some(row => row.uri === one.uri)) things.push({uri: one.uri, title: one.title}); close(); paintFront(); words.focus(); }, 'small'))))) : empty(tr('Nada con esas palabras.', 'Nothing with those words.')));
    };
    find.oninput = () => { clearTimeout(find.wait); find.wait = setTimeout(look, 220); }; body.append(node('label', 'pg-field', find), found); look();
  });
}
/** What would be made, by which app, and what it asks first. Nothing starts until it is ordered. */
async function plan(answers, drop = []) {
  const asked = {words: words.value.trim(), things: things.map(one => one.uri), lang: tr('es', 'en'), answers, drop}, answer = await api('/api/orders/plan', asked);
  if (!answer.ok) { planBox.replaceChildren(el('p', 'err', said(answer))); return; }
  const questions = answer.questions.map(one => {
    const options = (one.options || []).map(row => [row.uri ?? row.value ?? row.id, [text(row.title ?? row.label ?? row.name), row.app_name ? appName(row.app_name) : ''].filter(Boolean).join(' · ')]);
    const change = value => plan({...answers, [one.id]: value}, drop);
    if (options.length) return field(text(one.label), choice(text(one.label), options, one.value ?? '', change));
    const made = input('text', one.value ?? ''); made.onchange = () => change(made.value); return field(text(one.label), made);
  });
  const order = button(tr('Encargarlo', 'Order it'), async () => {
    const made = await api('/api/orders', asked);
    if (!made.ok) { notice(said(made), {bad: true}); return; }
    words.value = ''; things = []; paintFront(); planBox.replaceChildren(); open.add(made.order.id); was = ''; load();
  }, 'primary small');
  order.disabled = !answer.pieces.length;
  planBox.replaceChildren(node('article', 'pg-card pg-drop', el('h3', '', answer.title), questions.length ? node('div', 'pg-fields', questions) : null,
    node('ul', 'pg-lines', answer.pieces.map(piece => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', piece.title), el('small', '', [appName(piece.app_name), text(piece.does)].join(' · '))),
      button(tr('Quitar', 'Leave out'), () => plan(answers, [...drop, piece.id]), 'ghost small')))), answer.missing.map(one => node('li', '', el('span', 'err', `${text(one.name)}: ${text(one.why)}`)))),
    answer.unclear && !answer.pieces.length ? el('p', 'hint', tr('Di qué tiene que salir: un retrato, un vídeo, una presentación, una figura…', 'Say what should come out: a portrait, a video, a presentation, a figure…')) : null,
    node('div', 'pg-actions', order, drop.length ? button(tr('Volver a poner lo quitado', 'Put back what was left out'), () => plan(answers), 'ghost small') : null, button(tr('Cancelar', 'Cancel'), () => planBox.replaceChildren(), 'ghost small'))));
}

export async function load() {
  if (/^#hub\/app_orders\?/.test(location.hash)) arrive();
  const mine = ++turn, answer = await api('/api/orders?limit=40' + (archived ? '&archived=1' : '')).catch(() => null);
  if (mine !== turn) return;
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  for (const one of answer.orders) if (one.state === 'deciding' && !known.has(one.id)) open.add(one.id);
  for (const one of answer.orders) known.add(one.id);
  const whole = new Map(await Promise.all(answer.orders.filter(one => open.has(one.id)).map(async one => [one.id, (await api('/api/orders/one?id=' + encodeURIComponent(one.id))).order])));
  if (mine !== turn || list.contains(document.activeElement) && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
  const signature = JSON.stringify([answer.orders, [...whole], changing, tr('es', 'en')]);
  if (signature === was) return; was = signature;
  list.replaceChildren(...answer.orders.length ? answer.orders.map(one => card(one, whole.get(one.id))) : [empty(tr('Aún no hay encargos.', 'There are no orders yet.'))]);
}
const known = new Set();
async function post(path, body, done) {
  const answer = await api('/api/orders' + path, body);
  if (!answer.ok) notice(said(answer), {bad: true}); else if (done) notice(done, answer.undo ? {label: tr('Deshacer', 'Undo'), run: () => post('/undo', {undo: answer.undo})} : {});
  was = ''; await load(); return answer;
}
function card(one, whole) {
  const shown = open.has(one.id);
  return node('article', 'pg-card', node('div', 'pg-head', node('div', 'pg-title', el('h3', '', one.title), el('small', '', [one.words, when(one.created)].join(' · '))), el('span', 'chip ' + ({deciding: 'warn', stopped: 'bad', done: 'on'}[one.state] || ''), `${tr(...(STATE[one.state] || STATE.working))} · ${tr(`${one.made} de ${one.total}`, `${one.made} of ${one.total}`)}`)),
    shown && whole ? node('ul', 'pg-lines', whole.pieces.map(piece => pieceLine(one, piece))) : null,
    node('div', 'pg-actions', button(shown ? tr('Ocultar', 'Hide') : tr(`Ver ${many(one.total, 'pieza', 'piezas', 'piece', 'pieces')}`, `See ${many(one.total, 'pieza', 'piezas', 'piece', 'pieces')}`), () => { shown ? open.delete(one.id) : open.add(one.id); was = ''; return load(); }, 'ghost small'),
      one.ready > 1 ? button(tr('Conservar todo', 'Keep all'), () => post('/decide', {id: one.id, pieces: ['all'], decision: 'keep'}, tr('Conservado', 'Kept'))) : null,
      one.state === 'working' || one.state === 'paused' ? button(one.state === 'paused' ? tr('Seguir', 'Go on') : tr('Pausar', 'Pause'), () => post('/pause', {id: one.id, paused: one.state !== 'paused'}), 'ghost small') : null, el('span', 'spacer'), button(tr('Cambiar el nombre', 'Rename'), () => rename(one), 'ghost small'),
      button(one.state === 'archived' ? tr('Recuperar', 'Bring back') : tr('Archivar', 'Archive'), () => post('/edit', {id: one.id, archived: one.state !== 'archived'}, one.state === 'archived' ? tr('Recuperado', 'Brought back') : tr('Archivado', 'Archived')), 'ghost small')));
}
function rename(one) {
  dialog(tr('Nombre del encargo', 'Name of the order'), (body, close) => {
    const title = input('text', one.title, {maxLength: 200, required: true}), form = el('form', 'pg-dialog-body'); form.append(field(tr('Nombre', 'Name'), title), node('div', 'pg-actions', el('button', 'primary small', tr('Guardar', 'Save'))));
    form.onsubmit = async event => { event.preventDefault(); close(); await post('/edit', {id: one.id, title: title.value.trim()}, tr('Nombre cambiado', 'Renamed')); }; body.append(form);
  });
}
function pieceLine(order, piece) {
  const decide = (decision, more, done) => post('/decide', {id: order.id, pieces: [piece.id], decision, ...more}, done), result = piece.result;
  const key = order.id + piece.id, item = node('li', piece.state === 'discarded' ? 'is-over' : '', node('div', 'pg-line',
    node('div', 'pg-head', appIcon(piece.app), node('div', 'pg-title', el('b', '', piece.title), el('small', '', [tr(...(PIECE[piece.state] || PIECE.waiting)), appName(piece.app_name), text(piece.does), piece.progress ? `${Math.round(piece.progress * 100)} %` : ''].filter(Boolean).join(' · ')),
      piece.error ? el('small', 'err', text(piece.error)) : null, ...(piece.checks?.notes || []).map(one => el('small', '', text(one))))),
    node('div', 'pg-actions', result?.uri && piece.state !== 'discarded' ? button(tr('Abrir', 'Open'), () => openThing(result.uri, text(result.title)), 'ghost small') : null,
      piece.state === 'ready' ? button(tr('Conservar', 'Keep'), () => decide('keep', {}, tr('Conservada', 'Kept'))) : null,
      piece.state === 'discarded' ? button(tr('Volver a hacerla', 'Make it again'), () => decide('again', {}, tr('Se hace otra vez', 'It is made again')), 'ghost small') : null,
      piece.state === 'ready' || piece.state === 'kept' ? button(tr('Así no', 'Not like this'), () => { changing = changing === key ? '' : key; was = ''; return load(); }, 'ghost small') : null,
      ['ready', 'stopped'].includes(piece.state) ? button(tr('Repetir', 'Do it again'), () => decide('again', {}, tr('Se hace otra vez', 'It is made again')), 'ghost small') : null,
      ['ready', 'kept', 'stopped'].includes(piece.state) ? button(tr('Descartar', 'Discard'), () => decide('discard', {}, tr('Descartada', 'Discarded')), 'ghost small') : null)));
  if (/^(image|deck|mesh|video|document)$/.test(piece.type) && result?.preview && piece.state !== 'discarded') { const at = el('div', 'pg-diff'); item.append(at); picture(result.preview, at); }
  if (piece.asks?.length) {
    const made = piece.asks.map(one => [one.arg, (one.options || []).length ? choice(text(one.label), one.options.map(row => [row.value ?? row.id ?? row, text(row.label ?? row.name ?? row)]), one.default ?? one.options[0].value ?? one.options[0].id ?? one.options[0], () => {}) : input('text', one.default ?? '', {required: true}), text(one.label)]);
    const form = el('form', 'pg-list'); form.append(node('div', 'pg-fields', made.map(([, box, label]) => field(label, box))), node('div', 'pg-actions', el('button', 'primary small', tr('Contestar', 'Answer'))));
    form.onsubmit = event => { event.preventDefault(); document.activeElement?.blur(); post('/answer', {id: order.id, piece: piece.id, args: Object.fromEntries(made.map(([arg, box]) => [arg, box.value]))}); };
    item.append(form);
  }
  if (changing === key) {
    const note = input('text', '', {maxLength: 600, placeholder: tr('Más vieja, con el vestido azul', 'Older, with the blue dress')}), values = {}; note.setAttribute('aria-label', tr('Qué cambias', 'What you change'));
    const form = el('form', 'pg-list'), offers = (piece.offers || []).map(one => { const options = (one.options || []).map(row => [row.value ?? row, text(row.label ?? row)]); if (options.length) return field(text(one.label), choice(text(one.label), options, one.value ?? '', value => { values[one.arg] = value; })); const box = input('text', one.value ?? ''); box.onchange = () => { values[one.arg] = box.value; }; return field(text(one.label), box); });
    form.append(offers.length ? node('div', 'pg-fields', offers) : '', node('label', 'pg-field', note), node('div', 'pg-actions', el('button', 'primary small', tr('Hacerla así', 'Make it so'))));
    form.onsubmit = event => { event.preventDefault(); if (!note.value.trim() && !Object.keys(values).length) return; document.activeElement?.blur(); changing = ''; decide('change', {note: note.value.trim(), values}, tr('Se hace otra vez', 'It is made again')); };
    item.append(form);
  }
  if (piece.versions?.length) item.append(node('div', 'pg-actions', el('span', 'hint', tr('Versiones de antes:', 'Earlier versions:')), ...piece.versions.map((one, i) => button(String(one.version ?? i + 1), () => post('/restore', {id: order.id, version: one.id}, tr('Recuperada', 'Brought back')), 'ghost small')),
    result?.preview && piece.versions.at(-1)?.result?.preview ? button(tr('Comparar con la última', 'Compare with the last one'), () => versus(piece), 'ghost small') : null));
  return item;
}
/** A piece beside how it was in its earlier version. */
async function versus(piece) {
  const old = piece.versions.at(-1), [before, after] = await Promise.all([api(old.result.preview), api(piece.result.preview)].map(one => one.catch(() => null)));
  if (!before?.blocks?.length || !after?.blocks?.length) { notice(tr('Una de las dos ya no está.', 'One of the two is gone.'), {bad: true}); return; }
  dialog(piece.title, body => { const side = (label, view) => { const at = el('div', 'pg-diff is-whole'); for (const block of view.blocks.slice(0, 3)) draw(block, at); return node('div', '', el('b', '', label), at); }; body.append(node('div', 'pg-fields', side(tr('Antes', 'Before'), before), side(tr('Ahora', 'Now'), after))); }).classList.add('pg-wide');
}
function draw(block, at) { if (block.as === 'image' && block.src) { const image = el('img'); image.src = block.src; image.alt = block.alt || ''; at.append(image); } else if (block.as === 'text') at.append(String(block.text).slice(0, 4000)); else if ((block.as === 'audio' || block.as === 'video') && block.src) { const made = el(block.as); made.controls = true; made.src = block.src; at.append(made); } }
async function picture(url, at) {
  const answer = await api(url).catch(() => null);
  for (const block of (answer?.blocks || []).slice(0, 3)) if (block.as === 'image' && block.src) { const image = el('img'); image.src = block.src; image.alt = block.alt || ''; at.append(image); } else if (block.as === 'text') at.append(String(block.text).slice(0, 600));
}
