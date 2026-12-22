// What the Desk knows: things, projects, what the night left, conversions. Paints from the last copy in this browser
// and asks the Hub again in the background, so an open page never blinks and never waits for an app.
import {api, dayOf, ms, norm, notice, dayShort, today, tr} from '/ui/desk_text.js';
import '/ui/stream.js';

const bus = new EventTarget();
export const on = (names, fn) => { for (const n of names.split(' ')) bus.addEventListener(n, e => fn(e.detail)); };
export const say = (name, detail) => bus.dispatchEvent(new CustomEvent(name, {detail}));

export const D = {
  things: [], by: new Map(), etag: '', loaded: false, apps: new Map(), labels: new Map(),
  projects: [], pby: new Map(), desk: {projects: [], placements: {}, hidden: [], quiet: []},
  night: null, proposals: [], stale: new Map(), jobs: [], queue: [], modes: null, summary: null,
  day: null, past: null, days: [],
  did: [], // what was arranged here and can be put back, the last one at the end: Ctrl Z
  matters: [], matterOf: new Map(),      // what the person is busy with (desk_matters.js)
};
export const V = {matter: null, project: null, type: null, app: null, pile: null, q: '', group: 'auto', view: 'shelves', size: innerWidth >= 2200 ? 190 : innerWidth >= 1700 ? 165 : 150, sel: new Set(), focus: null, anchor: null};
try { Object.assign(V, JSON.parse(localStorage.getItem('hub.desk.2') || '{}')); } catch (_) { /* first visit */ }
V.sel = new Set(); V.focus = V.anchor = V.pile = V.type = V.app = V.matter = null; V.q = '';
export function remember() { try { localStorage.setItem('hub.desk.2', JSON.stringify({project: V.project, group: V.group, view: V.view, size: V.size})); } catch (_) { /* private window */ } }

// -- a small copy in this browser ------------------------------------------------
let dbp = null;
function db() {
  return dbp ||= new Promise(done => {
    try {
      const r = indexedDB.open('hub-desk', 1);
      r.onupgradeneeded = () => { r.result.createObjectStore('kv'); r.result.createObjectStore('pv'); };
      r.onsuccess = () => done(r.result); r.onerror = () => done(null);
    } catch (_) { done(null); }
  });
}
async function get(store, key) { const d = await db(); if (!d) return null; return new Promise(done => { const r = d.transaction(store).objectStore(store).get(key); r.onsuccess = () => done(r.result ?? null); r.onerror = () => done(null); }); }
async function put(store, key, value) { const d = await db(); if (!d) return; try { d.transaction(store, 'readwrite').objectStore(store).put(value, key); } catch (_) { /* full */ } }

