// What the Desk knows: things, projects, what the night left, conversions. Paints from the last copy in this browser
// and asks the Hub again in the background, so an open page never blinks and never waits for an app.
import {api, dayOf, ms, norm, notice, today, tr} from '/ui/desk_text.js';

const bus = new EventTarget();
export const on = (names, fn) => { for (const n of names.split(' ')) bus.addEventListener(n, e => fn(e.detail)); };
export const say = (name, detail) => bus.dispatchEvent(new CustomEvent(name, {detail}));

export const D = {
  things: [], by: new Map(), etag: '', loaded: false, apps: new Map(), labels: new Map(),
  projects: [], pby: new Map(), desk: {projects: [], placements: {}, hidden: [], quiet: []},
  night: null, proposals: [], stale: new Map(), jobs: [], queue: [], modes: null, summary: null,
  day: null, past: null, days: [],
};
export const V = {project: null, type: null, app: null, pile: null, q: '', group: 'project', view: 'shelves', size: innerWidth >= 2200 ? 190 : innerWidth >= 1700 ? 165 : 150, sel: new Set(), focus: null, anchor: null};
try { Object.assign(V, JSON.parse(localStorage.getItem('hub.desk') || '{}')); } catch (_) { /* first visit */ }
V.sel = new Set(); V.focus = V.anchor = V.pile = V.type = V.app = null; V.q = '';
export function remember() { try { localStorage.setItem('hub.desk', JSON.stringify({project: V.project, group: V.group, view: V.view, size: V.size})); } catch (_) { /* private window */ } }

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
const slim = t => { const k = ms(t.updated); return {...t, at: k, day: dayOf(new Date(k)), key: norm([t.title, t.summary, t.app_name].join(' '))}; };
function adopt(res) {
  D.etag = res.etag || (res.version !== undefined ? '"' + res.version + '"' : '');
  D.things = (res.things || []).map(slim).sort((a, b) => b.at - a.at);
  D.by = new Map(D.things.map(t => [t.uri, t]));
  D.apps = new Map((res.apps || []).map(a => [a.app, a]));
  for (const t of res.types || []) D.labels.set(t.type, t.label);
  for (const t of D.things) if (!D.labels.has(t.type)) D.labels.set(t.type, t.type_label);
  D.loaded = true; group();
}
export async function loadThings(force = false) {
  const res = await api('/api/things?limit=5000', undefined, {headers: !force && D.etag ? {'If-None-Match': D.etag} : {}});
  if (!res.ok) { if (!D.loaded) { D.loaded = true; D.error = res.error || tr('No se han podido leer las cosas', 'The things could not be read'); say('things'); } return; }
  D.error = '';
  if (res.same || (res.etag && res.etag === D.etag && D.loaded && !force)) return;
  adopt(res); say('things');
  put('kv', 'things', {etag: res.etag, version: res.version, things: res.things, apps: res.apps, types: res.types});
}
export const ratioOf = t => LOOKS[t.uri] || t.aspect || null;
let looksTimer = 0;
export function learn(uri, ratio) { if (!ratio || LOOKS[uri] && Math.abs(LOOKS[uri] / ratio - 1) < .02) return false; LOOKS[uri] = Math.round(ratio * 1000) / 1000; clearTimeout(looksTimer); looksTimer = setTimeout(() => put('kv', 'looks', {...LOOKS}), 800); return true; }

