// The sides: the month and the calendars on the left; on the right, the work that has a date, or the thing that is chosen.
import {$, $$, api, appName, esc, icon, L, mark, notice, phone, tr} from '/ui/desk_text.js';
import {add, between, hm, initials, lasting, long, mondayOf, monthOf, monthText, near, num, plus, short} from '/ui/agenda_time.js';
import {change, done, finish, go, isOwn, isWork, item, items, load, loadWork, move, openIn, opens, pick, refused, remove, rename, reserve, S, scope, share, span, toggle} from '/ui/agenda.js';
import * as Grid from '/ui/agenda_grid.js';

let left, right, body, mini = '', full = null;
const name = i => appName(i.app_name) || i.app;
const last = i => (i.wall.end || i.wall.start).slice(0, 10);
export function mount(l, r) {
  left = l; right = r; body = $('.rueda', r);
  left.addEventListener('click', e => {
    const m = e.target.closest('[data-mes]'); if (m) { mini = m.dataset.mes; months(); return; } const d = e.target.closest('[data-mini]'); if (d) { mini = monthOf(d.dataset.mini); go(d.dataset.mini); return; }
    const s = e.target.closest('[data-share]'); if (s) share(s.dataset.share);
  });
  left.addEventListener('change', e => { if (e.target.dataset.src) toggle(e.target.dataset.src); });
  body.addEventListener('click', click); body.addEventListener('change', edit);
  body.addEventListener('pointerdown', e => { const n = e.target.closest('[data-w]'); if (!n || e.button || e.target.closest('button') || S.view === 'list') return; const i = item(n.dataset.w); if (i) Grid.take(i, e); });
  body.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('input:not([type=checkbox])')) e.target.blur(); if (e.key === 'Enter' && e.target.matches('[data-w]')) pick(e.target.dataset.w); if (e.key !== 'Escape') e.stopPropagation(); });
}

// -- left -------------------------------------------------------------------------------------------------------------
function months() {
  if (!left || phone.matches) return; const m = mini || monthOf(S.day || S.today || new Date().toLocaleDateString('sv')), from = mondayOf(m), [a, b] = span(), prev = monthOf(add(m, -1)), next = monthOf(add(m, 32));
  const h = `<div class="cl-mini"><header><b>${esc(monthText(m))}</b><button type="button" class="h-btn h-btn-0 h-btn-i" data-mes="${prev}" aria-label="${tr('Mes anterior', 'Previous month')}">${icon('left')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" data-mes="${next}" aria-label="${tr('Mes siguiente', 'Next month')}">${icon('right')}</button></header><div>${initials().map(d => `<span>${d}</span>`).join('')}${[...Array(42)].map((_, n) => { const d = add(from, n); return `<button type="button" data-mini="${d}" class="${d.slice(0, 7) === m.slice(0, 7) ? '' : 'otro'} ${d === S.today ? 'hoy' : ''} ${d >= a && d <= b && S.view !== 'month' ? 'ahi' : ''}" aria-label="${esc(short(d))}">${num(d)}</button>`; }).join('')}</div></div>`;
  let w = $('.cl-mini', left)?.parentNode; if (!w) { left.innerHTML = '<div></div><div></div>'; w = left.firstElementChild; } if (w._h !== h) { w.innerHTML = h; w._h = h; }
  const rows = S.data?.sources || [], row = s => `<label class="h-fila"><input type="checkbox" class="h-cas" data-src="${esc(s.id)}" ${S.off.has(s.id) ? '' : 'checked'}>${mark(s.kind === 'calendar' ? 'cal' : s.id)}<span class="h-crece" title="${esc(s.error ? L(s.error) : s.name)}">${esc(appName(s.name))}</span><small class="${s.error ? 'mal' : ''}">${s.error ? tr('no se lee', 'not read') : s.items || ''}</small></label>`;
  const own = rows.filter(s => s.kind !== 'calendar' && (s.items || S.off.has(s.id) || s.id === 'hub')), out = rows.filter(s => s.kind === 'calendar');
  const g = `<section class="lado-g"><h3>${tr('Tus apps', 'Your apps')}</h3>${own.map(row).join('')}</section><section class="lado-g"><h3>${tr('De fuera', 'From outside')}<button type="button" data-share="outside" aria-label="${tr('Añadir un calendario', 'Add a calendar')}" title="${tr('Añadir un calendario', 'Add a calendar')}">${icon('plus')}</button></h3>${out.map(row).join('') || `<button type="button" class="h-fila" data-share="outside"><span class="h-crece">${tr('Añadir un calendario', 'Add a calendar')}</span></button>`}</section><section class="lado-g"><button type="button" class="h-fila" data-share="feeds">${icon('deadline')}<span class="h-crece">${tr('Llevar al móvil', 'Take to the phone')}</span></button><button type="button" class="h-fila" data-share="hours">${icon('clock')}<span class="h-crece">${tr('Horas y zona', 'Hours and zone')}</span></button></section>`;
  const x = left.lastElementChild; if (x._h !== g) { x.innerHTML = g; x._h = g; }
}

