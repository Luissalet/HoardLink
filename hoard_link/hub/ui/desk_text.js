// Words, dates, icons and small DOM helpers shared by the Desk's modules.
import {patch, still} from '/api/family/motion.js';
export const lang = () => { try { return (localStorage.getItem('hub.lang') || document.documentElement.lang || navigator.language || 'es').startsWith('es') ? 'es' : 'en'; } catch (_) { return 'es'; } };
export const tr = (es, en) => lang() === 'es' ? es : en;
export const L = o => o && typeof o === 'object' ? (o[lang()] ?? o.es ?? o.en ?? '') : String(o ?? '');
export const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const el = html => { const t = document.createElement('template'); t.innerHTML = html.trim(); return document.adoptNode(t.content.firstElementChild); };
export const reduced = matchMedia('(prefers-reduced-motion:reduce)');
export const phone = matchMedia('(max-width:760px)');
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
export const norm = s => String(s ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
const loc = () => lang() === 'es' ? 'es-ES' : 'en-GB';
export const num = (n, d = 0) => Number(n).toLocaleString(loc(), {maximumFractionDigits: d, useGrouping: 'always'});

export const ms = v => typeof v === 'number' ? v * 1000 : Date.parse(v) || 0;
export const dayOf = v => { const d = v instanceof Date ? v : new Date(ms(v)); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
export const today = () => dayOf(new Date());
export const dateOf = day => { const [y, m, d] = day.split('-').map(Number); return new Date(y, m - 1, d); };
export const addDays = (day, n) => { const d = dateOf(day); d.setDate(d.getDate() + n); return dayOf(d); };
export const hour = v => new Date(ms(v)).toLocaleTimeString(loc(), {hour: '2-digit', minute: '2-digit'});
const short = (d, o) => d.toLocaleDateString(loc(), o).replace(/\./g, '').replace(',', '');
export function dayName(day) {
  const now = today();
  if (day === now) return tr('Hoy', 'Today');
  if (day === addDays(now, -1)) return tr('Ayer', 'Yesterday');
  if (day === addDays(now, 1)) return tr('Mañana', 'Tomorrow');
  const d = dateOf(day), same = d.getFullYear() === new Date().getFullYear();
  const near = Math.abs((dateOf(now) - d) / 864e5) < 7;
  const s = short(d, near ? {weekday: 'long', day: 'numeric'} : {weekday: 'short', day: 'numeric', month: 'short', ...(same ? {} : {year: 'numeric'})});
  return s[0].toUpperCase() + s.slice(1);
}
/** «2026-03-05» as «5 mar», with its year when it is not this one. */
export const dayShort = x => new Date(x + 'T12:00').toLocaleDateString(lang() === 'es' ? 'es-ES' : 'en-GB', {day: 'numeric', month: 'short', ...(x.slice(0, 4) === today().slice(0, 4) ? {} : {year: 'numeric'})});
const DAY = /^\d{4}-\d{2}-\d{2}$/;                  // a day with no time: it has no hour to show, and no time zone to cross
const dayWord = day => ({[today()]: tr('Hoy', 'Today'), [addDays(today(), 1)]: tr('Mañana', 'Tomorrow'), [addDays(today(), -1)]: tr('Ayer', 'Yesterday')})[day] || dayShort(day);
export const when = v => { if (!v) return ''; if (DAY.test(v)) return dayWord(v); const day = dayOf(v); return day === today() ? hour(v) : day === addDays(today(), -1) ? tr('ayer', 'yesterday') + ' ' + hour(v) : short(new Date(ms(v)), {day: 'numeric', month: 'short', ...(day.slice(0, 4) === today().slice(0, 4) ? {} : {year: 'numeric'})}); };
export const whenLong = v => { if (!v) return ''; if (DAY.test(v)) return dayName(v); const n = dayName(dayOf(v)); return n + ', ' + hour(v); };
export const lasts = s => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
export const TIMES = {seconds: ['segundos', 'seconds'], minutes: ['minutos', 'minutes'], hours: ['horas', 'hours']};
export const takes = t => typeof t === 'number' ? (t < 60 ? Math.max(1, Math.round(t)) + ' s' : t < 3600 ? Math.round(t / 60) + ' min' : num(t / 3600, 1) + ' h') : TIMES[t] ? tr(...TIMES[t]) : String(t || '');

// Stroke icons on a 16 grid. Material types first, then the interface's own.
const P = {
  text: 'M3 3.500h10M3 6.500h10M3 9.500h10M3 12.500h6', quote: 'M3 4.500h4v4.500c0 1.500-1 2.500-2.500 2.800M9 4.500h4v4.500c0 1.500-1 2.500-2.500 2.800',
  document: 'M4 2h5.500L12 4.500V14H4zM9.500 2v2.500H12M6 8h4M6 10.500h4', deck: 'M2 3h12v7.500H2zM8 10.500V13M5.500 13.500h5', table: 'M2.500 3h11v10h-11zM2.500 6.300h11M2.500 9.600h11M6.500 3v10',
  image: 'M2.500 3h11v10h-11zM2.800 11.500 6.200 8l2.300 2.300L10.300 8.500l3 3M10.500 5.700h.1', audio: 'M2 8h1.500M5 5v6M7.500 3v10M10 5.500v5M12.500 7v2M14 8h.1',
  video: 'M2.500 3.500h11v9h-11zM6.800 6v4l3.200-2z', voice: 'M8 2.500a2 2 0 0 0-2 2v3a2 2 0 0 0 4 0v-3a2 2 0 0 0-2-2M3.800 7.500a4.200 4.200 0 0 0 8.400 0M8 11.800v2',
  mesh: 'M8 1.800 13.500 5v6L8 14.200 2.500 11V5zM2.500 5 8 8.200 13.500 5M8 8.200v6', print: 'M2.500 13.500h11M4 11h8M5 8.500h6M8 2v3.500M6.500 5.500h3L8 7z',
  page: 'M2.500 3h11v10h-11zM2.500 5.800h11M4.500 4.400h.1M6 4.400h.1M4.500 8.300h7M4.500 10.500h4.500', link: 'M6.800 9.200a2.600 2.600 0 0 0 3.700 0l2-2a2.600 2.600 0 0 0-3.700-3.700l-.8.8M9.200 6.800a2.600 2.600 0 0 0-3.700 0l-2 2a2.600 2.600 0 0 0 3.700 3.700l.8-.8',
  code: 'M5.500 4.500 2 8l3.500 3.500M10.500 4.500 14 8l-3.500 3.500M9 3.500l-2 9', design: 'M2 2.500h5v3.500H2zM9 10h5v3.500H9zM4.500 6v5.800H9M11.500 10V4.200H7', miniapp: 'M2.500 2.500h11v11h-11zM2.500 5.500h11M5 8.500h2.500M5 11h2.500M10 8.500h1.500v2.500H10z', style: 'M8 2.500a5.500 5.500 0 1 0 0 11c1 0 1.300-.8 1-1.600-.4-1 .2-1.900 1.300-1.900h1.700c1 0 1.500-.7 1.500-2C13.500 5 11 2.500 8 2.500M5.500 6.500h.1M8 5h.1M10.500 6.500h.1',
  character: 'M8 2.500a2.700 2.700 0 1 0 0 5.400 2.700 2.700 0 0 0 0-5.400M3 13.500c.3-2.800 2.300-4.300 5-4.300s4.700 1.500 5 4.300', place: 'M8 14s4.500-4.300 4.500-7.600a4.500 4.500 0 0 0-9 0C3.500 9.700 8 14 8 14M8 4.800a1.700 1.700 0 1 0 0 3.400 1.700 1.700 0 0 0 0-3.400',
  task: 'M2.500 4.500 3.700 5.700 6 3.300M2.500 11l1.200 1.200L6 9.800M8.500 4.500h5M8.500 11h5', deadline: 'M2.500 3.500h11v10h-11zM2.500 6.500h11M5.500 2v2.500M10.500 2v2.500M8 8.500v2l1.500 1', contact: 'M2.500 3h11v10h-11zM6 6a1.300 1.300 0 1 0 0 2.600A1.300 1.300 0 0 0 6 6M4 11c.2-1 1-1.500 2-1.500s1.800.5 2 1.500M10 6.500h2M10 9h2',
  expense: 'M3.500 2v12l1.500-1 1.500 1L8 13l1.500 1 1.500-1 1.500 1V2zM5.500 5h5M5.500 7.500h5M5.500 10h2.500', product: 'M2 5l6-3 6 3v6l-6 3-6-3zM2 5l6 3 6-3M8 8v6M5 3.500l6 3', item: 'M3 5.500h10v8H3zM2.500 3h11v2.500h-11zM6.500 8h3',
  recipe: 'M3 7.500h10c0 3-1.700 5.500-5 5.500s-5-2.500-5-5.500M6 5.500c-.7-.9.7-1.600 0-2.500M9.500 5.500c-.7-.9.7-1.600 0-2.500', game: 'M4.500 5h7a3 3 0 0 1 2.900 3.700l-.6 2.300a1.500 1.500 0 0 1-2.500.7L10 10.500H6l-1.300 1.200a1.500 1.500 0 0 1-2.500-.7l-.6-2.300A3 3 0 0 1 4.500 5M5.500 6.500v2.500M4.300 7.700h2.500M10.800 7.700h.1',
  card: 'M4.500 4.500h9v7.500h-9zM2.500 10V2.500h9M6.500 7h5M6.500 9.300h3', model: 'M8 2.500v3M8 10.500v3M2.500 8h3M10.500 8h3M5.500 5.500h5v5h-5zM4 4l1.500 1.500M12 4l-1.500 1.500M4 12l1.500-1.500M12 12l-1.500-1.500', data: 'M3 4.500c0-1.100 2.200-2 5-2s5 .9 5 2-2.200 2-5 2-5-.9-5-2M3 4.500v7c0 1.100 2.200 2 5 2s5-.9 5-2v-7M3 8c0 1.100 2.200 2 5 2s5-.9 5-2',
  mic: 'M8 2a2 2 0 0 0-2 2v4a2 2 0 0 0 4 0V4a2 2 0 0 0-2-2M3.800 7.500a4.200 4.200 0 0 0 8.400 0M8 11.700V14M5.800 14h4.400',
  shelves: 'M2 7h12M2 13.500h12M3.500 7V3h3v4M9 7V4.500h3.500V7M3.500 13.500v-3H7v3M10 13.500V9.500h2.500v4', list: 'M2.500 4h11M2.500 8h11M2.500 12h11', search: 'M7 2.500a4.500 4.500 0 1 0 0 9 4.500 4.500 0 0 0 0-9M10.300 10.300l3.200 3.200', theme: 'M8 2.500a5.500 5.500 0 1 0 0 11zM8 2.500a5.500 5.500 0 0 1 0 11',
  compare: 'M2.500 3h4.500v10H2.500zM9 3h4.500v10H9M10.500 6.500h1.500M10.500 9.500h1.500',
  play: 'M5 3.300 12 8l-7 4.700z', stop: 'M4 4h8v8H4z', undo: 'M5.500 3 2.500 6l3 3M2.800 6H9a4 4 0 0 1 0 8H6', plus: 'M8 3v10M3 8h10', x: 'M4 4l8 8M12 4l-8 8', right: 'M6 3.500 10.500 8 6 12.500', left: 'M10 3.500 5.500 8l4.500 4.500', down: 'M3.500 6 8 10.500 12.500 6', folder: 'M2 4h4l1.500 1.500H14v7.500H2z', move: 'M2 4h4l1.500 1.500H14v7.500H2zM6 9.300h4.500M9 7.800l1.500 1.500L9 10.800',
  ask: 'M8 2.500 12.800 13 8 10.800 3.200 13z', eye: 'M1.500 8S4 3.800 8 3.800 14.500 8 14.500 8 12 12.200 8 12.200 1.500 8 1.500 8M8 6.200a1.800 1.800 0 1 0 0 3.600 1.800 1.800 0 0 0 0-3.600', moon: 'M13 9.500A5.500 5.500 0 0 1 6.500 3 5.500 5.500 0 1 0 13 9.500', more: 'M3.500 8h.1M8 8h.1M12.500 8h.1', open: 'M9 2.500h4.500V7M13.500 2.500 7.500 8.500M11.500 9.500v4h-9v-9h4',
  filter: 'M2.500 4h11M4.500 8h7M6.500 12h3', gear: 'M8 5.800a2.200 2.200 0 1 0 0 4.400 2.200 2.200 0 0 0 0-4.400M8 2v1.800M8 12.200V14M2 8h1.800M12.200 8H14M3.800 3.800 5 5M11 11l1.200 1.200M12.200 3.800 11 5M5 11l-1.200 1.200', bell: 'M4 11V7a4 4 0 0 1 8 0v4l1 1.500H3zM6.800 14h2.400', apps: 'M2.500 2.500h4.500V7H2.500zM9 2.500h4.500V7H9zM2.500 9h4.500v4.500H2.500zM9 9h4.500v4.500H9z',
  map: 'M3 14V2.500h10V14M1.500 14h13M5.500 5.500H7M9 5.500h1.500M5.500 8.500H7M9 8.500h1.500M5.500 11.500H7M9 11.500h1.500',
  orders: 'M4 2h6l2.500 2.500V14H4zM10 2v2.500h2.500M6 7.500h4.500M6 10.500h3', agora: 'M2 6.500 8 2.500l6 4M3 6.500h10M4.500 6.500v6M8 6.500v6M11.500 6.500v6M2.500 13h11', bolt: 'M8.700 1.800 3.500 9H8l-.700 5.200L12.500 7H8z', chip: 'M4 4h8v8H4zM6.500 6.500h3v3h-3zM6 2v2M10 2v2M6 12v2M10 12v2M2 6h2M2 10h2M12 6h2M12 10h2', idea: 'M8 2a4 4 0 0 0-2.300 7.300c.500.400.800.900.800 1.500V11h3v-.200c0-.600.300-1.100.800-1.500A4 4 0 0 0 8 2M6.700 13.500h2.600', hide: 'M2.500 2.500l11 11M6 4.200A7 7 0 0 1 8 3.800C12 3.800 14.500 8 14.500 8a12 12 0 0 1-2 2.400M4 5.300A12 12 0 0 0 1.500 8S4 12.200 8 12.200a7 7 0 0 0 2.300-.400', tray: 'M2 9.500h3.500l1 1.500h3l1-1.500H14M2 9.500 4 4h8l2 5.500V13H2z', redo: 'M12.500 5.500A5 5 0 1 0 13 9M12.800 2.500v3h-3', check: 'M3 8.500l3.200 3L13 4.500', clock: 'M8 2.500a5.500 5.500 0 1 0 0 11 5.500 5.500 0 0 0 0-11M8 5v3.300l2.200 1.300', pencil: 'M3 13l.700-2.800L10.800 3.200l2 2L5.800 12.300z', trash: 'M3 4.500h10M6 4.500V3h4v1.500M4.500 4.500l.600 9h5.800l.600-9', mode: 'M2.500 5h11M2.500 11h11M5.500 3.300v3.400M10.500 9.300v3.400', home: 'M2.500 7.200 8 2.800l5.500 4.400V13.500h-11zM6.500 13.500V9.500h3v4',
};
export const icon = (n, c = '') => `<svg class="ic ${c}" viewBox="0 0 16 16" aria-hidden="true"><path d="${P[n] || P.data}"/></svg>`;
export const hasIcon = n => !!P[n];
/** Writes `html` in a node touching only what is different: the chosen key slides, a bar grows and the focus stays. */
export const write = (node, html) => { if (node._h === html) return false; patch(node, html); node._h = html; return true; };
/** A job by its steps: lit what is done, dim what is being done, dark what is to come. Never a figure nobody has given. */
export const steps = (done = 0, total = 1, part = 0) => { const n = Math.max(1, total || 1), d = Math.min(n, done || 0); return `<div class="h-prog" role="progressbar" ${n > 1 ? 'data-pasos ' : ''}style="--n:${n};--v:${((d + (part || 0)) / n).toFixed(3)};--hasta:${Math.min(1, (d + 1) / n).toFixed(3)}"></div>`; };

// One tone per app, and only on its mark: the theme gives them all (scripts/hoard_palettes.py). An app without one, a small
// app made at home, gets a stable one from its id.
export const tint = app => { const id = String(app || ''); let h = 7; for (const c of id) h = (h * 31 + c.charCodeAt(0)) % 360; return `var(--hoard-tono-${id.replace(/[^\w-]/g, '')}, oklch(.74 .08 ${h}))`; };
export const mark = app => `<i class="h-canal" style="--hoard-tono:${tint(app)};--tono:${tint(app)}"></i>`;
/** «Kafka's Hoard» is Kafka, and what an app took in («Phileas's Hoard · Hermes») goes by the name of the app it lives in. */
export const appName = n => String(n || '').replace(/^.+ · (?=\S)/, '').replace(/['’]s Hoard$/i, '').replace(/ ?Hoard$/i, '') || String(n || '');

// Plural names for the "What it is" column; the Hub's own label (singular) is the fallback.
const PLURAL = {text: ['Textos', 'Texts'], quote: ['Citas', 'Quotes'], document: ['Documentos', 'Documents'], deck: ['Presentaciones', 'Presentations'], table: ['Tablas', 'Tables'], image: ['Imágenes', 'Images'], audio: ['Audios', 'Audio'], video: ['Vídeos', 'Videos'], voice: ['Voces', 'Voices'], mesh: ['Piezas 3D', '3D parts'], print: ['Impresiones', 'Prints'], page: ['Páginas web', 'Web pages'], link: ['Enlaces', 'Links'], code: ['Código', 'Code'], design: ['Diseños', 'Designs'], miniapp: ['Miniapps', 'Mini apps'], style: ['Estilos', 'Styles'], character: ['Personajes', 'Characters'], place: ['Lugares', 'Places'], task: ['Tareas', 'Tasks'], deadline: ['Plazos', 'Deadlines'], contact: ['Personas', 'People'], expense: ['Gastos', 'Expenses'], product: ['Productos y envíos', 'Products and parcels'], item: ['Objetos', 'Objects'], recipe: ['Recetas', 'Recipes'], game: ['Juegos', 'Games'], card: ['Tarjetas', 'Cards'], model: ['Modelos', 'Models'], data: ['Datos', 'Data']};
export const plural = (type, label) => PLURAL[type] ? tr(...PLURAL[type]) : L(label) || type;

export async function api(path, body, opts = {}) {
  const o = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  let res;
  try { res = await fetch(path, {...o, ...opts}); } catch (e) { if (e.name === 'AbortError') throw e; return {ok: false, status: 0, error: tr('El Hub no responde', 'The Hub is not answering')}; }
  if (res.status === 304) return {ok: true, same: true};
  let data = null;
  try { data = await res.json(); } catch (_) { data = {}; }
  if (!data || typeof data !== 'object') data = {};
  if (data.ok === undefined) data.ok = res.ok;
  data.http = res.status; data.etag = res.headers.get('ETag') || ''; data.keptAt = +res.headers.get('X-Hoard-Kept') || 0;
  return data;
}

/** A notice, drawn by the gestures as in every app: one place and one look. One with a button takes the place of the one before it. */
let asked = null;
export async function notice(text, action, {bad = false, detail = '', done = false} = {}) {
  const {toast} = await import('/api/family/gestures.js'), said = {bad, detail, iconName: done ? 'ok' : null, ms: action ? 9000 : bad ? 9000 : 4500};
  if (!action) return toast(text, said);
  const own = {...said, actions: [{title: action.label, run: action.run}]}, there = asked?.node.isConnected && asked.node.dataset.va === undefined;
  if (there) asked.update({text, ...own}); else asked = toast(text, own);
  return asked;
}
/** The same for the scripts that are not modules: kind is 'ok', 'err' or 'info'. */
window.hubToast = (text, kind = 'info', detail = '', action = null) => void notice(String(text), action, {bad: kind === 'err', done: kind === 'ok', detail: String(detail || '')});

// One menu at a time, by the pointer or under a control. Rows: {label, icon, detail, run, danger} | {head} | '-' | {node}
export function menu(at, rows, {width} = {}) {
  closeMenu();
  const m = el('<div class="mz-menu h h-menu h-suelto" role="menu"></div>');
  if (width) m.style.width = width + 'px';
  for (const r of rows.filter(Boolean)) {
    if (r === '-') { m.append(el('<hr>')); continue; }
    if (r.head) { m.append(el(`<h4>${esc(r.head)}</h4>`)); continue; }
    if (r.node) { m.append(r.node); continue; }
    const b = el(`<button class="h-fila" type="button" role="menuitem" ${r.disabled ? 'disabled' : ''}>${r.icon ? icon(r.icon) : r.mark ? mark(r.mark) : ''}<span class="h-crece">${esc(r.label)}</span>${r.detail ? `<small>${esc(r.detail)}</small>` : ''}</button>`);
    if (r.danger) b.style.color = 'var(--hoard-peligro-tinta)';
    b.onclick = () => { closeMenu(); r.run?.(); };
    m.append(b);
  }
  document.body.append(m);
  m._put = () => {                                                     // again when what it holds has grown
    const b = {width: m.offsetWidth, height: m.offsetHeight};      // its size, not the one it has while it opens
    let x, y;
    if (at instanceof Element) { const r = at.getBoundingClientRect(); x = r.left; y = r.bottom + 4; if (y + b.height > innerHeight - 8) y = Math.max(8, r.top - b.height - 4); } else { x = at.x; y = at.y; if (y + b.height > innerHeight - 8) y = Math.max(8, y - b.height); }
    x = clamp(x, 8, innerWidth - b.width - 8); m.style.left = x + 'px'; m.style.top = y + 'px';
    const o = at instanceof Element ? at.getBoundingClientRect() : {left: at.x, top: at.y, height: 0}; m.style.setProperty('--hoard-origen', `${clamp(o.left - x, 0, b.width)}px ${clamp(o.top + (o.height || 0) - y, 0, b.height)}px`); // it opens from where it was asked for
  };
  m._put();
  const back = m._back = document.activeElement;
  const items = () => $$('button.h-fila:not([disabled])', m);
  (m.querySelector('input') || items()[0])?.focus();
  m.addEventListener('keydown', e => {
    const l = items(), i = l.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); l[(i + (e.key === 'ArrowDown' ? 1 : -1) + l.length) % l.length]?.focus(); } else if (e.key === 'Escape') { e.preventDefault(); closeMenu(); back?.focus?.(); }
    e.stopPropagation();
  });
  const off = e => { if (!m.contains(e.target)) closeMenu(); };
  setTimeout(() => document.addEventListener('pointerdown', off, true));
  m._off = () => document.removeEventListener('pointerdown', off, true);
  open = m;
  return m;
}
let open = null;
/** Who was using it with the keyboard goes back to where they were. */
export function closeMenu() { if (!open) return; const m = open, back = m.contains(document.activeElement) && m._back; open = null; m._off(); m.remove(); if (back?.isConnected) back.focus({preventScroll: true}); }
export const menuOpen = () => !!open?.isConnected;

// A small dialog with fields. Resolves to the values, or null. Without fields it is a question: danger leaves «Cancel» at hand.
export function ask(title, fields, {ok = tr('Aceptar', 'OK'), text = '', danger = false} = {}) {
  return new Promise(done => {
    const w = el(`<div class="mz-dlg h"><div class="h-velo"></div><form class="h-dialogo h-suelto" role="dialog" aria-modal="true" aria-label="${esc(title)}"><h2>${esc(title)}</h2>${text ? `<p class="mz-dlg-p">${esc(text)}</p>` : ''}${fields.map(f => `<label class="h-dato"><span>${esc(f.label)}</span><input class="h-campo" name="${esc(f.name)}" value="${esc(f.value || '')}" ${f.required === false ? '' : 'required'} maxlength="${f.max || 160}" autocomplete="off"></label>`).join('')}<div class="h-pie"><button type="button" class="h-btn">${tr('Cancelar', 'Cancel')}</button><button class="h-btn ${danger ? 'h-btn-x h-lleno' : 'h-btn-1'}">${esc(ok)}</button></div></form></div>`);
    document.body.append(w);
    const back = document.activeElement, end = v => { w.remove(); back?.focus?.(); done(v); };
    $('form', w).onsubmit = e => { e.preventDefault(); end(Object.fromEntries(new FormData(e.target))); };
    $('.h-pie button', w).onclick = $('.h-velo', w).onclick = () => end(null);
    w.addEventListener('keydown', e => { if (e.key === 'Escape') end(null); e.stopPropagation(); });
    const i = $('input', w); if (i) { i.focus(); i.select(); } else $$('.h-pie button', w)[danger ? 0 : 1].focus();
  });
}
