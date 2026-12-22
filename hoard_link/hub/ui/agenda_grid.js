// The days drawn: hours, whole days, month and list, and what the pointer does on them.
import {$, $$, appName, clamp, el, esc, icon, L, menu, phone, reduced, tint, tr} from '/ui/desk_text.js';
import {add, between, clock, dow, hm, lasting, long, mins, monthOf, near, num, plus, short, wall, weekend} from '/ui/agenda_time.js';
import {finish, go, isWork, item, items, move, nowWall, openIn, opens, pick, remove, reserve, S, span, step, toggle, zoneOf, zoom} from '/ui/agenda.js';
import {compose} from '/ui/agenda_new.js';
import {find, put} from '/ui/agenda_panel.js';

const GUT = () => phone.matches ? 40 : 52, STEP = 15;
let host, days = [], drag = null, top = null, viewed = '';
export const busy = () => !!drag?.on || !!$('.cl-nueva');
export function mount(h) { host = h; h.addEventListener('pointerdown', down); h.addEventListener('dblclick', twice); h.addEventListener('contextmenu', context); h.addEventListener('click', click); h.addEventListener('keydown', key); h.addEventListener('wheel', wheel, {passive: false}); h.addEventListener('focusin', e => { const v = e.target.closest?.('[data-id]'); if (v && v.matches(':focus-visible') && v.dataset.id !== S.sel) pick(v.dataset.id, {open: false}); }); swipe(); new ResizeObserver(() => { if (S.data && S.view === 'month' && !drag) month(); }).observe(h); }

// -- one thing --------------------------------------------------------------------------------------------------
const end = i => i.wall.end || (i.all_day ? i.wall.start : plus(i.wall.start, 30));
/** In the strip of whole days: what has no hour, what lasts a day, and what goes on by itself for hours. */
const strip = i => i.all_day || lasting(i.wall.start, end(i)) >= 1440 || i.busy === false && lasting(i.wall.start, end(i)) >= 240;
const lastDay = i => { const e = end(i); return !i.all_day && e.slice(11) === '00:00' && e > i.wall.start ? add(e.slice(0, 10), -1) : e.slice(0, 10); };
const past = i => (i.all_day ? lastDay(i) < S.today : end(i) < nowWall()) || i.done;
const cls = i => [past(i) && 'ya', i.done && 'hecho', i.waits && 'espera', i.busy === false && 'libre', i.clash && 'choca', i.kind === 'block' && 'bloque', S.sel === i.id && 'on', S.fresh === i.id && 'nueva', i.priority === 'high' && isWork(i) && !past(i) && 'urge'].filter(Boolean).join(' ');
const attrs = i => `data-id="${esc(i.id)}" ${i.uri ? `data-hoard-thing="${esc(i.uri)}" data-hoard-title="${esc(i.title)}"` : ''} data-hoard-drag="off" role="button" tabindex="0" aria-pressed="${S.sel === i.id}" style="--tono:${tint(i.app.startsWith('cal:') ? 'cal' : i.app)};`;
const there = i => i.wall.end_there ? ` (${hm(i.wall.end_there)} ${tr('en', 'in')} ${i.wall.end_place})` : i.wall.start_there ? ` (${hm(i.wall.start_there)} ${tr('en', 'in')} ${i.wall.start_place})` : '';
export const hours = i => i.all_day ? '' : hm(i.wall.start) + (i.wall.end ? `–${hm(i.wall.end)}${i.wall.end.slice(11) !== '00:00' && i.wall.end.slice(0, 10) > i.wall.start.slice(0, 10) ? ` +${between(i.wall.start.slice(0, 10), i.wall.end.slice(0, 10))}` : ''}` : '');
const says = i => `${i.title}, ${i.all_day ? near(i.wall.start, S.today) + (lastDay(i) > i.wall.start ? ` ${tr('a', 'to')} ${near(lastDay(i), S.today)}` : '') : `${short(i.wall.start)}${i.wall.end ? '–' + hm(i.wall.end) : ''}`}${there(i)}${i.place ? ', ' + i.place : ''}`;

