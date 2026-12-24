// «Capturar»: one door for whatever arrives. A text, a link, files or a recording go in; the Hub reads them and says which app
// each belongs to, and one press takes it there (GET /api/capture, docs/commons/capture.md).
import {api, appIcon, appName, button, choice, dialog, el, empty, field, input, keep, node, notice, openThing, said, text, tr, when} from '/ui/page_parts.js';

const ROUTE = '/api/capture';
let list = null, state = 'waiting', was = '', turn = 0, badge = null;

export function mount(root) {
  list = el('div', 'pg-list'); was = '';
  const words = input('textarea', '', {placeholder: tr('Un texto o un enlace', 'A text or a link'), rows: 2}), files = input('file', '', {multiple: true});
  words.setAttribute('aria-label', words.placeholder); files.setAttribute('aria-label', tr('Archivos', 'Files')); files.hidden = true;
  const pick = button(tr('Elegir archivos', 'Choose files'), () => files.click(), 'small');
  files.onchange = () => { pick.textContent = files.files.length ? [...files.files].map(file => file.name).join(', ').slice(0, 60) : tr('Elegir archivos', 'Choose files'); };
  const photo = input('file', '', {accept: 'image/*'}); photo.setAttribute('capture', 'environment'); photo.hidden = true; photo.setAttribute('aria-label', tr('Foto', 'Photo'));
  photo.onchange = async () => { const taken = [...photo.files]; photo.value = ''; if (taken.length) await put('', taken); };
  const form = el('form', 'pg-card pg-drop'), send = el('button', 'primary small', tr('Capturar', 'Capture')), record = button(tr('Grabar una nota de voz', 'Record a voice note'), () => voice(record), 'ghost small');
  form.append(node('label', 'pg-field', words), node('div', 'pg-actions', send, pick, files, matchMedia('(pointer: coarse)').matches ? button(tr('Hacer una foto', 'Take a photo'), () => photo.click(), 'small') : null, photo, navigator.mediaDevices?.getUserMedia && window.MediaRecorder ? record : null));
  form.onsubmit = async event => {
    event.preventDefault(); send.disabled = true;
    const done = await put(words.value.trim(), [...files.files]);
    send.disabled = false; if (done) { words.value = ''; files.value = ''; files.onchange(); }
  };
  words.onpaste = event => { if (event.clipboardData?.files.length) { event.preventDefault(); put('', [...event.clipboardData.files]); } };
  form.ondragover = event => event.preventDefault();
  form.ondrop = event => { event.preventDefault(); put(event.dataTransfer.files.length ? '' : event.dataTransfer.getData('text/uri-list') || event.dataTransfer.getData('text/plain'), [...event.dataTransfer.files]); };
  const tabs = node('div', 'tab-tools', choice(tr('Qué enseñar', 'What to show'), [['waiting', tr('Por colocar', 'To place')], ['placed', tr('Colocado', 'Placed')], ['discarded', tr('Descartado', 'Discarded')]], state, value => { state = value; was = ''; load(); }),
    button(tr('Lo que va solo', 'What goes on its own'), habits, 'ghost small'));
  list.append(empty(tr('Cargando…', 'Loading…')));
  root.replaceChildren(form, tabs, list);
  keep(root, load, 5);
}