// -- things ----------------------------------------------------------------------
const LOOKS = {}; // uri → width/height learned from a preview; kept so shelves do not move the next time
const slim = t => { const k = ms(t.touched || t.updated); return {...t, at: k, day: dayOf(new Date(k)), key: norm([t.title, t.summary, t.app_name].join(' '))}; };
function adopt(res) {
  D.etag = res.etag || (res.version !== undefined ? '"' + res.version + '"' : '');
  D.things = (res.things || []).map(slim).sort((a, b) => b.at - a.at);
  D.by = new Map(D.things.map(t => [t.uri, t]));
  D.apps = new Map((res.apps || []).map(a => [a.app, a]));
  for (const t of res.types || []) D.labels.set(t.type, t.label);
  for (const t of D.things) if (!D.labels.has(t.type)) D.labels.set(t.type, t.type_label);
  D.loaded = true; group();
}
/** Something new while a job runs may be what it has made: that is known before it is put on the desk, so it takes the place of its job. */
async function whose() { const r = await api('/api/materials/convert'); for (const j of r.items || r.conversions || r.jobs || []) if (j.result?.uri && D.jobs.some(x => x.id === j.id && x.state === 'running')) heirs.set(j.result.uri, 'job:' + j.id); }
export async function loadThings(force = false) {
  const res = await api('/api/things?limit=20000', undefined, {headers: !force && D.etag ? {'If-None-Match': D.etag} : {}});
  if (!res.ok) { if (!D.loaded) { D.loaded = true; D.error = res.error || tr('No se han podido leer las cosas', 'The things could not be read'); say('things'); } return; }
  D.error = '';
  if (res.same || (res.etag && res.etag === D.etag && D.loaded && !force)) return;
  if (D.loaded && D.jobs.some(j => j.state === 'running') && res.things?.some(t => !D.by.has(t.uri))) await whose();
  adopt(res); say('things');
  put('kv', 'things', {etag: res.etag, version: res.version, things: res.things, apps: res.apps, types: res.types});
}
export const ratioOf = t => LOOKS[t.uri] || t.aspect || null;
// What the caption says: how many rows, pages or words it has. Never its bytes or its extension.
const FACTS = {}, EXT = /^(jpe?g|png|gif|webp|heic|avif|svg|bmp|tiff?|pdf|md|markdown|txt|rtf|csv|tsv|xlsx?|docx?|odt|ods|pptx?|epub|wav|mp3|flac|ogg|m4a|opus|aac|mp4|mov|webm|mkv|avi|stl|3mf|obj|glb|gltf|step|stp|dxf|py|m?js|ts|tsx|html?|css|json|ya?ml|xml|zip|gcode)$/i, SIZE = /^\d+([.,]\d+)?\s?(bytes?|[KMGT]i?B)$/i;
export function facts(t) {
  const said = (t.summary || '').split(/\s+·\s+|,\s+/).filter(x => x && !EXT.test(x.trim()) && !SIZE.test(x.trim())).map(x => /^\d{4}-\d\d-\d\d$/.test(x) ? dayShort(x) : x).join(', '), own = FACTS[t.uri];
  return said || (own && own[0] === (t.revision || '') ? tr(own[1], own[2]) : '');
}
const count = (n, one, many) => `${n.toLocaleString('es-ES')} ${n === 1 ? one : many}`, clock = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
/** Learns what a preview says about the thing. True when its caption changes. */
export function study(t, data, size) {
  const b = data?.blocks?.[0]; if (!b) return false; let es = '', en = '';
  if (b.as === 'table') { const n = b.total ?? b.rows?.length ?? 0; es = count(n, 'fila', 'filas'); en = count(n, 'row', 'rows'); }
  else if (b.as === 'text' || b.as === 'code') { const n = (b.text || '').split(b.as === 'code' ? /\n/ : /\s+/).filter(Boolean).length, w = b.as === 'code' ? ['línea', 'líneas', 'line', 'lines'] : ['palabra', 'palabras', 'word', 'words']; if (n) { es = (b.truncated ? 'más de ' : '') + count(n, w[0], w[1]); en = (b.truncated ? 'over ' : '') + count(n, w[2], w[3]); } }
  else if (b.as === 'document' && b.pages) { es = count(b.pages, 'página', 'páginas'); en = count(b.pages, 'page', 'pages'); }
  else if (b.as === 'image' && (b.width || size)) { const [w, h] = b.width ? [b.width, b.height] : size; es = en = `${w}×${h}`; }
  else if (b.as === 'gallery' && b.total) { const w = t.type === 'deck' ? ['diapositiva', 'diapositivas', 'slide', 'slides'] : t.type === 'document' ? ['página', 'páginas', 'page', 'pages'] : ['imagen', 'imágenes', 'picture', 'pictures']; es = count(b.total, w[0], w[1]); en = count(b.total, w[2], w[3]); }
  else if ((b.as === 'audio' || b.as === 'video') && (b.seconds || b.duration)) es = en = clock(b.seconds || b.duration);
  if (!es) return false; const rev = t.revision || '', old = FACTS[t.uri]; if (old && old[0] === rev && old[1] === es) return false;
  FACTS[t.uri] = [rev, es, en]; clearTimeout(study.t); study.t = setTimeout(() => put('kv', 'facts', {...FACTS}), 900); return true;
}
let looksTimer = 0;
export function learn(uri, ratio) { if (!ratio || LOOKS[uri] && Math.abs(LOOKS[uri] / ratio - 1) < .02) return false; LOOKS[uri] = Math.round(ratio * 1000) / 1000; clearTimeout(looksTimer); looksTimer = setTimeout(() => put('kv', 'looks2', {...LOOKS}), 800); return true; }