// -- hours --------------------------------------------------------------------------------------------------------
/** Things at the same time share the width; each one takes what is free at its right. */
function pack(segs) {
  segs.sort((a, b) => a.a - b.a || (a.i.busy === false) - (b.i.busy === false) || b.b - a.b); let group = [], until = -1;
  const close = () => { const cols = [], wide = []; for (const s of group) { let c = cols.findIndex(t => t <= s.a); if (c < 0) c = cols.push(0) - 1; cols[c] = Math.max(s.b, s.a + 22); s.c = c; } for (const s of group) if (s.i.busy !== false) wide[s.c] = 1; const w = cols.map((_, c) => wide[c] ? 1 : .55), sum = w.reduce((a, b) => a + b, 0); for (const s of group) { s.n = cols.length; s.w = 1; while (s.c + s.w < s.n && !group.some(o => o.c === s.c + s.w && o.a < s.b && o.b > s.a)) s.w++; s.x = w.slice(0, s.c).reduce((a, b) => a + b, 0) / sum * 100; s.l = w.slice(s.c, s.c + s.w).reduce((a, b) => a + b, 0) / sum * 100; } group = []; };
  for (const s of segs) { if (s.a >= until && group.length) close(); group.push(s); until = Math.max(group.length === 1 ? 0 : until, s.b, s.a + 22); } close();
  return segs;
}
function block(i, s) {
  const h = Math.max(17, (s.b - s.a) * S.hh / 60 - 1.5), one = h < 31, can = i.can || [];
  return `<div class="cl-ev ${cls(i)} ${one ? 'fina' : ''} ${s.pre ? 'pre' : ''} ${s.post ? 'post' : ''}" ${attrs(i)}top:${s.a * S.hh / 60}px;height:${h}px;left:calc(${s.x}% + 1px);width:calc(${s.l}% - 3px)" title="${esc(says(i))}" aria-label="${esc(says(i))}"><div><b style="-webkit-line-clamp:${Math.max(1, Math.min(4, Math.floor((h - 20 - (i.place && h > 48 ? 15 : 0)) / 16)))}">${esc(i.title)}</b>${one ? `<span>${hm(i.wall.start)}</span>` : `<span>${hours(i)}${esc(there(i))}</span>${i.place && h > 48 ? `<span>${esc(i.place)}</span>` : ''}`}</div>${can.includes('resize') && !s.post ? '<i class="cl-fin"></i>' : ''}</div>`;
}
function bars(from, to, list, max) {
  const rows = [], out = [];
  for (const i of [...list].sort((a, b) => a.wall.start.slice(0, 10).localeCompare(b.wall.start.slice(0, 10)) || between(b.wall.start.slice(0, 10), lastDay(b)) - between(a.wall.start.slice(0, 10), lastDay(a)) || (b.all_day ? 1 : 0) - (a.all_day ? 1 : 0) || a.wall.start.localeCompare(b.wall.start))) {
    const a = Math.max(0, between(from, i.wall.start.slice(0, 10))), b = Math.min(between(from, to), between(from, lastDay(i))); if (b < 0 || a > between(from, to)) continue;
    let r = rows.findIndex(t => t < a); if (r < 0) r = rows.push(-1) - 1; rows[r] = b; out.push({i, a, b, r, pre: i.wall.start.slice(0, 10) < from, post: lastDay(i) > to});
  }
  const more = {}; for (const o of out) if (o.r >= max) for (let d = o.a; d <= o.b; d++) more[d] = (more[d] || 0) + 1;
  return {shown: out.filter(o => o.r < max), more, rows: Math.min(rows.length, max)};
}
const bar = o => `<div class="cl-ba ${cls(o.i)} ${o.pre ? 'pre' : ''} ${o.post ? 'post' : ''}" ${attrs(o.i)}grid-column:${o.a + 1}/${o.b + 2};grid-row:${o.r + 1}" title="${esc(says(o.i))}" aria-label="${esc(says(o.i))}">${o.i.all_day ? '' : `<span>${S.view === 'month' ? hm(o.i.wall.start) : hours(o.i)}</span>`}<b>${esc(o.i.title)}</b></div>`;
function dayHead(day) {
  const z = zoneOf(day), first = z && (z.from === day || day === days[0]), h = S.data.holidays?.[day];
  return `<button type="button" class="cl-d ${day === S.today ? 'hoy' : ''} ${weekend(day) || h ? 'fiesta' : ''}" data-day="${day}" aria-label="${esc(short(day))}"><span>${dow(day)}</span><b>${num(day)}</b><small class="corta">${esc(first ? `${z.place || ''}${z.ahead ? `, ${z.ahead > 0 ? '+' : '−'}${long(Math.abs(z.ahead))}` : ''}` : h || '')}</small></button>`;
}
function slots() { const w = S.when; return !w ? [] : (w.slots?.length ? w.slots : w.pieces || []).map((s, n) => ({...s, n, at: s.wall?.start || s.start, to: s.wall?.end || s.end})); }
function openHours(day) {
  if (!S.prefs) return []; const rows = Object.values(S.prefs.hours).flat(), k = weekend(day) ? 'weekends' : 'weekdays', names = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'], d = names[new Date(day + 'T00:00Z').getUTCDay()];
  const l = rows.filter(r => r.days === 'daily' || r.days === k || String(r.days).includes(d)).map(r => [mins('0'.repeat(11) + r.start), mins('0'.repeat(11) + r.end)]).sort((a, b) => a[0] - b[0]), out = [];
  for (const [a, b] of l) if (out.length && a <= out[out.length - 1][1]) out[out.length - 1][1] = Math.max(b, out[out.length - 1][1]); else out.push([a, b]); return out;
}
function week() {
  const [from, to] = span(), all = items(), lane = all.filter(strip), timed = all.filter(i => !strip(i)); days = [...Array(between(from, to) + 1)].map((_, n) => add(from, n));
  const many = S.open === from ? 40 : phone.matches ? 3 : 5, b = bars(from, to, lane, many), now = nowWall(), over = Object.keys(b.more).length;
  const ghosts = slots(), key = `${S.view}${from}`, keepTop = $('.cl-ru', host)?.scrollTop;
  host.innerHTML = `<div class="cl-sem" style="--n:${days.length};--hh:${S.hh}px;--gut:${GUT()}px"><div class="cl-cab"><span></span>${days.map(dayHead).join('')}</div>
  <div class="cl-ent"><span class="cl-gu">${over || S.open === from ? `<button type="button" class="h-btn h-btn-0 h-btn-i" data-g="lane" aria-label="${S.open === from ? tr('Recoger', 'Fold') : tr('Ver todo', 'Show all')}">${icon(S.open === from ? 'left' : 'down')}</button>` : ''}</span><div class="cl-ba-s" style="--r:${Math.max(1, b.rows)}">${days.map((d, n) => `<i class="cl-c ${d === S.today ? 'hoy' : ''}" data-lane="${d}" style="grid-column:${n + 1}"></i>`).join('')}${b.shown.map(bar).join('')}${Object.entries(b.more).map(([d, n]) => `<button type="button" class="cl-mas-d" data-more="${days[d]}" style="grid-column:${+d + 1};grid-row:${b.rows + 1}">+${n}</button>`).join('')}</div></div>
  <div class="cl-ru" tabindex="-1"><div class="cl-ho" style="height:${24 * S.hh}px"><div class="cl-gu">${[...Array(23)].map((_, h) => `<span style="top:${(h + 1) * S.hh}px">${h + 1}:00</span>`).join('')}</div>
  ${days.map(d => {
    const segs = timed.filter(i => i.wall.start.slice(0, 10) <= d && lastDay(i) >= d).map(i => ({i, a: i.wall.start.slice(0, 10) === d ? mins(i.wall.start) : 0, b: end(i).slice(0, 10) === d ? mins(end(i)) : 1440, pre: i.wall.start.slice(0, 10) < d, post: end(i).slice(0, 10) > d && end(i).slice(11) !== '00:00' || end(i).slice(0, 10) > add(d, 1)})).filter(s => s.b > s.a || s.a === s.b);
    const o = openHours(d); let t = 0; const shut = S.prefs ? [...o.map(([a, z]) => { const r = [t, a]; t = z; return r; }), [t, 1440]].filter(([a, z]) => z > a) : [];
    return `<div class="cl-c ${d === S.today ? 'hoy' : ''}" data-col="${d}">${shut.map(([a, z]) => `<i class="cl-shut" style="top:${a * S.hh / 60}px;height:${(z - a) * S.hh / 60}px"></i>`).join('')}${(S.data.modes || []).filter(m => m.start.slice(0, 10) === d).map(m => `<i class="cl-modo" style="top:${mins(m.start) * S.hh / 60}px;height:${lasting(m.start, m.end) * S.hh / 60}px" title="${esc(L(m.name))}"></i>`).join('')}${pack(segs).map(s => block(s.i, s)).join('')}${ghosts.filter(g => g.at.slice(0, 10) === d).map(g => `<button type="button" class="cl-hueco ${g.best ? 'mejor' : ''}" data-slot="${g.n}" style="top:${mins(g.at) * S.hh / 60}px;height:${Math.max(18, g.minutes * S.hh / 60 - 1.5)}px"><b>${hm(g.at)}</b> ${long(g.minutes)}</button>`).join('')}</div>`;
  }).join('')}${now && days.includes(now.slice(0, 10)) ? '<div class="cl-ahora"></div>' : ''}</div></div></div>`;
  const ru = $('.cl-ru', host); $('.cl-sem', host).style.setProperty('--barra-v', ru.offsetWidth - ru.clientWidth + 'px'); tick();
  if (viewed !== key || keepTop === undefined) { const first = Math.min(...timed.filter(i => days.includes(i.wall.start.slice(0, 10))).map(i => mins(i.wall.start)), 24 * 60), n = days.includes((now || '').slice(0, 10)) ? mins(now) - 90 : 24 * 60; ru.scrollTop = (viewed.replace(/\d.*/, '') === S.view && top !== null ? top : Math.max(0, Math.min(8 * 60, first, n) - 20) * S.hh / 60); } else ru.scrollTop = keepTop;
  viewed = key; ru.addEventListener('scroll', () => { top = ru.scrollTop; }, {passive: true});
}
export function tick() {
  const n = $('.cl-ahora', host), now = nowWall(); if (!n || !now) return; const k = days.indexOf(now.slice(0, 10)); n.hidden = k < 0;
  n.style.cssText = `top:${mins(now) * S.hh / 60}px;--k:${k}`;
}