async function add(words, files, title = '') {
  const form = new FormData();
  form.set('source', files.length ? 'drop' : 'paste'); form.set('key', crypto.randomUUID?.() || String(Math.random()).slice(2));
  if (title) form.set('title', title);
  if (files.length && words) form.set('note', words); else if (words) form.set(/^https?:\/\/\S+$/.test(words) ? 'url' : 'text', words);
  for (const file of files) form.append('files', file, file.name || tr('Archivo', 'File'));
  const answer = await sent(form, title || files[0]?.name || words.slice(0, 60));
  if (answer.queued) notice(tr('Guardado aquí. Sube al volver la conexión.', 'Kept here. It goes up when the connection is back.'));
  else if (!answer.ok) notice(answer.error === 'space' ? tr('No queda sitio en este aparato.', 'There is no room left on this device.') : said(answer), {bad: true});
  return answer;
}
async function put(words, files, title = '') {
  if (!words && !files.length) return false;
  const answer = await add(words, files, title);
  if (!answer.queued) { if (!answer.ok) return false; state = 'waiting'; was = ''; }
  await load(); return true;
}
/** From any page of the Hub (anywhere.js): it goes in and the page stays where it was. */
export async function take(words, files = []) {
  const answer = await add(String(words || '').trim(), [...files]);
  if (answer.ok && !answer.queued) notice(files.length > 1 ? tr(`${files.length} archivos capturados`, `${files.length} files captured`) : tr('Capturado', 'Captured'), {label: tr('Ver', 'See'), run: () => { location.hash = '#hub/capture'; }});
  if (list?.isConnected) { was = ''; load(); }
  return Boolean(answer.ok || answer.queued);
}
export function ask() {
  dialog(tr('Capturar', 'Capture'), (body, close) => {
    const words = input('textarea', '', {placeholder: tr('Un texto o un enlace', 'A text or a link'), rows: 3}), files = input('file', '', {multiple: true}), form = el('form', 'pg-dialog-body');
    words.setAttribute('aria-label', words.placeholder); files.setAttribute('aria-label', tr('Archivos', 'Files')); files.hidden = true;
    const pick = button(tr('Elegir archivos', 'Choose files'), () => files.click(), 'small'); files.onchange = () => { pick.textContent = [...files.files].map(file => file.name).join(', ').slice(0, 60) || tr('Elegir archivos', 'Choose files'); };
    form.append(node('label', 'pg-field', words), node('div', 'pg-actions', el('button', 'primary small', tr('Capturar', 'Capture')), pick, files));
    words.onkeydown = event => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); form.requestSubmit(); } };
    form.onsubmit = async event => { event.preventDefault(); if (!words.value.trim() && !files.files.length) return; if (await take(words.value, files.files)) close(); };
    body.append(form); setTimeout(() => words.focus(), 0);
  });
}
/** Without a connection the phone keeps it and sends it, once, when the Hub answers again (offline.js, on the page of its own). */
async function sent(form, title) {
  const away = window.hoardOffline;
  if (away?.send) { try { const answer = await away.send(ROUTE + '/add', {body: form, title, first: form.has('files')}); return answer.queued || answer.error === 'space' ? answer : {...answer.data, ok: answer.ok !== false && answer.data?.ok !== false}; } catch (_) { /* straight to the Hub */ } }
  try { const response = await fetch(ROUTE + '/add', {method: 'POST', body: form}), answer = await response.json().catch(() => ({})); return {...answer, ok: answer.ok ?? response.ok}; } catch (_) { return {ok: false, error: tr('El Hub no responde.', 'The Hub is not answering.')}; }
}
async function unsent() {
  try { return ((await window.hoardOffline?.waiting?.()) || []).filter(one => String(one.url).startsWith(ROUTE + '/add')).reverse(); } catch (_) { return []; }
}
const queued = one => { const box = node('article', 'pg-card', node('div', 'pg-line', node('div', 'pg-title', el('b', '', String(one.title || '')), el('small', '', tr('Sube al volver la conexión', 'It goes up when the connection is back'))), button(tr('Quitar', 'Remove'), async () => { await window.hoardOffline.drop(one.id); was = ''; load(); }, 'ghost small'))); box.dataset.q = one.id; return box; };