// -- projects: the ones made here, plus the ones the apps already use, joined by name ---
function group() {
  D.turn = (D.turn || 0) + 1;
  const by = new Map(), names = new Map();
  for (const p of D.desk.projects || []) { const x = {...p, n: 0, last: 0, own: true}; by.set(p.id, x); names.set(norm(p.title), x); for (const a of p.aliases || []) names.set(norm(a), x); }
  const placed = D.desk.placements || {};
  for (const t of D.things) {
    let p = null;
    if (t.uri in placed) p = placed[t.uri] ? by.get(placed[t.uri]) || null : null;
    else if (t.project?.title) {
      const k = norm(t.project.title); p = names.get(k);
      if (!p) { p = {id: 'n:' + k, title: t.project.title, uri: t.project.uri || null, n: 0, last: 0, own: false}; by.set(p.id, p); names.set(k, p); }
    }
    t.pid = p ? p.id : null;
    if (p && !hiddenThing(t)) { p.n++; p.last = Math.max(p.last, t.at); }
  }
  D.pby = by; D.projectUris = new Set([...by.values()].map(p => p.uri).filter(Boolean));
  D.projects = [...by.values()].filter(p => !p.archived).sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9) || errand(a) - errand(b) || b.last - a.last || a.title.localeCompare(b.title));
  if (V.project && V.project !== 'none' && !by.has(V.project)) V.project = null;
}
/** Projects an order or a trial left in an app: they stand together, after the person's own. One made here by hand is never one. */
const ERRAND = /^(zz|qa|tests?|pruebas?|tmp|temp|demo)\b|^(orden|encargo|order|tarea|task)\s+#?\d+\b|\b\d{3,}\s?[-–]\s?\d{3,}\b|\bde pruebas?\b|\((ejemplo|example)\b/i;
export const errand = p => !p.own && ERRAND.test(p.title);
// Movements, contacts, stock and dates are records: loose, they do not stand beside a chapter or a part.
const RECORD = new Set(['expense', 'item', 'contact', 'product', 'deadline', 'task', 'card', 'data', 'place', 'link', 'quote']), BOOKS = new Set(['ledger', 'homehoard', 'people']);
export const record = t => !t.pid && (RECORD.has(t.type) || BOOKS.has(t.app) || t.apart === 'log');
/** What a robot gathered to read (own_things.py): it is there, after everything of the person's. */
export const gathered = t => t.apart === 'found' && !t.pid;
/** Of several kinds, one of each in turn, the most recent of each first: no kind takes the whole place. */
export function mixed(list, max = Infinity, kind = t => t.app + '/' + t.kind) {
  const by = new Map(); for (const t of list) { const k = kind(t); by.has(k) ? by.get(k).push(t) : by.set(k, [t]); }
  const lines = [...by.values()], out = []; for (let i = 0; out.length < Math.min(max, list.length); i++) for (const l of lines) if (l[i] && out.length < max) out.push(l[i]);
  return out;
}
/** How the desk is laid out: what was chosen, or by project once enough of what is made here is in one. */
let auto = [];
export function grouping() {
  if (V.group !== 'auto') return V.group; if (auto[0] !== D.turn) auto = [D.turn, natural()]; return auto[1];
}
function natural() {
  let all = 0, placed = 0; for (const t of D.things) if (!record(t) && !gathered(t) && !hiddenThing(t) && !D.pby.has(t.uri)) { all++; if (t.pid) placed++; }
  return placed >= 6 && placed >= all * .4 ? 'project' : 'recent';
}
export const hiddenThing = t => (D.hid ||= new Set(D.desk.hidden || [])).has(t.uri) || (D.qui ||= new Set(D.desk.quiet || [])).has(t.app + '/' + t.kind);
function setDesk(d) { D.desk = {projects: d.projects || [], placements: d.placements || {}, hidden: d.hidden || [], quiet: d.quiet || [], ago: d.ago}; D.hid = D.qui = null; group(); }
// At the start the same answer that was kept draws nothing again.
const same = (a, b) => !!b && JSON.stringify(a) === JSON.stringify(b);
export async function loadDesk(was) { const d = await api('/api/desk'); if (!d.ok || same(d, was)) return; setDesk(d); put('kv', 'desk', d); say('things'); }
async function change(path, body, text) {
  const res = await api('/api/desk/' + path, body);
  if (!res.ok) { notice(res.error || tr('No se ha podido guardar', 'It could not be saved'), null, {bad: true}); await loadDesk(); return null; }
  if (res.desk) { setDesk(res.desk); put('kv', 'desk', res.desk); say('things'); }
  if (res.undo) D.did = [...D.did.slice(-19), {id: res.undo, at: Date.now() / 1000, run: () => change('undo', {undo: res.undo}, tr('Deshecho', 'Undone'))}];
  if (path === 'undo') D.did = D.did.filter(x => x.id !== body.undo);
  if (text) notice(text, res.undo ? {label: tr('Deshacer', 'Undo'), run: () => change('undo', {undo: res.undo})} : null);
  return res;
}
export function place(uris, pid) {
  const p = pid ? D.pby.get(pid) : null, many = uris.length > 1;
  for (const u of uris) D.desk.placements[u] = pid; group(); say('things'); // paint now, then save
  return change('place', {uris, project: pid || null, title: p && !p.own ? p.title : undefined, uri: p && !p.own ? p.uri : undefined},
    p ? tr(`${many ? uris.length + ' cosas' : 'Está'} en «${p.title}»`, `${many ? uris.length + ' things are' : 'It is'} in “${p.title}”`) : tr('Fuera del proyecto', 'Out of the project'));
}
export const newProject = (title, uris = []) => change('project', {title, uris}, tr(`Proyecto «${title}» creado`, `Project “${title}” created`));
export const editProject = (id, body, text) => { const p = D.pby.get(id); return change('project', {id: p?.own ? id : undefined, from: p?.own ? undefined : p?.title, uri: p?.uri || undefined, ...body}, text); };
export const hide = (uris, off = false) => change('hide', {uris, hidden: !off}, off ? tr('De vuelta en la mesa', 'Back on the desk') : tr(uris.length > 1 ? `${uris.length} cosas quitadas de la mesa` : 'Quitada de la mesa', uris.length > 1 ? `${uris.length} things taken off the desk` : 'Taken off the desk'));
export const quiet = (kind, off = false) => change('hide', {kinds: [kind], hidden: !off}, off ? tr('Vuelven a la mesa', 'Back on the desk') : tr('Esa clase ya no sale en la mesa', 'That kind no longer shows on the desk'));

