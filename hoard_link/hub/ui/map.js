// The living map: the family as a house seen from the street at night. Each app has a window that never moves; the light is on where
// something is being done, and runs along the walls when an app asks another. Data: /api/map (live_map.py). Layout: map_house.js.
// Glass and light: map_light.js. Time: map_time.js. What an open window holds: map_inside.js. All that can be read is HTML, so it
// reads the same without WebGL, and aloud.
import {api, esc, icon, L, num, tr} from '/ui/desk_text.js';
import {layout, length, next, stretch, way} from '/ui/map_house.js';
import {inside} from '/ui/map_inside.js';
import {Light} from '/ui/map_light.js';
import {Time} from '/ui/map_time.js';
import '/ui/stream.js';

export const span = s => { s = Math.max(0, Math.round(s || 0)); return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min` : s < 86400 ? `${Math.floor(s / 3600)} h ${String(Math.floor(s % 3600 / 60)).padStart(2, '0')} min` : `${Math.floor(s / 86400)} ${tr('d', 'd')}`; };
export const gb = mb => num(mb / 1024, mb < 102400 ? 1 : 0);
const hhmm = t => new Date(t * 1000).toLocaleTimeString(tr('es-ES', 'en-GB'), {hour: '2-digit', minute: '2-digit'});
const RATIO = {text: .78, document: .75, deck: 1.78, table: 1.5, image: 1.4, audio: 2.7, video: 1.78, voice: 1.6, mesh: 1.3, print: 1.3, page: .78, design: 1.6, miniapp: .7, style: 1.6, character: .9, recipe: .78};
export const ratioOf = t => Math.min(2.8, Math.max(.6, t.r || RATIO[String(t.w || '').split('/')[0]] || 1.35));
export const bar = (v, neutral = true) => `<div class="h-prog ${neutral ? 'h-neutro' : ''}" style="--v:${Math.max(0, Math.min(1, v || 0)).toFixed(3)}"></div>`;
/** «a el Hub» is «al Hub». */
export const glue = t => tr('es', 'en') === 'es' ? String(t || '').replace(/\b([Aa]|[Dd]e) el (?=Hub|modelo|correo)/g, (_, w) => (w.toLowerCase() === 'a' ? w : w[0] + 'e') + 'l ') : t;
const UP = new Set(['running', 'starting', 'asleep']), MIDDLE = ['faustus', 'hub', 'agora'];
const FULL = '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.500 6V2.500H6M10 2.500h3.500V6M13.500 10v3.500H10M6 13.500H2.500V10"/></svg>';
const LOGO = '<svg viewBox="0 0 17 17" fill="currentColor" aria-hidden="true"><path d="M2 2h3.200v13H2zM6.900 7h3.200v3H6.900zM11.800 2H15v13h-3.200z"/></svg>';

export function mount(root, opts = {}) {
  root.className = 'mapa' + (opts.screen ? ' lejos' : '') + (opts.inside ? ' dentro' : '');
  root.innerHTML = `<canvas aria-hidden="true"></canvas>
  <header class="m-cab">${opts.inside ? '' : `<a class="casa-a" href="/" aria-label="Hoard Hub">${LOGO}</a><h1>${tr('Mapa', 'Map')}</h1>`}<p class="m-di"></p>
  ${opts.inside ? '' : `<button class="h-btn h-btn-0 h-btn-i" type="button" data-a="theme" aria-label="${tr('Cambiar entre oscuro y claro', 'Switch between dark and light')}" title="${tr('Oscuro o claro', 'Dark or light')}">${icon('theme')}</button>`}<button class="h-btn h-btn-0 h-btn-i" type="button" data-a="full" aria-label="${tr('Pantalla completa', 'Full screen')}" title="${tr('Pantalla completa', 'Full screen')}">${FULL}</button></header>
  <main class="m-casa" aria-label="${tr('Las apps de la familia', 'The apps of the family')}"></main><aside class="m-lado" aria-label="${tr('Lo que te espera y lo que está en camino', 'What waits for you and what is on its way')}"></aside><section class="m-horas" aria-label="${tr('El día', 'The day')}"></section><p class="solo-lector" aria-live="polite"></p>`;
  const $ = s => root.querySelector(s), stage = $('.m-casa'), side = $('.m-lado'), canvas = $('canvas'), voice = $('.solo-lector'), small = matchMedia('(max-width:760px)'), calm = matchMedia('(prefers-reduced-motion:reduce)');
  const S = {shot: null, box: {}, wing: {}, ring: [], lum: {}, imp: {}, red: {}, pulses: [], last: {}, focus: null, z: 0, now: null, from: null, to: null, t0: 0, dur: 0, skew: 0, look: 0, lookTo: 0, far: !!opts.screen, near: null, at: null, verbs: [], trail: null};
  let light = null, raf = 0, before = 0, ticked = 0, source = null, pane = null;
  try { light = opts.plain || small.matches ? null : Light.on(canvas); } catch (e) { console.warn('map light', e); }
  root.classList.toggle('sin-gl', !light); if (light) light.onrestore = () => { size(); wake(); };
  const clock = () => Date.now() / 1000 + S.skew, place = id => S.shot?.places[id], day = () => document.documentElement.dataset.theme === 'light' ? 1 : 0;
  const gestures = () => window.hoardGestures, note = (t, o) => { if (!t) return; if (gestures()?.toast) gestures().toast(t, o); else voice.textContent = t; };

  // -- names -------------------------------------------------------------------------------------------------------------------------------
  const FIX = {web: ['la web', 'the web'], you: ['ti', 'you'], mail: ['el correo', 'the mail'], hub: ['el Hub', 'the Hub'], agora: ['un agente', 'an agent'], model: ['el modelo', 'the model'], faustus: ['Faustus', 'Faustus'], machine: ['la gráfica', 'the GPU']};
  const TITLE = {agora: ['Ágora', 'Agora'], model: ['Modelo', 'Model'], you: ['Tú', 'You'], web: ['La web', 'The web'], mail: ['Correo', 'Mail'], hub: ['Hub', 'Hub'], machine: ['PC', 'PC'], faustus: ['Faustus', 'Faustus']};
  const called = id => FIX[id] ? tr(...FIX[id]) : place(id)?.name || id;                       // inside a sentence
  const title = id => TITLE[id] ? tr(...TITLE[id]) : place(id)?.name || S.shot?.machines.find(m => m.id === id)?.name || id;
  const verb = tool => { const t = String(tool || '').toLowerCase(), hit = S.verbs.find(v => v[0].test(t)); return hit ? tr(hit[1], hit[2]) : tr('Trabaja', 'Works'); };
  const times = n => tr(`${num(n)} ${n === 1 ? 'vez' : 'veces'}`, `${num(n)} time${n === 1 ? '' : 's'}`);

  // -- the windows, in HTML --------------------------------------------------------------------------------------------------------------------
  const cellar = () => ['model', ...(S.shot?.machines || []).map(m => m.id)], stories = () => S.shot.floors.filter(f => f.some(w => w.apps.length)), plan = () => ({floors: stories(), cellar: cellar(), shaft: MIDDLE});      // a floor where nobody lives takes no room
  function windows() {
    const key = JSON.stringify([S.shot.floors.map(f => f.map(w => w.apps)), cellar(), small.matches]); if (key === S.key) return; S.key = key; stage.replaceChildren(); S.box = {}; S.wing = {};
    const make = (id, host) => { const v = document.createElement('article'); v.className = 'v'; v.dataset.app = id; v.innerHTML = '<button class="v-abre" type="button" tabindex="-1"></button><div class="v-t"></div><div class="balda" aria-hidden="true"></div><i class="v-p"></i>'; host.append(v); S.box[id] = v; };
    const name = (id, text) => { const n = document.createElement('h2'); n.className = 'ala'; n.textContent = text; S.wing[id] = n; return n; };
    const floor = () => { if (!small.matches) return stage; const p = document.createElement('div'); p.className = 'piso'; stage.append(p); return p; };
    if (small.matches) { const p = floor(); MIDDLE.forEach(id => make(id, p)); }
    for (const f of stories()) for (const wing of f) { if (!wing.apps.length) continue; const p = floor(); p.append(name(wing.id, L(wing.name))); wing.apps.forEach(id => make(id, p)); }
    if (!small.matches) MIDDLE.forEach(id => make(id, stage)); const p = floor(); cellar().forEach(id => make(id, p));
    const first = S.box[stories()[0]?.flatMap(w => w.apps)[0]]; if (first) first.firstChild.tabIndex = 0; S.now = null; arrange(true); paintAll(); const open_ = S.focus, uri = pane?.uri; if (open_ && S.box[open_]) pane.enter(open_, S.box[open_], uri); else S.focus = null;
  }

  const since = s => { const cut = clock() - s; return S.ring.filter(m => m.t >= cut); };
  /** What a window says: a line, a second one, whether it is lit and how far along it is. */
  function doing(id) {
    if (S.at != null) return time.said(id, S.at) || {};
    const p = place(id); if (!p) return {}; const w = p.work.filter(x => x.k !== 'agent'), one = w.find(x => x.state !== 'queued') || w[0], out = {};
    if (one) {
      const more = w.length > 1 ? tr(` y ${w.length - 1} más`, ` and ${w.length - 1} more`) : ''; out.lit = one.state !== 'queued';
      out.q = one.k === 'step' || one.k === 'call' ? L(one.text) : one.k === 'gpu' && /^resident\b/i.test(one.x || '') ? tr('Modelo cargado', 'Model loaded') : one.x || (one.k === 'gpu' ? tr('Usa la gráfica', 'Uses the GPU') : tr('Trabaja', 'Works'));
      out.q2 = (one.state === 'queued' ? tr('En cola', 'Queued') : one.k === 'call' ? tr('para ', 'for ') + called(one.for) : one.k === 'step' ? one.x : one.k === 'gpu' ? `${tr('Gráfica', 'GPU')} ${one.gpu}` : one.p != null ? `${Math.round(one.p * 100)} %` : span(clock() - (one.since || clock())));
      out.more = (one.k === 'gpu' && one.mb ? `, ${gb(one.mb)} GB` : one.k === 'job' && one.eta && one.state !== 'queued' ? tr(`, quedan ${span(one.eta)}`, `, ${span(one.eta)} left`) : '') + more;
      if (one.p != null && one.k === 'job') out.p = one.p;
    } else {
      const mine = since(60).filter(m => m.k === 'call' && m.b === id && m.ok), web = since(60).filter(m => m.k === 'web' && m.a === id), asked = since(15).filter(m => m.k === 'turn' && m.a === id), last = mine[mine.length - 1], n = mine.reduce((s, m) => s + m.n, 0), pages = web.reduce((s, m) => s + m.n, 0);
      if (web.length && clock() - web[web.length - 1].t < 15) { out.q = tr('Lee la web', 'Reads the web'); out.q2 = tr(`${num(pages)} ${pages === 1 ? 'página' : 'páginas'}`, `${num(pages)} page${pages === 1 ? '' : 's'}`); out.more = tr(' en un minuto', ' in a minute'); out.warm = true; }
      else if (asked.length) { out.q = tr('Pregunta a Faustus', 'Asks Faustus'); out.warm = true; }
      else if (last && clock() - last.t < 15) { out.q = verb(last.w); out.q2 = tr('para ', 'for ') + called(last.a); out.more = n > 2 ? `, ${times(n)}` : ''; out.warm = true; }
    }
    const agent = p.work.find(x => x.k === 'agent'); if (!out.q && agent) { out.q = tr(`${agent.who} la está cambiando`, `${agent.who} is changing it`); out.q2 = agent.x; }
    if (p.bad && !out.lit) {
      const b = p.bad, who = (b.callers || []).map(called), few = who.slice(0, 2).join(tr(' y ', ' and ')); out.bad = true; if (b.k === 'machine') return Object.assign(out, {q: L(b.short), q2: b.at, more: b.since ? tr(`, desde las ${hhmm(b.since)}`, `, since ${hhmm(b.since)}`) : ''}); out.q = b.k === 'job' ? tr('Falló', 'Failed') : b.away ? tr('Cerrada', 'Closed') : tr('Falla', 'Failing');
      out.q2 = b.k === 'job' ? b.job : few ? (who.length > 1 ? tr('La llaman ', 'Called by ') : tr('La llama ', 'Called by ')) + few : ''; out.more = b.k !== 'job' && b.n ? `, ${times(b.n)}` : '';
    }
    if (!out.q && p.state === 'starting') out.q = tr('Se está encendiendo', 'Starting');
    return out;
  }
  const row = (a, b) => `<div class="fila"><span>${esc(a)}</span>${b ? `<small>${esc(b)}</small>` : ''}</div>`, line = t => t ? `<span class="q">${esc(glue(t))}</span>` : '', under = (t, more = '') => t ? `<span class="q2">${esc(glue(t))}${more ? `<i class="mas">${esc(more)}</i>` : ''}</span>` : '';
  const free = () => { const m = S.ring.findLast(x => x.k === 'turn'); return m ? tr(`Libre desde hace ${span(clock() - m.t)}`, `Free for ${span(clock() - m.t)}`) : tr('Libre', 'Free'); };
  const apps = n => n === 1 ? tr('1 app encendida', '1 app on') : tr(`${n} apps encendidas`, `${n} apps on`);
  const shares = use => { const sum = use.reduce((t, u) => t + (u.tok || u.n), 0) || 1; return use.map(u => ({...u, share: (u.tok || u.n) / sum})); };
  /** So many agents, and in how many tasks when some have several. */
  const agents = l => { const n = new Set(l.map(x => x.id || x.name)).size, more = l.length > n ? tr(`, ${l.length} tareas`, `, ${l.length} tasks`) : ''; return (n === 1 ? more ? tr('Un agente', 'One agent') : tr('Un agente trabaja', 'One agent at work') : more ? tr(`${n} agentes`, `${n} agents`) : tr(`${n} agentes trabajan`, `${n} agents at work`)) + more; };
  /** The windows that are not apps. */
  function special(id) {
    const s = S.shot, past = S.at != null, said = past ? time.said(id, S.at) || {} : null;
    if (id === 'faustus') {
      if (!past && place('faustus')?.bad && !s.turns.length) { const d = doing('faustus'); return {name: 'Faustus', off: true, bad: true, html: `<span class="q mal">${esc(d.q)}</span>` + under(d.q2, d.more)}; }
      const on = s.turns.filter(x => x.state !== 'queued'), q = s.turns.length - on.length, off = !past && place('faustus')?.state === 'down';
      const text = on.length === 1 ? tr('Una conversación', 'One conversation') : tr(`${on.length} conversaciones a la vez`, `${on.length} conversations at once`);
      const n = !past && !off && s.night?.enabled !== false ? s.night : null, night = ['planning', 'working'].includes(n?.state) && !n.waits, later = n?.waits && ['planning', 'working'].includes(n.state) ? tr('Turno de noche en espera', 'Night turn waiting') : n?.window?.start && !night ? tr(`Turno de noche a las ${n.window.start}`, `Night turn at ${n.window.start}`) : '';
      if (night && !on.length) return {name: 'Faustus', lit: true, html: line(tr('Turno de noche en marcha', 'Night turn under way')) + under(n.waiting ? tr(`${n.waiting} ${n.waiting === 1 ? 'pieza hecha' : 'piezas hechas'}`, `${n.waiting} piece${n.waiting === 1 ? '' : 's'} made`) : '')};
      return {name: 'Faustus', off, lit: past ? said.lit : on.length > 0, html: past ? line(said.q) + under(said.q2) : on.length ? line(text + (q ? tr(`, ${q} en cola`, `, ${q} queued`) : '')) + `<div class="lista">${on.slice(0, 12).map(x => row([title(x.who), x.x].filter(Boolean).join(', '), span(clock() - x.since))).join('')}</div>` : line(off ? tr('Apagado', 'Off') : free()) + under(later)};
    }
    if (id === 'hub') { const d = doing(id), who = [...new Set(since(60).filter(m => m.a === 'hub' && m.k === 'call').map(m => title(m.b)))]; return {...d, name: 'Hub', html: d.q ? line(d.q) + under(d.q2, d.more) : !past && who.length ? line(tr('Pregunta a ', 'Asks ') + who.slice(0, 3).join(', ').replace(/, ([^,]*)$/, tr(' y $1', ' and $1'))) : ''}; }
    if (id === 'agora') { const a = past ? [] : s.agents; return {name: tr('Ágora', 'Agora'), lit: past ? said.lit : a.length > 0, html: a.length ? line(agents(a)) + `<div class="lista">${a.slice(0, 14).map(x => row(`${x.name}: ${x.title}`, span(clock() - x.since))).join('')}</div>` : line(past ? said.q : tr('Nadie trabajando', 'Nobody at work'))}; }
    if (id === 'model') {
      const m = s.model, all_ = past ? time.use(S.at) : m.use.hour.length ? m.use.hour : m.use.day, use = shares(all_.some(u => u.who !== 'faustus') ? all_ : []), busy = !past && m.busy > 0, main = m.servers.find(x => x.main) || m.servers[0];
      const text = past ? '' : m.state === 'off' ? tr('Apagado', 'Off') : busy ? (m.busy === 1 ? tr('Una petición', 'One request') : tr(`${m.busy} peticiones a la vez`, `${m.busy} requests at once`)) + (main?.tps ? `, ${num(main.tps)} tokens/s` : '') : tr('Libre', 'Free');
      return {name: m.name || tr('Modelo', 'Model'), off: !past && m.state === 'off', lit: past ? said.lit : busy, html: line(past ? said.q : text) + (use.length ? `<div class="reparto">${use.slice(0, 5).map(u => `<i style="width:${(100 * u.share).toFixed(1)}%"></i>`).join('')}</div>` + under(use.slice(0, 3).map(u => `${title(u.who)} ${Math.round(100 * u.share)} %`).join(', ') + (past ? '' : m.use.hour.length ? tr(' en la última hora', ' in the last hour') : tr(' hoy', ' today'))) : '')};
    }
    const m = s.machines.find(x => x.id === id); if (!m) return null; if (past) { const on = id === 'pc' ? Object.keys(s.places).filter(a => s.places[a].where === 'PC' && time.stateAt(a, S.at) === 'running').length : 0; return {name: m.name, off: false, lit: said.lit, level: .5, html: said.q ? line(said.q) + under(said.q2) : under(on ? apps(on) : '')}; }
    if (m.lost) return {name: m.name, off: true, bad: true, html: `<span class="q mal">${tr('No responde', 'Not answering')}</span>` + under(m.lost.since ? tr(`desde las ${hhmm(m.lost.since)}`, `since ${hhmm(m.lost.since)}`) : '')};
    const util = (m.util || 0) / 100, using = Object.values(s.places).some(p => p.work.some(w => w.gpu != null && w.state !== 'queued')), meter = (v, t) => `<div class="medidor">${bar(v)}<span>${t}</span></div>`;
    return {name: m.name, off: !m.on, lit: !past && (m.gpus ? using : util > .05), level: m.gpus ? .5 : .25 + util * .6, html: (m.gpus || []).slice(0, 3).map(g => meter(g.used / g.total, `${gb(g.used)} ${tr('de', 'of')} ${gb(g.total)} GB`) + under(g.by.map(title).join(', '))).join('') + (m.total ? meter(m.used / m.total, `${num(m.used / 2 ** 30)} ${tr('de', 'of')} ${num(m.total / 2 ** 30)} GB`) + under([m.temp ? `${num(m.temp)} °C` : '', m.watts ? `${num(m.watts)} W` : ''].filter(Boolean).join(', ')) : '') + under(m.apps ? apps(m.apps) : '') + (m.on ? '' : line(tr('Apagada', 'Off')))};
  }
  const wrongAt = id => place(id)?.bad || S.shot.machines.find(m => m.id === id)?.lost, steady = {};
  const off_ = p => !UP.has(p.state) && !p.bad;
  function paint(id) {
    const v = S.box[id]; if (!v) return; const p = place(id), own = !p || id === 'faustus' || id === 'hub' ? special(id) : null; if (!p && !own) return;
    const d = own || doing(id), past = S.at != null, state = past ? time.stateAt(id, S.at) : own ? (own.off ? 'off' : 'running') : UP.has(p.state) ? p.state : 'off', name = own ? own.name : p.name, waits = !past && p?.waits;
    const far = !past && p?.where && p.where !== 'PC' && !off_(p) ? p.where.replace(/^spark\s*(\d)/i, 'Spark $1') : '';
    const html = `<b><span>${esc(name)}</span>${far ? `<i class="don">${esc(far)}</i>` : ''}${waits ? `<span class="h-ins h-ins-on">${waits}</span>` : ''}</b>${own ? own.html : (d.q ? `<span class="q ${d.bad ? 'mal' : ''}">${esc(glue(d.q))}</span>` : '') + under(d.q2, d.more)}`;
    steady[id] = d.lit ? (own?.level ?? .72 + Math.min(.3, (p?.work.length || 1) * .06)) + (id === 'faustus' ? Math.min(.25, S.shot.turns.length * .06) : id === 'model' ? Math.min(.25, S.shot.model.busy * .07) : 0) : 0;
    const lit = !!(d.lit || d.warm), off = state === 'off'; if (v._h !== html) { v._h = html; v.children[1].innerHTML = html; }
    v.dataset.e = off ? 'off' : state; v.classList.toggle('luz', lit); v.classList.toggle('mala', !!d.bad); v.classList.toggle('dice', !own && !!d.q); v.children[3].style.width = d.p != null ? `${(d.p * 100).toFixed(1)}%` : '0';
    const rest = [...v.children[1].children].slice(1).map(n => n.textContent).join('. '), say = `${name}. ${off ? tr('Cerrada', 'Closed') : state === 'asleep' ? tr('En reposo', 'Asleep') : lit ? tr('Trabaja', 'Working') : tr('Abierta', 'Open')}.${waits ? tr(` Te esperan ${waits}.`, ` ${waits} wait for you.`) : ''} ${rest}`.replace(/\s+/g, ' ').trim();
    if (v._s !== say) { v._s = say; v.firstChild.setAttribute('aria-label', say); } shelf(id, v, p);
  }
  /** How tall the name and each line of a window are: read once for each size of the page, never while painting. */
  function lineOf() {
    if (S.line?.far === S.far) return S.line; const b = stage.querySelector('.v-t b'), q = stage.querySelector('.v-t .q'); if (!b) return {name: 25, row: 16};
    S.line = {far: S.far, name: b.offsetTop + b.offsetHeight, row: q?.offsetHeight || Math.round(b.offsetHeight * .92)}; return S.line;
  }
  /** The last things of an app, on the sill of its window, at the shape each one has. */
  function shelf(id, v, p) {
    const past = S.at != null, had = past ? (p?.things || []).filter(t => t.t && t.t <= S.at) : p?.things || [], list = past ? [...time.made(id, S.at).filter(t => !had.some(h => h.u === t.u)), ...had].sort((a, b) => b.t - a.t).slice(0, 5) : had, r = small.matches ? null : S.to?.rects[id]; if (!r || S.focus === id && S.z > .5) return; if (!list.length) { if (v._k) { v._k = ''; v._u = new Set(); v.children[2].replaceChildren(); } return; }
    const said = v.children[1].childElementCount - 1, {name, row: step} = lineOf(), tall = Math.round(Math.min(r.h - name - 18, r.h * .54, 190)); v.classList.toggle('llena', said > 0 && name + said * step + tall + 12 > r.h); const key = `${tall}|${Math.round(r.w / 8)}|${list.map(t => t.u + (t.v || '')).join('|')}`; if (tall < 26 || v._k === key) return;
    const was = v._u; v._k = key; v._u = new Set(list.map(t => t.u)); let x = 0; const keep = [];
    for (const t of list) {
      const k = ratioOf(t), h = Math.round(Math.min(tall * (k > 2 ? .62 : k < .95 ? 1 : .86), (r.w - 16) / k)), w = Math.round(h * k); if (keep.length && x + w > r.w - 16) continue; if (keep.length > 4) break;
      const n = document.createElement('hoard-preview'); n.setAttribute('small', ''); n.setAttribute('fill', ''); n.setAttribute('uri', t.u); n.style.cssText = `width:${w}px;height:${h}px`; x += w + 7; keep.push(n);
      if (was && !was.has(t.u) && !calm.matches) n.animate([{opacity: 0, transform: 'translateY(8px)'}, {opacity: 1, transform: 'none'}], {duration: 220, easing: 'cubic-bezier(.2,.8,.2,1)'});
    }
    v.children[2].style.setProperty('--alto', tall + 'px'); v.children[2].replaceChildren(...keep);
  }

  // -- the column: what waits, what is on its way, what fails --------------------------------------------------------------------------------------
  function fill(parts) {
    const was = side.childElementCount, held = new Map([...side.children].map(n => [n.dataset.part, n])); for (const [id, html] of parts) { if (!html) continue; let n = held.get(id); held.delete(id); if (!n) { n = document.createElement('section'); n.dataset.part = id; } if (n._h !== html) { n._h = html; n.innerHTML = html; } side.append(n); } held.forEach(n => n.remove());
    if (!was !== !side.childElementCount) requestAnimationFrame(size);
  }
  function before_then() {
    const made = time.born(S.at, 7), wrong = time.wrong(S.at).slice(0, 4), head = (id, uri, text) => `<button type="button" class="t" data-do="then" data-app="${esc(id)}" ${uri ? `data-u="${esc(uri)}"` : ''}>${esc(text)}</button>`;
    return [['made', made.length ? `<h2>${tr('Hecho hasta entonces', 'Made until then')}</h2>${made.map(m => `<div class="it ${m.u ? '' : 'sin'} ${m.ok ? '' : 'mal'}" ${m.u ? `data-hoard-thing="${esc(m.u)}" data-hoard-title="${esc(m.x)}"` : ''}>${m.u ? `<i><hoard-preview small fill uri="${esc(m.u)}"></hoard-preview></i>` : ''}${head(m.b, m.u, m.x)}<small>${esc([title(m.b), time.hour(m.t)].join(', '))}${m.ok ? '' : tr('. No salió', '. It did not come out')}</small></div>`).join('')}` : ''],
      ['wrong', wrong.length ? `<h2>${tr('Fallaba', 'Was failing')}</h2>${wrong.map(r => `<div class="it sin mal">${head(r.b, '', title(r.b))}<small>${esc(glue(tr(`No contestaba a ${called(r.a)}`, `It did not answer ${called(r.a)}`)))}, ${times(r.bad)}</small></div>`).join('')}` : '']];
  }
  function column() {
    if (S.at != null) { fill(before_then()); return; }
    const s = S.shot, btn = (a, t, main) => `<button class="h-btn h-btn-s ${main ? 'h-btn-1' : ''}" type="button" data-do="${a}">${esc(t)}</button>`, thing = w => w.u ? `data-hoard-thing="${esc(w.u)}" data-hoard-title="${esc(w.x)}"` : '';
    const pic = w => w.img ? `<img alt="" src="${esc(w.img)}">` : w.u ? `<hoard-preview small fill uri="${esc(w.u)}"></hoard-preview>` : '', head = (w, name) => `<button type="button" class="t" data-do="where">${esc(name)}</button>`;
    const wait = s.waiting.slice(0, 7).map((w, i) => `<div class="it ${pic(w) ? '' : 'sin'}" data-k="waiting" data-i="${i}" ${thing(w)}>${pic(w) ? `<i>${pic(w)}</i>` : ''}${head(w, L(w.xl) || w.x)}<small>${esc([L(w.sub) || L(w.kind), w.app && !['agora', 'hub'].includes(w.app) ? title(w.app) : ''].filter(Boolean).join(', '))}${w.until ? `<br>${esc(time.until(w.until))}` : ''}</small><div class="bot">${w.do.slice(0, 3).map((d, j) => btn(`act${j}`, L(d.label) || d.id)).join('')}${w.do.length < 3 && w.open ? btn('see', tr('Ver', 'See')) : ''}</div></div>`);
    let done = 0; const way_ = s.way.map((w, i) => w.state === 'done' && ++done > 3 || i > 9 ? '' : `<div class="it sin ${w.state === 'failed' ? 'mal' : ''}" data-k="way" data-i="${i}" ${thing(w)}>${head(w, w.x || tr('Conversación con Faustus', 'Conversation with Faustus'))}<small>${w.state === 'failed' ? tr('No ha salido. ', 'It did not come out. ') : ''}${esc(L(w.why))}</small>${w.p != null && !['done', 'failed'].includes(w.state) ? bar(w.p, false) : ''}${w.do?.length || w.k === 'order' || w.state === 'done' && w.open ? `<div class="bot">${(w.do || []).map(d => btn(d, {retry: tr('Reintentar', 'Try again'), stop: tr('Parar', 'Stop')}[d])).join('')}${w.k === 'order' ? btn('see', tr('Ver', 'See')) : w.state === 'done' && w.open ? btn('see', tr('Abrir', 'Open')) : ''}</div>` : ''}</div>`).filter(Boolean);
    const bad = s.trouble.slice(0, 5).map((t, i) => `<div class="it sin mal" data-k="trouble" data-i="${i}">${head(t, title(t.app))}<small>${esc(L(t.detail || t.text))}${t.e && t.k === 'job' ? `. ${esc(String(t.e).slice(0, 90))}` : ''}</small><div class="bot">${t.away && place(t.app)?.launch ? btn('start', tr('Encender', 'Start')) : ''}${t.ids?.length ? btn('again', tr('Reintentar', 'Try again')) : ''}${t.url ? btn('see', tr('Ver', 'See')) : ''}</div></div>`);
    fill([['waiting', wait.length ? `<h2>${tr('Te espera', 'Waits for you')} <span class="h-ins h-ins-on">${s.waiting.length}</span></h2>${wait.join('')}` : ''], ['way', way_.length ? `<h2>${tr('En camino', 'On its way')}</h2>${way_.join('')}` : ''], ['bad', bad.length ? `<h2>${tr('Falla', 'Failing')}</h2>${bad.join('')}` : '']]);
  }
  /** Asks for what an answer needs, in the place of its buttons. null when it is let go. */
  const wanted = (b, ask) => new Promise(done => {
    const row = b.parentElement, was = [...row.children], form = document.createElement('form'), field = document.createElement(ask.options ? 'select' : 'input'), name = L(ask.label); form.className = 'pide'; field.className = 'h-campo'; field.setAttribute('aria-label', name);
    if (ask.options) for (const o of ask.options) field.add(new Option(L(o.label) || o.name || o.id || o.value || o, o.id ?? o.value ?? o)); else field.placeholder = name; const end = v => { row.replaceChildren(...was); done(v); };
    form.innerHTML = `<button class="h-btn h-btn-s h-btn-1" type="submit">${tr('Enviar', 'Send')}</button><button class="h-btn h-btn-s h-btn-0" type="button">${tr('Dejarlo', 'Leave it')}</button>`; form.prepend(field); form.onsubmit = e => { e.preventDefault(); if (field.value) end(field.value); }; form.lastChild.onclick = () => end(null); form.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); end(null); } }; row.replaceChildren(form); field.focus();
  });
  async function act(b) {
    if (b.dataset.do === 'then') { open(S.box[b.dataset.app] ? b.dataset.app : 'faustus', b.dataset.u || null); return; }
    const it = b.closest('.it'), k = it.dataset.k, w = S.shot[k]?.[+it.dataset.i], a = b.dataset.do; if (!w) return;
    if (a === 'where') { S.trail = w.path?.length > 1 ? {path: w.path, bad: w.state === 'failed'} : w.callers ? {path: [w.callers[0], w.app], bad: true} : null; open(S.box[w.app] ? w.app : 'faustus', w.u && place(w.app) && w.u.startsWith(`hoard://${w.app}/`) ? w.u : null, true); return; }
    if (a === 'see') { const url = String(w.open || w.url || ''); if (url.startsWith('hoard://')) gestures()?.openThing?.({uri: url}); else if (url) (url.startsWith('/#') ? location.assign(url) : window.open(url, '_blank', 'noopener')); return; }
    const todo = a.startsWith('act') ? w.do[+a.slice(3)] : null; let value; if (todo?.ask) { value = await wanted(b, todo.ask); if (value == null) return; }
    b.disabled = true; const r = todo ? await api('/api/waiting/act', {id: w.id, action: todo.id, ...(value != null ? {value} : {})}) : a === 'retry' ? await api('/api/materials/convert/resume', {id: w.id, confirm: true}) : a === 'stop' ? await api('/api/map/stop-run', {session: w.id}) : a === 'start' ? await api(`/api/apps/${encodeURIComponent(w.app)}/start`, {}) : await api('/api/stalled-calls/retry', {app: w.via || w.app});
    b.disabled = false; note(r.ok ? (todo ? L(todo.label) : {retry: tr('Otra vez en marcha', 'Under way again'), stop: tr('Parado', 'Stopped'), start: tr('Encendiendo', 'Starting'), again: tr('Se vuelve a intentar', 'Trying again')}[a]) : L(r.error) || tr('No se ha podido', 'It could not be done')); if (todo && r.ok) it.remove();
  }

  // -- where everything goes ---------------------------------------------------------------------------------------------------------------------
  const target = (focus = S.focus, z = S.z) => layout({...plan(), W: Math.max(320, stage.clientWidth), H: Math.max(220, stage.clientHeight), focus, z, k: S.far ? Math.max(1.25, root.clientHeight / 860) : 1}), lerp = (a, b, t) => a + (b - a) * t;
  function between(A, B, t) {
    if (!A || t >= 1) return B; const rects = {}, near = (a, b) => b.map((y, i) => lerp(a[i] ?? y, y, t)); for (const id in B.rects) { const b = B.rects[id], a = A.rects[id] || b; rects[id] = {x: lerp(a.x, b.x, t), y: lerp(a.y, b.y, t), w: lerp(a.w, b.w, t), h: lerp(a.h, b.h, t)}; }
    return {...B, rects, left: lerp(A.left, B.left, t), right: lerp(A.right, B.right, t), floorY: near(A.floorY, B.floorY), cross: near(A.cross, B.cross), wings: B.wings.map((w, i) => { const a = A.wings[i] || w; return {...w, x: lerp(a.x, w.x, t), y: lerp(a.y, w.y, t), w: lerp(a.w, w.w, t), h: lerp(a.h, w.h, t)}; })};
  }
  function arrange(force) {
    if (!S.shot) return; if (force || !S.now) S.now = S.to = target(); if (small.matches) return; const N = S.now;
    for (const id in S.box) { const r = N.rects[id], st = S.box[id].style; if (!r) continue; st.left = r.x.toFixed(1) + 'px'; st.top = r.y.toFixed(1) + 'px'; st.width = Math.max(0, r.w).toFixed(1) + 'px'; st.height = Math.max(0, r.h).toFixed(1) + 'px'; }
    for (const w of N.wings) { const n = S.wing[w.id]; if (n) { n.style.left = w.x + 'px'; n.style.top = w.y + 'px'; n.style.width = Math.max(0, w.w) + 'px'; n.style.opacity = Math.max(0, w.h / 16 * 1.4 - .4).toFixed(2); } }
  }
  const paintAll = () => { for (const id in S.box) paint(id); };
  /** Moves the walls so that `focus` is open by `z`. */
  function go(focus, z, ms = 210) { if (!S.shot) return; S.focus = z > 0 ? focus : null; S.z = z; S.from = S.now; S.to = target(focus, z); S.t0 = performance.now(); S.dur = calm.matches || small.matches || document.hidden ? 0 : ms; if (!S.dur) { S.now = S.to; arrange(); paintAll(); } wake(); }
  pane = inside({S, root, called, title, verb, clock, times, shares, small, close: () => back(), open: (id, uri) => open(id, uri), note, gestures, trail: t => { S.trail = t; wake(); }});
  function open(id, uri = null, keep = false) {
    if (!S.box[id]) return; if (time.tall()) time.fold(); const other = S.focus && S.focus !== id; if (other) pane.leave(S.box[S.focus]); if (!keep && !uri) S.trail = null; if (S.focus !== id || S.z < 1) go(id, 1); pane.enter(id, S.box[id], uri); remember();
  }
  function back() { if (pane.back()) return; const id = S.focus; if (!id) { if (time.tall()) time.fold(); else if (S.at != null) time.live(); return; } pane.leave(S.box[id]); S.trail = null; go(id, 0); S.focus = null; remember(); S.box[id].firstChild.focus({preventScroll: true}); }
  function remember() {
    if (opts.inside && /^#map(\?|$)/.test(location.hash)) history.replaceState(null, '', `${location.pathname}${location.search}#map${S.focus ? '?app=' + S.focus : ''}`); if (!opts.page) return; const q = new URLSearchParams(location.search); q.delete('app'); q.delete('uri'); if (S.focus) q.set('app', S.focus); history.replaceState(null, '', location.pathname + (q.size ? '?' + q : '')); }

  // -- the light ----------------------------------------------------------------------------------------------------------------------------------
  const tilt = {}, tiltOf = id => tilt[id] ??= (([...id].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % 1000) / 500 - 1), pc = id => id === 'machine' ? 'pc' : id;
  function impulse(id, e, red) { id = pc(id); if (!S.box[id]) return; S.imp[id] = Math.min(1.1, (S.imp[id] || 0) + e); S.red[id] = red ? Math.min(1, (S.red[id] || 0) + .6) : (S.red[id] || 0) * .6; }
  function pulse(a, b, o = {}) {
    a = pc(a); b = pc(b); if (a === b || S.at != null || small.matches || document.hidden) { o.land?.(); return; } const key = `${a}>${b}${o.red ? '!' : ''}`, now = performance.now(); if (now - (S.last[key] || 0) < 260 || S.pulses.length > 60) { o.land?.(); return; } S.last[key] = now;
    S.pulses.push({a, b, t0: now, i: Math.min(1, .55 + .1 * Math.log2(1 + (o.n || 1))) * (o.dim || 1), red: o.red ? 1 : o.white ? 2 : 0, land: o.land}); wake();
  }
  function moved(m) {
    if (m.st === 'start') { pulse(m.a, 'faustus', {land: () => pulse('faustus', 'model')}); return; } S.ring.push(m); const quiet = m.a === 'hub' && m.k === 'call', bad = !m.ok;
    if (m.k === 'turn') { impulse('faustus', .5); impulse('model', .5); if (m.a !== 'faustus') pulse('faustus', m.a, {red: bad}); }
    else if (m.k === 'web') { impulse(m.a, .22, bad); pulse(m.a, 'web', {n: m.n, dim: .6}); }
    else if (m.k === 'call') pulse(m.a, m.b, {n: m.n, dim: quiet ? .55 : 1, red: bad, land: () => impulse(m.b, quiet ? .2 : .42, bad)});
    else if (m.k === 'made') { travel(m); impulse(m.b, .7); }
    else if (m.k === 'thing') impulse(m.a, .6); else if (m.k === 'job') impulse(m.a, m.w === 'done' ? .7 : .35, bad); else if (m.k === 'power') impulse(m.b, m.ok && m.w === 'on' ? .5 : .25, bad);
    else if (m.k === 'wait' && m.b === 'you') pulse(m.a, 'you', {white: true}); else if (m.k === 'notice') pulse(m.a, 'you', {dim: .8}); else if (m.k === 'mail') pulse('mail', 'hub', {land: () => impulse('hub', .3)});
    else if (m.k === 'gpu') pulse(m.a, 'pc', {dim: .7}); else if (m.k === 'agent') impulse('agora', .3); else if (m.a === 'you') pulse('you', m.b, {land: () => impulse(m.b, .3)}); else impulse(m.b, .25, bad);
    wake();
  }
  /** Something made from something goes from window to window, itself. */
  function travel(m) {
    pulse(m.a, m.b, {white: true}); if (calm.matches || small.matches || !S.now || document.hidden || S.at != null) return; const pts = way(S.now, m.a, m.b); if (pts.length < 2 || root.querySelectorAll('.viaja').length > 3) return; const o = stage.getBoundingClientRect(), p = root.getBoundingClientRect(), n = document.createElement('div'); n.className = 'viaja'; if (m.f || m.u) n.innerHTML = `<hoard-preview small fill uri="${esc(m.f || m.u)}"></hoard-preview>`; root.append(n);
    const at = pts.map(([x, y]) => [x + o.left - p.left - 22, y + o.top - p.top - 16]), len = length(pts) || 1; let run = 0; const frames = at.map((q, i) => { if (i) run += Math.abs(q[0] - at[i - 1][0]) + Math.abs(q[1] - at[i - 1][1]); return {transform: `translate(${q[0]}px,${q[1]}px)`, offset: Math.min(1, run / len)}; });
    n.animate(frames, {duration: Math.min(2600, 700 + len * 1.3), easing: 'cubic-bezier(.45,.05,.3,1)', fill: 'both'}).onfinish = () => { n.animate([{opacity: 1}, {opacity: 0}], {duration: 200, fill: 'both'}).onfinish = () => n.remove(); };
  }
  function lines(now, out) {
    const N = S.now, seg = (a, b, i, red = 0, wide = 1.5, from = i) => { const p = way(N, pc(a), pc(b)); if (p.length > 1) for (const s of stretch(p, 0, length(p), from, i)) out.push({...s, red, wide}); };
    if (S.at != null) for (const f of time.flows(S.at)) seg(f.a, f.b, f.i, f.red, 1.2 + f.i * .6);
    else {
      for (const t of S.shot.trouble) if (t.away) for (const c of t.callers.slice(0, 2)) seg(c, t.app, .17, 1, 1.2);
      for (const f of S.shot.flows) { const i = f.k === 'gpu' ? .22 : f.k === 'made' ? .6 : Math.min(.56, .30 + .08 * f.n); seg(f.a, f.b, i, f.k === 'made' ? 2 : 0, 1.4, i * .32); }      // brighter towards whoever is doing it
      S.pulses = S.pulses.filter(u => {
        const p = way(N, u.a, u.b); if (p.length < 2) return false; const len = length(p), tail = Math.min(190, 70 + len * .22), t = (now - u.t0) / Math.min(1150, 380 + len * .62); if (t >= .78 && u.land) { const land = u.land; u.land = null; land(); } if (t >= 1) return false;
        const e = t < .5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2, head = e * (len + tail); for (const s of stretch(p, Math.max(0, head - tail), Math.min(len, head), Math.max(0, tail - head) / tail * u.i, head > len ? u.i * (1 - (head - len) / tail) : u.i)) out.push({...s, red: u.red, wide: 1.7}); return true;
      });
    }
    if (S.trail?.path) S.trail.path.forEach((b, i, l) => { if (i) seg(l[i - 1], b, .85, S.trail.bad && i === l.length - 1 ? 1 : 2, 1.6); });
  }
  function frame(now) {
    raf = 0; if (ticked && light?.beat(now - ticked)) before = 0; ticked = 0; if (!S.shot && light && !document.hidden) light.draw({panes: [], lines: [], day: day()}); if (!S.shot || document.hidden) { before = 0; return; }
    // Thirty pictures a second are enough for a screen across the room, and for what the Hub asks by itself all day.
    if (before && now - before < 30 && S.now === S.to && !time.playing() && (S.far || S.pulses.every(u => u.i < .5))) { ticked = now; wake(); return; }
    const real = before ? (now - before) / 1000 : .016, dt = Math.min(.1, real); before = now; let fast = false, slow = false;
    if (S.now !== S.to) { const t = S.dur ? Math.min(1, (now - S.t0) / S.dur) : 1; S.now = t >= 1 ? S.to : between(S.from, S.to, 1 - (1 - t) ** 3); arrange(); if (t >= 1) paintAll(); else fast = true; }
    if (time.playing()) { time.step(Math.min(1, real)); fast = true; } S.look += (S.lookTo - S.look) * Math.min(1, dt * 7); if (Math.abs(S.lookTo - S.look) > .003) fast = true;
    const past = S.at != null ? time.levels(S.at) : null, panes = [];
    for (const id in S.box) {
      const r = S.now.rects[id], bad = !past && wrongAt(id); if (!r) continue; S.imp[id] = past ? 0 : (S.imp[id] || 0) * Math.exp(-dt / 2); if (S.imp[id] < .02) S.imp[id] = 0; S.red[id] = Math.max(bad && !steady[id] ? 1 : 0, (S.red[id] || 0) * Math.exp(-dt / 2.2));
      const goal = past ? past[id]?.l || 0 : Math.min(1, Math.max(steady[id] || 0, bad ? (bad.k === 'job' ? .16 : .3) : 0) + S.imp[id] * .8), was = S.lum[id] || 0, l = was + (goal - was) * (1 - Math.exp(-dt / (past ? .10 : goal > was ? .07 : .45))); S.lum[id] = Math.abs(goal - l) < .008 ? goal : l; if (S.lum[id] !== goal || S.imp[id]) slow = true;
      const e = S.box[id].dataset.e; panes.push({x: r.x, y: r.y, w: Math.max(0, r.w), h: Math.max(0, r.h), on: e === 'off' ? 0 : e === 'asleep' ? .74 : 1, lum: S.lum[id] * (S.focus === id ? 1 - .78 * S.z : 1), red: past ? past[id]?.red || 0 : S.red[id], tilt: tiltOf(id), near: S.near === id ? 1 : 0}); if (!light) S.box[id].style.setProperty('--l', S.lum[id].toFixed(2));
    }
    if (light) { const o = stage.getBoundingClientRect(), p = root.getBoundingClientRect(), segs = []; if (!time.tall()) lines(now, segs); light.draw({panes: time.tall() ? [] : panes, lines: segs, day: day(), look: S.look, dx: o.left - p.left, dy: o.top - p.top}); }
    if (S.pulses.length) fast = true; if (fast) { ticked = now; wake(); } else if (slow) { clearTimeout(frame.t); frame.t = setTimeout(wake, 50); } else before = 0;      // a slow fade does not need sixty pictures a second, and a quiet house needs none
  }
  function wake() { if (!raf && !document.hidden) raf = requestAnimationFrame(frame); }
  function size() { const w = root.clientWidth, h = root.clientHeight; light?.resize(w, h, Math.min(devicePixelRatio || 1, w > 2600 ? 1.25 : 2)); if (S.shot) { windows(); S.now = S.to = target(); arrange(); paintAll(); } time.size(); wake(); }

  // -- time ----------------------------------------------------------------------------------------------------------------------------------------
  const time = new Time($('.m-horas'), {S, title, called, verb, times, clock, wake, order: () => ['you', 'faustus', 'model', ...S.shot.floors.flatMap(f => f.flatMap(w => w.apps)), 'hub', 'agora', 'web'], open: (id, uri) => open(id, uri), tall: on => { root.style.setProperty('--alto-horas', on ? `${Math.max(320, root.clientHeight - 56)}px` : ''); root.classList.toggle('horario', on); wake(); },
    moment: t => { const was = S.at; S.at = t; if ((was == null) !== (t == null)) { root.classList.toggle('ayer', t != null); S.pulses = []; } paintAll(); column(); say(); wake(); }});
  function say() { const el = $('.m-di'), t = S.at != null ? time.sentence(S.at) : L(S.shot?.say); if (el.textContent === t) return; el.textContent = t; el.title = t; clearTimeout(say.t); if (S.at == null) say.t = setTimeout(() => { voice.textContent = t; }, 4000); }

  // -- news from the Hub ---------------------------------------------------------------------------------------------------------------------------
  function all(shot) {
    const first = !S.shot || !!S.shot.drawn; S.skew = shot.at - Date.now() / 1000; S.shot = shot; S.verbs = (shot.verbs || []).map(([r, es, en]) => [new RegExp(r), es, en]); S.ring = shot.recent || []; windows(); column(); size(); say(); pane.news(); keep();
    if (first) { time.load(); if (opts.app) open(opts.app); if (opts.uri) open(/^hoard:\/\/([a-z0-9_-]+)/.exec(opts.uri)?.[1], opts.uri); if (opts.at) time.go(+opts.at); }
  }
  function patch(p) {
    const {places = {}, gone = [], ...rest} = p, touched = new Set(Object.keys(places)); Object.assign(S.shot, rest); Object.assign(S.shot.places, places); gone.forEach(k => delete S.shot.places[k]); if (rest.at) S.skew = rest.at - Date.now() / 1000; if (rest.floors || rest.machines || gone.length) windows();
    if (rest.turns || rest.model) touched.add('faustus').add('model'); if (rest.agents) touched.add('agora'); rest.machines?.forEach(m => touched.add(m.id)); if (S.at == null) touched.forEach(paint); if (S.at == null && (rest.waiting || rest.way || rest.trouble)) column(); if (rest.say) say(); pane.news(touched); wake();
  }
  const KEPT = 'hub.map';
  function keep() { try { const s = S.shot; localStorage.setItem(KEPT, JSON.stringify({floors: s.floors, places: Object.fromEntries(Object.entries(s.places).map(([k, p]) => [k, {name: p.name, state: p.state, where: p.where}])), machines: s.machines.map(m => ({id: m.id, name: m.name})), model: s.model.name})); } catch (_) { /* this visit only */ } }
  function drawn() {
    let k = null; try { k = JSON.parse(localStorage.getItem(KEPT) || 'null'); } catch (_) { /* nothing kept */ } if (!k?.floors || S.shot) return;
    S.shot = {drawn: true, at: Date.now() / 1000, floors: k.floors, places: Object.fromEntries(Object.entries(k.places).map(([id, p]) => [id, {...p, work: []}])), machines: k.machines.map(m => ({...m, on: true, gpus: []})), model: {name: k.model, state: 'unknown', busy: 0, servers: [], use: {hour: [], day: []}}, turns: [], flows: [], agents: [], waiting: [], way: [], trouble: [], say: {es: '', en: ''}}; windows(); size();
  }
  function connect() {
    const moves = list => { list.forEach(moved); time.add(list); if (S.at == null) new Set(list.flatMap(m => [m.a, m.b])).forEach(paint); };
    const off = [hubEvents.map((what, data) => { if (what === 'all') all(data); else if (S.shot) (what === 'state' ? patch : moves)(data); }),
      hubEvents.state(on => { clearTimeout(connect.t); if (!on) connect.t = setTimeout(() => { if (!document.hidden) $('.m-di').textContent = tr('El Hub no responde. Se vuelve a intentar solo.', 'The Hub does not answer. It keeps trying by itself.'); }, 2500); })];
    source = {close() { clearTimeout(connect.t); off.forEach(stop => stop()); }};
  }
  const beat = setInterval(() => {
    if (document.hidden || !S.shot) return; const cut = clock() - 200; if (S.ring.length && S.ring[0].t < cut) S.ring = S.ring.filter(m => m.t >= cut); if (S.at == null) for (const id in S.box) if (S.box[id].classList.contains('luz') || S.imp[id] || MIDDLE.includes(id)) paint(id); pane.beat(); time.beat();
  }, 1000);
  const seen = () => { if (!document.hidden) { before = 0; wake(); } };

  // -- hands -----------------------------------------------------------------------------------------------------------------------------------------
  stage.addEventListener('click', e => { if (e.target.closest('.v-abre')) open(e.target.closest('.v').dataset.app); });
  stage.addEventListener('pointermove', e => { if (e.pointerType === 'touch' || !light) return; const id = e.target.closest('.v')?.dataset.app || null; if (id !== S.near) { S.near = id; wake(); } if (!calm.matches) { S.lookTo = (e.clientX / innerWidth - .5) * 2; wake(); } }, {passive: true});
  stage.addEventListener('pointerleave', () => { S.near = null; wake(); }); let wheelEnd = 0;
  stage.addEventListener('wheel', e => {      // the wheel opens a window little by little; let go halfway and it falls to the nearest side
    if (small.matches || time.tall() || e.target.closest('.v-d') && !e.ctrlKey) return; const id = S.focus || e.target.closest('.v')?.dataset.app; if (!id) return; e.preventDefault(); const z = Math.max(0, Math.min(1, S.z - e.deltaY * .0022)); if (!S.focus && z <= 0) return;
    S.z = z; S.focus = z > 0 ? id : null; S.now = S.to = target(id, z); arrange(); if (z > .55) pane.enter(id, S.box[id]); else pane.leave(S.box[id]); wake(); clearTimeout(wheelEnd); wheelEnd = setTimeout(() => { if (S.z > .4) open(id); else { pane.leave(S.box[id]); go(id, 0); S.focus = null; remember(); } }, 170);
  }, {passive: false});
  root.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); back(); return; } const b = e.target.closest?.('.v-abre'); if (!b || !S.now || !e.key.startsWith('Arrow') || small.matches) return; const to = next(S.now, b.parentElement.dataset.app, e.key); if (to) { e.preventDefault(); b.tabIndex = -1; const n = S.box[to].firstChild; n.tabIndex = 0; n.focus({preventScroll: true}); }
  });
  side.addEventListener('click', e => { const b = e.target.closest('[data-do]'); if (b) act(b); });
  root.addEventListener('click', e => { const a = e.target.closest('[data-a]')?.dataset.a; if (a === 'full') { if (document.fullscreenElement) document.exitFullscreen(); else root.requestFullscreen?.(); } if (a === 'theme') { const l = !day(); document.documentElement.dataset.theme = l ? 'light' : 'dark'; try { localStorage.setItem('hub.theme', l ? 'light' : 'dark'); } catch (_) { /* this page only */ } dispatchEvent(new CustomEvent('hub:theme')); } });
  // Full screen it is read from across the room: larger, and with nothing to press until a hand comes near.
  const far = () => { const on = !!opts.screen || document.fullscreenElement === root; root.classList.toggle('lejos', on); S.far = on; requestAnimationFrame(size); }; document.addEventListener('fullscreenchange', far);
  const hand = () => { if (!S.far) return; root.classList.add('mano'); clearTimeout(hand.t); hand.t = setTimeout(() => root.classList.remove('mano'), 4000); }; root.addEventListener('pointermove', hand, {passive: true}); root.addEventListener('pointerdown', hand, {passive: true});
  const themed = () => { time.draw(); wake(); }, ready = () => { for (const id in S.box) S.box[id]._k = ''; paintAll(); }, ro = new ResizeObserver(size); [root, stage, time.canvas].forEach(n => ro.observe(n));      // the strip unfolds little by little, and the house gives way addEventListener('hub:theme', themed); document.addEventListener('visibilitychange', seen); document.addEventListener('hoard-gestures', ready, {once: true});
  if (opts.screen) document.documentElement.requestFullscreen?.().catch(() => {}); drawn(); connect(); const self = {S, open, back, time, light: () => light, close() { clearInterval(beat); source?.close(); source = null; ro.disconnect(); document.removeEventListener('visibilitychange', seen); document.removeEventListener('fullscreenchange', far); clearTimeout(hand.t); document.removeEventListener('hoard-gestures', ready); removeEventListener('hub:theme', themed); cancelAnimationFrame(raf); root.replaceChildren(); root.className = ''; }}; window.hoardMap = self; return self;
}