/** /capture: this page alone, for the share sheet of a phone and the shortcut of the computer, with what is on its clipboard. */
export async function alone(root) {
  document.title = tr('Capturar', 'Capture');
  await import('/api/family/offline.js').catch(() => {});
  let forced = false; try { forced = Boolean(localStorage.getItem('hub.offline')); } catch (_) { /* no storage */ }
  if (forced || !/^(localhost|127\.|\[::1\])/.test(location.hostname)) void window.hoardOffline?.register();
  const clip = el('div'), box = el('div'); root.append(clip, box); mount(box); load();
  if (new URLSearchParams(location.search).get('saved')) notice(tr('Guardado aquí. Sube al volver la conexión.', 'Kept here. It goes up when the connection is back.'));
  addEventListener('hoard-offline', () => { clearTimeout(alone.timer); alone.timer = setTimeout(() => { was = ''; load(); }, 300); });
  if (!window.hoardCapture) return;
  const offer = async () => {
    const got = await window.hoardCapture.peek().catch(() => null);
    clip.replaceChildren(...got ? [node('article', 'pg-card pg-drop', node('div', 'pg-line', node('div', 'pg-title', el('b', '', tr('Del portapapeles', 'From the clipboard')), el('small', '', got.text || got.name || '')), button(tr('Capturar', 'Capture'), async () => {
      const taken = await window.hoardCapture.take().catch(() => null); clip.replaceChildren();
      if (taken?.data) await put('', [new File([Uint8Array.from(atob(taken.data), char => char.charCodeAt(0))], taken.name, {type: taken.type})]); else if (taken) await put(taken.url || taken.text || '', []);
    }, 'primary small')))] : []);
  };
  offer(); window.hoardCapture.onShown?.(() => { offer(); load(); });
}
let recorder = null;
async function voice(target) {
  if (recorder) { recorder.stop(); return; }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({audio: true}); } catch (_) { notice(tr('No se puede usar el micrófono.', 'The microphone cannot be used.'), {bad: true}); return; }
  const parts = []; recorder = new MediaRecorder(stream);
  recorder.ondataavailable = event => parts.push(event.data);
  recorder.onstop = () => { for (const track of stream.getTracks()) track.stop(); const type = recorder.mimeType || 'audio/webm'; recorder = null; target.textContent = tr('Grabar una nota de voz', 'Record a voice note'); put('', [new File(parts, `nota.${type.includes('ogg') ? 'ogg' : type.includes('mp4') ? 'm4a' : 'webm'}`, {type})]); };
  recorder.start(); target.textContent = tr('Terminar la grabación', 'Finish recording');
}

export async function load() {
  if (!list) return;
  const mine = ++turn, answer = await api(`${ROUTE}?state=${state}&limit=60`).catch(() => null);
  const kept = state === 'waiting' ? await unsent() : [];
  if (mine !== turn) return;
  if (!answer?.ok) { list.replaceChildren(...kept.map(queued), ...(kept.length ? [] : [empty(tr('El Hub no responde.', 'The Hub is not answering.'))])); was = ''; return; }
  badge ||= document.getElementById('capture-badge'); if (badge) badge.textContent = answer.counts.waiting || '';
  const signature = JSON.stringify([state, answer.entries, kept.map(one => one.id), tr('es', 'en')]);
  if (signature === was || list.contains(document.activeElement) && ['INPUT', 'SELECT'].includes(document.activeElement.tagName)) return;
  was = signature;
  // What needs no question goes to its place in one press.
  const clear = state === 'waiting' ? answer.entries.filter(one => one.state === 'waiting' && one.settled && !one.ask && one.places?.length && !one.same) : [];
  const all = clear.length > 1 ? [node('div', 'pg-actions', button(tr(`Colocar las ${clear.length} que están claras`, `Place the ${clear.length} that are clear`), async () => {
    const done = await post('/place_many', {ids: clear.map(one => one.id)}); if (!done.ok) return; const ids = (done.entries || []).filter(one => one.state !== 'waiting').map(one => one.id);
    notice(tr(`${ids.length} en su sitio`, `${ids.length} in their place`), ids.length ? {label: tr('Deshacer', 'Undo'), run: async () => { for (const id of ids) await api(ROUTE + '/undo', {id}); was = ''; await load(); }} : {});
  }, 'primary small'))] : [];
  list.replaceChildren(...all, ...kept.map(queued), ...answer.entries.length ? answer.entries.map((entry, i) => card(entry, answer.entries[i + 1])) : kept.length ? [] : [empty(state === 'waiting' ? tr('No hay nada por colocar.', 'There is nothing to place.') : tr('Nada por aquí.', 'Nothing here.'))]);
}
async function post(path, body, done, back) {
  const answer = await api(ROUTE + path, body);
  if (!answer.ok) notice(said(answer), {bad: true}); else if (done) notice(done, back ? {label: tr('Deshacer', 'Undo'), run: back} : {});
  was = ''; await load(); return answer;
}
async function place(entry, body = {}) {
  const answer = await post('/place', {id: entry.id, wait: 15, ...body});
  const now = answer.entry || answer.entries?.[0], kept = now?.placed?.[0];
  if (answer.ok && kept) notice(tr(`Guardado en ${appName(kept.app_name)}`, `Kept in ${appName(kept.app_name)}`), {label: tr('Deshacer', 'Undo'), run: () => post('/undo', {id: entry.id})});
}

