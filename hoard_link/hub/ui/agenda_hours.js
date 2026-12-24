// The hours of the agenda: a week (three days on a phone) with what lasts whole days above and the rest at its hour. A thing is taken
// to another hour or day, or by its lower edge to end at another time; an empty stretch is drawn to write something down there.
import {el, text, tr} from '/ui/page_parts.js';
import {between, dateOf, lastDay, lasting, later, local, long, minutes, plus, short, wall} from '/ui/agenda_days.js';

const STEP = 15, HOUR = 44;
let top = null, ate = 0;
/** Whether something is being taken somewhere: the page is not drawn again meanwhile. */
export let busy = false;
const end = item => item.wall.end || (item.all_day ? item.wall.start : later(item.wall.start, 30));
const whole = item => item.all_day || lasting(item.wall.start, end(item)) >= 1440;
const says = item => `${item.title}, ${item.all_day ? short(item.wall.start) + (lastDay(item) > item.wall.start ? ` – ${short(lastDay(item))}` : '') : short(item.wall.start) + (item.wall.end ? `–${item.wall.end.slice(11, 16)}` : '')}${item.place ? `, ${item.place}` : ''}`;
const look = item => (item.done ? ' is-over' : '') + (item.kind === 'block' ? ' is-kept' : '') + (item.clash?.length ? ' is-clash' : '') + (item.waits ? ' is-waiting' : '');

/** Things at the same time share the width of their day. */
function pack(rows) {
  rows.sort((a, b) => a.from - b.from || b.to - a.to);
  let group = [], until = -1;
  const close = () => { const ends = []; for (const row of group) { let at = ends.findIndex(time => time <= row.from); if (at < 0) at = ends.push(0) - 1; ends[at] = Math.max(row.to, row.from + 20); row.at = at; } for (const row of group) row.of = ends.length; group = []; };
  for (const row of rows) { if (row.from >= until && group.length) close(); group.push(row); until = Math.max(until, row.to, row.from + 20); }
  close();
  return rows;
}
function thing(item, cls, show) {
  const made = el('button', cls + look(item)); made.type = 'button'; made.title = says(item); made.setAttribute('aria-label', says(item)); made.dataset.id = item.id;
  made.onclick = () => { if (Date.now() - ate > 300) show(item); };
  return made;
}

