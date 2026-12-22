/* The frame of an ambient view: what every one needs so that none has to think of it.
   How big a letter is, how much light it gives, the slow drift that keeps the panel from wearing, when to look again, what
   to do without the Hub. A view (./<view>.js) says {name, every, events, load(ctx), paint(root, data, ctx), open?, actions?}.

   Everything is still unless something has changed: the panels share one connection that says when there is news (stream.js),
   a view is painted only when its data are different, and the drift is one step every two minutes. */
import '/ui/stream.js';
const params = Object.fromEntries(new URLSearchParams(location.search));
const view = decodeURIComponent(location.pathname.split('/')[2] || '');
const key = params.key || '', preview = params.preview === '1';
const root = document.getElementById('view'), state = document.getElementById('state'), bar = document.getElementById('bar'), html = document.documentElement;
const DRIFT_S = 120, LOOK_MIN_MS = 2000;
let panel = {arc: Number(params.arc) || 2.1, light: {level: 1, night: 0}, lang: params.lang || localStorage.getItem('hub.lang') || (navigator.language.startsWith('es') ? 'es' : 'en'), hold: false};
let module = null, data = null, shown = '', seq = 0, since = 0, readAt = 0, failedAt = 0, timer = 0;

const sleep = ms => new Promise(done => setTimeout(done, ms));
const L = o => (o && typeof o === 'object' ? o[ctx.lang] ?? o.es ?? o.en ?? '' : String(o ?? ''));
const tr = (es, en) => (ctx.lang === 'es' ? es : en);
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const out = await res.json();
  if (!res.ok) throw new Error(out?.error || `HTTP ${res.status}`);
  return out;
}
/** h('p', 'menor', 'text', node…): an element with its class and what goes inside, as text. */
function h(tag, cls, ...inside) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  for (const one of inside.flat()) if (one !== null && one !== undefined && one !== false) e.append(one);
  return e;
}
/** A moment that writes itself: how = 'ago' (hace 5 min), 'left' (quedan 2 h), 'at' (14:05, or the day). */
function when(epoch, how = 'at') {
  const e = h('time');
  e.dataset.ambAt = epoch; e.dataset.how = how; e.textContent = said(epoch, how);
  return e;
}
const clock = d => d.toLocaleTimeString(ctx.lang === 'es' ? 'es-ES' : 'en-GB', {hour: '2-digit', minute: '2-digit'});
function said(epoch, how) {
  const now = Date.now() / 1000, d = new Date(epoch * 1000), locale = ctx.lang === 'es' ? 'es-ES' : 'en-GB';
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  if (how === 'at') return days === 0 ? clock(d) : days === 1 ? tr('mañana ', 'tomorrow ') + clock(d) : d.toLocaleDateString(locale, {weekday: 'short', day: 'numeric', month: 'short'});
  const s = Math.max(0, how === 'left' ? epoch - now : now - epoch), m = Math.round(s / 60);
  const span = m < 1 ? tr('menos de 1 min', 'under 1 min') : m < 60 ? `${m} min` : m < 1440 ? `${Math.round(m / 60)} h` : tr(`${Math.round(m / 1440)} d`, `${Math.round(m / 1440)} d`);
  return how === 'left' ? tr(`quedan ${span}`, `${span} left`) : tr(`hace ${span}`, `${span} ago`);
}

const ctx = {w: 0, h: 0, u: 2, lang: panel.lang, L, tr, api, el: h, when, clock, params, preview, get night() { return panel.light.night; }, get distance() { return panel.distance_cm; },
  /** Paint again with the same data (a page turned, a picture that has arrived). */
  repaint: () => { shown = ''; paint(); }};

// -- size and light -------------------------------------------------------------------------------------------------------
function measure() {
  const w = innerWidth, high = innerHeight;
  // The arc comes in real pixels. In a narrow strip the letters give way before the words do.
  const u = Math.min(panel.arc / (preview ? 1 : devicePixelRatio), w / 190, high / 150);
  const slack = {x: Math.round(w * .05), y: Math.round(high * .06)}, edge = Math.round(12 * u);
  Object.assign(ctx, {u, w: w - slack.x - 2 * edge, h: high - slack.y - 2 * edge, slack, edge, lang: panel.lang});
  html.lang = panel.lang;
  html.dataset.shape = w >= high * 1.35 ? 'flat' : 'tall';
  size(1);
  root.style.width = `${ctx.w}px`; root.style.height = `${ctx.h}px`;
  drift();
}
/** The whole view goes round a margin of about a line, one step every two minutes and along two periods that do not
    meet: no edge of a letter is twice in the same place during the day. */
