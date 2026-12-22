// The shelves and the day list. Places are computed for everything; only the rows in view exist in the page.
import {$, addDays, appName, clamp, dateOf, dayName, el, esc, hour, icon, L, lang, mark, phone, plural, today, tr, steps, write} from '/ui/desk_text.js';
import {flip, glow} from '/api/family/motion.js';
import {all, D, facts, forget, gathered, grouping, learn, mixed, preview, ratioOf, record, underway, heirs, seen, shown, study, V, origin} from '/ui/desk_data.js';

// Before its preview is known, a thing takes the shape its material usually has. [width/height, area]
const SHAPE = {text: [.76, 1], quote: [1.35, .8], document: [.72, 1], deck: [1.78, 1.35], table: [1.35, 1.35], image: [1.4, 1.3], audio: [2.3, 1.05], video: [1.78, 1.35], voice: [2.3, .8], mesh: [1.25, 1.25], print: [1.25, 1.2], page: [1.2, 1.1], link: [1.7, .72], code: [1.3, 1.05], design: [1.35, 1.3], miniapp: [.72, 1.1], style: [1.5, .8], character: [.8, .95], place: [1.35, 1.1], task: [1, .9], deadline: [1.55, .72], contact: [1.6, .68], expense: [1.6, .68], product: [1.35, .85], item: [1.2, .85], recipe: [.8, .95], game: [1.5, 1], card: [1.5, .72], model: [1.6, .75], data: [1.5, .75]};
const CAP = 42; // caption under each thing
const live = new Map(); // key → element in the page
let G = null, grid, box, plan = {items: [], height: 0}, lastW = 0, frame = 0;
export const fresh = new Set(); // results that have just arrived

export function setPainter(g) { G = g; for (const c of live.values()) if (c._t) paint(c); }
export function mount(scroller, host) {
  box = scroller; grid = host;
  box.addEventListener('scroll', () => { frame ||= requestAnimationFrame(() => { frame = 0; windowed(); }); }, {passive: true});
  new ResizeObserver(() => { if (grid.clientWidth !== lastW) draw(); else windowed(); }).observe(box);
}

// The shape a thing was given stays while this view is looked at: what is learned of it afterwards only fits it inside its place.
const given = new Map(); let view = '';
const shapeOf = t => { if (!given.has(t.uri)) given.set(t.uri, ratioOf(t)); return given.get(t.uri); };
function size(t, W) {
  const S = V.size, [r0, area] = SHAPE[t.type] || SHAPE.data, r = clamp(shapeOf(t) || r0, .42, 3.4);
  let w = Math.sqrt(S * S * 1.12 * area * r), h = w / r;
  const mh = S * 1.3, mw = Math.min(W, S * 2.15); if (h > mh) { h = mh; w = h * r; } if (w > mw) { w = mw; h = w / r; }
  if (h < S * .38) h = S * .38;
  return [Math.round(Math.max(w, S * .56)), Math.round(h)];
}
function buckets(list) {
  const now = today(), y = addDays(now, -1), week = addDays(now, -6), month = now.slice(0, 7), out = new Map();
  for (const t of list) {
    const d = t.day, k = d > now ? 'soon' : d === now ? 'today' : d === y ? 'yesterday' : d >= week ? 'week' : d.slice(0, 7) === month ? 'month' : d.slice(0, 7);
    if (!out.has(k)) out.set(k, []); out.get(k).push(t);
  }
  const name = k => ({soon: tr('Con fecha futura', 'Dated ahead'), today: tr('Hoy', 'Today'), yesterday: tr('Ayer', 'Yesterday'), week: tr('Esta semana', 'This week'), month: tr('Este mes', 'This month')}[k] || (s => s[0].toUpperCase() + s.slice(1))(dateOf(k + '-01').toLocaleDateString(lang() === 'es' ? 'es-ES' : 'en-GB', {month: 'long', year: k.slice(0, 4) === now.slice(0, 4) ? undefined : 'numeric'})));
  return [...out].map(([k, l]) => ({id: 'd:' + k, title: name(k), things: l, n: l.length, from: l.at(-1).day, to: l[0].day}));
}
// A batch of pictures or papers that came together is one pile. Loose records (movements, contacts, stock, dates) go below the
// shelf, each app's in one line: «14 gastos, 212 €». Both open in place.
const free = () => V.pile || V.q || V.type || V.app;
const where = s => ({from: s.from, to: s.to, where: s.title, pid: s.pid});
const kindOf = t => t.app + '/' + t.kind, loose = t => ({t, key: t.uri});
const byKind = list => { const by = new Map(); for (const t of list) { const k = kindOf(t); by.has(k) ? by.get(k).push(t) : by.set(k, [t]); } return by; };
const pile = (left, all, section) => { const t = left[0], k = kindOf(t); return {t, key: 'pile:' + section.id + ':' + k, pile: {key: section.id + '|' + k, app: t.app, kind: t.kind, type: t.type, label: plural(t.type, t.type_label), n: left.length, more: left.length < all.length, ...where(section)}}; };
// Loose records stand on the shelf only where there is room left beside what is made; the others stay below it, in words.
const STANDS = new Set(['link', 'quote', 'place', 'contact', 'product', 'task', 'deadline', 'item', 'card']), stands = t => STANDS.has(t.type) && !t.apart && !t.bare;
/** What stands on the shelves of a section: one of each kind in turn, the most recent first, and never three of a kind side by
 *  side. What is left of a kind goes in a pile at the end; one alone, to the line below. A kind that has the section for
 *  itself fills one shelf. */