/** `data`: {days, items, today, now, holidays, zones, open: day → [[from, to]]}; `on`: {show, day, move(item, to), make({start, end, all_day}), reserve(item, start, minutes)}. */
export function hours(data, on) {
  const {days} = data, box = el('div', 'pg-hours'), head = el('div', 'pg-hours-head'), lane = el('div', 'pg-hours-lane'), roll = el('div', 'pg-hours-roll'), sheet = el('div', 'pg-hours-sheet');
  box.style.setProperty('--days', days.length); sheet.style.height = `${24 * HOUR}px`;
  head.append(el('span'));
  for (const day of days) {
    const made = el('button', 'ghost small' + (day === data.today ? ' is-today' : '')), zone = data.zones.find(one => one.from <= day && day <= one.to); made.type = 'button';
    made.append(el('small', '', dateOf(day).toLocaleDateString(local(), {weekday: 'short'})), el('b', '', String(dateOf(day).getDate())));
    const more = [text(data.holidays[day]?.name || data.holidays[day]), zone?.place && (zone.from === day || day === days[0]) ? zone.place + (zone.ahead ? ` (${zone.ahead > 0 ? '+' : '−'}${long(Math.abs(zone.ahead))})` : '') : ''].filter(Boolean).join(' · ');
    if (more) made.append(el('small', 'pg-hours-more', more));
    made.setAttribute('aria-label', short(day) + (more ? `, ${more}` : '')); made.onclick = () => on.day(day); head.append(made);
  }
  // -- what lasts whole days
  const rows = [], cells = days.map((day, n) => { const cell = el('i'); cell.dataset.lane = day; cell.style.gridColumn = String(n + 2); lane.append(cell); return cell; });
  for (const item of data.items.filter(whole).sort((a, b) => a.wall.start.localeCompare(b.wall.start) || lastDay(b).localeCompare(lastDay(a)))) {
    const a = Math.max(0, between(days[0], item.wall.start)), b = Math.min(days.length - 1, between(days[0], lastDay(item)));
    if (b < 0 || a >= days.length) continue;
    let row = rows.findIndex(last => last < a); if (row < 0) row = rows.push(-1) - 1; rows[row] = b;
    const made = thing(item, 'pg-hours-whole', on.show); made.textContent = item.title; made.style.gridColumn = `${a + 2} / ${b + 3}`; made.style.gridRow = String(row + 1); lane.append(made);
  }
  for (const cell of cells) cell.style.gridRow = `1 / ${rows.length + 2}`;
  // -- the hours
  for (let hour = 1; hour < 24; hour++) { const mark = el('span', 'pg-hours-mark', `${hour}:00`); mark.style.top = `${hour * HOUR}px`; sheet.append(mark); }
  const columns = days.map((day, n) => {
    const column = el('div', 'pg-hours-day' + (day === data.today ? ' is-today' : '')); column.dataset.day = day; column.style.gridColumn = String(n + 2);
    let at = 0; for (const [from, to] of [...data.open(day), [1440, 1440]]) { if (from > at) { const shut = el('i', 'pg-hours-shut'); shut.style.top = `${at * HOUR / 60}px`; shut.style.height = `${(from - at) * HOUR / 60}px`; column.append(shut); } at = Math.max(at, to); }
    const mine = data.items.filter(item => !whole(item) && item.wall.start.slice(0, 10) <= day && lastDay(item) >= day).map(item => ({item, from: item.wall.start.slice(0, 10) === day ? minutes(item.wall.start) : 0, to: end(item).slice(0, 10) === day ? minutes(end(item)) : 1440}));
    for (const row of pack(mine)) {
      const {item} = row, high = Math.max(19, (row.to - row.from) * HOUR / 60 - 2), made = thing(item, 'pg-hours-item' + (high < 34 ? ' is-low' : ''), on.show);
      made.append(el('b', '', item.title), el('small', '', item.wall.start.slice(11, 16) + (item.wall.end ? `–${item.wall.end.slice(11, 16)}` : '') + (item.place && high > 50 ? ` · ${item.place}` : '')));
      Object.assign(made.style, {top: `${row.from * HOUR / 60}px`, height: `${high}px`, left: `calc(${100 * row.at / row.of}% + 1px)`, width: `calc(${100 / row.of}% - 3px)`});
      if (item.can?.includes('resize') && row.to < 1440) made.append(el('i', 'pg-hours-end'));
      column.append(made);
    }
    if (data.now && data.now.slice(0, 10) === day) { const line = el('i', 'pg-hours-now'); line.style.top = `${minutes(data.now) * HOUR / 60}px`; column.append(line); }
    sheet.append(column); return column;
  });
  roll.append(sheet); box.append(head, lane, roll);
  roll.addEventListener('scroll', () => { top = roll.scrollTop; }, {passive: true});
  const first = Math.min(8 * 60, ...data.items.filter(item => !whole(item) && days.includes(item.wall.start.slice(0, 10))).map(item => minutes(item.wall.start)));
  requestAnimationFrame(() => { roll.scrollTop = top ?? Math.max(0, first * HOUR / 60 - 16); box.style.setProperty('--bar', `${roll.offsetWidth - roll.clientWidth}px`); });
  const spot = (x, y) => {
    const n = columns.findIndex(column => { const r = column.getBoundingClientRect(); return x >= r.left && x < r.right; }); if (n < 0) return null;
    const over = roll.getBoundingClientRect(), up = head.getBoundingClientRect();
    if (y >= up.top && y < over.top) return {day: days[n], whole: true};
    if (y < over.top || y > over.bottom) return null;
    return {day: days[n], at: (y - columns[n].getBoundingClientRect().top) / HOUR * 60};
  };
  pointer(box, {
    items: data.items, spot, roll, ghost: to => {
      box.querySelectorAll('.is-ghost').forEach(old => old.remove()); if (!to) return;
      const made = el('i', 'is-ghost');
      if (to.all_day) { const n = days.indexOf(to.start.slice(0, 10)); if (n < 0) return; made.style.gridColumn = `${n + 2} / ${Math.min(days.length, n + 1 + (to.end ? between(to.start, to.end) : 0)) + 2}`; made.style.gridRow = '1'; lane.append(made); return; }
      const column = columns[days.indexOf(to.start.slice(0, 10))]; if (!column) return;
      made.style.top = `${minutes(to.start) * HOUR / 60}px`; made.style.height = `${Math.max(18, Math.min(1440 - minutes(to.start), to.end ? lasting(to.start, to.end) : 30) * HOUR / 60 - 2)}px`; column.append(made);
    },
  }, on);
  return box;
}