function drift() {
  const step = preview ? 0 : Math.floor(Date.now() / 1000 / DRIFT_S);
  const swing = (n, period) => Math.abs(((n / period) % 2) - 1);
  const x = ctx.edge + Math.round(ctx.slack.x * (preview ? .5 : swing(step, 37))), y = ctx.edge + Math.round(ctx.slack.y * (preview ? .5 : swing(step, 23)));
  root.style.transform = `translate(${x}px, ${y}px)`;
}
const oklch = (l, c, hue) => `oklch(${l.toFixed(3)} ${c.toFixed(3)} ${hue})`;
function light() {
  const {level, night} = panel.light, mix = (a, b) => a + (b - a) * level, warm = .008 + .016 * night;
  html.toggleAttribute('data-off', level === 0);
  const colours = {'--amb-fondo': level === 0 || night >= 1 ? '#000' : oklch(.155 * (1 - .6 * night), .002, 90), '--amb-pozo': oklch(mix(.2, .235), .003, 90), '--amb-linea': oklch(mix(.24, .3), .003, 90),
    '--amb-tinta': oklch(mix(.43, .8), warm, 80), '--amb-tinta-2': oklch(mix(.42, .68), warm, 80), '--amb-tinta-3': oklch(mix(.4, .58), warm, 80),
    '--amb-acento': oklch(mix(.46, .74), .11, 80), '--amb-mal': oklch(mix(.45, .66), .13, 32), '--amb-foto': mix(.35, 1).toFixed(2)};
  for (const [name, value] of Object.entries(colours)) html.style.setProperty(name, value);
}
/** How much a picture has to be dimmed so that a white page is not a lamp: its mean light never goes over a third. */
export function tame(img) {
  const dim = () => {
    try {
      const c = document.createElement('canvas'); c.width = c.height = 16;
      const g = c.getContext('2d', {willReadFrequently: true}); g.drawImage(img, 0, 0, 16, 16);
      const px = g.getImageData(0, 0, 16, 16).data; let sum = 0;
      for (let i = 0; i < px.length; i += 4) sum += (.2126 * (px[i] / 255) ** 2.2 + .7152 * (px[i + 1] / 255) ** 2.2 + .0722 * (px[i + 2] / 255) ** 2.2) * (px[i + 3] / 255);
      const mean = sum / 256;
      img.style.setProperty('--brillo', `calc(${Math.min(.9, mean > .3 ? (.3 / mean) ** (1 / 2.2) : .9).toFixed(2)} * var(--amb-foto))`);
    } catch { /* a picture from another place: the usual dimming */ }
  };
  if (img.complete && img.naturalWidth) dim(); else img.addEventListener('load', dim, {once: true});
  return img;
}
ctx.tame = tame;

// -- painting ---------------------------------------------------------------------------------------------------------------
function paint() {
  if (!module || data === null || panel.light.level === 0 && !preview) return;
  const text = JSON.stringify([data, ctx.w, ctx.h, ctx.u, ctx.lang, module.turn ? Math.floor(Date.now() / 1000 / module.turn) : 0]);
  if (text === shown) return;
  shown = text;
  root.replaceChildren();
  try { module.paint(root, data, ctx); fit(); } catch (error) { console.error(view, error); }
  html.dataset.painted = String(Number(html.dataset.painted || 0) + 1);
}
/** What does not fit goes away whole, the least important first (data-amb-least="1" is the last to go) of those that make
    room: with two columns, what is in the short one is not in the way. */
function fit() {
  const extra = [...root.querySelectorAll('[data-amb-least]')].sort((a, b) => b.dataset.ambLeast - a.dataset.ambLeast);
  const over = () => root.scrollHeight > root.clientHeight + 1 || root.scrollWidth > root.clientWidth + 1;
  size(1);
  while (extra.length && over()) {
    const high = root.scrollHeight, wide = root.scrollWidth;
    const helps = extra.findIndex(one => { one.hidden = true; const room = root.scrollHeight < high || root.scrollWidth < wide; one.hidden = false; return room; });
    const [one] = extra.splice(Math.max(0, helps), 1), group = one.parentElement;
    one.remove(); if (group.classList.contains('grupo') && !group.children.length) group.remove();
  }
  if (module.grows === false || over()) return;
  // With room to spare the letters grow, but never at the cost of a word: a short list is read from farther away.
  const cut = () => [...root.querySelectorAll('.una, .dos')].filter(e => e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 1).length;
  for (const more of [1.6, 1.45, 1.3, 1.15]) { size(more); if (!over() && !cut()) return; }
  size(1);
}
const size = more => html.style.setProperty('--u', `${(ctx.u * more).toFixed(3)}px`);
function words() {
  for (const e of root.querySelectorAll('time[data-amb-at]')) { const text = said(Number(e.dataset.ambAt), e.dataset.how); if (e.textContent !== text) e.textContent = text; }
  for (const e of root.querySelectorAll('[data-amb-clock]')) { const text = clock(new Date()); if (e.textContent !== text) e.textContent = text; }
}

