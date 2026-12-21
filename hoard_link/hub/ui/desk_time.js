// The time bar: one column per day with what changed. Drag it and the desk goes back to that day.
import {$, addDays, clamp, dateOf, dayName, el, esc, icon, lang, phone, today, tr} from '/ui/desk_text.js';
import {D, goTo, loadDays, on} from '/ui/desk_data.js';

let host, track, cv, N = 21, end = today(), drag = null;
const MAX = 31;
export function mount(h) {
  host = h;
  h.append(el(`<button type="button" class="pag" data-p="-1" aria-label="${tr('Días anteriores', 'Earlier days')}">${icon('left')}</button>`),
    el(`<div class="pista" role="slider" tabindex="0" aria-label="${tr('Día de la mesa', 'Day of the desk')}" aria-valuemin="1"><canvas></canvas><i class="cab"></i></div>`), el('<div class="ahora"></div>'));
  track = $('.pista', h); cv = $('canvas', h);
  h.addEventListener('click', e => { const p = e.target.closest('[data-p]'); if (p) { end = addDays(end, +p.dataset.p * Math.max(7, N - 3)); if (end > today()) end = today(); load(); } if (e.target.closest('[data-hoy]')) { end = today(); goTo(null); load(); } });
  const at = e => { const r = track.getBoundingClientRect(); return addDays(end, clamp(Math.floor((e.clientX - r.left) / r.width * N), 0, N - 1) - N + 1); };
  track.onpointerdown = e => { track.setPointerCapture(e.pointerId); track.classList.add('tira-on'); drag = at(e); draw(); };
  track.onpointermove = e => { const d = at(e); if (drag) { if (d !== drag) { drag = d; draw(); wait(d); } } else track.title = tip(d); };
  track.onpointerup = track.onpointercancel = () => { if (!drag) return; const d = drag; drag = null; track.classList.remove('tira-on'); clearTimeout(wait.t); goTo(d); draw(); };
  track.onkeydown = e => { const m = {ArrowLeft: -1, ArrowRight: 1, PageUp: -7, PageDown: 7}[e.key]; if (!m && e.key !== 'Home' && e.key !== 'End') return; e.preventDefault(); e.stopPropagation(); const d = e.key === 'End' ? today() : e.key === 'Home' ? addDays(end, 1 - N) : addDays(D.day || today(), m); if (d < addDays(end, 1 - N) || d > end) { end = d > today() ? today() : addDays(d, 3) > today() ? today() : addDays(d, 3); load(); } goTo(d); };
  new ResizeObserver(() => { const n = clamp(Math.floor(track.clientWidth / (phone.matches ? 30 : 42)), 7, MAX); if (n !== N) { N = n; load(); } else draw(); }).observe(track);
  on('day days things', draw); load();
}
const wait = d => { clearTimeout(wait.t); wait.t = setTimeout(() => goTo(d), 110); };
const load = () => loadDays(N, end).then(draw);
const row = d => D.days.find(x => x.day === d);
const tip = d => { const r = row(d); return dayName(d) + (r?.n ? `, ${r.n} ${tr(r.n === 1 ? 'cambio' : 'cambios', r.n === 1 ? 'change' : 'changes')}` : '') + (r?.copy ? `, ${tr('con copia', 'backed up')}` : ''); };
export function draw() {
  if (!cv || !track.clientWidth) return;
  const day = drag || D.day || today(), w = track.clientWidth, h = track.clientHeight, k = Math.min(2, devicePixelRatio), g = cv.getContext('2d'), cs = getComputedStyle(host), v = n => cs.getPropertyValue('--hoard-' + n).trim(), dw = w / N;
  if (cv.width !== Math.round(w * k)) { cv.width = Math.round(w * k); } if (cv.height !== Math.round(h * k)) cv.height = Math.round(h * k);
  g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, w, h); g.font = '11px "Radio Canada", "Segoe UI", sans-serif'; g.textBaseline = 'alphabetic';
  const days = Array.from({length: N}, (_, i) => addDays(end, i - N + 1)), peak = Math.max(4, ...days.flatMap(d => row(d)?.hours || [row(d)?.n || 0])), names = lang() === 'es' ? ['do', 'lu', 'ma', 'mi', 'ju', 'vi', 'sá'] : ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'];
  days.forEach((d, i) => {
    const x = i * dw, on = d <= day, r = row(d), hs = r?.hours || [], D0 = dateOf(d), first = D0.getDate() === 1 || !i;
    g.fillStyle = v('linea-suave'); g.fillRect(Math.round(x), 0, 1, h);
    const n = 12, bw = (dw - 7) / n; for (let b = 0; b < n; b++) { const q = (hs[b * 2] || 0) + (hs[b * 2 + 1] || 0), hh = q ? 2 + Math.sqrt(q / peak) * 14 : 1; g.fillStyle = v(on ? q ? b < 4 ? 'tinta-off' : 'tinta-3' : 'linea-suave' : 'linea-suave'); g.fillRect(x + 4 + b * bw, h - 20 - Math.min(18, hh), Math.max(1, bw - 1), Math.min(18, hh)); }
    if (r?.copy) { g.fillStyle = v(on ? 'tinta-off' : 'linea-suave'); g.fillRect(x + dw - 8, h - 13, 4, 4); }
    g.fillStyle = v(d === day ? D.day || drag ? 'acento-tinta' : 'tinta' : 'tinta-3');
    const t = d === today() ? tr('Hoy', 'Today') : first && dw > 38 ? D0.getDate() + ' ' + D0.toLocaleDateString(lang() === 'es' ? 'es-ES' : 'en-GB', {month: 'short'}).replace('.', '') : (dw > 40 ? names[D0.getDay()] + ' ' : '') + D0.getDate();
    if (dw > 24 || D0.getDay() === 1 || d === day) g.fillText(t, x + 4, h - 6);
  });
  const i = days.indexOf(day), c = $('.cab', host); c.hidden = i < 0; if (i >= 0) c.style.left = (i + 1) * dw - 1 + 'px';
  track.classList.toggle('antes', day < today()); track.setAttribute('aria-valuemax', N); track.setAttribute('aria-valuenow', Math.max(1, i + 1)); track.setAttribute('aria-valuetext', dayName(day));
  const a = $('.ahora', host), html = D.day || drag ? `<button type="button" class="h-btn h-btn-s" data-hoy>${tr('Volver a hoy', 'Back to today')}</button>` : `<span class="t3">${esc(tr('Hoy', 'Today'))}</span>`; if (a._h !== html) { a.innerHTML = html; a._h = html; }
  $('[data-p]', host).title = tr('Días anteriores', 'Earlier days');
}
export const follow = () => { if (D.day && (D.day > end || D.day < addDays(end, 1 - N))) { end = addDays(D.day, 3) > today() ? today() : addDays(D.day, 3); load(); } };