// -- what is on the table right now -------------------------------------------------
export function mode() { const m = D.modes; return m ? (m.modes || []).find(x => x.id === m.active) || null : null; }
export function inMode(t) {
  const h = mode()?.home; if (!h) return true;
  return (!h.types?.length || h.types.includes(t.type)) && (!h.apps?.length || h.apps.includes(t.app)) && (!h.projects?.length || h.projects.includes('p:' + t.pid) || h.projects.includes(t.pid));
}
export const all = () => D.day && D.past ? D.past : D.things;
// Asked several times each time the page is drawn: the same question gets the same list until something changes.
on('matters modes day', () => { D.turn++; }); const lists = new Map(); let listsOf = 0;
export function shown({project = true, type = true} = {}) {
  const x = V.pile, key = [project, type, V.q, V.type, V.app, V.project, V.matter, D.day, D.past?.length, mode()?.id, x && [x.key, x.app, x.kind, x.type, x.from, x.to, x.pid, x.uris?.size]].join('|');
  if (listsOf !== D.turn) { lists.clear(); listsOf = D.turn; } if (!lists.has(key)) lists.set(key, sift(project, type)); return lists.get(key);
}
function sift(project, type) {
  const words = norm(V.q).split(/\s+/).filter(Boolean), free = words.length || V.type || V.pile || V.matter;
  return all().filter(t => (words.length || V.pile || V.type === t.type && V.app === t.app || !hiddenThing(t)) && inMode(t)
    && (!project || !V.project || (V.project === 'none' ? !t.pid : t.pid === V.project))
    && (!project || !V.matter || D.matterOf.get(V.matter)?.has(t.uri))
    && (!type || !V.type || t.type === V.type) && (!V.app || t.app === V.app)
    && (free || !D.projectUris?.has(t.uri)) && (!V.pile || V.pile.uris?.has(t.uri) || !V.pile.uris && t.app === V.pile.app && (V.pile.kind ? t.kind === V.pile.kind : t.type === V.pile.type && (record(t) || t.bare)) && (!V.pile.from || t.day >= V.pile.from && t.day <= V.pile.to) && (V.pile.pid === undefined || t.pid === V.pile.pid))
    && words.every(w => t.key.includes(w)));
}
export const thing = uri => D.day && D.past ? D.past.find(t => t.uri === uri) || D.by.get(uri) : D.by.get(uri);
export const chosen = () => [...V.sel].map(thing).filter(Boolean);