async function look() {
  if (!module?.load) { data = data || {}; paint(); return; }
  readAt = Date.now();
  try {
    data = await module.load(ctx);
    if (failedAt) { failedAt = 0; say(''); }
    paint();
  } catch (error) { if (!failedAt) failedAt = Date.now(); if (data === null) say(tr('Sin datos todavía', 'No data yet')); console.warn(view, String(error)); }
}
function say(text) { state.textContent = text; state.hidden = !text; }

/** The minute: clocks, the drift, and a look when it is time. */
function minute() {
  clearTimeout(timer);
  const now = Date.now();
  if (panel.light.level > 0 || preview) {
    words(); drift();
    if (module?.turn) paint();
    const every = (panel.hold ? 300 : module?.every || 60) * 1000;
    if (now - readAt >= every - 500) look();
  }
  const next = Math.min(60000 - (now % 60000) + 30, panel.hold ? 60000 : Math.max(1000, (module?.every || 60) * 1000));
  timer = setTimeout(minute, next);
}

/** Asks the Hub for its place, its light and whether there is something new for this view, each time it is told that there may be. */
async function listen() {
  let misses = 0, called = false, call = null;
  const mine = ['hub.screens.news', ...(module?.events || [])].map(p => new RegExp('^' + p.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*') + '$'));
  const news = () => { called = true; call?.(); }, quiet = ms => called ? null : new Promise(done => { call = done; setTimeout(done, ms); });
  hubEvents.on(null, event => { if (mine.some(p => p.test(event.type))) news(); }); hubEvents.state(live => { if (live) news(); });
  for (;; await quiet(hubEvents.live ? 60000 : 5000)) {
    called = false;
    try {
      const events = encodeURIComponent((module?.events || []).join(','));
      const next = await api(`/api/screens/panel?key=${encodeURIComponent(key)}&seq=${seq}&since=${since}&events=${events}`);
      const before = JSON.stringify([panel.arc, panel.lang, panel.light, panel.hold]);
      const again = misses > 0 || next.fresh;
      if (misses > 1) say('');
      misses = 0; seq = next.seq; since = next.since; panel = {...panel, ...next};
      if (before !== JSON.stringify([panel.arc, panel.lang, panel.light, panel.hold])) { const off = html.hasAttribute('data-off'); light(); measure(); if (off && panel.light.level > 0) await look(); else paint(); }
      if (again && panel.light.level > 0 && !panel.hold) { await sleep(Math.max(0, LOOK_MIN_MS - (Date.now() - readAt))); await look(); }
    } catch {
      misses += 1;
      if (misses === 2) say(tr(`Sin conexión desde las ${clock(new Date())}`, `No connection since ${clock(new Date())}`));
      await sleep(Math.min(15000, 1000 * 2 ** misses));
    }
  }
}

// -- the bar, for whoever comes close -----------------------------------------------------------------------------------------
let hide = 0;
function drawBar() {
  const button = (label, run) => { const b = h('button', '', label); b.type = 'button'; b.onclick = run; return b; };
  const act = (path, body) => () => api(path, body).catch(error => say(String(error.message || error)));
  bar.replaceChildren(h('b', '', L(module?.name)), ...(module?.actions?.(ctx, data) || []).map(a => button(L(a.label), a.run)),
    ...(view === 'negro' ? [] : [button(tr('Abrir', 'Open'), act('/api/screens/open', {key}))]),
    button(tr('Cambiar', 'Change'), act('/api/screens/edit', {monitor: panel.monitor})), button(tr('Quitar', 'Remove'), act('/api/screens/clear', {monitor: panel.monitor, what: view === 'cosa' ? params.uri : view})));
}
addEventListener('mousemove', event => {
  if (preview || !event.movementX && !event.movementY) return;
  if (bar.hidden) { drawBar(); bar.hidden = false; }
  clearTimeout(hide); hide = setTimeout(() => { bar.hidden = true; }, 3500);
});
document.addEventListener('mouseleave', () => { bar.hidden = true; });

// -- start -----------------------------------------------------------------------------------------------------------------------
light(); measure();
addEventListener('resize', () => { measure(); paint(); });
const load = async name => (await import(`./${name}.js`)).default;
module = /^[a-z]+$/.test(view) ? await load(view).catch(() => (view === 'mapa' ? load('faustus') : null)) : null;
if (!module) say(tr('Esta vista no existe', 'There is no such view'));
else {
  document.title = params.title || L(module.name);
  if (!preview) {
    const first = await api(`/api/screens/panel?key=${encodeURIComponent(key)}`).catch(() => null);
    if (first) { panel = {...panel, ...first}; seq = first.seq; since = first.since; light(); measure(); }
  }
  await Promise.allSettled(['450 20px "Radio Canada"', '380 20px "Literata"'].map(font => document.fonts.load(font)));      // a view measures its text
  await look();
  html.dataset.ready = '1';
  if (!preview) { minute(); listen(); }
}