// -- right --------------------------------------------------------------------------------------------------------------
export function draw({open = false} = {}) {
  if (!right) return; if (S.shown !== S.day) { mini = ''; S.shown = S.day; } months(); const i = item(S.sel), w = S.when;
  if (body.contains(document.activeElement) && document.activeElement.matches('input:not([type=checkbox]),textarea') && !open) return;
  const h = i ? thing(i) : w ? gaps(w, null) : work(); if (body._h !== h) { const keep = body.scrollTop; body.innerHTML = h; body._h = h; body.scrollTop = i?.id === body._i ? keep : 0; body._i = i?.id; }
  const up = !!i || !!w; $('.asa>div', right).innerHTML = i ? `<b>${esc(i.title)}</b><span class="t3 corta">${esc(when(i))}</span>` : w ? `<b>${esc(w.title)}</b>` : ''; right.classList.toggle('sube', phone.matches && up); right.classList.toggle('abre', up);
  if (i && isOwn(i) && full?.id !== i.id && !i.id.endsWith('·')) api('/api/agenda/event?id=' + encodeURIComponent(i.id)).then(r => { if (r.ok && S.sel === i.id) { full = {...r.event, id: i.id}; draw(); } });
}
const when = i => i.all_day ? short(i.wall.start) + (last(i) > i.wall.start ? ` ${tr('a', 'to')} ${short(last(i))}` : '') : short(i.wall.start) + (i.wall.end ? `–${last(i) > i.wall.start.slice(0, 10) ? short(i.wall.end) : hm(i.wall.end)}` : '');
const row = (a, b) => b ? `<div class="d"><span>${a}</span><span>${b}</span></div>` : '';
const DUR = [15, 30, 60, 120, 240];