// -- previews: only what is in view. A browser keeps six connections to the Hub and one of them listens to events: three at a time,
// two for the same app and none for longer than nine seconds, so that an app that does not answer never stops the desk or its search.
const PV = new Map(), waiting = new Map(), asked = new Map(); let busy = 0;
const look = path => api(path, undefined, {signal: AbortSignal.timeout(9000)});
// On an earlier day, what a thing looked like then: what the Hub or its app kept of that revision.
const OLD = new Map(), old = t => t.past && t.now !== 'same' && t.revision ? t.uri + '|' + t.revision : '';
export const seen = t => { if (old(t)) return OLD.get(old(t)) || null; const p = PV.get(t.uri); return p && p.rev === (t.revision || '') ? p.data : null; };
export function preview(t, fn, who = t.uri) {
  const now = seen(t); if (now) return fn(now);
  waiting.set(who, {t, fn}); pump();
}
export const forget = who => waiting.delete(who);
async function pump() {
  while (busy < 3 && waiting.size) {
    const next = [...waiting].find(([, x]) => (asked.get(x.t.app) || 0) < 2); if (!next) return;
    const [who, {t, fn}] = next; waiting.delete(who); busy++; asked.set(t.app, (asked.get(t.app) || 0) + 1);
    one(t).then(d => { if (!d) return; fn(d); const row = PV.get(t.uri), b = d.blocks?.[0]; if (row && !row.looked && !b?.image && (b?.as === 'document' || t.type === 'deck' && b?.as === 'text' && t.running && t.formats?.some(f => f === 'document/pdf' || f === 'deck/pdf'))) firstPage(t, row, fn); }).finally(() => { busy--; asked.set(t.app, asked.get(t.app) - 1); pump(); });
  }
}
// A document without a picture of its own: the Hub draws its first page, one at a time and after everything else.
const pages = []; let drawing = 0;
function firstPage(t, row, fn) { pages.push([t, row, fn]); turn(); }
async function turn() {
  while (drawing < 1 && pages.length) {
    const [t, row, fn] = pages.shift(); drawing++;
    (async () => {
      for (let i = 0; i < 4; i++) {
        const l = await api('/api/desk/look?uri=' + encodeURIComponent(t.uri)); if (l.pending) continue;
        row.looked = true; if (l.ok && l.image) { if (row.data.blocks[0].as === 'text') row.data.blocks.unshift({as: 'image', src: l.image, width: l.width, height: l.height}); const b = row.data.blocks[0]; if (b.as === 'document') b.image = l.width ? {src: l.image, width: l.width, height: l.height} : l.image; b.pages = l.pages || b.pages; }
        put('pv', t.uri, row); if (l.ok && l.image) fn(row.data); return;
      }
    })().finally(() => { drawing--; turn(); });
  }
}
async function one(t) {
  if (old(t)) {
    if (!OLD.has(old(t))) { const was = await look('/api/things/preview?uri=' + encodeURIComponent(t.uri) + '&revision=' + encodeURIComponent(t.revision)); OLD.set(old(t), was.ok && was.blocks?.length ? was : null); }
    return OLD.get(old(t));
  }
  const rev = t.revision || '', kept = await get('pv', t.uri);
  if (kept?.rev === rev && kept.data?.blocks?.length) { PV.set(t.uri, kept); return kept.data; }
  const res = await look('/api/things/preview?uri=' + encodeURIComponent(t.uri));
  let data = res.ok && res.blocks?.length ? res : null;
  if (!data && kept) data = kept.data;
  const row = {rev, data: data || plain(t)};
  PV.set(t.uri, row); if (data) put('pv', t.uri, row);
  return row.data;
}
// Nothing to show yet: the thing's own words, on its own material.
export const plain = t => ({title: t.title, type: t.type, blocks: ['text', 'quote', 'document', 'page', 'recipe', 'character', 'task', 'card', 'link'].includes(t.type)
  ? [{as: 'text', format: 'markdown', text: '# ' + t.title + '\n\n' + (t.summary || '')}]
  : [{as: 'facts', items: [{label: t.type_label || {es: '', en: ''}, value: t.title}, ...(t.summary ? [{label: {es: 'Datos', en: 'Data'}, value: t.summary}] : [])]}]});