const photoOf = one => one?.state === 'waiting' && /^image\//.test(one.type || '');
function card(entry, next) {
  const reading = entry.state === 'reading' || entry.state === 'placing';
  const title = input('text', entry.title, {maxLength: 200}); title.setAttribute('aria-label', tr('Título', 'Title'));
  const waits = entry.state === 'waiting', facts = new Map();
  const box = node('article', 'pg-card', node('div', 'pg-head', /^image\//.test(entry.type) ? Object.assign(el('img', 'pg-thumb'), {src: `${ROUTE}/file/${encodeURIComponent(entry.id)}?w=160`, alt: ''}) : appIcon(entry.placed[0]?.app || entry.places?.[0]?.app || ''),
    node('div', 'pg-title', waits ? title : el('h3', '', entry.title), el('small', '', [reading ? tr('Leyendo…', 'Reading…') : text(entry.label), when(entry.at), entry.note].filter(Boolean).join(' · '))),
    waits && entry.label && !entry.sure ? el('span', 'chip warn', tr('Sin seguridad', 'Not sure')) : null));
  const words = (entry.preview?.blocks || []).filter(block => block.as === 'text').map(block => block.text).join('\n').trim();
  if (words && words !== entry.title) box.append(node('details', '', el('summary', '', tr('Lo que dice', 'What it says')), el('p', 'pg-diff', words.slice(0, 2000))));
  if (waits && entry.facts?.length) box.append(node('div', 'pg-fields', entry.facts.map(fact => { const made = input('text', fact.raw ?? text(fact.value)); made.onchange = () => facts.set(fact.key, made.value.trim()); return field(text(fact.label), made); })));
  if (entry.same) {
    const kept = entry.same.placed?.[0];
    box.append(node('div', 'pg-actions', el('span', 'hint', tr('Ya estaba guardado', 'It was already kept') + (kept ? ` · ${appName(kept.app_name)}` : '')), kept?.uri ? button(tr('Abrir', 'Open'), () => openThing(kept.uri, kept.title), 'ghost small') : null));
  }
  const extra = () => ({...(title.value.trim() !== entry.title ? {title: title.value.trim()} : {}), ...(facts.size ? {set: Object.fromEntries(facts)} : {})});
  const also = (entry.also || []).map(one => { const tick = input('checkbox', one.picked); tick.dataset.id = one.id; return node('label', 'pg-check', tick, `${tr('Y también', 'And also')} ${one.title} · ${appName(one.app_name)}`); });
  const picked = () => also.length ? {also: also.map(row => row.querySelector('input')).filter(tick => tick.checked).map(tick => tick.dataset.id)} : {};
  if (waits) {
    box.append(...also);
    if (entry.ask) box.append(node('div', 'pg-list', el('b', '', text(entry.ask.text)), node('div', 'pg-actions', (entry.ask.options || []).map(one => button(text(one.label), () => place(entry, {...extra(), choice: one.id, ...(one.arg === 'into' ? {into: one.value} : one.arg ? {args: {[one.arg]: one.value}} : {})}))))));
    box.append(node('div', 'pg-actions', (entry.places || []).map((one, i) => button(text(one.label), () => place(entry, {...extra(), ...picked(), choice: one.id}), i || entry.ask ? 'small' : 'primary small')),
      button(tr('Otro sitio', 'Another place'), () => elsewhere(entry, extra), 'ghost small'), entry.pages?.ids?.length > 1 ? button(tr(`Juntar ${entry.pages.ids.length} páginas`, `Join ${entry.pages.ids.length} pages`), () => post('/join', {ids: entry.pages.ids, wait: 10}), 'ghost small') : null,
      !(entry.pages?.ids?.length > 1) && photoOf(entry) && photoOf(next) ? button(tr(`Juntar con «${next.title}»`, `Join with “${next.title}”`), () => post('/join', {ids: [next.id, entry.id], wait: 10}, tr('Son un solo papel', 'They are one paper')), 'ghost small') : null,
      entry.joined ? button(tr('Separar las páginas', 'Take the pages apart'), () => post('/join', {id: entry.id, apart: true}), 'ghost small') : null, el('span', 'spacer'),
      button(tr('Descartar', 'Discard'), () => post('/discard', {id: entry.id}, tr('Descartado', 'Discarded'), () => post('/restore', {id: entry.id})), 'ghost small')));
  } else if (entry.state === 'placed') box.append(node('ul', 'pg-lines', entry.placed.map(one => node('li', '', node('div', 'pg-line', el('span', '', `${one.title || entry.title} · ${appName(one.app_name)}${one.auto ? ' · ' + tr('fue solo', 'went on its own') : ''}`), one.uri ? button(tr(`Abrir en ${appName(one.app_name)}`, `Open in ${appName(one.app_name)}`), () => openThing(one.uri, one.title), 'ghost small') : null)))),
    node('div', 'pg-actions', button(tr('Sacarlo de ahí', 'Take it out of there'), async () => { const answer = await post('/undo', {id: entry.id}, tr('Vuelve a estar por colocar', 'It is to be placed again')); if ((answer.left || []).length) notice(tr('Algo se queda en su app: bórralo allí.', 'Something stays in its app: delete it there.'), {bad: true}); }, 'ghost small')));
  else if (entry.state === 'discarded') box.append(node('div', 'pg-actions', button(tr('Recuperar', 'Bring back'), () => post('/restore', {id: entry.id}, tr('Recuperado', 'Brought back')))));
  return box;
}