// -- month ------------------------------------------------------------------------------------------------------------
function month() {
  const [from] = span(), m = monthOf(S.day).slice(0, 7), weeks = add(from, 35).slice(0, 7) === m ? 6 : 5, to = add(from, weeks * 7 - 1); days = [...Array(weeks * 7)].map((_, n) => add(from, n));
  const all = items(), hh = (host.clientHeight - parseFloat(getComputedStyle(host).paddingTop) - parseFloat(getComputedStyle(host).paddingBottom) - 26) / weeks, row = phone.matches ? 17 : 20, fit = Math.max(1, Math.floor((hh - 26) / row));
  host.innerHTML = `<div class="cl-mes" style="--w:${weeks};--row:${row}px"><div class="cl-cab">${days.slice(0, 7).map(d => `<span>${dow(d)}</span>`).join('')}</div>${[...Array(weeks)].map((_, w) => {
    const a = days[w * 7], z = days[w * 7 + 6], mine = all.filter(i => i.wall.start.slice(0, 10) <= z && lastDay(i) >= a); let b = bars(a, z, mine, fit); if (Object.keys(b.more).length) b = bars(a, z, mine, fit - 1);
    return `<div class="cl-se">${days.slice(w * 7, w * 7 + 7).map((d, n) => { const zn = zoneOf(d), h = S.data.holidays?.[d]; return `<div class="cl-cd ${d === S.today ? 'hoy' : ''} ${d.slice(0, 7) === m ? '' : 'otro'} ${weekend(d) || h ? 'fiesta' : ''}" data-cell="${d}" style="grid-column:${n + 1}"><button type="button" data-day="${d}" aria-label="${esc(short(d))}">${num(d)}</button><small class="corta">${esc(zn && (zn.from === d || n === 0) ? zn.place : h || '')}</small></div>`; }).join('')}<div class="cl-ba-s">${b.shown.map(bar).join('')}${Object.entries(b.more).map(([d, n]) => `<button type="button" class="cl-mas-d" data-more="${days[w * 7 + +d]}" style="grid-column:${+d + 1};grid-row:${fit}">+${n}</button>`).join('')}</div></div>`;
  }).join('')}</div>`;
}