// -- the night, proposals, conversions, modes --------------------------------------------
export async function loadNight(was) {
  // With Faustus stopped the Hub answers what it left; when there is nothing to answer, it is not asked again until Faustus is back.
  const [n, p] = await Promise.all([D.faustus === false && D.nightless ? {ok: false} : api('/api/night'), api('/api/proposals?limit=60')]);
  if (was && same(n.ok ? n : null, was.night) && same(p.proposals, was.proposals)) return;
  D.nightless = !n.ok && !D.night; D.night = n.ok ? n : D.night; D.proposals = p.ok ? p.proposals || [] : D.proposals; say('night');
}
/** Loose things that look like one project. */
export async function loadIdeas(fresh) { const r = await api('/api/desk/ideas' + (fresh ? '?fresh=1' : '')); if (r.ok) { D.ideas = r.ideas || []; say('ideas'); } }
export async function takeIdea(x, accept) {
  D.ideas = D.ideas.filter(i => i !== x); say('ideas');
  const r = await change('idea', {id: x.id, accept}, accept ? x.project ? tr(`${x.uris.length} cosas más en «${x.title}»`, `${x.uris.length} more things in “${x.title}”`) : tr(`Proyecto «${x.title}» creado`, `Project “${x.title}” created`) : ''); loadIdeas(); return r;
}
export async function loadStale() { const s = await api('/api/materials/stale'); if (s.ok && (s.items?.length || D.stale.size)) { D.stale = new Map((s.items || []).map(x => [x.result?.uri || x.uri, x])); say('stale'); } }
export async function loadModes(was) { const m = await api('/api/modes'); if (m.ok && !same(m, was)) { D.modes = m; say('modes'); } }
export async function setMode(id) { if (D.modes) { D.modes.active = id; say('modes'); } const m = await api('/api/modes/set', {id}); if (m.ok) { D.modes = m.modes ? m : D.modes; say('modes'); } else { notice(m.error || tr('No se ha podido cambiar de modo', 'The mode could not be changed'), null, {bad: true}); loadModes(); } }
export async function loadQueue(was) { const q = await api('/api/night/queue'); if (q.ok && !same(q.queue || q.marks || q.items || [], was)) { D.queue = q.queue || q.marks || q.items || []; say('jobs'); } }
export async function loadMatters(was) { const m = await api('/api/matters'); if (m.ok && !(was && same(m.matters, was.matters) && same(m.closed || [], was.closedMatters))) { D.matters = m.matters || []; D.closedMatters = m.closed || []; matters(); say('matters'); } }
function matters() { D.matterOf = new Map((D.matters || []).map(x => [x.id, new Set(x.uris)])); if (V.matter && !D.matterOf.has(V.matter)) V.matter = null; }
/** How many things wait for the person: the count of the one list (`/api/waiting`). */
export async function loadWaiting() { const w = await api('/api/waiting/count'); if (w.ok) { D.waiting = w; say('waiting'); } }
export async function loadSummary() { const s = await api('/api/summary/last'); if (s.ok) { D.summary = s; say('summary'); } }

