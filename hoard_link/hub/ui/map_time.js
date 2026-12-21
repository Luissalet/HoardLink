// Time in the living map. Folded, the day in a strip: drag it and the house is lit as it was. Unfolded, a timetable: a line per app,
// what each was doing, and the light that went from one to another. It also answers, for any moment, what the house looked like.
// Data: /api/map/day (by the minute) and /api/map/moves (one by one, for short stretches).
import {api, esc, icon, num, tr} from '/ui/desk_text.js';
import {glue, span} from '/ui/map.js';

const DAY = 86400, NAMES = 104, ROOM = 156, WORK = new Set(['call', 'turn', 'job', 'made', 'thing', 'gpu', 'news', 'power', 'rule', 'mail', 'agent', 'stall', 'notice']);
const loc = () => tr('es-ES', 'en-GB'), hhmm = t => new Date(t * 1000).toLocaleTimeString(loc(), {hour: '2-digit', minute: '2-digit'});
const dayName = t => { const d = new Date(t * 1000), n = new Date(), k = Math.round((new Date(n.getFullYear(), n.getMonth(), n.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5); return k === 0 ? tr('Hoy', 'Today') : k === 1 ? tr('Ayer', 'Yesterday') : d.toLocaleDateString(loc(), {weekday: 'short', day: 'numeric', month: 'short'}).replace(/[.,]/g, ''); };
const cut = (c, text, w) => { let t = text; while (t.length > 1 && c.measureText(t + '…').width > w) t = t.slice(0, -1); return t.trimEnd() + '…'; };
const machine = id => id === 'machine' ? 'pc' : id;

export class Time {
  constructor(el, o) {
    const {tall, ...rest} = o; Object.assign(this, rest); this.tall_ = tall; this.el = el; this.view = {hours: 24, until: null}; this.day = null; this.fine = null; this.open_ = false; this.run = false; this.rate = 0; this.cache = new Map();
    el.innerHTML = `<div class="hb"><button class="h-btn h-btn-s" type="button" data-t="play"></button><time></time><button class="h-btn h-btn-0 h-btn-s" type="button" data-t="now" hidden>${tr('Volver a ahora', 'Back to now')}</button><span class="crece"></span>
      <div class="h-seg" role="group" aria-label="${tr('Cuánto tiempo se ve', 'How much time is shown')}">${[[1, tr('1 h', '1 h')], [24, tr('24 h', '24 h')], [168, tr('7 días', '7 days')]].map(([h, t]) => `<button type="button" data-h="${h}" aria-pressed="${h === 24}">${t}</button>`).join('')}</div><button class="h-btn h-btn-s" type="button" data-t="tall" aria-pressed="false">${tr('Horario', 'Timetable')}</button></div><canvas tabindex="0" role="slider" aria-label="${tr('Momento que se ve', 'Moment shown')}"></canvas><i class="aguja" hidden></i><div class="m-pista h-suelto" hidden></div>`;
    this.canvas = el.querySelector('canvas'); this.needle = el.querySelector('.aguja'); this.tip = el.querySelector('.m-pista'); this.label = el.querySelector('time'); this.buttons();
    el.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.h) this.range(+b.dataset.h); else ({play: () => this.run ? this.pause() : this.play(), now: () => this.live(), tall: () => this.open_ ? this.fold() : this.unfold()})[b.dataset.t]?.(); });
    const c = this.canvas; let held = false;
    c.addEventListener('pointerdown', e => { if (e.button) return; const hit = this.open_ && this.pick(e); if (hit?.name) { this.open(hit.name); return; } if (hit?.mark?.u) { this.open(hit.mark.b, hit.mark.u); return; } held = true; c.setPointerCapture(e.pointerId); this.pause(); this.go(this.when(e.offsetX)); });
    c.addEventListener('pointermove', e => { if (held) this.go(this.when(e.offsetX)); else this.hint(e); }); c.addEventListener('pointerup', () => { held = false; }); c.addEventListener('pointercancel', () => { held = false; }); c.addEventListener('pointerleave', () => { this.tip.hidden = true; });
    c.addEventListener('wheel', e => { e.preventDefault(); this.zoom(this.when(e.offsetX), Math.exp(e.deltaY * .0016)); }, {passive: false});
    c.addEventListener('keydown', e => { const step = (this.to() - this.from()) / (e.shiftKey ? 12 : 96), t = this.S.at ?? this.clock(); if (e.key === 'ArrowLeft') this.go(t - step); else if (e.key === 'ArrowRight') this.go(t + step); else if (e.key === 'Home') this.go(this.from()); else if (e.key === 'End') this.live(); else return; e.preventDefault(); this.pause(); });
  }

  // -- the stretch that is seen --------------------------------------------------------------------------------------------------------------
  to() { return this.view.until ?? this.clock(); }
  from() { return this.to() - this.view.hours * 3600; }
  left() { return this.open_ ? NAMES : 0; }
  /** Unfolded, what has just been made has room for its name after the last minute. */
  wide() { return Math.max(1, this.w - this.left() - (this.open_ && this.w > 700 ? ROOM : 0)); }
  x(t) { return this.left() + (t - this.from()) / (this.to() - this.from()) * this.wide(); }
  when(x) { return Math.min(this.clock(), this.from() + Math.max(0, x - this.left()) / this.wide() * (this.to() - this.from())); }
  range(hours) { this.view = {hours, until: null}; this.load(); }
  zoom(at, k) {
    const hours = Math.max(1 / 6, Math.min(24 * 60, this.view.hours * k)), f = (at - this.from()) / (this.to() - this.from()), until = at + (1 - f) * hours * 3600, now = this.clock();
    this.view = {hours, until: until >= now - hours * 36 ? null : until}; this.draw(); clearTimeout(this.later); this.later = setTimeout(() => this.load(), 220);
  }
  async load() {
    this.el.querySelectorAll('[data-h]').forEach(b => b.setAttribute('aria-pressed', String(this.view.until == null && Math.abs(+b.dataset.h - this.view.hours) < .01))); const turn = this.turn = (this.turn || 0) + 1, until = this.to(), since = this.from(), hours = this.view.hours;
    const d = await api(`/api/map/day?since=${Math.round(since)}&until=${Math.round(until)}&step=${Math.max(60, Math.round(hours * 3600 / 1440 / 60) * 60)}`); if (turn !== this.turn || !d.rows) return; this.day = d; this.index();
    this.day.marks.sort((a, b) => a.t - b.t); if (hours <= 3) { const m = await api(`/api/map/moves?since=${Math.round(since)}&until=${Math.round(until)}`); if (turn === this.turn) { this.fine = m.moves || null; } } else this.fine = null; this.draw(); if (this.S.at != null) this.moment(this.S.at); this.wake();
  }
  index() { const d = this.day; this.cache.clear(); this.bins = new Map(); for (const [bin, k, a, b, n, s, bad, tok] of d.rows) { if (!this.bins.has(bin)) this.bins.set(bin, []); this.bins.get(bin).push({k: d.kinds[k], a: machine(d.places[a]), b: machine(d.places[b]), n, s, bad, tok}); } this.active = new Set(d.rows.flatMap(r => [machine(d.places[r[2]]), machine(d.places[r[3]])])); this.states = {}; for (const c of d.changes) (this.states[c.app] ||= []).push(c); }
  /** What is happening now joins the day that is on screen. */
  add(moves) {
    const d = this.day; if (!d || this.view.until != null) return; for (const m of moves) { if (m.st === 'start') continue; const bin = Math.floor(m.t / d.step) * d.step; if (!this.bins.has(bin)) this.bins.set(bin, []); const rows = this.bins.get(bin), a = machine(m.a), b = machine(m.b); let r = rows.find(x => x.k === m.k && x.a === a && x.b === b); if (!r) rows.push(r = {k: m.k, a, b, n: 0, s: 0, bad: 0, tok: 0}); r.n += m.n; r.s += m.d; r.bad += m.ok ? 0 : m.n; r.tok += m.tok || 0; this.active.add(a).add(b); if (['job', 'made', 'thing', 'power', 'wait', 'stall', 'move', 'gpu'].includes(m.k)) d.marks.push(m); this.fine?.push(m); }
    this.dirty = true;
  }
  beat() { if (this.view.until == null && (this.dirty || !this.drawn || Date.now() - this.drawn > 20000)) { this.dirty = false; this.draw(); } if (this.S.at == null) this.stamp(); }

  // -- any moment of it ------------------------------------------------------------------------------------------------------------------------------
  /** What went on around a moment: while it plays, everything that went by in the last quarter of a second. */
  around(t) {
    const d = this.day; if (!d) return []; const reach = Math.max(d.step, this.rate * .28), lo = Math.floor((t - reach) / d.step) * d.step + d.step, hi = Math.floor(t / d.step) * d.step, key = `${Math.min(lo, hi)}-${hi}`; if (this.cache.has(key)) return this.cache.get(key); const sum = new Map();
    for (let bin = Math.min(lo, hi); bin <= hi; bin += d.step) for (const r of this.bins.get(bin) || []) { const id = `${r.k}|${r.a}|${r.b}`, h = sum.get(id); if (h) { h.n += r.n; h.s += r.s; h.bad += r.bad; h.tok += r.tok; } else sum.set(id, {...r}); }
    const out = [...sum.values()]; out.reach = (hi - Math.min(lo, hi)) + d.step; if (this.cache.size > 400) this.cache.clear(); this.cache.set(key, out); return out;
  }
  strength(r, reach) { const share = Math.min(1, r.s / reach), quiet = r.a === 'hub' && r.k === 'call'; return Math.min(1, .72 * Math.sqrt(share) + (quiet ? .07 : .15) * Math.log2(1 + r.n)); }
  levels(t) {
    const rows = this.around(t), out = {}, add = (id, v, r) => { const o = out[id] ||= {l: 0, n: 0, bad: 0}; o.l = Math.min(1.1, o.l + v); o.n += r.n; o.bad += r.bad; };
    for (const r of rows) { const v = this.strength(r, rows.reach); if (r.k === 'web') add(r.a, v, r); else if (r.k === 'turn') { add('faustus', Math.max(.45, v), r); add('model', Math.max(.45, v), r); if (r.a !== 'faustus') add(r.a, .22, r); } else if (r.k === 'gpu') { add(r.a, .5, r); add(r.b, .4, r); } else if (WORK.has(r.k)) add(r.b === 'you' ? r.a : r.b, ['made', 'thing', 'job'].includes(r.k) ? Math.max(.5, v) : v, r); }
    for (const id in out) { const o = out[id], red = o.bad / o.n; o.red = red > .5 ? red : 0; if (o.red) o.l = Math.min(.34, o.l); } return out;
  }
  flows(t) { return this.around(t).filter(r => r.a !== r.b).sort((a, b) => b.n - a.n).slice(0, 18).map(r => ({a: r.a, b: r.k === 'turn' ? 'faustus' : r.b, i: Math.min(.7, .16 + .085 * Math.log2(1 + r.n)) * (r.a === 'hub' ? .75 : 1), red: r.bad / r.n > .5 ? 1 : ['made', 'wait'].includes(r.k) ? 2 : 0})).concat(this.around(t).some(r => r.k === 'turn') ? [{a: 'faustus', b: 'model', i: .5, red: 0}] : []); }
  said(id, t) {
    const rows = this.around(t), reach = rows.reach || 60, mine = rows.filter(r => r.a === id || r.b === id || id === 'model' && r.k === 'turn'), mark = this.marks(t).findLast(m => (m.a === id || m.b === id) && m.x && ['job', 'made', 'thing', 'gpu'].includes(m.k)); if (!mine.length && !mark) return null;
    if (mark) return {q: mark.x, q2: hhmm(mark.t), lit: true}; const turns = mine.filter(r => r.k === 'turn'), web = mine.find(r => r.k === 'web'), calls = mine.filter(r => r.k === 'call' && r.b === id), bad = calls.filter(r => r.bad / r.n > .5), ok = calls.filter(r => r.bad / r.n <= .5), sum = l => l.reduce((s, r) => s + r.n, 0), who = l => [...new Set(l.map(r => this.called(r.a)))].slice(0, 3).join(', ');
    if (id === 'faustus' && turns.length) return {q: tr(`${num(sum(turns))} ${sum(turns) === 1 ? 'conversación' : 'conversaciones'}`, `${num(sum(turns))} conversation${sum(turns) === 1 ? '' : 's'}`), q2: turns.some(r => r.a !== 'faustus') ? tr('de ', 'for ') + who(turns) : '', lit: true};
    if (id === 'model' && turns.length) return {q: tr(`${num(sum(turns))} ${sum(turns) === 1 ? 'conversación' : 'conversaciones'}`, `${num(sum(turns))} conversation${sum(turns) === 1 ? '' : 's'}`), lit: true}; if (turns.length) return {q: tr('Pregunta a Faustus', 'Asks Faustus'), q2: this.times(sum(turns)), lit: true}; if (web) return {q: tr('Lee la web', 'Reads the web'), q2: tr(`${num(web.n)} ${web.n === 1 ? 'página' : 'páginas'} en ${span(reach)}`, `${num(web.n)} page${web.n === 1 ? '' : 's'} in ${span(reach)}`), lit: true};
    if (ok.length) return {q: tr('Contesta', 'Answers'), q2: tr('a ', '') + who(ok), more: `, ${this.times(sum(ok))}`, lit: true}; if (bad.length) return {q: tr('No contesta', 'No answer'), q2: tr('a ', 'to ') + who(bad), more: `, ${this.times(sum(bad))}`, bad: true}; return id === 'agora' ? {q: this.times(sum(mine)), lit: true} : {lit: false};
  }
  /** What had just been made at that moment, the newest first. */
  born(t, n) { const out = []; for (let i = (this.day?.marks.length || 0) - 1; i >= 0 && out.length < n; i--) { const m = this.day.marks[i]; if (m.t <= t + 1 && m.x && (['made', 'thing'].includes(m.k) || m.k === 'job' && ['done', 'failed'].includes(m.w)) && !out.some(o => o.u && o.u === m.u)) out.push(m); } return out; }
  made(id, t) { const out = []; for (let i = (this.day?.marks.length || 0) - 1; i >= 0 && out.length < 5; i--) { const m = this.day.marks[i]; if (m.b === id && m.u && m.t <= t + 1 && ['made', 'thing'].includes(m.k) && !out.some(o => o.u === m.u)) out.push({u: m.u, x: m.x, w: m.w, t: m.t}); } return out; }
  wrong(t) { return this.around(t).filter(r => r.k === 'call' && r.bad / r.n > .5).sort((a, b) => b.bad - a.bad); }
  hour(t) { return dayName(t) === dayName(this.clock()) ? hhmm(t) : `${dayName(t).toLowerCase()} ${hhmm(t)}`; }
  marks(t) { const d = this.day; if (!d) return []; const reach = Math.max(d.step, this.rate * .4); return d.marks.filter(m => m.t <= t + d.step / 2 && m.t > t - reach); }
  stateAt(id, t) { const list = this.states?.[id], now = this.S.shot.places[id], live = !now || ['running', 'starting', 'asleep'].includes(now.state) ? 'running' : 'off'; if (!list) return this.day?.open?.[id] ? (this.day.open[id] === 'on' ? 'running' : 'off') : live; let s = this.day.open[id]; for (const c of list) if (c.t <= t) s = c.state; return s === 'off' ? 'off' : 'running'; }
  use(t) { const d = this.day, out = {}; if (!d) return []; for (let b = Math.floor((t - 3600) / d.step) * d.step; b <= t; b += d.step) for (const r of this.bins.get(b) || []) if (r.k === 'turn') { const o = out[r.a] ||= {who: r.a, n: 0, tok: 0}; o.n += r.n; o.tok += r.tok; } return Object.values(out).sort((a, b) => (b.tok || b.n) - (a.tok || a.n)); }
  sentence(t) {
    const rows = this.around(t), parts = [], turns = rows.filter(r => r.k === 'turn' && r.a !== 'faustus'), cap = s => s[0].toUpperCase() + s.slice(1), names = l => [...new Set(l)].slice(0, 3).join(', '); if (turns.length) parts.push(tr(`Faustus atiende a ${names(turns.map(r => this.called(r.a)))}`, `Faustus works for ${names(turns.map(r => this.called(r.a)))}`)); else if (rows.some(r => r.k === 'turn')) parts.push(tr('Faustus trabaja', 'Faustus works'));
    const web = [...new Set(rows.filter(r => r.k === 'web').map(r => this.title(r.a)))]; if (web.length) parts.push(tr(`${names(web)} ${web.length > 1 ? 'leen' : 'lee'} la web`, `${names(web)} read${web.length > 1 ? '' : 's'} the web`)); const bad = rows.filter(r => r.k === 'call' && r.bad / r.n > .5).sort((a, b) => b.bad - a.bad)[0]; if (bad) parts.push(cap(tr(`${this.called(bad.a)} llama a ${this.title(bad.b)} y no contesta`, `${this.called(bad.a)} calls ${this.title(bad.b)} and gets no answer`)));
    const ok = rows.filter(r => r.k === 'call' && r.bad / r.n <= .5 && r.a !== 'hub').sort((a, b) => b.n - a.n)[0]; if (ok) parts.push(cap(tr(`${this.called(ok.a)} pide a ${this.title(ok.b)}`, `${this.called(ok.a)} asks ${this.title(ok.b)}`))); const m = this.marks(t).findLast(x => x.x && ['made', 'job', 'thing', 'gpu'].includes(x.k)); if (m) parts.push(`${this.title(m.b)}: ${m.x}`);
    return glue(`${dayName(t)}, ${hhmm(t)}. ${parts.length ? parts.join('. ') + '.' : tr('Todo en calma.', 'All quiet.')}`);
  }

  // -- moving through it -----------------------------------------------------------------------------------------------------------------------------
  go(t) { const now = this.clock(); t = Math.max(this.from(), Math.min(now, t)); this.S.at = t; this.moment(t); this.stamp(); }
  live() { this.pause(); this.moment(null); this.stamp(); this.wake(); }
  play() { const from = this.start(), to = this.to(); this.rate = (to - from) / 60; if (this.S.at == null || this.S.at > to - 5) this.go(from); this.run = true; this.buttons(); this.wake(); }
  /** Playing begins where the day does: the hours before the first thing that happened are skipped. */
  start() { const first = this.day?.rows[0]?.[0]; return first ? Math.max(this.from(), Math.min(first - this.day.step * 4, this.to() - 600)) : this.from(); }
  pause() { if (!this.run) return; this.run = false; this.rate = 0; this.buttons(); }
  playing() { return this.run; }
  step(dt) { const t = (this.S.at ?? this.from()) + dt * this.rate; if (t >= this.to()) { this.live(); return; } this.S.at = t; if (!this.shown || performance.now() - this.shown > 90) { this.shown = performance.now(); this.moment(t); } this.stamp(); }
  buttons() { const b = this.el.querySelector('[data-t=play]'), week = this.view.hours > 30, text = this.run ? tr('Parar', 'Stop') : week ? tr('La semana en un minuto', 'The week in a minute') : this.view.hours < 2 ? tr('La hora en un minuto', 'The hour in a minute') : tr('El día en un minuto', 'The day in a minute'); b.innerHTML = (this.run ? '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M5.500 3.500v9M10.500 3.500v9"/></svg>' : '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M5 3.500v9l7.500-4.500z"/></svg>') + `<span>${text}</span>`; }
  stamp() { const at = this.S.at, t = at ?? this.clock(), text = `${dayName(t)}, ${hhmm(t)}`; if (this.label.textContent !== text) { this.label.textContent = text; this.canvas.setAttribute('aria-valuetext', text); } this.el.querySelector('[data-t=now]').hidden = at == null; const x = this.x(t); this.needle.hidden = !this.w || x < this.left() - 1 || x > this.w + 1; this.needle.style.transform = `translateX(${Math.min(this.w - 1, x).toFixed(1)}px)`; }
  tall() { return this.open_; }
  unfold() { this.open_ = true; this.el.querySelector('[data-t=tall]').setAttribute('aria-pressed', 'true'); this.tall_(true); }
  fold() { this.open_ = false; this.el.querySelector('[data-t=tall]').setAttribute('aria-pressed', 'false'); this.tall_(false); }

  // -- drawing ----------------------------------------------------------------------------------------------------------------------------------------
  size() { const r = this.canvas.getBoundingClientRect(), k = Math.min(2, devicePixelRatio || 1); this.w = r.width; this.h = r.height; this.font = parseFloat(getComputedStyle(this.canvas).fontSize) || 11.5; this.foot = Math.round(this.font * 1.48); this.canvas.width = Math.round(r.width * k); this.canvas.height = Math.round(r.height * k); this.k = k; this.draw(); this.stamp(); }
  rows() {
    const all = this.order(), tall = this.open_, list = tall ? all : all.filter(id => this.active?.has(id) && id !== 'you'), h = this.h - this.foot, gap = tall ? 5 : 0, breaks = tall ? new Set(this.S.shot.floors.flatMap(f => f.map(w => w.apps[0])).concat('hub')) : new Set(), n = list.length || 1, rh = Math.min(tall ? 26 : 13, (h - breaks.size * gap) / n), y = {}; let at = tall ? 0 : Math.max(0, (h - rh * n) / 2); for (const id of list) { if (breaks.has(id)) at += gap; y[id] = at + rh / 2; at += rh; } return {list, y, rh, bottom: at};
  }
  ticks() { const total = this.to() - this.from(), px = this.wide(), wish = total / Math.max(3, px / 92), step = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, DAY, 2 * DAY, 7 * DAY].find(s => s >= wish) || 7 * DAY, zone = -new Date(this.from() * 1000).getTimezoneOffset() * 60, out = []; for (let t = Math.ceil((this.from() + zone) / step) * step - zone; t <= this.to(); t += step) out.push(t); return {out, days: step >= DAY}; }
  draw() {
    const c = this.canvas.getContext('2d'), day = this.day; if (!this.w || !this.S.shot) return; this.drawn = Date.now(); const light = document.documentElement.dataset.theme === 'light', ink = light ? '40,38,32' : '236,228,210', red = light ? '172,48,32' : '224,112,95', css = getComputedStyle(this.el), quiet = css.getPropertyValue('--hoard-tinta-3') || '#acaba7'; c.setTransform(this.k, 0, 0, this.k, 0, 0); c.clearRect(0, 0, this.w, this.h);
    const L0 = this.left(), foot = this.h - this.foot, R = this.rows(), font = this.font; c.fillStyle = light ? 'rgba(255,255,255,.38)' : 'rgba(25,25,24,.72)'; c.beginPath(); c.roundRect(L0, 0, this.w - L0, foot, 2); c.fill(); c.font = `400 ${font}px "Radio Canada",sans-serif`; c.textBaseline = 'alphabetic';
    const {out, days} = this.ticks(); for (const t of out) { const x = this.x(t); if (x < L0 + 2) continue; c.fillStyle = `rgba(${ink},.07)`; c.fillRect(Math.round(x), 0, 1, foot); c.fillStyle = quiet; const s = days || new Date(t * 1000).getHours() + new Date(t * 1000).getMinutes() === 0 ? dayName(t) : hhmm(t), w = c.measureText(s).width; c.fillText(s, Math.max(L0, Math.min(this.w - w, x - w / 2)), this.h - 3); }
    if (!day) return; const near = this.x(this.from() + day.step) - this.x(this.from()), w = Math.max(1, near - (near > 4 ? 1 : 0)); if (this.open_) { this.names(c, R, quiet, light); c.save(); c.beginPath(); c.rect(L0, 0, this.w - L0, foot); c.clip(); this.threads(c, R, ink, red, near); c.restore(); return; }
    const most = R.rh * .92; for (const [bin, rows] of this.bins) { const x = this.x(bin); if (x < -w || x > this.w) continue; const by = {}; for (const r of rows) for (const id of r.k === 'web' ? [r.a] : r.k === 'turn' ? ['faustus', 'model', r.a] : [r.b === 'you' ? r.a : r.b]) { if (R.y[id] == null) continue; const o = by[id] ||= {v: 0, n: 0, bad: 0}; o.v = Math.min(1, o.v + this.strength(r, day.step)); o.n += r.n; o.bad += r.bad; } for (const id in by) { const o = by[id], bad = o.bad / o.n > .5, h = Math.max(1.5, most * (.34 + .66 * o.v)); c.fillStyle = `rgba(${bad ? red : ink},${(bad ? .30 + .4 * o.v : .30 + .62 * o.v).toFixed(2)})`; c.fillRect(x, R.y[id] - h / 2, w, h); } }
    for (const m of day.marks) { if (!['made', 'thing', 'job'].includes(m.k) || R.y[m.b] == null) continue; const x = this.x(m.t); c.fillStyle = light ? '#1c1d1c' : '#fff'; c.fillRect(x - 1, R.y[m.b] - Math.min(4, most / 2), 2, Math.min(8, most)); }
  }
  names(c, R, quiet, light) { const lit = this.S.shot.places; c.textAlign = 'right'; for (const id of R.list) { const on = this.S.lum[id] > .2; c.font = `${on ? 600 : 400} ${Math.min(13, Math.max(10.5, R.rh * .78))}px "Radio Canada",sans-serif`; c.fillStyle = on ? (light ? '#111' : '#fff') : lit[id]?.state === 'down' ? (light ? '#6b6c69' : '#8b8a86') : quiet; c.fillText(this.title(id), NAMES - 10, R.y[id] + 4); } c.textAlign = 'left'; }
  threads(c, R, ink, red, near) {
    for (const id of R.list) { c.fillStyle = `rgba(${ink},.045)`; c.fillRect(NAMES, Math.round(R.y[id]), this.w, 1); }
    const line = (x0, y0, x1, y1, a, bad, wide = 1) => { for (const [w, k] of [[wide * 3.4, .16], [wide, 1]]) { c.strokeStyle = `rgba(${bad ? red : ink},${(a * k).toFixed(3)})`; c.lineWidth = w; c.beginPath(); c.moveTo(x0, y0); c.lineTo(x1, y1); c.stroke(); } }, thick = Math.min(5, R.rh * .34); c.lineCap = 'butt';
    if (this.fine) for (const m of this.fine) {
      const a = R.y[machine(m.a)], b = R.y[m.k === 'turn' ? 'faustus' : machine(m.b)], x1 = this.x(m.t), x0 = Math.min(this.x(m.t - m.d), x1 - .8); if (x1 < NAMES || a == null || b == null) continue; const bad = !m.ok, soft = m.a === 'hub' && m.k === 'call' ? .5 : 1, v = (bad ? .45 : .62) * soft;
      if (m.k === 'web') { line(x0, a, Math.max(x1, x0 + 1.5), a, .5, bad, thick * .6); line(x0, b, Math.max(x1, x0 + 1.5), b, .5, bad, thick * .6); continue; }
      if (m.k === 'turn') { const y = R.y.model; if (a !== b) { line(x0, a, x0, b, v, bad); line(x1, b, x1, a, v, bad); } line(x0, b, x1, b, .85, bad, thick * .7); if (y != null) line(x0, y, x1, y, .85, bad, thick * .7); } else if (a !== b) { line(x0, a, x0, b, v, bad); line(x0, b, x1, b, v, bad, thick * .55); if (!bad && x1 - x0 > 2.5) line(x1, b, x1, a, v * .55, bad); } else line(x0, b, Math.max(x1, x0 + 2), b, .8, bad, thick);
    } else for (const [bin, rows] of this.bins) { const x = this.x(bin); if (x < NAMES - near || x > this.w) continue; rows.forEach((r, i) => { const a = R.y[r.a], b = R.y[r.k === 'turn' ? 'faustus' : r.b]; if (a == null || b == null) return; const bad = r.bad / r.n > .5, v = this.strength(r, this.day.step), at = x + (i + .5) / rows.length * Math.max(1, near), dim = r.a === 'hub' && r.k === 'call'; if (r.k === 'web') line(at, a - thick, at, a + thick, .3 + .5 * v, bad); else if (a !== b) line(at, a, at, b, (dim ? .05 : .15) + v * (dim ? .12 : .5), bad); const len = Math.max(1.2, near * Math.min(1, r.s / this.day.step)); line(x, b, x + len, b, .3 + .6 * v, bad, thick * (.4 + .6 * v)); if (r.k === 'turn' && R.y.model != null) line(x, R.y.model, x + len, R.y.model, .3 + .6 * v, bad, thick * (.4 + .6 * v)); }); }
    this.spots = []; let last = {}; const light = document.documentElement.dataset.theme === 'light'; c.font = `500 ${Math.min(12.5, Math.max(11, R.rh * .74))}px "Radio Canada",sans-serif`;
    for (const m of [...this.day.marks].reverse()) { const y = R.y[m.b]; if (y == null || !['made', 'thing', 'job', 'gpu'].includes(m.k) || m.k === 'gpu' && m.w !== 'granted' || m.k === 'job' && !['done', 'failed', 'started'].includes(m.w)) continue; const x = this.x(m.t); if (x < NAMES || x > this.w) continue; const col = m.ok ? (light ? '#1c1d1c' : '#fff') : `rgb(${red})`; if (m.k === 'made' && m.a !== m.b && R.y[m.a] != null) { c.strokeStyle = col; c.lineWidth = 1.6; c.beginPath(); c.moveTo(x - 9, R.y[m.a]); c.lineTo(x, y); c.stroke(); } c.fillStyle = col; c.beginPath(); c.arc(x, y, 2.6, 0, 7); c.fill(); const text = m.x || '', w = c.measureText(text).width + 12, x0 = x + 7; this.spots.push({x, y, mark: m, w}); if (!text || x0 + 40 > this.w || (last[m.b] ?? 1e9) < x0 + Math.min(w, this.w - x0) + 6) continue; last[m.b] = x; c.fillStyle = light ? 'rgba(255,255,255,.86)' : 'rgba(42,42,41,.90)'; c.beginPath(); const fit = Math.min(w, this.w - x0); c.roundRect(x0, y - 8.5, fit, 17, 3); c.fill(); c.fillStyle = light ? '#1c1d1c' : '#ecebe8'; c.fillText(fit < w ? cut(c, text, fit - 12) : text, x0 + 6, y + 4); }
  }
  pick(e) { const R = this.rows(), y = e.offsetY; let id = null, best = R.rh / 2 + 2; for (const k of R.list) { const d = Math.abs(R.y[k] - y); if (d < best) { best = d; id = k; } } if (e.offsetX < this.left()) return {name: id}; const spot = (this.spots || []).find(s => Math.abs(s.y - y) < 9 && e.offsetX > s.x - 6 && e.offsetX < s.x + 8 + (this.open_ ? s.w : 0)); return {row: id, mark: this.open_ ? spot?.mark : null}; }
  hint(e) {
    const hit = this.pick(e), t = this.when(e.offsetX); this.canvas.style.cursor = hit.name || hit.mark?.u ? 'pointer' : 'ew-resize'; if (hit.name || !this.day) { this.tip.hidden = true; return; } const rate = this.rate; this.rate = 0; const d = hit.mark ? {q: hit.mark.x, q2: ''} : hit.row ? this.said(hit.row, t) : null; this.rate = rate;
    this.tip.innerHTML = `<b>${esc(dayName(t))}, ${hhmm(hit.mark?.t || t)}</b>${hit.row ? esc(this.title(hit.row)) + (d?.q ? `<br>${esc(d.q)}${d.q2 ? `${/^(a|de|to|for) /.test(d.q2) ? ' ' : ', '}${esc(glue(d.q2))}` : ''}${esc(d.more || '')}` : '') : ''}`; this.tip.hidden = false; const w = this.tip.offsetWidth; this.tip.style.left = Math.max(0, Math.min(this.w - w, e.offsetX + 14)) + 'px'; this.tip.style.top = (this.open_ ? Math.min(this.h - 30, e.offsetY + 40) : 0) + 'px'; if (!this.open_) this.tip.style.top = `${-this.tip.offsetHeight + 24}px`;
  }
}