function work() {
  const t = S.today, l = [...S.work].sort((a, b) => a.wall.start.localeCompare(b.wall.start)), group = [[tr('Vencido', 'Overdue'), l.filter(i => last(i) < t)], [tr('Estos siete días', 'These seven days'), l.filter(i => last(i) >= t && between(t, last(i)) < 7)], [tr('Más adelante', 'Later'), l.filter(i => last(i) >= t && between(t, last(i)) >= 7)]];
  return `${S.late.length ? `<div class="sec"><h3>${tr('No cabe antes de su fecha', 'It does not fit before its date')}</h3>${S.late.map(x => `<div class="cl-tarde"><span class="crece"><b>${esc(x.title)}</b><small>${esc(tr(`Faltan ${long(x.short)} libres hasta el ${short(x.start)}`, `${long(x.short)} missing until ${short(x.start)}`))}</small></span><button type="button" class="h-btn h-btn-s" data-find="${esc(x.id)}">${tr('Ver qué mover', 'See what to move')}</button></div>`).join('')}</div>` : ''}
  ${group.filter(g => g[1].length).map(([n, g]) => `<div class="sec"><h3>${n}</h3>${g.map(i => `<div class="cl-w" data-w="${esc(i.id)}" tabindex="0" role="button" aria-label="${esc(i.title)}">${mark(i.app)}<span class="crece"><b>${esc(i.title)}</b><small>${esc(near(i.wall.start.slice(0, 10), t))}${i.minutes ? `, ${long(i.minutes)}` : ''}</small></span><button type="button" class="h-btn h-btn-0 h-btn-s" data-find="${esc(i.id)}">${tr('¿Cuándo?', 'When?')}</button></div>`).join('')}</div>`).join('') || `<div class="mz-vacio">${tr('No hay nada con fecha límite', 'Nothing has a deadline')}</div>`}`;
}
function gaps(w, i) {
  if (w.wait) return `<div class="sec"><h3>${tr('¿Cuándo?', 'When?')}</h3><p>${tr('Buscando hueco', 'Looking for a gap')}</p></div>`;
  const chips = `<div class="linea cl-dur" role="group" aria-label="${tr('Cuánto lleva', 'How long it takes')}">${DUR.map(m => `<button type="button" class="h-btn h-btn-s" data-min="${m}" aria-pressed="${(w.full || w.minutes) === m}">${long(m)}</button>`).join('')}</div>`;
  if (w.asks || !w.minutes) return `<div class="sec"><h3>${tr('¿Cuánto lleva?', 'How long does it take?')}</h3>${chips}</div>`;
  const slot = (s, n) => `<button type="button" class="h-fila ${s.best ? 'mejor' : ''}" data-slot="${n}"><span class="h-crece">${esc(short(s.wall?.start || s.start))}–${hm(s.wall?.end || s.end)}</span><small>${esc(s.mode ? L(s.mode.name || s.mode) : s.away || '')}</small></button>`, kept = (w.placed || []).filter(p => !p.done);
  let h = kept.length ? `<div class="sec"><h3>${tr('Reservado', 'Reserved')}</h3><div class="dest">${kept.map(p => `<button type="button" class="h-fila" data-go="${esc(p.id)}" data-day="${p.start.slice(0, 10)}"><span class="h-crece">${esc(short(p.start))}–${hm(p.end)}</span></button>`).join('')}</div>${w.left === 0 ? `<div class="linea"><button type="button" class="h-btn h-btn-s" data-p="again">${tr('Buscar otro rato', 'Find another time')}</button></div>` : ''}</div>` : '';
  if (w.left === 0) return h + (i ? `<div class="sec"><h3>${tr('Cuánto lleva', 'How long it takes')}</h3>${chips}</div>` : '');
  h += `<div class="sec"><h3>${tr('¿Cuándo?', 'When?')}<small>${long(w.minutes)}${w.due ? `, ${tr('antes del ', 'before ')}${esc(short(w.due.slice(11) === '00:00' ? add(w.due.slice(0, 10), -1) : w.due))}` : ''}</small></h3>${chips}`;
  if (w.slots?.length) h += `<div class="dest">${w.slots.map(slot).join('')}</div>`;
  else if (w.pieces?.length && !w.short) h += `<p>${tr('Entero no cabe en ningún hueco. A trozos, sí.', 'It fits in no single gap, but it does in pieces.')}</p><div class="dest">${w.pieces.map(slot).join('')}</div><div class="linea"><button type="button" class="h-btn h-btn-s" data-p="pieces">${tr('Reservar los ', 'Reserve all ')}${w.pieces.length}</button></div>`;
  else { h += `<p class="mal">${w.free ? tr(`No cabe: hay ${long(w.free)} libres y faltan ${long(w.short)}.`, `It does not fit: ${long(w.free)} are free and ${long(w.short)} are missing.`) : tr('No queda ningún hueco antes de esa fecha.', 'There is no gap left before that date.')}</p>`;
    if (w.pieces?.length) h += `<div class="linea"><button type="button" class="h-btn h-btn-s" data-p="pieces">${tr('Reservar lo que hay', 'Reserve what there is')}</button></div>`;
    if (w.after) h += `<div class="dest"><button type="button" class="h-fila" data-p="after"><span class="h-crece">${tr('Después: ', 'After: ')}${esc(short(w.after.wall?.start || w.after.start))}</span></button></div>`; }
  if (w.could_move?.length) h += `<p>${tr('Se puede mover', 'This could move')}</p><div class="dest">${w.could_move.map((c, n) => `<button type="button" class="h-fila" data-cede="${n}"><span class="h-crece">${esc(c.title)}</span><small>${esc(short(c.start))} ${icon('right')} ${esc(short(c.to.start))}</small></button>`).join('')}</div>`;
  return h + '</div>';
}
const REP = [['', 'No se repite', 'It does not repeat'], ['FREQ=DAILY', 'Cada día', 'Every day'], ['FREQ=WEEKLY', 'Cada semana', 'Every week'], ['FREQ=WEEKLY;INTERVAL=2', 'Cada dos semanas', 'Every two weeks'], ['FREQ=MONTHLY', 'Cada mes', 'Every month'], ['FREQ=YEARLY', 'Cada año', 'Every year']];
const ALARM = [['', 'Sin aviso', 'No reminder'], [0, 'A la hora', 'On time'], [10, '10 min antes', '10 min before'], [30, '30 min antes', '30 min before'], [60, '1 h antes', '1 h before'], [1440, 'Un día antes', 'One day before']];
/** The date in fields, for whom prefers to write it. */
function dates(i, can) {
  const d = i.wall.start.slice(0, 10), z = (i.wall.end || i.wall.start).slice(0, 10), t = v => v ? v.slice(11, 16) : '';
  return `<div class="d"><span>${tr('Día', 'Day')}</span><span><input class="h-campo" type="date" name="day" value="${d}" aria-label="${tr('Día', 'Day')}">${i.all_day && z > d ? `<input class="h-campo" type="date" name="last" value="${z}" min="${d}" aria-label="${tr('Hasta', 'To')}">` : ''}</span></div>${can.includes('time') ? `<div class="d"><span>${tr('Hora', 'Time')}</span><span>${i.all_day ? '' : `<input class="h-campo" type="time" name="from" value="${t(i.wall.start)}" aria-label="${tr('Desde', 'From')}"><input class="h-campo" type="time" name="until" value="${t(i.wall.end)}" aria-label="${tr('Hasta', 'To')}">`}<label class="cl-td"><input type="checkbox" class="h-cas" name="whole" ${i.all_day ? 'checked' : ''}>${tr('Todo el día', 'All day')}</label></span></div>` : ''}`;
}
function dated(i, at) {
  const f = n => $(`[name=${n}]`, body)?.value || '', day = f('day'); if (!day) return draw({open: true}); const whole = $('[name=whole]', body)?.checked ?? i.all_day;
  if (whole) { const n = i.all_day ? between(i.wall.start, last(i)) : 0, end = f('last') || (n ? add(day, n) : ''); return move(i, {start: day, end: end > day ? end : '', all_day: true}, at); }
  const from = f('from') || (i.all_day ? '10:00' : i.wall.start.slice(11, 16)), was = i.wall.end && !i.all_day ? lasting(i.wall.start, i.wall.end) : 60; let end = at.name === 'until' && f('until') ? `${day}T${f('until')}` : i.wall.end || i.all_day ? plus(`${day}T${from}`, was) : '';
  if (end && end <= `${day}T${from}`) end = plus(end, 1440); return move(i, {start: `${day}T${from}`, end, all_day: false}, at);
}
/** Where a thing is usually put off to, one touch away. */
function jumps(i) {
  const t = S.today, d = i.wall.start.slice(0, 10), base = d > t ? d : t;
  return [[tr('Mañana', 'Tomorrow'), add(t, 1)], [tr('El lunes', 'Monday'), add(mondayOf(base), 7)], [tr('Una semana más', 'A week later'), add(base, 7)]].filter(([, x], n, l) => x !== d && l.findIndex(o => o[1] === x) === n);
}
function thing(i) {
  const can = i.can || [], own = isOwn(i) && full?.id === i.id ? full : null, others = i.sources.filter(s => s.id !== i.id), clash = (i.clash || []).map(item).filter(Boolean), w = S.when?.id === i.id ? S.when : null;
  const opt = (l, v) => l.map(([k, a, b]) => `<option value="${k}" ${String(k) === String(v ?? '') ? 'selected' : ''}>${tr(a, b)}</option>`).join(''), rule = (own?.rule || '').replace(/;?(BYDAY|UNTIL|COUNT|BYMONTHDAY|BYMONTH|WKST)=[^;]*/g, ''), known = REP.some(r => r[0] === rule);
  return `<div class="cuerpo">${can.includes('rename') ? `<input class="nom" name="title" value="${esc(i.title)}" aria-label="${tr('Nombre', 'Name')}" maxlength="200">` : `<div class="nom">${esc(i.title)}</div>`}
  ${can.includes('move') ? dates(i, can) : row(tr('Cuándo', 'When'), `<span class="cl-cu2">${esc(when(i))}</span>`)}${i.wall.start_there || i.wall.end_there ? row(tr('Allí', 'There'), esc([i.wall.start_there && `${hm(i.wall.start_there)} ${tr('en', 'in')} ${i.wall.start_place}`, i.wall.end_there && `${tr('llega', 'arrives')} ${hm(i.wall.end_there)} ${tr('en', 'in')} ${i.wall.end_place}`].filter(Boolean).join(', '))) : ''}
  ${can.includes('move') && phone.matches && !i.rule ? `<div class="linea cl-dur cl-pasa" role="group" aria-label="${tr('Pasar a otro día', 'Move to another day')}">${jumps(i).map(([n, d]) => `<button type="button" class="h-btn h-btn-s" data-jump="${d}">${n}</button>`).join('')}</div>` : ''}
  ${!i.all_day && i.lasts ? row(tr('Dura', 'Lasts'), long(i.lasts)) : ''}${own ? '' : row(tr('Lugar', 'Place'), esc(i.place)) + row(tr('Con', 'With'), esc(i.person))}
  ${row(tr('En', 'In'), `${mark(i.app.startsWith('cal:') ? 'cal' : i.app)}${opens(i) ? `<button type="button" class="uri" data-do="open">${esc(name(i))}</button>` : esc(name(i))}`)}${others.map(s => row(tr('Y en', 'And in'), `${mark(s.app)}<span class="corta">${esc(appName(s.app_name))}</span>${s.sure === false || i.sources[0].sure === false ? `<button type="button" class="uri" data-apart="${esc(s.id)}">${tr('Son dos', 'They are two')}</button>` : ''}`)).join('')}
  ${own ? `<label class="d"><span>${tr('Lugar', 'Place')}</span><input class="h-campo" name="place" value="${esc(own.place)}"></label><label class="d"><span>${tr('Con', 'With')}</span><input class="h-campo" name="person" value="${esc(own.person)}"></label>
  <label class="d"><span>${tr('Se repite', 'Repeats')}</span><select class="h-sel" name="rule">${known ? '' : `<option value="${esc(own.rule)}" selected>${tr('A su manera', 'Its own way')}</option>`}${opt(REP, rule)}</select></label><label class="d"><span>${tr('Avisar', 'Remind')}</span><select class="h-sel" name="alarms">${opt(ALARM, own.alarms?.[0])}</select></label>
  <label class="d cl-nota"><span>${tr('Notas', 'Notes')}</span><textarea class="h-campo" name="notes" rows="2">${esc(own.notes)}</textarea></label>` : i.detail ? `<p class="cl-det">${esc(i.detail)}</p>` : ''}
  ${i.fixed && !can.includes('move') ? `<p class="t3 cl-det">${esc(L(i.fixed))}</p>` : ''}</div>
  ${clash.length ? `<div class="sec"><h3 class="mal">${tr('Choca con', 'Clashes with')}</h3><div class="dest">${clash.map(c => `<button type="button" class="h-fila" data-go="${esc(c.id)}">${mark(c.app)}<span class="h-crece">${esc(c.title)}</span><small>${Grid.hours(c)}</small></button>`).join('')}</div></div>` : ''}
  ${w ? gaps(w, i) : ''}
  <div class="sec"><div class="linea cl-que-hacer">${can.includes('done') ? `<button type="button" class="h-btn h-btn-s" data-do="done">${i.done ? tr('Volver a abrir', 'Reopen') : tr('Hecho', 'Done')}</button>` : ''}${isWork(i) && !w ? `<button type="button" class="h-btn h-btn-s" data-find="${esc(i.id)}">${tr('¿Cuándo?', 'When?')}</button>` : ''}${opens(i) ? `<button type="button" class="h-btn h-btn-s" data-do="open">${tr('Abrir en ', 'Open in ')}${esc(name(i))}</button>` : ''}${can.includes('remove') ? `<button type="button" class="h-btn h-btn-0 h-btn-s h-btn-x" data-do="remove">${tr('Quitar', 'Remove')}</button>` : ''}</div></div>`;
}