// -- list ---------------------------------------------------------------------------------------------------------------
function list() {
  const [from, to] = span(), all = items(); days = [...Array(between(from, to) + 1)].map((_, n) => add(from, n)); const was = viewed === 'list' + from ? $('.cl-li', host)?.scrollTop : 0;
  const rows = days.map(d => {
    const mine = all.filter(i => i.wall.start.slice(0, 10) === d || d === from && i.wall.start.slice(0, 10) < d && lastDay(i) >= d).sort((a, b) => (b.all_day - a.all_day) || a.wall.start.localeCompare(b.wall.start)), z = zoneOf(d), h = S.data.holidays?.[d]; if (!mine.length && d !== S.today) return '';
    return `<section data-cell="${d}"><h3 class="${d === S.today ? 'hoy' : ''}"><button type="button" data-day="${d}">${esc(near(d, S.today))}</button><small>${esc([h, z && (z.from === d || d === from) ? `${z.place}${z.ahead ? `, ${z.ahead > 0 ? '+' : '−'}${long(Math.abs(z.ahead))}` : ''}` : ''].filter(Boolean).join(', '))}</small></h3>${mine.map(i => `<div class="cl-lf ${cls(i)}" ${attrs(i)}" aria-label="${esc(says(i))}"><time>${i.all_day ? lastDay(i) > d ? tr('hasta ', 'to ') + esc(short(lastDay(i)).replace(/^\S+ /, '')) : '' : hours(i).replace(/–(.*)$/, '<i>–$1</i>')}</time><b>${esc(i.title)}</b><span class="cl-lp">${esc([i.waits && tr('Sin enviar', 'Not sent'), i.place, there(i).replace(/^ \(|\)$/g, '') || i.detail].filter(Boolean).join(', '))}</span><span class="cl-la">${esc(appName(i.app_name))}</span></div>`).join('') || `<p>${tr('Nada', 'Nothing')}</p>`}</section>`;
  }).join('');
  const html = `<div class="cl-li">${rows || `<div class="mz-vacio"><b>${tr('Nada en estas semanas', 'Nothing in these weeks')}</b></div>`}${S.data.until && to >= S.data.until ? `<p class="t3 cl-sigue">${tr('Guardado hasta el ', 'Kept until ')}${esc(short(S.data.until))}</p>` : `<button type="button" class="h-btn cl-sigue" data-g="on">${tr('Ver más adelante', 'See further on')}</button>`}</div>`;
  if (html === host._list && $('.cl-li', host) && !$('.lleva', host)) return;             // the same days read again: a finger on its way down keeps its line
  host.innerHTML = host._list = html; if (was) $('.cl-li', host).scrollTop = was; viewed = 'list' + from;
}

