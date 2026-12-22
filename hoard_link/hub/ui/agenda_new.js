// Writing something new: a phrase, what was understood of it, and where it will be kept.
import {$, $$, api, appName, clamp, closeMenu, el, esc, icon, L, notice, phone, tr} from '/ui/desk_text.js';
import {add, hm, lasting, long, short, wall, mins} from '/ui/agenda_time.js';
import {done, go, S, span, zoneOf} from '/ui/agenda.js';
import * as Grid from '/ui/agenda_grid.js';
import {look} from '/ui/agenda_panel.js';

let box = null;
export function closeNew() { if (!box) return; const b = box; box = null; b.ghost?.remove(); b.node.remove(); removeEventListener('pointerdown', b.off, true); b.back?.isConnected && b.back.focus?.(); }

export function compose({at, slot = null, text = '', ghost = null} = {}) {
  closeNew(); closeMenu();
  const node = el(`<form class="cl-nueva h h-suelto" role="dialog" aria-label="${tr('Nueva cita o plazo', 'New appointment or deadline')}"><input class="h-campo" name="t" autocomplete="off" maxlength="300" placeholder="${slot ? tr('Qué es', 'What it is') : tr('Dentista el jueves a las 5', 'Dentist on Thursday at 5')}" value="${esc(text)}" aria-label="${tr('Qué y cuándo', 'What and when')}"><div class="cl-leo"></div><div class="h-pie"><button type="button" class="h-btn" data-n="gap">${tr('Buscar hueco', 'Find a gap')}</button><button class="h-btn h-btn-1" data-n="ok">${tr('Crear', 'Create')}</button></div></form>`);
  document.body.append(node); const input = $('input', node), out = $('.cl-leo', node);
  const st = box = {node, ghost, back: document.activeElement, slot, read: null, where: '', start: null, off: e => { if (!node.contains(e.target) && !e.target.closest('.mz-menu')) closeNew(); }};
  place(node, at); input.focus(); setTimeout(() => addEventListener('pointerdown', st.off, true));
  let t = 0, turn = 0;
  const read = async () => { const mine = ++turn, r = input.value.trim() ? await api('/api/agenda/parse', {text: input.value}) : {ok: true, title: '', places: st.read?.places || []}; if (mine !== turn || box !== st) return; if (r.ok) { st.read = r; paint(); } };
  input.oninput = () => { st.start = null; clearTimeout(t); t = setTimeout(read, 140); };
  node.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); closeNew(); Grid.draw(); } e.stopPropagation(); });
  node.onsubmit = async e => { e.preventDefault(); clearTimeout(t); if (!st.read || st.read.text !== input.value) await read(); create(); };
  out.addEventListener('click', e => { const g = e.target.closest('[data-guess]'); if (g) { st.start = g.dataset.guess; paint(); } });
  out.addEventListener('change', e => { if (e.target.name === 'where') st.where = e.target.value; });
  $('[data-n=gap]', node).onclick = async () => {
    clearTimeout(t); if (!st.read || st.read.text !== input.value) await read(); const r = st.read || {}; if (!r.title) { input.focus(); return; } closeNew(); look({title: r.title, minutes: r.minutes, due: r.start || null});
  };
  /** What it would be now: what the phrase says, over the stretch drawn with the pointer. */
  const now = () => {
    const r = st.read || {}, own = r.start ? {start: r.start, end: r.end, all_day: r.all_day} : slot ? {start: slot.start, end: slot.end || null, all_day: !!slot.all_day} : null; if (!own) return null;
    if (st.start) { const len = r.end ? lasting(r.start, r.end) : 0; return {start: st.start, end: len ? wall(st.start.slice(0, 10), mins(st.start) + len) : null, all_day: false}; }
    if (slot && !slot.all_day && r.start && r.all_day) return {start: r.start.slice(0, 10) + slot.start.slice(10), end: slot.end ? wall(r.start.slice(0, 10), mins(slot.start) + lasting(slot.start, slot.end)) : null, all_day: false};
    return own;
  };
  function paint() {
    const r = st.read || {}, w = now(), rows = [], other = st.start ? r.start : r.guess, z = w && !w.all_day && (r.clock || r.tz || !r.start && S.clock !== 'home') ? zoneOf(w.start.slice(0, 10)) || (r.clock ? {place: r.clock.split('/').pop().replace(/_/g, ' ')} : null) : null;
    if (w) rows.push([r.due ? tr('Antes de', 'Before') : tr('Cuándo', 'When'), `<b>${esc(short(w.start))}${w.end && w.end !== w.start ? (w.all_day ? ` ${tr('a', 'to')} ${esc(short(w.end))}` : '–' + hm(w.end)) : ''}</b>${z ? `<span class="t3">${esc(z.place)}</span>` : ''}${other ? `<button type="button" class="uri" data-guess="${other}">${tr('o a las ', 'or at ')}${hm(other)}</button>` : ''}`]);
    else if (r.title) rows.push([tr('Cuándo', 'When'), `<span class="t3">${tr('Falta el día', 'The day is missing')}</span>`]);
    if (r.minutes && !(w?.end)) rows.push([tr('Dura', 'Lasts'), long(r.minutes)]); if (r.repeats) rows.push([tr('Se repite', 'Repeats'), esc(L(r.repeats))]);
    if (r.place) rows.push([tr('Lugar', 'Place'), esc(r.place)]); if (r.person) rows.push([tr('Con', 'With'), esc(r.person)]);
    if (r.clash?.length) rows.push([tr('Choca con', 'Clashes with'), `<span class="mal">${r.clash.slice(0, 2).map(c => `${esc(c.title)}, ${hm(c.start)}`).join('; ')}</span>`]);
    if (r.places?.length > 1) rows.push([tr('Se guarda en', 'Kept in'), `<select class="h-sel" name="where" aria-label="${tr('Se guarda en', 'Kept in')}">${r.places.map(p => `<option value="${esc(p.id)}" ${(st.where || r.where) === p.id ? 'selected' : ''}>${esc(L(p.label))}</option>`).join('')}</select>`]);
    out.innerHTML = (r.title && r.title !== input.value.trim() ? `<div class="cl-que">${esc(r.title)}</div>` : '') + rows.map(([a, b]) => `<div class="d"><span>${a}</span><span>${b}</span></div>`).join('');
    $('[data-n=ok]', node).setAttribute('aria-disabled', String(!r.title || !w)); $('[data-n=gap]', node).hidden = !(r.title && (r.due || !w || w.all_day && r.minutes)); if (!st.moved) place(node, at);
  }
  async function create() {
    const r = st.read || {}, w = now(); if (!r.title || !w) { input.focus(); return; } if (st.busy) return; st.busy = true;
    const same = !st.start && r.start === w.start;
    const res = await api('/api/agenda/add', {text: input.value, ...(same ? {} : {start: w.start, end: w.end, all_day: w.all_day}), ...(st.where ? {where: st.where} : {}), clock: slot ? S.clock : 'auto'});
    st.busy = false; if (!res.ok) { notice(L(res.error) || tr('No se ha podido crear', 'It could not be created'), null, {bad: true}); return; }
    closeNew(); S.fresh = res.id; S.sel = phone.matches ? '' : res.id; const day = w.start.slice(0, 10), [a, b] = span(); if (day < a || day > b) S.day = day;
    done(`${L(res.label)}: ${r.title}, ${short(w.start)}`, res.undo); setTimeout(() => { Grid.reveal(res.id); S.fresh = ''; }, 700);
  }
  if (text) read(); else api('/api/agenda/parse', {text: 'x'}).then(r => { if (box === st && !st.read && r.ok) { st.read = {title: '', places: r.places, where: 'calendar'}; paint(); } }); paint();
}
function place(node, at) {
  if (phone.matches) { node.classList.add('abajo'); return; } const w = node.offsetWidth, h = node.offsetHeight; let x = 0, y = 0;
  if (at instanceof Element) { const r = at.getBoundingClientRect(); if (at.classList.contains('cl-fant')) { x = r.right + 8; if (x + w > innerWidth - 8) x = r.left - w - 8; y = r.top - 8; } else { x = r.right - w; y = r.bottom + 7; } } else if (at) { x = at.x + 12; y = at.y - 12; if (x + w > innerWidth - 8) x = at.x - w - 12; }
  node.style.left = clamp(x, 8, innerWidth - w - 8) + 'px'; node.style.top = clamp(y, 48, innerHeight - h - 34) + 'px';
}