/** The month: a thing is taken to another day and keeps its hour. */
export const month = (table, items, on) => pointer(table, {items, roll: null, spot: (x, y) => { const cell = document.elementsFromPoint(x, y).find(one => one.dataset?.cell); return cell ? {day: cell.dataset.cell, month: true} : null; },
  ghost: to => table.querySelectorAll('[data-cell]').forEach(cell => cell.classList.toggle('is-ghosted', cell.dataset.cell === to?.start.slice(0, 10)))}, on);

/** What a pointer does over the days. A finger holds a moment first: before that, it scrolls. */
function pointer(box, {items, spot, ghost, roll}, on) {
  let drag = null, label = null;
  const round = n => Math.max(0, Math.min(1440 - STEP, Math.round(n / STEP) * STEP));
  /** What letting go here would mean. */
  function target(at) {
    const {item, how, size} = drag;
    if (!at) return null;
    if (how === 'new') {
      if (at.whole !== drag.from.whole) return null;
      if (at.whole) { const [a, b] = [drag.from.day, at.day].sort(); return {start: a, end: b > a ? b : '', all_day: true}; }
      const a = round(Math.min(drag.from.at, at.at) - STEP / 2), b = Math.max(a + STEP, round(Math.max(drag.from.at, at.at))); return {start: wall(drag.from.day, a), end: wall(drag.from.day, b), all_day: false};
    }
    if (how === 'end') { if (at.whole) return null; const last = wall(at.day, round(at.at)); return {start: item.wall.start, end: lasting(item.wall.start, last) >= STEP ? last : later(item.wall.start, STEP), all_day: false}; }
    if (at.month || at.whole) {
      const day = plus(at.day, -(drag.days || 0));
      if (at.month && !item.all_day) return {start: day + item.wall.start.slice(10), end: item.wall.end ? later(day + item.wall.start.slice(10), size) : '', all_day: false};
      const n = item.all_day ? between(item.wall.start, lastDay(item)) : 0; return {start: day, end: n ? plus(day, n) : '', all_day: true};
    }
    const start = wall(at.day, round(at.at - (drag.off || 0)));
    return {start, end: item.wall.end && !item.all_day ? later(start, size) : item.all_day ? later(start, size) : '', all_day: false, keeps: item.all_day && !item.can?.includes('time')};
  }
  function track(x, y) {
    drag.x = x; drag.y = y; drag.to = target(spot(x, y)); ghost(drag.to);
    if (!label) { label = el('div', 'pg-hours-says'); document.body.append(label); }
    const {to, item} = drag, fixed = item && to && !to.keeps && !item.can?.includes('move') && drag.how === 'move';
    label.hidden = !to; if (!to) return;
    label.textContent = (to.keeps || fixed && !to.all_day ? tr('Reservar ', 'Reserve ') : '') + short(to.start) + (to.all_day ? to.end ? ` – ${short(to.end)}` : '' : to.end ? `–${to.end.slice(11, 16)} (${long(lasting(to.start, to.end))})` : '');
    label.style.transform = `translate(${Math.min(x + 14, innerWidth - label.offsetWidth - 8)}px, ${Math.min(y + 16, innerHeight - 40)}px)`;
    if (roll) { const r = roll.getBoundingClientRect(), n = y > r.bottom - 34 ? 9 : y < r.top + 22 && y > r.top ? -9 : 0; cancelAnimationFrame(drag.edge); if (n) drag.edge = requestAnimationFrame(() => { if (drag?.on) { roll.scrollTop += n; track(drag.x, drag.y); } }); }
  }
  const still = event => { if (drag?.on) event.preventDefault(); };
  function begin() { drag.on = busy = true; document.body.classList.add('pg-taking'); if (drag.item) box.querySelectorAll(`[data-id="${CSS.escape(drag.item.id)}"]`).forEach(one => one.classList.add('is-taken')); }
  function moved(event) {
    if (!drag || event.pointerId !== drag.pointer) return;
    const far = Math.hypot(event.clientX - drag.x0, event.clientY - drag.y0);
    if (!drag.on) { if (drag.touch) { if (far > 9) stop(); return; } if (far < 5) return; begin(); }
    track(event.clientX, event.clientY);
  }
  function stop() {
    if (!drag) return null; const was = drag; drag = null; busy = false; clearTimeout(was.hold); cancelAnimationFrame(was.edge); ghost(null); label?.remove(); label = null; document.body.classList.remove('pg-taking');
    box.querySelectorAll('.is-taken').forEach(one => one.classList.remove('is-taken'));
    removeEventListener('pointermove', moved); removeEventListener('pointerup', up); removeEventListener('pointercancel', stop); removeEventListener('keydown', escape, true); removeEventListener('touchmove', still);
    return was;
  }
  const escape = event => { if (event.key === 'Escape' && drag?.on) { event.preventDefault(); event.stopPropagation(); stop(); ate = Date.now(); } };
  function up(event) {
    if (!drag || event.pointerId !== drag.pointer) return; const was = stop();
    if (!was.on) { if (was.how === 'new' && was.from && !was.from.whole && !was.from.month) { const at = Math.floor(was.from.at / 30) * 30; on.make({start: wall(was.from.day, at), end: wall(was.from.day, at + 60), all_day: false}); } return; }
    ate = Date.now(); const {to, item} = was; if (!to) return;
    if (was.how === 'new') { on.make(to); return; }
    if (to.keeps || !item.can?.includes('move') && !to.all_day && spot(was.x, was.y)?.at !== undefined) { on.reserve(item, to.start, was.size); return; }
    if (to.start === item.wall.start && Boolean(to.all_day) === Boolean(item.all_day) && (was.how !== 'end' || to.end === item.wall.end)) return;
    on.move(item, {start: to.start, end: to.end, all_day: Boolean(to.all_day)});
  }
  box.addEventListener('pointerdown', event => {
    if (event.button || drag) return; const held = event.target.closest('[data-id]'), item = held && items.find(one => one.id === held.dataset.id), at = spot(event.clientX, event.clientY);
    if (held && !item || !held && (event.target.closest('button') || !at || at.month)) return;
    drag = {item, from: at, how: !item ? 'new' : event.target.closest('.pg-hours-end') ? 'end' : 'move', x0: event.clientX, y0: event.clientY, x: event.clientX, y: event.clientY, pointer: event.pointerId, touch: event.pointerType === 'touch', on: false,
      size: item ? item.all_day ? item.minutes || 60 : Math.max(STEP, lasting(item.wall.start, end(item))) : 0, off: item && at?.at !== undefined && !whole(item) ? at.at - minutes(item.wall.start) + between(item.wall.start, at.day) * 1440 : 0, days: item && at && at.at === undefined ? between(item.wall.start, at.day) : 0};
    if (drag.touch) { const mine = drag; mine.hold = setTimeout(() => { if (drag === mine) { begin(); track(mine.x0, mine.y0); navigator.vibrate?.(8); } }, 380); addEventListener('touchmove', still, {passive: false}); }
    addEventListener('pointermove', moved); addEventListener('pointerup', up); addEventListener('pointercancel', stop); addEventListener('keydown', escape, true);
  });
  box.addEventListener('contextmenu', event => { if (drag?.touch) event.preventDefault(); });
  // The same by keys: Shift and an arrow on a thing.
  box.addEventListener('keydown', event => {
    const held = event.target.closest?.('[data-id]'), item = held && items.find(one => one.id === held.dataset.id); if (!item || !event.shiftKey || !item.can?.includes('move')) return;
    const n = {ArrowLeft: -1440, ArrowRight: 1440, ...(roll && !item.all_day ? {ArrowUp: -STEP, ArrowDown: STEP} : {ArrowUp: roll ? 0 : -10080, ArrowDown: roll ? 0 : 10080})}[event.key]; if (!n) return;
    event.preventDefault(); const to = at => !at ? '' : item.all_day ? plus(at, n / 1440) : later(at, n);
    on.move(item, {start: to(item.wall.start), end: item.all_day && lastDay(item) === item.wall.start ? '' : to(item.wall.end), all_day: item.all_day});
  });
}
/** The hours a person has for each part of life, as stretches of one day. */
export function openHours(prefs, day) {
  if (!prefs?.hours) return [[0, 1440]];
  const n = dateOf(day).getDay(), name = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'][n], kind = n % 6 ? 'weekdays' : 'weekends', out = [];
  const rows = Object.values(prefs.hours).flat().filter(row => row.days === 'daily' || row.days === kind || String(row.days).includes(name)).map(row => [minutes('0000-00-00T' + row.start), minutes('0000-00-00T' + row.end)]).sort((a, b) => a[0] - b[0]);
  for (const row of rows) if (out.length && row[0] <= out.at(-1)[1]) out.at(-1)[1] = Math.max(out.at(-1)[1], row[1]); else out.push([...row]);
  return out;
}