// -- when? -------------------------------------------------------------------------------------------------------------------
export async function look(q) {
  S.when = {...q, wait: true}; if (q.id) S.sel = q.id; else S.sel = ''; Grid.mark(); draw({open: true});
  const res = await api('/api/agenda/when', q); if (S.when?.title !== q.title && S.when?.id !== q.id) return; if (!res.ok) { S.when = null; refused(res, {}); draw({open: true}); return; }
  S.when = {...res, id: q.id || '', full: q.minutes || res.minutes, q}; const s = (res.slots?.length ? res.slots : res.pieces || [])[0], [a, b] = span(), day = s && (s.wall?.start || s.start).slice(0, 10);
  if (day && (day < a || day > b) && S.view !== 'list') { S.day = day; await load(); } else { if (S.view === 'month') S.view = 'week', await load(); Grid.draw(); } draw({open: true});
}
export const find = i => look({id: i.id, near: i.start, title: i.title, minutes: i.minutes || null});

function click(e) {
  const b = e.target.closest('button'), i = item(S.sel), w = S.when, n = e.target.closest('[data-w]'); if (!b) { if (n) { pick(n.dataset.w); const d = item(n.dataset.w)?.wall.start.slice(0, 10), [a, z] = span(); if (d && (d < a || d > z)) go(d); } return; }
  const q = b.dataset;
  if (q.jump) { const far = between(i.wall.start.slice(0, 10), q.jump), to = w => w && add(w.slice(0, 10), far) + w.slice(10); move(i, {start: to(i.wall.start), end: i.all_day && last(i) === i.wall.start ? '' : to(i.wall.end || ''), all_day: i.all_day}, b); return; }
  if (q.find) { const x = item(q.find); look({id: q.find, near: x?.start, title: x?.title || S.late.find(l => l.id === q.find)?.title, minutes: x?.minutes || S.late.find(l => l.id === q.find)?.minutes || null}); } else if (q.min) { look({...w.q, id: w.id || undefined, title: w.title, minutes: +q.min, again: true}); if (w.id) api('/api/agenda/lasts', {id: w.key || w.id, minutes: +q.min}).then(() => loadWork()); }
  else if (q.slot) { const s = (w.slots?.length ? w.slots : w.pieces)[+q.slot]; put([s]); } else if (q.p === 'pieces') put(w.pieces); else if (q.p === 'after') put([w.after]); else if (q.p === 'again') look({...w.q, id: w.id, title: w.title, minutes: w.full, again: true});
  else if (q.cede) { const c = w.could_move[+q.cede]; change({id: c.id, action: 'move', start: c.to.start, end: c.to.end, all_day: false, near: c.start, clock: 'home'}, tr(`${c.title}: ahora, ${short(c.to.start)}`, `${c.title}: now ${short(c.to.start)}`)).then(r => r && look(w.q)); }
  else if (q.go) { if (q.day) { const [a, z] = span(); if (q.day < a || q.day > z) { S.day = q.day; load().then(() => pick(q.go)); return; } } pick(q.go); Grid.reveal(q.go); }
  else if (q.apart) api('/api/agenda/apart', {a: i.sources[0].id, b: q.apart}).then(r => { if (r.ok) { notice(tr('Ahora son dos', 'They are two now'), {label: tr('Deshacer', 'Undo'), run: () => api('/api/agenda/apart', {a: i.sources[0].id, b: q.apart, apart: false}).then(() => load({quiet: true}))}); load({quiet: true}); } });
  else if (q.do === 'open') openIn(i); else if (q.do === 'done') finish(i); else if (q.do === 'remove') remove(i, b);
}
/** Reserve the gaps found, which are in the hours of home. */
export function put(list) { const w = S.when, i = item(w.id) || {id: w.id || undefined, title: w.title}, s = list[0]; reserve(i, s.start, s.minutes || lasting(s.start, s.end), {clock: 'home', pieces: list.map(p => ({start: p.start, minutes: p.minutes || lasting(p.start, p.end)})), again: !!w.q?.again}); }
async function edit(e) {
  const f = e.target, i = item(S.sel); if (!i || !f.name) return; if (['day', 'last', 'from', 'until', 'whole'].includes(f.name)) { dated(i, f); return; } const v = f.type === 'checkbox' ? f.checked : f.value.trim();
  if (f.name === 'title') { if (v && v !== i.title) rename(i, v, f); else f.value = i.title; return; }
  const s = f.name === 'rule' ? 'all' : await scope(i, f); if (!s) { draw({open: true}); return; } full = null;
  change({id: i.id, action: 'edit', [f.name]: f.name === 'alarms' ? v === '' ? [] : [+v] : v, near: i.start, scope: s}, tr('Guardado', 'Saved'));
}