let jobTimer = 0; const settled = new Set();
export async function loadJobs(first = false) {
  const r = await api('/api/materials/convert'); if (!r.ok) return;
  const list = r.items || r.conversions || r.jobs || [];
  const fresh = [];
  for (const j of list) if (j.state !== 'running' && !settled.has(j.id)) { settled.add(j.id); if (!first && D.jobs.some(x => x.id === j.id && x.state === 'running')) fresh.push(j); }
  for (const j of fresh) if (j.state === 'done' && j.result?.uri) heirs.set(j.result.uri, 'job:' + j.id);
  D.jobs = list; say('jobs');
  for (const j of fresh) { if (j.state === 'done') { await loadThings(true); loadStale(); } settledAt.add(j.id); if (j.by !== 'orders') say('settled', j); }
  watchJobs();
}
export function watchJobs() { clearTimeout(jobTimer); if (D.jobs.some(j => j.state === 'running')) jobTimer = setTimeout(() => loadJobs(), document.hidden ? 5000 : 1100); }
// What a finished job has made takes its place on the desk: until it is there, the job keeps it.
export const heirs = new Map();
export const underway = () => { const here = new Set([...heirs].filter(([uri]) => D.by.has(uri)).map(([, job]) => job)); return D.jobs.filter(j => !here.has('job:' + j.id) && (j.state === 'running' || heirs.has(j.result?.uri) && !settledAt.has(j.id))); };
const settledAt = new Set();
export const running = () => D.jobs.filter(j => j.state === 'running');
export async function convert(t, route, {args, title, into} = {}) {
  const p = t.pid ? D.pby.get(t.pid) : null;
  const j = await api('/api/materials/convert', {uri: t.uri, route: route.id, to: route.to, args, title, into, project: p?.uri || undefined, lang: tr('es', 'en')});
  if (!j.ok || !j.id) { notice(j.error || tr('No se ha podido empezar', 'It could not start'), null, {bad: true}); return null; }
  D.jobs = [{...j, pid: t.pid}, ...D.jobs.filter(x => x.id !== j.id)]; if (t.pid) origin.set(j.id, t.pid); say('jobs'); watchJobs(); return j;
}
export const origin = new Map(); // conversion → project of the thing it started from
export async function tonight(t, instruction, extra = {}) {
  const r = await api('/api/night/queue', {uri: t.uri, title: t.title, instruction, ...extra});
  if (!r.ok) { notice(r.error || r.detail || tr('No se ha podido dejar para esta noche', 'It could not be left for tonight'), null, {bad: true}); return false; }
  await loadQueue(); return r;
}

// -- time ------------------------------------------------------------------------------
export async function loadDays(n, until) { const r = await api(`/api/desk/timeline?days=${n}${until ? '&until=' + until : ''}`); if (r.ok) { D.days = r.days || []; D.since = r.since || null; say('days'); } }
let dayReq = 0;
export async function goTo(day) {
  if (!day || day >= today()) { dayReq++; if (D.day) { D.day = D.past = null; V.sel = new Set([...V.sel].filter(u => D.by.has(u))); say('day'); say('things'); } return; }
  D.day = day; const mine = ++dayReq; say('day');
  const r = await api('/api/desk/at?day=' + day); if (mine !== dayReq) return;
  D.past = (r.things || []).map(t => { const x = slim(t), n = D.by.get(t.uri); x.type_label ||= n?.type_label || D.labels.get(t.type); x.app_name ||= n?.app_name || D.apps.get(t.app)?.name || t.app; x.apart ||= n?.apart; x.past = true; return x; });
  const placed = D.desk.placements || {};
  for (const t of D.past) { const n = D.by.get(t.uri); t.pid = n ? n.pid : t.uri in placed ? placed[t.uri] : [...D.pby.values()].find(p => t.project?.title && norm(p.title) === norm(t.project.title))?.id || null; }
  V.sel = new Set([...V.sel].filter(u => D.past.some(t => t.uri === u))); say('day'); say('things');
}