export function draw() {
  if (!S.data || drag?.on) return;
  if (S.data.error) { host.innerHTML = `<div class="mz-vacio"><b>${esc(S.data.error)}</b></div>`; return; }
  const f = document.activeElement?.closest?.('[data-id]')?.dataset.id;
  if (S.view === 'month') { viewed = 'month'; month(); } else if (S.view === 'list') list(); else week();
  if (f) $(`[data-id="${CSS.escape(f)}"]`, host)?.focus({preventScroll: true});
}
export function mark() { $$('[data-id]', host).forEach(n => { const on = n.dataset.id === S.sel; n.classList.toggle('on', on); n.setAttribute('aria-pressed', String(on)); }); if (!S.when) $$('.cl-hueco', host).forEach(n => n.remove()); }
export const at = id => $(`[data-id="${CSS.escape(id)}"]`, host) || {x: innerWidth / 2, y: innerHeight / 3};
/** Bring an hour into view, and let the eye find what has just been written. */
export function reveal(id) { const n = $(`[data-id="${CSS.escape(id)}"]`, host); if (!n) return; n.scrollIntoView({block: 'nearest', behavior: reduced.matches ? 'auto' : 'smooth'}); if (!reduced.matches) n.animate([{backgroundColor: 'var(--hoard-acento-velo)'}, {}], {duration: 500}); }