function fill(s, rows, W, gap) {
  const jobs = s.items || [], made = s.made || []; s.alone = []; if (free()) return [...jobs, ...made.map(loose)];
  const wide = t => size(t, W)[0] + gap, shelves = l => { let n = 1, x = 0; for (const i of l) { const w = wide(i.t); if (x && x + w - gap > W) { n++; x = 0; } x += w; } return n; };
  const kinds = byKind(made), turn = mixed(made, rows * Math.ceil(W / (V.size * .56 + gap)), kindOf);
  const from = turn.findIndex((t, i) => i > 1 && kindOf(turn[i - 1]) === kindOf(t) && kindOf(turn[i - 2]) === kindOf(t)), seq = from < 0 ? turn : turn.slice(0, from);
  if (from > 0) {
    let room = W - seq.reduce((n, t) => n + wide(t), 0) - mixed((s.books || []).filter(stands), 5).reduce((n, t) => n + wide(t), 0) - wide(turn[from]);
    for (let k = from; k < turn.length && room >= wide(turn[k]); k++) { seq.push(turn[k]); room -= wide(turn[k]); }
  }
  for (let n = seq.length; ; n--) {
    const l = seq.slice(0, n), on = new Map(), piles = [], alone = []; for (const t of l) on.set(kindOf(t), (on.get(kindOf(t)) || 0) + 1);
    for (const [k, all] of kinds) { const left = all.slice(on.get(k) || 0); if (left.length > 1) piles.push(pile(left, all, s)); else alone.push(...left); }
    const out = [...jobs, ...l.map(loose), ...piles]; if (!n || shelves(out) <= rows) { s.alone = alone; return out; }
  }
}
/** In the list, the last three of a long kind and the rest in one line. */
function lines(list, section) {
  if (free()) return list.map(loose);
  const kinds = byKind(list), seen = new Map(), out = [];
  for (const t of list) {
    const all = kinds.get(kindOf(t)), n = seen.get(kindOf(t)) || 0; seen.set(kindOf(t), n + 1);
    if (all.length < 9 || n < 3) out.push(loose(t)); else if (n === 3) out.push(pile(all.slice(3), all, section));
  }
  return out;
}
const AMOUNT = /([-−+]?\d[\d.\s]*(?:,\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?)\s?(€|EUR|\$|USD|£)/;
function sum(list) {
  let total = 0, coin = ''; for (const t of list) { const m = AMOUNT.exec(t.summary || ''); if (!m) return ''; if (coin && coin !== m[2]) return ''; coin = m[2]; const x = m[1].replace(/[−]/g, '-').replace(/\s/g, ''); total += Math.abs(parseFloat(/,\d{1,2}$/.test(x) ? x.replace(/\./g, '').replace(',', '.') : x.replace(/,/g, ''))) || 0; }
  return coin ? total.toLocaleString(lang() === 'es' ? 'es-ES' : 'en-GB', {maximumFractionDigits: total < 100 ? 2 : 0, minimumFractionDigits: 0}) + ' ' + (coin === 'EUR' ? '€' : coin) : '';
}
// What a machine logs goes by the name its app gives it: «2 incidencias».
const many = t => { if (t.apart !== 'log' && !t.bare) return plural(t.type, t.type_label); const n = L(t.type_label) || plural(t.type); return /s$/i.test(n) ? n : n + (lang() !== 'es' || /[aeiouáéó]$/i.test(n) ? 's' : 'es'); };
function rest(list, section) {
  const by = new Map(); for (const t of list) { const k = t.app + '|' + t.type; by.has(k) ? by.get(k).push(t) : by.set(k, [t]); }
  return [...by].map(([k, l]) => { const t = l[0], add = t.type === 'expense' ? sum(l) : '', one = l.length === 1; return {k, t, one, text: one ? t.title : `${l.length.toLocaleString('es-ES')} ${many(t).toLowerCase()}`, more: one ? add || '' : add, pile: {key: section.id + '|' + k, app: t.app, type: t.type, label: plural(t.type, t.type_label), n: l.length, ...where(section)}}; });
}
const part = l => { if (free()) return {made: l, books: []}; const made = [], books = []; for (const t of l) (record(t) || t.bare ? books : made).push(t); return {made, books}; };
const inWords = s => s.books?.length ? rest(s.books, s) : null;
const afterAll = l => l.length ? [{id: 'found', title: tr('Recogido por los agentes', 'Gathered by the agents'), n: l.length, made: l, books: [], from: l.at(-1).day, to: l[0].day, few: true}] : [];
export function sections() {
  const every = shown(), list = free() ? every : every.filter(t => !gathered(t)), found = afterAll(free() ? [] : every.filter(gathered));
  if (V.view === 'list') { const by = new Map(); for (const t of list) { if (!by.has(t.day)) by.set(t.day, []); by.get(t.day).push(t); } return [...by].map(([d, l]) => { const x = {id: 'l:' + d, title: dayName(d), n: l.length, from: d, to: d}; const {made, books} = part(l); return {...x, items: lines(made, x), books}; }).concat(found.map(x => ({...x, items: lines(x.made, x)}))); }
  const pend = underway().map(j => ({job: j, key: 'job:' + j.id, t: {type: j.to?.split('/')[0] || 'data', title: j.title, uri: 'job:' + j.id}, pid: jobProject(j)}));
  if (byProject()) {
    const out = [];
    for (const p of [...D.projects, {id: null, title: tr('Sin proyecto', 'No project')}]) {
      const l = list.filter(t => t.pid === p.id), wait = D.day ? [] : pend.filter(x => x.pid === p.id);
      if (l.length || wait.length) out.push({id: 'p:' + p.id, pid: p.id, title: p.title, n: l.length, items: wait, ...part(l), rows: free() ? 0 : p.id ? 2 : D.projects.some(x => x.n) ? 3 : 0});
    }
    return out.concat(found);
  }
  const out = buckets(list).map(b => ({...b, items: [], ...part(b.things), near: ['d:soon', 'd:today', 'd:yesterday', 'd:week'].includes(b.id)}));
  const wait = D.day || V.pile || V.matter ? [] : pend.filter(x => !V.project || x.pid === (V.project === 'none' ? null : V.project));
  if (wait.length) { if (out[0]?.id === 'd:today') out[0].items.unshift(...wait); else out.unshift({id: 'd:today', title: tr('Hoy', 'Today'), n: wait.length, items: wait, made: [], books: []}); }
  return out.concat(found);
}
// With nothing in a project yet, days say more than one endless "no project".
export const byProject = () => grouping() === 'project' && !V.project && !V.matter && !V.pile && D.projects.some(p => p.n);
const jobProject = j => { const t = D.by.get(j.from?.uri); return t ? t.pid : j.pid ?? origin.get(j.id) ?? null; };

function lay(W) {
  const items = [], S = sections(); let y = 0;
  if (V.view === 'list') {
    const lh = phone.matches ? 52 : 36;
    for (const s of S) { items.push({key: 'h:' + s.id, kind: 'dia', y, h: 36, s}); y += 38; for (const i of s.items) { items.push({...i, kind: 'lf', y, h: lh}); y += lh; } s.rest = inWords(s); if (s.rest) { items.push({key: 'r:' + s.id, kind: 'resto', y, h: 34, s, W}); y += 36; } y += 6; }
    return {items, height: y};
  }
  const gap = phone.matches ? 18 : 26, gh = phone.matches ? 42 : 34;
  for (const s of S) {
    const top = y; items.push({key: 'h:' + s.id, kind: 'gh', y, h: gh, s}); y += gh;
    const all = [[]]; let x = 0, cut = 0; s.items = fill(s, s.rows || (s.few ? phone.matches ? 2 : 1 : (phone.matches ? 3 : 2) + (s.id === 'd:today')), W, gap);
    for (let k = 0; k < s.items.length; k++) {
      const [w, h] = size(s.items[k].t, W);
      if (all.at(-1).length && x + w > W) { if (s.rows && all.length >= s.rows) { cut = s.items.length - k; break; } all.push([]); x = 0; }
      all.at(-1).push({...s.items[k], kind: 'cel', w, oh: h}); x += w + gap;
    }
    // Room left at the end of the last shelf is for the records that can be looked at: a link, a deadline, somebody.
    if (!cut && !free() && s.books?.length && (all[0].length || s.near)) {
      const on = new Set(); let tries = 0;
      const row = all.at(-1), third = t => row.length > 1 && !row.at(-1).job && kindOf(row.at(-1).t) === kindOf(t) && kindOf(row.at(-2).t) === kindOf(t);
      for (const t of mixed(s.books.filter(stands), 40)) { const [w, h] = size(t, W); if (third(t)) continue; if (x + w > W) { if (++tries > 6) break; continue; } all.at(-1).push({...loose(t), kind: 'cel', w, oh: h}); x += w + gap; on.add(t); }
      if (on.size) s.books = s.books.filter(t => !on.has(t));
    }
    if (s.alone.length) s.books = [...s.alone, ...(s.books || [])];
    s.rest = inWords(s);
    // One or two that did not fit by little: everybody moves up instead of leaving them alone on a shelf.
    if (all.length > 1 && !cut) { const two = [...all.at(-2), ...all.at(-1)], room = W - gap * (two.length - 1), f = room / two.reduce((n, i) => n + i.w, 0); if (f > .84) { all.length -= 2; all.push(two.map(i => ({...i, w: Math.floor(i.w * f), oh: Math.round(i.oh * f)}))); } }
    // A full shelf reaches the edge: what is left over is shared out, when it is little.
    all.forEach((row, n) => { if (n === all.length - 1 && !cut) return; const f = Math.min(phone.matches ? 1.34 : 1.14, (W - gap * (row.length - 1)) / row.reduce((n, i) => n + i.w, 0)); if (f > 1) for (const i of row) { i.w = Math.floor(i.w * f); i.oh = Math.round(i.oh * f); } });
    all.forEach((row, n) => {
      if (!row.length) return; const H = Math.max(...row.map(i => i.oh)); let x = 0;
      for (const i of row) { i.x = x; x += i.w + gap; i.y = y + H - i.oh; i.h = i.oh + CAP; items.push(i); }
      items.push({key: 'b:' + s.id + ':' + n, kind: 'balda', y: y + H, h: 8}); y += H + CAP + 16;
    });
    if (s.rest) { const h = phone.matches ? 46 : 32; items.push({key: 'r:' + s.id, kind: 'resto', y: y - (all[0].length ? 4 : 0), h, s, W}); y += h; }
    s.cut = cut; y += 6;
    if (s.pid !== undefined) items.push({key: 'z:' + s.id, kind: 'zona', y: top, h: y - top - 8, s});
  }
  return {items, height: y};
}

export function draw({move = false, first = null} = {}) {
  if (!grid) return first?.();
  const W = grid.clientWidth; if (!W) return first?.(); lastW = W;
  const now = [W, V.size, V.view, grouping(), V.project, V.type, V.app, V.q, V.matter, V.pile?.key, D.day].join('|'); if (now !== view) { view = now; given.clear(); }
  const swap = drawn && drawn !== V.view; drawn = V.view;
  const change = () => { first?.(); plan = lay(W); plan.items.sort((a, b) => a.y - b.y); grid.style.height = plan.height + 'px'; grid.classList.toggle('lista', V.view === 'list'); windowed(true); };
  if (!move || !live.size) return change();
  // What is still on the table goes to its new place; from shelves to list, and back, it is the picture of each thing that goes.
  if (swap) flip(() => [...live.values()].filter(n => n._kind === 'cel' || n._kind === 'lf').map(n => n.firstElementChild), change, {key: n => n.parentNode?.dataset.uri || n.parentNode?.dataset.pile || n, size: true, born: true});
  else flip(() => [...live.values()].filter(n => n._kind !== 'zona'), change, {born: true, key: n => n._job || n, was: n => heirs.get(n.dataset.uri)});
}
let drawn = '';
function windowed(all = false) {
  if (!grid || !plan) return;
  const off = box.getBoundingClientRect().top - grid.getBoundingClientRect().top, a = off - 500, b = off + box.clientHeight + 700, want = new Set(), at = document.activeElement, mine = at !== grid && grid.contains(at);
  for (const i of plan.items) { if (i.y > b) break; if (i.y + i.h < a) continue; want.add(i.key); put(i, all); }
  for (const [k, n] of live) if (!want.has(k)) { live.delete(k); n._clean?.(); forget(n); n._gone = true; n.remove(); }
  if (mine && !at.isConnected) (at.dataset.uri && live.get(keyOf(at.dataset.uri)) || grid).focus({preventScroll: true}); // who uses the keyboard stays on the table
}
const keyOf = uri => [...live.keys()].find(k => live.get(k).dataset.uri === uri);
function put(i, all) {
  let n = live.get(i.key);
  if (n && n._kind !== i.kind) { n._clean?.(); forget(n); n._gone = true; n.remove(); n = null; } // shelves and list share keys, not shapes
  if (!n) { n = make(i); live.set(i.key, n); grid.append(n); } else if (all) update(n, i);
  if (n._y !== i.y || n._x !== i.x) { n.style.transform = `translate(${i.x || 0}px,${i.y}px)`; n._y = i.y; n._x = i.x; }
}
const caption = (t, pile) => {
  if (pile) return `<b>${esc(pile.label)}</b><small>${mark(t.app)}<span>${pile.n} ${pile.more ? tr('más de', 'more from') : tr('de', 'from')} ${esc(appName(t.app_name))}</span></small>`;
  const p = D.day ? (t.now === 'gone' ? tr('ya no está', 'now gone') : t.now === 'changed' ? tr('cambió después', 'changed since') : '') : D.stale.has(t.uri) ? tr('ha cambiado el original', 'its source changed') : waitingOn(t.uri) || (fresh.has(t.uri) ? tr('nuevo', 'new') : '');
  return `<b>${esc(t.title)}</b><small>${mark(t.app)}${p ? `<span class="mz-marca">${esc(p)}</span>` : ''}<span>${esc((D.day ? t.summary : facts(t)) || L(t.type_label) || appName(t.app_name))}</span></small>`;
};
export const waitingOn = uri => { const p = D.proposals.find(x => x.uri === uri); return p?.counts?.pending ? p.counts.pending === 1 ? tr('1 cambio', '1 change') : tr(`${p.counts.pending} cambios`, `${p.counts.pending} changes`) : ''; };

function make(i) {
  let n;
  if (i.kind === 'cel') {
    if (i.job) { n = el(`<div class="mz-cel" role="option" tabindex="-1"><div class="ob" data-t="${esc(i.t.type)}"><div class="mz-pend"></div></div><div class="mz-cap"></div></div>`); }
    else {
      n = el(`<div class="mz-cel" role="option" tabindex="-1" aria-selected="false"><div class="ob" data-t="${esc(i.t.type)}"><div class="p"></div></div><div class="mz-cap"></div></div>`);
      if (i.pile) { n.dataset.pile = i.pile.key; $('.ob', n).classList.add('pila'); } else { n.dataset.uri = n.dataset.hoardThing = i.t.uri; n.draggable = !phone.matches; }
    }
  } else if (i.kind === 'lf') {
    n = el(`<div class="mz-lf" role="option" tabindex="-1" aria-selected="false"><span class="mi"><span class="ob" data-t="${esc(i.t.type)}"><span class="p"></span></span></span><b></b><span class="lt-t"></span><span class="lt-a"></span><span class="lt-p"></span><span class="lt-m"></span><span class="lt-h"></span></div>`);
    if (i.pile) { n.dataset.pile = i.pile.key; $('.ob', n).classList.add('pila'); } else { n.dataset.uri = n.dataset.hoardThing = i.t.uri; n.draggable = !phone.matches; } n.style.height = i.h + 'px';
  } else if (i.kind === 'gh') n = el('<div class="mz-gh"></div>');
  else if (i.kind === 'dia') n = el('<h2 class="mz-dia"></h2>');
  else if (i.kind === 'balda') n = el('<div class="mz-balda"></div>');
  else if (i.kind === 'resto') n = el('<div class="mz-resto"></div>');
  else n = el('<div class="mz-zona"></div>');
  n._kind = i.kind; if (i.job) n._job = i.key; else if (heirs.has(i.t?.uri) && i.kind === 'cel') $('.ob', n).classList.add('hereda'); update(n, i, true); return n;
}
// It rests on its shelf in its own proportions, also while its place was made for the ones its kind usually has.
function stand(n) {
  const i = n._i, ob = n.firstElementChild, r = i.pile || i.job ? 0 : n._r || 0, slot = i.w / i.oh; let w = i.w, h = i.oh;
  if (r && Math.abs(r / slot - 1) > (n._words ? .16 : .03)) { if (r > slot) h = Math.max(34, Math.round(w / r)); else w = Math.max(56, Math.round(h * r)); }
  if (n._high && h > n._high) h = Math.max(34, n._high);                                       // a table of two rows is that tall
  const k = w + 'x' + h + 'x' + i.oh; if (n._k === k) return; n._k = k; ob.style.height = h + 'px'; ob.style.width = w === i.w ? '' : w + 'px'; ob.style.marginTop = h === i.oh ? '' : i.oh - h + 'px';
}
function update(n, i, born) {
  if (i.kind === 'gh') {
    const h = `${i.s.pid !== undefined ? `<button type="button" data-ir="${i.s.pid ?? 'none'}">${esc(i.s.title)}</button>` : `<span>${esc(i.s.title)}</span>`}<small>${i.s.n}</small>${i.s.cut ? `<button type="button" class="ver" data-ir="${i.s.pid ?? 'none'}">${tr('Ver todo', 'See all')}</button>` : ''}`;
    if (n._h !== h) { n.innerHTML = h; n._h = h; } return;
  }
  if (i.kind === 'dia') { const h = `${esc(i.s.title)} <small>${i.s.n}</small>`; if (n._h !== h) { n.innerHTML = h; n._h = h; } return; }
  if (i.kind === 'zona') { n.style.height = i.h + 'px'; n.dataset.zona = i.s.pid ?? 'none'; return; }
  if (i.kind === 'balda') return;
  if (i.kind === 'resto') {
    const h = i.s.rest.map(r => r.k + r.text + r.more + r.t.uri).join('|'); n._rest = i.s.rest; if (n._h === h) return; n._h = h;
    n.innerHTML = i.s.rest.map((r, k) => `<button type="button" data-resto="${k}" title="${esc(appName(r.t.app_name))}">${icon(r.t.type)}<span>${esc(r.text)}</span>${r.more ? `<small>${esc(r.more)}</small>` : ''}</button>`).join(''); return;
  }
  const t = i.t;
  if (i.kind === 'lf') {
    const st = waitingOn(t.uri), h = [t.title, L(t.type_label), t.app, t.app_name, t.pid, facts(t), st, i.pile?.n].join('|');
    if (n._h !== h) {
      n._h = h; const c = n.children; c[1].textContent = i.pile ? `${i.pile.n} ${i.pile.label.toLowerCase()}` : t.title; c[2].textContent = i.pile ? '' : L(t.type_label); c[3].innerHTML = mark(t.app) + `<span class="corta">${esc(appName(t.app_name))}</span>`;
      c[4].textContent = t.pid ? D.pby.get(t.pid)?.title || '' : ''; c[5].innerHTML = st ? `<span class="mz-marca">${esc(st)}</span>` : i.pile ? '' : esc(facts(t)); c[5].title = c[5].textContent; c[6].textContent = hour(t.at / 1000);
    }
  } else {
    if (n._w !== i.w) { n.style.width = i.w + 'px'; n._w = i.w; }
    n._i = i; stand(n);
    if (i.job) {
      const j = i.job, st = j.steps?.find(s => s.state === 'running') || j.steps?.[j.done] || {}, h = [j.done, j.total, st.app].join('|');
      if (n._h !== h) { n._h = h; write($('.mz-pend', n), `<span class="h-sub">${esc(L(st.does) || '')}</span>${steps(j.done, j.total, st.progress)}`); $('.mz-cap', n).innerHTML = `<b>${esc((D.by.get(j.from?.uri)?.title) || j.title || '')}</b><small>${mark(st.app || '')}<span>${esc(appName(st.app_name || st.app))}, ${(j.done || 0) + 1} ${tr('de', 'of')} ${j.total || 1}</span></small>`; }
      return;
    }
    const h = caption(t, i.pile); if (n._h !== h) { n.lastElementChild.innerHTML = h; n._h = h; }
  }
  const rev = t.uri + '|' + (t.revision || '');
  if (n._rev !== rev || born) { n._rev = rev; n._t = t; paint(n); } else n._t = t;
  const on = !i.pile && V.sel.has(t.uri); if ((n.getAttribute('aria-selected') === 'true') !== on) n.setAttribute('aria-selected', on);
}
function paint(n) {
  const t = n._t; if (!t) return; const ob = $('.ob', n), p = $('.p', n);
  if (!G || t.past && !seen(t) && t.now !== 'same') { if (G) show(n, t, sketch(t)); if (!G || !t.revision) return; }
  // Its place is held in its own material until it arrives, and it comes in where it was held.
  if (p && !p.firstChild) { ob.classList.add('espera'); p.innerHTML = icon(t.type); }
  preview(t, data => { if (n._t?.uri === t.uri && !n._gone) show(n, t, data); }, n);
}
function sketch(t) { return {blocks: [{as: 'text', format: 'markdown', text: '# ' + t.title + '\n\n' + (t.summary || '')}], title: t.title, type: t.type}; }
// A deck that only gives its titles is drawn as a slide: its title where a slide has it, and what comes after.
export function slide(p, t, data) {
  const b = data.blocks?.[0]; if (t.type !== 'deck' || b?.as !== 'text' || p.shadowRoot) return false;
  const lines = String(b.text || '').split('\n').map(x => x.replace(/^\s*(#+|\d+[.)]|[-*])\s*/, '').trim()).filter(Boolean); if (!lines.length) lines.push(t.title);
  p.innerHTML = `<div class="lam"><b>${esc(lines[0])}</b>${lines.slice(1, 4).map(x => `<span>${esc(x)}</span>`).join('')}</div>`; return true;
}
function show(n, t, data) {
  const p = $('.p', n); if (!p) return; const ob = $('.ob', n);
  n._clean?.(); try { n._clean = slide(p, t, data) ? null : G.paint(p, data, {small: true}); } catch (e) { console.warn('preview', t.uri, e); }
  if (ob.classList.contains('espera')) { const i = p.shadowRoot?.querySelector('img'); if (i && !i.complete) { p.classList.add('llega'); const ok = () => { ob.classList.remove('espera'); p.classList.remove('llega'); }; i.addEventListener('load', ok, {once: true}); i.addEventListener('error', ok, {once: true}); } else ob.classList.remove('espera'); }
  if (n._kind === 'cel' && !n.dataset.pile) { const tb = ['table', 'facts'].includes(data.blocks?.[0]?.as) && p.shadowRoot?.querySelector('table,dl'), high = tb ? Math.ceil(tb.getBoundingClientRect().bottom - p.getBoundingClientRect().top) + 1 : 0; if (high !== (n._high || 0)) { n._high = high; n._k = ''; stand(n); } }
  const sheet = data.blocks?.[0]?.as === 'text' && p.shadowRoot?.querySelector('.hoja'), long = sheet ? sheet.textContent.trim().length : 0; n._words = Boolean(sheet);
  if (long && long < 220 && n._i) sheet.style.fontSize = `clamp(9px,${Math.min(9.6, 71 * Math.sqrt(n._i.oh / n._i.w / long)).toFixed(1)}cqw,17px)`; // a few words fill it, and all of them fit
  if (D.day) return;
  // A few words are not the shape of a deck or a contact: those keep the shape of their kind.
  const words = data.blocks?.[0]?.as === 'text' && !['text', 'document', 'recipe', 'page'].includes(t.type);
  const know = size => { if (study(t, data, size) && n._h !== undefined && n.isConnected) { const i = plan.items.find(x => live.get(x.key) === n); if (i) update(n, i); } };
  know(); const main = data.blocks?.[0], img = main?.as === 'image' && !main.width ? p.shadowRoot?.querySelector('img') : null;
  const shape = r => { if (!r || words) return; learn(t.uri, r); if (n._i && n._kind === 'cel') { n._r = clamp(r, .42, 6); stand(n); } };
  if (img) { const got = () => { if (!img.naturalWidth) return; know([img.naturalWidth, img.naturalHeight]); shape(clamp(img.naturalWidth / img.naturalHeight, .45, 3.2)); }; img.complete ? got() : img.addEventListener('load', got, {once: true}); } else shape(G.ratio(data));
}
export function select() { for (const n of live.values()) if (n.dataset.uri) { const on = V.sel.has(n.dataset.uri); if ((n.getAttribute('aria-selected') === 'true') !== on) n.setAttribute('aria-selected', on); } }
export const cellOf = uri => live.get(uri) || null;
export const done = uri => glow(live.get(uri)?.firstElementChild);
export const order = () => plan.items.filter(i => (i.kind === 'cel' || i.kind === 'lf') && !i.job && !i.pile).sort(V.view === 'list' ? (a, b) => a.y - b.y : (a, b) => (a.y + a.oh) - (b.y + b.oh) || a.x - b.x).map(i => i.t.uri);
export function reveal(uri, {focus = true} = {}) {
  const i = plan.items.find(x => x.key === uri); if (!i) return false;
  const off = grid.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop, top = off + i.y, over = phone.matches ? 110 : 96, under = phone.matches ? 90 : 150;
  if (top < box.scrollTop + over) box.scrollTop = top - over; else if (top + i.h > box.scrollTop + box.clientHeight - under) box.scrollTop = top + i.h - box.clientHeight + under;
  windowed(); if (focus) live.get(uri)?.focus({preventScroll: true}); return true;
}
// Arrow keys: along the shelf, and to the nearest thing above or below.
export function next(uri, key) {
  const l = order(); if (!l.length) return null; const k = l.indexOf(uri); if (k < 0) return l[0];
  if (key === 'ArrowRight' || key === 'ArrowLeft' || V.view === 'list') return l[clamp(k + (key === 'ArrowRight' || key === 'ArrowDown' ? 1 : -1), 0, l.length - 1)];
  if (key === 'Home') return l[0]; if (key === 'End') return l.at(-1);
  const cells = plan.items.filter(i => i.kind === 'cel' && !i.job && !i.pile), me = cells.find(i => i.key === uri), dir = key === 'ArrowDown' ? 1 : -1, base = i => i.y + i.oh, mid = i => i.x + i.w / 2;
  const rows = [...new Set(cells.map(base))].sort((a, b) => a - b), r = rows[rows.indexOf(base(me)) + dir]; if (r === undefined) return uri;
  return cells.filter(i => base(i) === r).sort((a, b) => Math.abs(mid(a) - mid(me)) - Math.abs(mid(b) - mid(me)))[0].key;
}
// A rubber band over the table picks what it touches, in the page or not.
export function within(x0, y0, x1, y1) { const g = grid.getBoundingClientRect(); x0 -= g.left; x1 -= g.left; y0 -= g.top; y1 -= g.top; return plan.items.filter(i => (i.kind === 'cel' && !i.job && !i.pile && i.x < x1 && i.x + i.w > x0 || i.kind === 'lf' && g.width > 0) && i.y < y1 && i.y + i.h > y0).map(i => i.t.uri); }
export const count = () => ({all: all().length, live: live.size});