// -- start and stay fresh --------------------------------------------------------------
// What stands above and beside the shelves is kept as well: the page opens whole and nothing comes in late to push it down.
const TOP = ['night', 'proposals', 'ideas', 'modes', 'queue', 'matters', 'closedMatters', 'summary']; let kept = 0;
on('night ideas modes jobs matters summary', () => { clearTimeout(kept); kept = setTimeout(() => put('kv', 'top', Object.fromEntries(TOP.map(k => [k, D[k]]))), 600); });
export async function start() {
  const [things, desk, looks, known, top] = await Promise.all([get('kv', 'things'), get('kv', 'desk'), get('kv', 'looks2'), get('kv', 'facts'), get('kv', 'top')]);
  Object.assign(LOOKS, looks || {}); Object.assign(FACTS, known || {});
  if (desk) setDesk(desk);
  if (top) { for (const k of TOP) if (top[k] !== undefined) D[k] = top[k]; matters(); for (const n of ['modes', 'matters', 'night', 'ideas', 'summary', 'jobs']) say(n); }
  if (things) { adopt(things); say('things'); say('first', false); }             // the very first time it is held until it can come in whole
  const above = Promise.all([loadNight(things && top), loadMatters(things && top), loadIdeas()]), wait = new Promise(ok => setTimeout(ok, 1200));
  await Promise.all([loadDesk(things && desk), loadThings(), loadModes(things && top?.modes), ...(things ? [] : [Promise.race([above, wait])])]); say('first', false);
  loadStale(); loadQueue(top?.queue); loadJobs(true); loadSummary(); loadWaiting();
  listen();
  if (!things || !D.by.size) { let n = 0; const filling = setInterval(() => { if (++n > 12) clearInterval(filling); loadThings(); }, 3000); }   // the first time, the apps are still saying what they have
  setInterval(() => { if (!document.hidden) loadThings(); }, 120000);   // 'things.changed' brings the rest at once
  setInterval(() => { if (!document.hidden) { loadNight(); loadStale(); loadSummary(); loadWaiting(); } }, 90000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { loadThings(); loadNight(); } });
}
const later = {}; const soon = (k, fn, wait = 350) => { clearTimeout(later[k]); later[k] = setTimeout(fn, wait); };
function listen() {
  const names = {
    'materials.converted': () => { loadJobs(); loadThings(); }, 'materials.failed': loadJobs, 'materials.stale': loadStale, 'things.changed': loadThings,
    'proposal.ready': loadNight, 'proposal.changed': loadNight, 'proposal.closed': loadNight, 'night.ready': loadNight, 'night.piece.ready': loadNight,
    'hub.mode.changed': loadModes, 'hub.mode.applied': loadModes, 'hub.mode.saved': loadModes, 'hub.summary.changed': loadSummary, 'notify.sent': loadSummary, 'waiting.changed': loadWaiting, 'desk.changed': loadDesk, 'hub.agenda.changed': () => say('agenda'),
    'agent.write': () => say('changes'), 'agent.undo': () => say('changes'), 'changes.undone': () => { say('changes'); loadThings(); }, 'changes.cut': () => say('changes'),
    'order.started': () => say('orders'), 'order.piece.ready': () => say('orders'), 'order.piece.stopped': () => say('orders'), 'order.changed': () => say('orders'), 'order.done': () => { say('orders'); loadThings(); }, 'matters.changed': loadMatters, 'comeback.ready': () => say('comeback'), 'comeback.changed': () => say('comeback'),
    'app.started': () => say('machine'), 'app.stopped': () => say('machine'), 'hub.app.started': () => say('machine'), 'hub.app.stopped': () => say('machine'),
    'hub.language': () => say('language'), 'capture.waiting': () => say('capture'), 'capture.placed': () => say('capture'),
  };
  hubEvents.on(Object.keys(names).join(' '), e => soon(e.type, () => names[e.type]()));
  hubEvents.state((_, missed) => { if (missed) for (const fn of new Set(Object.values(names))) fn(); });
}