// -- the pointer -------------------------------------------------------------------------------------------------------------
function spot(x, y, off = 0) {
  const all = document.elementsFromPoint(x, y), hit = s => all.map(n => n.closest?.(s)).find(Boolean);
  const mini = hit('[data-mini]'); if (mini) return {zone: 'day', day: mini.dataset.mini, node: mini};
  const cell = hit('[data-cell]'); if (cell) return {zone: 'day', day: cell.dataset.cell, node: cell};
  const lane = $('.cl-ent', host), ru = $('.cl-ru', host); if (!ru) return null; const r = ru.getBoundingClientRect(), g = $('.cl-ho', host).getBoundingClientRect(), k = Math.floor((x - g.left - GUT()) / ((g.width - GUT()) / days.length)); if (k < 0 || k >= days.length) return null;
  if (lane && y >= $('.cl-cab', host).getBoundingClientRect().top && y < r.top) return {zone: 'lane', day: days[k], k};
  if (y < r.top || y > r.bottom) return null; const m = clamp(Math.round(((y - g.top) / S.hh * 60 - off) / STEP) * STEP, 0, 1440 - STEP); return {zone: 'time', day: days[k], k, m, raw: (y - g.top) / S.hh * 60};
}
/** Something from the side is taken to the hours: a piece of work to keep time for. */
export const take = (i, e) => begin(e, {what: 'work', i, len: i.minutes || 60, off: 0});
function down(e) {
  if (e.button || e.target.closest('button,.cl-nueva')) return; const n = e.target.closest('[data-id]');
  if (n) { const i = item(n.dataset.id); if (!i) return; const s = spot(e.clientX, e.clientY), foot = e.target.closest('.cl-fin'); begin(e, foot ? {what: 'end', i} : {what: 'move', i, off: s?.zone === 'time' && !strip(i) ? (days[s.k] > i.wall.start.slice(0, 10) ? between(i.wall.start.slice(0, 10), days[s.k]) * 1440 : 0) + s.raw - mins(i.wall.start) : 0, days0: s && s.zone !== 'time' ? between(i.wall.start.slice(0, 10), s.day) : 0, len: i.all_day ? i.minutes || 60 : Math.max(15, lasting(i.wall.start, end(i) || i.wall.start) || 30)}); } else if (e.target.closest('[data-col],[data-lane]')) begin(e, {what: 'new', from: spot(e.clientX, e.clientY)});
}
function begin(e, d) {
  const touch = e.pointerType === 'touch'; drag = {...d, x: e.clientX, y: e.clientY, id: e.pointerId, touch, on: false}; const mine = drag;
  if (touch) { drag.hold = setTimeout(() => { if (drag === mine) { start(); track(mine.x, mine.y); navigator.vibrate?.(8); } }, 380); addEventListener('touchmove', still, {passive: false}); }
  addEventListener('pointermove', moved); addEventListener('pointerup', up); addEventListener('pointercancel', stop); addEventListener('keydown', esc_, true);
}
const still = e => { if (drag?.on) e.preventDefault(); };
function start() { drag.on = true; document.body.classList.add('cl-lleva'); if (drag.i) $$(`[data-id="${CSS.escape(drag.i.id)}"]`, host).forEach(n => n.classList.add('lleva')); }
function moved(e) {
  if (!drag || e.pointerId !== drag.id) return; const far = Math.hypot(e.clientX - drag.x, e.clientY - drag.y);
  if (!drag.on) { if (drag.touch) { if (far > 9) stop(); return; } if (far < 4) return; start(); }
  drag.shift = e.altKey; track(e.clientX, e.clientY);
}
let edge = 0;
function track(x, y) {
  drag.px = x; drag.py = y; const ru = $('.cl-ru', host);
  if (ru) { const r = ru.getBoundingClientRect(), v = y > r.bottom - 34 && y < r.bottom + 40 ? 9 : y < r.top + 26 && y > r.top - 2 ? -9 : 0; cancelAnimationFrame(edge); if (v) edge = requestAnimationFrame(() => { if (drag?.on) { ru.scrollTop += v; track(drag.px, drag.py); } }); }
  const nav = document.elementFromPoint(x, y)?.closest?.('[data-a=prev],[data-a=next]'); if (nav !== drag.nav) { clearTimeout(drag.turn); drag.nav = nav; if (nav) drag.turn = setTimeout(() => turn(nav), 550); }
  drag.to = target(spot(x, y, drag.what === 'move' ? drag.off : 0)); ghost();
}
function turn(nav) { if (!drag?.on || drag.nav !== nav) return; const d = drag; drag = null; step(nav.dataset.a === 'next' ? 1 : -1); draw(); drag = d; drag.turn = setTimeout(() => turn(nav), 900); }
/** What letting go here would mean. */
function target(s) {
  if (!s) return null; const {i, what, len} = drag, can = i?.can || [];
  if (what === 'new') { if (s.zone === 'time' && drag.from?.zone === 'time') { const a = Math.min(drag.from.m, s.m), b = Math.max(drag.from.m, s.m) + STEP; return {day: drag.from.day, a, b, start: wall(drag.from.day, a), end: wall(drag.from.day, b)}; } if (s.zone === 'lane') { const [a, b] = [drag.from.day, s.day].sort(); return {lane: true, day: a, to: b, start: a, end: b, all_day: true}; } return null; }
  if (what === 'end') { if (s.zone !== 'time') return null; const a = mins(i.wall.start), d = between(i.wall.start.slice(0, 10), s.day), b = Math.max(a + STEP, d * 1440 + s.m + STEP); return d < 0 ? null : {day: i.wall.start.slice(0, 10), a, b, start: i.wall.start, end: wall(i.wall.start.slice(0, 10), b)}; }
  if (s.zone === 'time') { if (what === 'work' || i.all_day && !can.includes('time')) return {block: true, day: s.day, a: s.m, b: s.m + len, start: wall(s.day, s.m), minutes: len}; return {day: s.day, a: s.m, b: s.m + len, start: wall(s.day, s.m), end: i.wall.end || i.all_day ? wall(s.day, s.m + len) : ''}; }
  const day = add(s.day, -(drag.days0 || 0)); if (what === 'work' && s.zone === 'lane') return {lane: true, day, to: day, start: day, all_day: true, end: ''};
  if (i.all_day || s.zone === 'lane' && can.includes('time')) { const n = i.all_day ? between(i.wall.start, lastDay(i)) : 0; return {lane: s.zone === 'lane', cell: s.zone === 'day', day, to: add(day, n), start: day, end: n ? add(day, n) : '', all_day: true}; }
  const m = mins(i.wall.start); return {cell: true, day, to: day, start: wall(day, m), end: i.wall.end ? wall(day, m + len) : ''};
}
let label = null;
function ghost() {
  $$('.cl-fant,.cl-va', document).forEach(n => { n.classList.remove('cl-va'); if (n.classList.contains('cl-fant')) n.remove(); }); const t = drag.to, i = drag.i;
  label ||= document.body.appendChild(el('<div class="cl-dice h h-suelto"></div>')); const no = i && drag.what !== 'work' && !t?.block && !(i.can || []).includes(drag.what === 'end' ? 'resize' : 'move');
  label.hidden = !t; if (!t) return;
  label.textContent = (t.block ? tr('Reservar ', 'Reserve ') : '') + (t.all_day ? short(t.start) + (t.end && t.end !== t.start ? ` ${tr('a', 'to')} ${short(t.end)}` : '') : `${short(t.start)}${t.end ? '–' + hm(t.end) : ''}`) + (drag.what === 'new' || drag.what === 'end' ? t.all_day ? '' : `, ${long(t.b - t.a)}` : '') + (no ? `. ${L(i.fixed) || tr('No se puede mover desde aquí', 'It cannot be moved from here')}` : ''); label.classList.toggle('no', !!no);
  label.style.transform = `translate(${clamp(drag.px + 14, 8, innerWidth - label.offsetWidth - 8)}px,${clamp(drag.py + 16, 8, innerHeight - 40)}px)`;
  if (t.cell) { $$(`[data-cell="${t.day}"],[data-mini="${t.day}"]`).forEach(n => n.classList.add('cl-va')); return; }
  if (t.lane) { const c = $('.cl-ba-s', host), a = Math.max(0, between(days[0], t.day)), b = Math.min(days.length - 1, between(days[0], t.to)); if (c && b >= a) c.append(el(`<div class="cl-ba cl-fant" style="grid-column:${a + 1}/${b + 2};grid-row:1"><b>${esc(i?.title || '')}</b></div>`)); return; }
  for (let d = t.day, a = t.a, b = t.b; b > 0; d = add(d, 1), a -= 1440, b -= 1440) { const c = $(`[data-col="${d}"]`, host); if (c) c.append(el(`<div class="cl-ev cl-fant ${no ? 'no' : ''}" style="top:${Math.max(0, a) * S.hh / 60}px;height:${Math.max(17, (Math.min(1440, b) - Math.max(0, a)) * S.hh / 60 - 1.5)}px;left:1px;width:calc(100% - 3px)"><b>${esc(i?.title || '')}</b><span>${clock((t.a) % 1440)}–${clock(t.b % 1440)}</span></div>`)); }
}
function off() { clearTimeout(drag?.hold); clearTimeout(drag?.turn); cancelAnimationFrame(edge); removeEventListener('pointermove', moved); removeEventListener('pointerup', up); removeEventListener('pointercancel', stop); removeEventListener('keydown', esc_, true); removeEventListener('touchmove', still); document.body.classList.remove('cl-lleva'); $$('.lleva', host).forEach(n => n.classList.remove('lleva')); $$('.cl-va').forEach(n => n.classList.remove('cl-va')); label?.remove(); label = null; const d = drag; drag = null; return d; }
function stop() { if (!drag) return; const was = drag.on; off(); $$('.cl-fant', host).forEach(n => n.remove()); if (was) draw(); }
const esc_ = e => { if (e.key === 'Escape' && drag?.on) { e.preventDefault(); e.stopPropagation(); stop(); } };
let ate = 0;
function up(e) {
  if (!drag || e.pointerId !== drag.id) return; const d = off(), at = {x: e.clientX, y: e.clientY}; if (!d.on) return; ate = Date.now(); const t = d.to;
  if (d.what === 'new' && t) { const g = $('.cl-fant', host); compose({at: g || at, slot: t, ghost: g}); return; }
  $$('.cl-fant', host).forEach(n => n.remove()); draw(); if (!t) return; const i = d.i;
  if (t.block || d.what === 'work' && !t.all_day) { reserve(i, t.start, t.minutes || d.len); return; }
  if (t.start === i.wall.start && (t.end || '') === (i.all_day && t.end === '' ? '' : i.wall.end || '') && !!t.all_day === i.all_day || t.all_day && i.all_day && t.start === i.wall.start) return;
  pick(i.id, {open: false}); move(i, {start: t.start, end: t.end, all_day: !!t.all_day}, at);
}
function click(e) {
  if (Date.now() - ate < 250) return; const g = e.target.closest('[data-g]')?.dataset.g;
  // on a phone a day of the month is small: touching it anywhere opens it
  const c = phone.matches && S.view === 'month' && spot(e.clientX, e.clientY); if (c?.day) { go(c.day, 'list'); return; }
  if (g === 'lane') { S.open = S.open === days[0] ? '' : days[0]; draw(); return; } if (g === 'on') { S.list += 28; go(''); return; }
  const s = e.target.closest('[data-slot]'); if (s) { const w = S.when; put(w.slots?.length ? [w.slots[+s.dataset.slot]] : w.pieces); return; }
  const m = e.target.closest('[data-more]'); if (m) { const d = m.dataset.more; menu(m, [{head: near(d, S.today)}, ...items().filter(i => i.wall.start.slice(0, 10) <= d && lastDay(i) >= d).map(i => ({label: i.title, mark: i.app, detail: hours(i).split('–')[0], run: () => pick(i.id)})), '-', {label: tr('Ver el día', 'See the day'), icon: 'right', run: () => go(d, 'day')}], {width: 280}); return; }
  const n = e.target.closest('[data-id]'); if (n) { pick(n.dataset.id); return; }
  const d = e.target.closest('[data-day]'); if (d) { go(d.dataset.day, phone.matches && S.view === 'month' ? 'list' : 'day'); return; }
  if (S.sel) pick('');
}
function twice(e) {
  const n = e.target.closest('[data-id]'); if (n) { const i = item(n.dataset.id); if (i && opens(i)) openIn(i); return; } if (e.target.closest('button')) return;
  const s = spot(e.clientX, e.clientY); if (s) compose({at: {x: e.clientX, y: e.clientY}, slot: s.zone === 'time' ? {start: wall(s.day, Math.floor(s.raw / 30) * 30), end: wall(s.day, Math.floor(s.raw / 30) * 30 + 60)} : {start: s.day, all_day: true}});
}
function context(e) {
  const n = e.target.closest('[data-id]'); if (!n) return; e.preventDefault(); e.stopPropagation(); const i = item(n.dataset.id); if (!i) return; pick(i.id, {open: false}); const can = i.can || [];
  menu({x: e.clientX, y: e.clientY}, [opens(i) && {label: tr('Abrir en ', 'Open in ') + appName(i.app_name), icon: 'open', run: () => openIn(i)}, can.includes('done') && {label: i.done ? tr('Volver a abrir', 'Reopen') : tr('Hecho', 'Done'), icon: 'check', detail: 'X', run: () => finish(i)}, isWork(i) && {label: tr('Buscar cuándo', 'Find when'), icon: 'clock', run: () => find(i)}, {label: tr('No ver ', 'Hide ') + appName(i.app_name), icon: 'hide', run: () => toggle(i.app)}, can.includes('remove') && '-', can.includes('remove') && {label: tr('Quitar', 'Remove'), icon: 'x', danger: true, run: () => remove(i, {x: e.clientX, y: e.clientY})}]);
}
function key(e) {
  const n = e.target.closest?.('[data-id]'); if (!n) return; const i = item(n.dataset.id); if (e.shiftKey && i?.can?.includes('move') && /^Arrow/.test(e.key)) {
    e.preventDefault(); e.stopPropagation(); const d = {ArrowLeft: -1440, ArrowRight: 1440, ArrowUp: -STEP, ArrowDown: STEP}[e.key]; if (i.all_day) { if (Math.abs(d) === 1440) move(i, {start: add(i.wall.start, d / 1440), end: i.wall.end > i.wall.start ? add(i.wall.end, d / 1440) : '', all_day: true}, n); } else move(i, {start: plus(i.wall.start, d), end: i.wall.end ? plus(i.wall.end, d) : '', all_day: false}, n); return; }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); const l = $$('[data-id]', host), k = l.indexOf(n) + (e.key === 'ArrowDown' ? 1 : -1); l[k]?.focus(); l[k] && pick(l[k].dataset.id, {open: false}); }
}
function wheel(e) { if (!e.ctrlKey || !$('.cl-ru', host)) return; e.preventDefault(); const ru = $('.cl-ru', host), y = e.clientY - ru.getBoundingClientRect().top, m = (ru.scrollTop + y) / S.hh; zoom(S.hh * (e.deltaY < 0 ? 1.12 : .89)); draw(); $('.cl-ru', host).scrollTop = m * S.hh - y; }
function swipe() {
  let a = null; host.addEventListener('touchstart', e => { a = e.touches.length === 1 ? {x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now()} : null; }, {passive: true});
  host.addEventListener('touchend', e => { if (!a || drag?.on || S.view === 'list') return; const b = e.changedTouches[0], dx = b.clientX - a.x; if (Math.abs(dx) > 60 && Math.abs(b.clientY - a.y) < 45 && Date.now() - a.t < 600) step(dx < 0 ? 1 : -1); a = null; }, {passive: true});
}