function elsewhere(entry, extra) {
  dialog(tr('¿A qué sitio?', 'Where to?'), async (body, close) => {
    const answer = await api('/api/materials/routes?' + new URLSearchParams({from: entry.type})), known = new Set((entry.places || []).map(one => one.to));
    const rows = (answer.routes || []).filter(one => one.steps?.length === 1 && !known.has(one.id)).slice(0, 40);
    body.append(rows.length ? node('ul', 'pg-lines', rows.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(one.does)), el('small', '', appName(one.app_name))), button(tr('Llevar aquí', 'Take it here'), () => { close(); return place(entry, {...extra(), to: one.id}); })))))
      : empty(answer.ok ? tr('Ninguna aplicación en marcha toma algo de este tipo.', 'No running application takes something of this kind.') : said(answer)));
  });
}
function habits() {
  dialog(tr('Lo que va solo', 'What goes on its own'), async body => {
    const paint = answer => body.replaceChildren(answer.habits?.length ? node('ul', 'pg-lines', answer.habits.map(one => {
      const alone = input('checkbox', one.alone); alone.onchange = async () => paint(await api(ROUTE + '/habits', {sig: one.sig, to: one.to, direct: alone.checked}));
      return node('li', '', node('div', 'pg-line', el('span', '', `${[text(one.kind), one.who].filter(Boolean).join(' · ')}: ${text(one.does)}`), node('div', 'pg-actions', node('label', 'pg-check', alone, tr('Sin preguntar', 'Without asking')), button(tr('Olvidar', 'Forget'), async () => paint(await api(ROUTE + '/habits', {forget: one.sig, to: one.to})), 'ghost small'))));
    })) : empty(tr('Aún nada: cuando contestes lo mismo tres veces seguidas, irá solo.', 'Nothing yet: after the same answer three times in a row it goes on its own.')));
    paint(await api(ROUTE + '/habits'));
  });
}
