// What the pages of the Hub share: building a row, saying a before and an after, asking before something serious and
// opening a thing in its app. The classes are in pages.css; buttons, chips and fields are the ones of style.css.
import {words} from '/api/proposals.js';

const {el, api, lang, bus} = window.HubFacets.ctx;
export {el, api, bus};
export const es = () => lang() === 'es';
export const tr = (spanish, english) => es() ? spanish : english;
export const text = value => value && typeof value === 'object' ? String((es() ? value.es : value.en) || value.en || value.es || '') : String(value ?? '');
export const many = (n, one, more, oneEn, moreEn) => `${n} ${n === 1 ? tr(one, oneEn) : tr(more, moreEn)}`;
export const appName = name => String(name || '').replace(/['’]s Hoard$| Hoard$/, '');
export const said = answer => answer?.code === 'offline' ? tr('Sin conexión, y esto no se había guardado aquí.', 'No connection, and this was not kept here.') : text(answer?.error) || tr('No se ha podido hacer.', 'It could not be done.');

export function when(value) {
  if (value === null || value === undefined || value === '') return '';
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value);
  if (isNaN(date)) return '';
  const today = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(es() ? 'es-ES' : 'en-GB', today ? {hour: '2-digit', minute: '2-digit'}
    : {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
}

/** `node('div', 'class', child, 'text', …)`: null and '' are left out. */
export function node(tag, cls, ...children) {
  const made = el(tag, cls || '');
  made.append(...children.flat().filter(child => child !== null && child !== undefined && child !== ''));
  return made;
}

export function button(label, action, kind = 'small') {
  const made = el('button', kind, label);
  made.type = 'button';
  made.onclick = async event => {
    event.stopPropagation();
    if (made.disabled) return;
    made.disabled = true;
    try { await action(made); } finally { made.disabled = false; }
  };
  return made;
}

export function appIcon(app) {
  const image = el('img', 'pg-icon');
  image.src = !app || app === 'hub' ? '/ui/hub-icon-128.png' : window.hubAppIcon ? window.hubAppIcon(app) : `/api/apps/${encodeURIComponent(app)}/icon`;
  image.alt = '';
  image.onerror = () => { image.onerror = null; image.src = '/ui/fallback-icon.svg'; };
  return image;
}

export function choice(label, options, value, change) {
  const field = el('select');
  field.setAttribute('aria-label', label);
  for (const [id, name] of options) { const option = el('option', '', name); option.value = id; field.append(option); }
  field.value = value;
  field.onchange = () => change(field.value);
  return field;
}

export function segment(label, options, value, change) {
  const group = el('div', 'hub-seg');
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', label);
  for (const [id, name] of options) {
    const made = el('button', '', name);
    made.type = 'button';
    made.setAttribute('aria-pressed', String(id === value));
    made.onclick = () => {
      for (const other of group.children) other.setAttribute('aria-pressed', String(other === made));
      change(id);
    };
    group.append(made);
  }
  return group;
}

export const heading = title => node('div', 'hub-section-heading', el('h2', '', title));
export const empty = message => el('p', 'hint', message);

const FIELDS = {title: ['Título', 'Title'], name: ['Nombre', 'Name'], text: ['Texto', 'Text'], body: ['Texto', 'Text'], content: ['Texto', 'Text'],
  note: ['Nota', 'Note'], notes: ['Notas', 'Notes'], description: ['Descripción', 'Description'], summary: ['Resumen', 'Summary'], subject: ['Asunto', 'Subject'],
  tags: ['Etiquetas', 'Labels'], labels: ['Etiquetas', 'Labels'], date: ['Fecha', 'Date'], due: ['Vence', 'Due'], due_date: ['Vence', 'Due'], start: ['Empieza', 'Starts'],
  end: ['Acaba', 'Ends'], place: ['Lugar', 'Place'], location: ['Lugar', 'Place'], amount: ['Importe', 'Amount'], budget: ['Presupuesto', 'Budget'],
  category: ['Categoría', 'Category'], account: ['Cuenta', 'Account'], counterparty: ['Con quién', 'With whom'], merchant: ['Comercio', 'Merchant'], priority: ['Prioridad', 'Priority'],
  folder: ['Carpeta', 'Folder'], done: ['Hecho', 'Done'], archived: ['Archivado', 'Archived'], color: ['Color', 'Colour'], style: ['Estilo', 'Style'], url: ['Dirección', 'Address'],
  email: ['Correo', 'Email'], phone: ['Teléfono', 'Phone'], file: ['Archivo', 'File'], documents: ['Documentos', 'Documents'], currency: ['Moneda', 'Currency'], person: ['Persona', 'Person'],
  nickname: ['Apodo', 'Nickname'], circles: ['Círculos', 'Circles'], how_met: ['De qué os conocéis', 'How you met'], contact_every_days: ['Hablar cada (días)', 'Talk every (days)'], warranty: ['Garantía', 'Warranty'], brand: ['Marca', 'Brand'], model: ['Modelo', 'Model'], kind: ['Tipo', 'Kind'], type: ['Tipo', 'Kind'], birthday: ['Cumpleaños', 'Birthday'], quantity: ['Cantidad', 'Quantity'], room: ['Habitación', 'Room'], items: ['Cosas', 'Items'], steps: ['Pasos', 'Steps'], facts: ['Datos', 'Facts'], aliases: ['Otros nombres', 'Other names'], reminders: ['Recordatorios', 'Reminders'], company: ['Empresa', 'Company'], relation: ['Relación', 'Relation'], price: ['Precio', 'Price'], status: ['Estado', 'Status'], state: ['Estado', 'Status'], order: ['Orden', 'Order'], language: ['Idioma', 'Language']};
/** The name of a place of a thing. An app may leave the bare name of its field. */
export const placeName = name => FIELDS[String(name).toLowerCase()] ? tr(...FIELDS[String(name).toLowerCase()])
  : /^[A-Za-z][a-z0-9_]*$/.test(name || '') ? String(name)[0].toUpperCase() + String(name).slice(1).replace(/_/g, ' ') : String(name || '');

const ID = /^(id|.*_id|uuid)$/;
/** One value as a person reads it: `true` → «Sí», a list by its parts, an object by its filled fields. With `whole`, all it has. */
export function plain(value, whole = false) {
  if (value === null || value === undefined || value === '') return '';
  if (value === true) return tr('Sí', 'Yes');
  if (value === false) return tr('No', 'No');
  if (Array.isArray(value)) {
    const rows = value.map(item => plain(item, whole)).filter(Boolean);
    return value.some(item => item && typeof item === 'object' && !item.$blob) ? rows.map(row => '– ' + row.replace(/\n/g, ' · ')).join('\n') : rows.join(', ');
  }
  if (typeof value === 'object') {
    if (value.$blob) return value.name || value.mime || tr('Archivo', 'File');
    return Object.entries(value).filter(([key, item]) => !ID.test(key) && plain(item) !== '' && (whole || item !== false && !/^(kind|type|layout)$/.test(key)))
      .map(([key, item]) => { const said = plain(item, whole); return `${placeName(key)}:${typeof item === 'object' && said.includes('\n') ? '\n' : ' '}${said}`; }).join('\n');
  }
  return String(value);
}

/** Before and after: the words that go crossed out, the ones that come marked. `context` is what surrounds a passage. */
export function difference(before, after, context, whole = false) {
  const box = el('div', whole ? 'pg-diff is-whole' : 'pg-diff');
  const was = plain(before, whole), now = plain(after, whole);
  const short = was.length + now.length < 60 && !/\s/.test(was.trim() + now.trim());
  const pieces = was && now && !short ? words(was, now) : [{type: 'del', text: was}, {type: 'ins', text: now}].filter(piece => piece.text);
  if (context?.[0]) box.append(el('span', 'hint', '…' + context[0]));
  let last = '';
  for (const piece of pieces) {
    if (last === 'del' && piece.type === 'ins') box.append(' ');
    box.append(piece.type === 'same' ? piece.text : el(piece.type, '', piece.text));
    last = piece.type;
  }
  if (context?.[1]) box.append(el('span', 'hint', context[1] + '…'));
  if (!pieces.length) box.append(el('span', 'hint', tr('Vacío', 'Empty')));
  return box;
}

const boxed = () => { let box = document.getElementById('toasts'); if (!box) { box = el('div', 'toasts'); box.id = 'toasts'; document.body.append(box); } return box; };
/** A notice like the rest of the Hub's, with a way back when there is one. */
export function notice(message, {bad = false, label = '', run = null} = {}) {
  const made = el('div', `toast ${bad ? 'err' : 'info'}`, message);
  made.setAttribute('role', bad ? 'alert' : 'status');
  if (run) { const back = button(label, async () => { made.remove(); await run(); }, 'ghost small'); back.classList.add('pg-toast-action'); made.append(back); }
  boxed().append(made);
  setTimeout(() => made.remove(), bad || run ? 9000 : 4500);
}

/** Opens a thing in its app, starting it when it is stopped. */
export async function openThing(uri, title) {
  if (uri.startsWith('#') || uri.startsWith('/')) { location.href = uri; return; }
  const answer = await window.HubOpenUri.open(uri, undefined, {title, start: true});
  if (!answer?.ok) notice(text(answer?.note) || said(answer), {bad: true});
}

/** A dialog with a title, what `fill(body, close)` puts in it and a button to close it. */
export function dialog(title, fill) {
  const box = el('dialog', 'pg-dialog'), body = el('div', 'pg-dialog-body');
  const close = () => box.close();
  box.append(node('div', 'dialog-head', el('strong', '', title), button(tr('Cerrar', 'Close'), close, 'ghost small')), body);
  box.setAttribute('aria-label', title);
  box.onclose = () => box.remove();
  document.body.append(box);
  fill(body, close);
  box.showModal();
  return box;
}

export function sure(question, label, {danger = true} = {}) {
  return new Promise(done => {
    let answer = false;
    dialog(question, (body, close) => body.append(node('div', 'pg-actions',
      button(label, () => { answer = true; close(); }, danger ? 'danger small' : 'primary small'),
      button(tr('Cancelar', 'Cancel'), close, 'ghost small')))).addEventListener('close', () => done(answer));
  });
}

export function field(label, input, hint) {
  const made = node('label', 'pg-field', el('span', '', label), input, hint ? el('small', 'hint', hint) : null);
  return made;
}
export function input(type, value = '', more = {}) {
  const made = el(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') made.type = type;
  if (type === 'checkbox') made.checked = Boolean(value); else made.value = value ?? '';
  Object.assign(made, more);
  return made;
}

/** Runs `load` now, when the page comes back to the front and every `seconds` while `root` is on screen. */
export function keep(root, load, seconds) {
  const shown = () => root.isConnected && !document.hidden && root.offsetParent !== null;
  const timer = setInterval(() => { if (!root.isConnected) { clearInterval(timer); document.removeEventListener('visibilitychange', back); } else if (shown()) load(); }, seconds * 1000);
  const back = () => { if (shown()) load(); };
  document.addEventListener('visibilitychange', back);
  load();
}