// -- projects: the ones made here, plus the ones the apps already use, joined by name ---
function group() {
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
  D.pby = by;
  D.projects = [...by.values()].filter(p => !p.archived).sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9) || b.last - a.last || a.title.localeCompare(b.title));
  if (V.project && V.project !== 'none' && !by.has(V.project)) V.project = null;
}
export const hiddenThing = t => (D.hid ||= new Set(D.desk.hidden || [])).has(t.uri) || (D.qui ||= new Set(D.desk.quiet || [])).has(t.app + '/' + t.kind);
function setDesk(d) { D.desk = {projects: d.projects || [], placements: d.placements || {}, hidden: d.hidden || [], quiet: d.quiet || [], ago: d.ago}; D.hid = D.qui = null; group(); }
export async function loadDesk() { const d = await api('/api/desk'); if (!d.ok) return; setDesk(d); put('kv', 'desk', d); say('things'); }
async function change(path, body, text) {
  const res = await api('/api/desk/' + path, body);
  if (!res.ok) { notice(res.error || tr('No se ha podido guardar', 'It could not be saved'), null, {bad: true}); await loadDesk(); return null; }
  if (res.desk) { setDesk(res.desk); put('kv', 'desk', res.desk); say('things'); }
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
export function shown({project = true, type = true} = {}) {
  const words = norm(V.q).split(/\s+/).filter(Boolean);
  return all().filter(t => (words.length || V.pile || V.type === t.type && V.app === t.app || !hiddenThing(t)) && inMode(t)
    && (!project || !V.project || (V.project === 'none' ? !t.pid : t.pid === V.project))
    && (!type || !V.type || t.type === V.type) && (!V.app || t.app === V.app)
    && (!V.pile || t.app === V.pile.app && t.kind === V.pile.kind && (!V.pile.from || t.day >= V.pile.from && t.day <= V.pile.to) && (V.pile.pid === undefined || t.pid === V.pile.pid))
    && words.every(w => t.key.includes(w)));
}
export const thing = uri => D.day && D.past ? D.past.find(t => t.uri === uri) || D.by.get(uri) : D.by.get(uri);
export const chosen = () => [...V.sel].map(thing).filter(Boolean);

// -- previews: only what is in view, four at a time ------------------------------------
const PV = new Map(), waiting = new Map(); let busy = 0;
export const seen = t => { const p = PV.get(t.uri); return p && p.rev === (t.revision || '') ? p.data : null; };
export function preview(t, fn) {
  const now = seen(t); if (now) return fn(now);
  waiting.set(t.uri, {t, fn}); pump();
}
export const forget = uri => waiting.delete(uri);
async function pump() {
  while (busy < 4 && waiting.size) {
    const [uri, {t, fn}] = [...waiting].at(0); waiting.delete(uri); busy++;
    one(t).then(d => { if (d) fn(d); }).finally(() => { busy--; pump(); });
  }
}
async function one(t) {
  const rev = t.revision || '', kept = await get('pv', t.uri);
  if (kept?.rev === rev && kept.data?.blocks?.length) { PV.set(t.uri, kept); return kept.data; }
  const res = await api('/api/things/preview?uri=' + encodeURIComponent(t.uri));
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
export async function loadNight() {
  const [n, p] = await Promise.all([api('/api/night'), api('/api/proposals?limit=60')]);
  D.night = n.ok ? n : D.night; D.proposals = p.ok ? p.proposals || [] : D.proposals; say('night');
}
export async function loadStale() { const s = await api('/api/materials/stale'); if (s.ok) { D.stale = new Map((s.items || []).map(x => [x.result?.uri || x.uri, x])); say('stale'); } }
export async function loadModes() { const m = await api('/api/modes'); if (m.ok) { D.modes = m; say('modes'); } }
export async function setMode(id) { if (D.modes) { D.modes.active = id; say('modes'); } const m = await api('/api/modes/set', {id}); if (m.ok) { D.modes = m.modes ? m : D.modes; say('modes'); } else { notice(m.error || tr('No se ha podido cambiar de modo', 'The mode could not be changed'), null, {bad: true}); loadModes(); } }
export async function loadQueue() { const q = await api('/api/night/queue'); if (q.ok) { D.queue = q.queue || q.marks || q.items || []; say('jobs'); } }
export async function loadSummary() { const s = await api('/api/summary/last'); if (s.ok) { D.summary = s; say('summary'); } }

let jobTimer = 0; const settled = new Set();
export async function loadJobs(first = false) {
  const r = await api('/api/materials/convert'); if (!r.ok) return;
  const list = r.items || r.conversions || r.jobs || [];
  const fresh = [];
  for (const j of list) if (j.state !== 'running' && !settled.has(j.id)) { settled.add(j.id); if (!first && D.jobs.some(x => x.id === j.id && x.state === 'running')) fresh.push(j); }
  D.jobs = list; say('jobs');
  for (const j of fresh) { if (j.state === 'done') { await loadThings(true); loadStale(); } say('settled', j); }
  watchJobs();
}
export function watchJobs() { clearTimeout(jobTimer); if (D.jobs.some(j => j.state === 'running')) jobTimer = setTimeout(() => loadJobs(), document.hidden ? 5000 : 1100); }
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
  if (!day || day >= today()) { dayReq++; if (D.day) { D.day = D.past = null; V.sel.clear(); say('day'); say('things'); } return; }
  D.day = day; const mine = ++dayReq; say('day');
  const r = await api('/api/desk/at?day=' + day); if (mine !== dayReq) return;
  D.past = (r.things || []).map(t => { const x = slim(t), n = D.by.get(t.uri); x.type_label ||= n?.type_label || D.labels.get(t.type); x.app_name ||= n?.app_name || D.apps.get(t.app)?.name || t.app; x.past = true; return x; });
  const placed = D.desk.placements || {};
  for (const t of D.past) { const n = D.by.get(t.uri); t.pid = n ? n.pid : t.uri in placed ? placed[t.uri] : [...D.pby.values()].find(p => t.project?.title && norm(p.title) === norm(t.project.title))?.id || null; }
  V.sel = new Set([...V.sel].filter(u => D.past.some(t => t.uri === u))); say('day'); say('things');
}

// -- start and stay fresh --------------------------------------------------------------
export async function start() {
  const [things, desk, looks] = await Promise.all([get('kv', 'things'), get('kv', 'desk'), get('kv', 'looks')]);
  Object.assign(LOOKS, looks || {});
  if (desk) setDesk(desk);
  if (things) { adopt(things); say('things'); }
  await Promise.all([loadDesk(), loadThings(), loadModes()]);
  loadNight(); loadStale(); loadQueue(); loadJobs(true); loadSummary();
  listen();
  setInterval(() => { if (!document.hidden) loadThings(); }, 120000);   // 'things.changed' brings the rest at once
  setInterval(() => { if (!document.hidden) { loadNight(); loadStale(); loadSummary(); } }, 90000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { loadThings(); loadNight(); } });
}
const later = {}; const soon = (k, fn, wait = 350) => { clearTimeout(later[k]); later[k] = setTimeout(fn, wait); };
function listen() {
  let es; try { es = new EventSource('/api/events/stream'); } catch (_) { return; }
  const names = {
    'materials.converted': () => { loadJobs(); loadThings(); }, 'materials.failed': loadJobs, 'materials.stale': loadStale, 'things.changed': loadThings,
    'proposal.ready': loadNight, 'proposal.changed': loadNight, 'proposal.closed': loadNight, 'night.ready': loadNight, 'night.piece.ready': loadNight,
    'hub.mode.changed': loadModes, 'hub.mode.applied': loadModes, 'hub.mode.saved': loadModes, 'hub.summary.changed': loadSummary, 'notify.sent': loadSummary, 'desk.changed': loadDesk,
    'app.started': () => say('machine'), 'app.stopped': () => say('machine'), 'hub.app.started': () => say('machine'), 'hub.app.stopped': () => say('machine'),
  };
  for (const [n, fn] of Object.entries(names)) es.addEventListener(n, () => soon(n, () => fn()));
}
