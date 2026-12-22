// What an open window of the map holds: an app at work, its things and who it talks to; one thing, whole, with where it came from;
// or who is using the model, Faustus, the Agora or a machine. Data: /api/map/app, /api/things and /api/materials/lineage.
import {api, esc, hour, icon, L, num, tr, when} from '/ui/desk_text.js';
import {bar, gb, glue, ratioOf, span} from '/ui/map.js';

const line = (text, detail = '', more = '') => `<div class="hace"><b>${esc(text)}</b><small>${esc(detail)}</small>${more}</div>`;
const btn = (a, t, cls = '') => `<button class="h-btn ${cls}" type="button" data-in="${a}">${esc(t)}</button>`;

export function inside({S, root, called, title, verb, clock, times, shares, small, close, open, note, gestures, trail}) {
  const cur = {id: null, box: null, uri: null, info: null, things: null, line: null, scroll: 0, at: 0};
  const app = () => S.shot.places[cur.id], isApp = () => cur.id && !['faustus', 'hub', 'agora', 'model'].includes(cur.id) && !S.shot.machines.some(m => m.id === cur.id);

  function enter(id, box, uri = null) {
    if (cur.id === id && cur.box === box && box.classList.contains('abierta')) { if (uri && uri !== cur.uri) look(uri); return; }
    if (cur.box && cur.box !== box) leave(cur.box); Object.assign(cur, {id, box, uri: null, info: null, things: null, line: null, at: 0}); box.classList.add('abierta'); root.classList.add('abre'); const d = document.createElement('div'); d.className = 'v-d'; d.setAttribute('role', 'region'); d.tabIndex = -1; box.append(d); d.onclick = click; draw(); requestAnimationFrame(() => { d.style.opacity = ''; if (!root.contains(document.activeElement) || box.contains(document.activeElement)) d.focus({preventScroll: true}); }); load(); if (uri) look(uri);
  }
  function leave(box) { if (!box) return; box.classList.remove('abierta'); root.classList.remove('abre'); box.querySelector('.v-d')?.remove(); box._k = ''; if (cur.box === box) { cur.id = cur.box = cur.uri = null; } }
  function back() { if (!cur.uri) return false; cur.uri = null; cur.line = null; trail(null); draw(); return true; }
  async function load() {
    const id = cur.id; if (!isApp() && id !== 'hub') return; cur.at = Date.now(); const [info, things] = await Promise.all([api('/api/map/app?id=' + encodeURIComponent(id)), id === 'hub' ? null : api('/api/things?limit=60&app=' + encodeURIComponent([id, ...(app()?.parts || []).map(p => p.id)].join(',')))]);
    if (cur.id !== id) return; cur.info = info.ok ? info : null; cur.things = things?.ok ? things : cur.things; draw();
  }
  async function look(uri) {
    cur.uri = uri; cur.line = null; draw(); const [one, lin] = await Promise.all([api('/api/things/one?uri=' + encodeURIComponent(uri)), api('/api/materials/lineage?uri=' + encodeURIComponent(uri))]); if (cur.uri !== uri) return; cur.line = {one: one.thing, from: lin.from || [], made: lin.made || []};
    const path = [...chain(cur.line.from, 'source', 'from').reverse(), uri, ...chain(cur.line.made, 'result', 'made')].map(u => homeOf(u)).filter((p, i, l) => p && p !== l[i - 1]); if (path.length > 1) trail({path}); draw();
  }
  const chain = (rows, end, deeper) => { const out = []; let at = rows[0]; while (at) { if (at[end]?.uri) out.push(at[end].uri); at = at[deeper]?.[0]; } return out; };
  const homeOf = u => { const a = /^hoard:\/\/([a-z0-9_-]+)/.exec(u || '')?.[1]; return S.shot.places[a] ? a : Object.keys(S.shot.places).find(k => S.shot.places[k].parts?.some(p => p.id === a)) || null; };

  // -- drawing ------------------------------------------------------------------------------------------------------------------------------------
  function draw() {
    const d = cur.box?.querySelector('.v-d'); if (!d) return; const html = cur.uri ? thing() : isApp() ? work() : other(); if (d._h === html) return; const keep = [...d.querySelectorAll('[data-roll]')].map(n => [n.dataset.roll, n.scrollTop]); d._h = html; d.innerHTML = html; keep.forEach(([k, y]) => { const n = d.querySelector(`[data-roll="${k}"]`); if (n) n.scrollTop = y; }); d.setAttribute('aria-label', d.querySelector('h2')?.textContent || '');
  }
  const top = (name, state, buttons) => `<header>${cur.uri ? `<button class="h-btn h-btn-0 h-btn-i" type="button" data-in="back" aria-label="${tr('Volver', 'Back')}">${icon('left')}</button>` : ''}<h2>${esc(name)}</h2><span class="est">${esc(state)}</span>${buttons}<button class="h-btn h-btn-0 h-btn-i" type="button" data-in="close" aria-label="${tr('Cerrar la ventana', 'Close the window')}">${icon('x')}</button></header>`;
  function now(p) {
    const items = p.work.map(w => {
      const t = w.k === 'step' || w.k === 'call' ? L(w.text) : w.k === 'agent' ? tr(`${w.who} la está cambiando`, `${w.who} is changing it`) : w.x || tr('Usa la gráfica', 'Uses the GPU'), sub = [w.k === 'step' || w.k === 'agent' ? w.x : w.k === 'call' ? tr('para ', 'for ') + called(w.for) : '', w.gpu != null ? `${tr('gráfica', 'GPU')} ${w.gpu}` : '', w.state === 'queued' ? tr('en cola', 'queued') : ''].filter(Boolean).join(', ');
      return line(t, w.state === 'queued' ? '' : span(clock() - (w.since || clock())), `${sub ? `<small>${esc(sub)}</small>` : ''}${w.p != null ? bar(w.p, false) : ''}`);
    });
    if (p.bad) items.unshift(`<div class="hace"><b class="mal">${esc(L(p.bad.text))}</b>${p.bad.e ? `<small style="grid-column:1/-1">${esc(p.bad.e)}</small>` : ''}<div class="bot">${p.bad.away && p.launch ? btn('start', tr('Encender', 'Start'), 'h-btn-s') : ''}${p.bad.ids?.length ? btn('again', tr('Reintentar', 'Try again'), 'h-btn-s') : ''}${btn('log', tr('Ver el registro', 'See the log'), 'h-btn-s')}</div></div>`);
    return items.join('');
  }
  function waits() {
    const mine = S.shot.waiting.filter(w => w.app === cur.id).map(w => line(L(w.xl) || w.x, L(w.kind), L(w.sub) ? `<small class="bajo">${esc(L(w.sub))}</small>` : ''));
    return (mine.length ? `<h3>${tr('Te espera', 'Waits for you')}</h3>${mine.join('')}` : '');
  }
  function talks() {
    const by = new Map(); for (const c of cur.info?.calls || []) { const k = `${c.way}|${c.with}`, r = by.get(k) || {...c, n: 0, bad: 0, tools: []}; r.n += c.n; r.bad += c.bad; r.why ||= c.why; r.tools.push(c); by.set(k, r); } if (!by.size) return '';
    const count = r => !r.bad ? times(r.n) : r.bad === r.n ? tr(`${num(r.n)} sin respuesta`, `${num(r.n)} unanswered`) : tr(`${num(r.bad)} de ${num(r.n)} fallan`, `${num(r.bad)} of ${num(r.n)} fail`);
    return `<h3>${tr('Con quién habla', 'Who it talks to')}<small>${tr('últimas 24 h', 'last 24 h')}</small></h3>${[...by.values()].slice(0, 16).map(r => { const names = [...new Set(r.tools.sort((a, b) => b.n - a.n).map(t => verb(t.tool)))].slice(0, 4).join(', '); return `<div class="hace" title="${esc(r.tools.map(t => `${t.tool} ${t.n}`).join(', '))}"><b>${esc(glue(r.way === 'in' ? tr('Le pide ', 'Asked by ') + called(r.with) : tr('Pide a ', 'Asks ') + called(r.with)))}</b><small class="${r.bad ? 'mal' : ''}">${count(r)}</small><small class="bajo">${esc(names)}${r.bad && r.why ? `. ${esc(L(r.why))}` : ''}</small></div>`; }).join('')}`;
  }
  function work() {
    const p = app(), room = (cur.box?.clientWidth || 700) * .62; if (!p) return ''; const up = ['running', 'starting', 'asleep'].includes(p.state), many = cur.things?.total ?? p.count ?? 0, list = cur.things?.things?.map(t => ({u: t.uri, x: t.title, w: t.type, r: t.aspect, s: t.summary, t: t.updated, stale: t.stale, o: t.made_from?.outdated})) || (p.things || []).map(t => ({...t, t: t.t}));
    const state = p.state === 'starting' ? tr('Se está encendiendo', 'Starting') : p.state === 'asleep' ? tr('En reposo, se carga al usarla', 'Asleep, it loads when used') : up ? tr(`En marcha en ${p.where === 'PC' ? 'el PC' : p.where}`, `Running on ${p.where === 'PC' ? 'the PC' : p.where}`) : p.stopped ? tr('La cerraste tú', 'You closed it') : tr('Cerrada', 'Closed'), done = (cur.info?.jobs || []).filter(j => ['done', 'failed'].includes(j.status)).slice(0, 6), going = now(p);
    return top(p.name, [state, ...(p.parts || []).map(x => x.name)].join(', '), (up ? (p.stop ? btn('stop', tr('Apagar', 'Turn off')) : '') : p.launch ? btn('start', tr('Encender', 'Start')) : '') + btn('open', tr('Abrir', 'Open') + ' ' + p.name, 'h-btn-1')) +
      `<div class="v-c"><div data-roll="a"><h3>${tr('Ahora', 'Now')}</h3>${going || `<div class="hace"><small>${tr('Nada en marcha', 'Nothing under way')}</small></div>`}${waits()}${done.length ? `<h3>${tr('Hecho hace poco', 'Done lately')}</h3>${done.map(j => `<div class="hace"><b class="${j.status === 'failed' ? 'mal' : ''}">${esc(j.title)}</b><small>${j.finished_ts ? hour(j.finished_ts) : ''}</small>${j.error ? `<small style="grid-column:1/-1" class="mal">${esc(j.error)}</small>` : ''}</div>`).join('')}` : ''}${talks()}</div>
      <div data-roll="b"><h3>${tr('Cosas', 'Things')}<small>${many ? num(many) : ''}</small></h3>${list.length ? `<div class="cosas">${list.slice(0, 40).map(t => { const h = Math.round(list.length < 5 ? Math.max(96, Math.min(180, room / 3.2)) : list.length < 11 ? Math.max(96, Math.min(140, room / 4)) : 104), w = Math.round(Math.min(h * 2.2, h * ratioOf(t))); return `<button type="button" data-u="${esc(t.u)}" data-hoard-thing="${esc(t.u)}" data-hoard-type="${esc(t.w)}" data-hoard-title="${esc(t.x)}" style="width:${Math.max(w, 96)}px"><hoard-preview small fill uri="${esc(t.u)}" style="width:${w}px;height:${Math.round(Math.min(h, w / Math.max(.6, ratioOf(t))))}px"></hoard-preview><span>${esc(t.x)}</span><small>${t.o ? tr('Su origen ha cambiado', 'Its origin has changed') : esc(when(t.t))}</small></button>`; }).join('')}</div>` : `<div class="hace"><small>${up ? tr('Todavía no guarda nada que enseñar', 'It keeps nothing to show yet') : tr('Se verán al encenderla', 'They show once it is on')}</small></div>`}</div></div>`;
  }
  const kin = (rows, end, deeper) => rows.length ? `<ul class="linaje">${rows.map(r => { const t = r[end], a = homeOf(t.uri); return `<li><button type="button" ${t.uri ? `data-u="${esc(t.uri)}"` : 'disabled'}><span>${esc(t.title || t.path || '')}</span><small>${esc(a ? title(a) : '')}${end === 'result' && r.outdated ? tr(', viejo', ', outdated') : ''}</small></button>${kin(r[deeper] || [], end, deeper)}</li>`; }).join('')}</ul>` : '';
  function thing() {
    const one = cur.line?.one, made = cur.line?.made || [], from = cur.line?.from || [], name = one?.title || (app()?.things || []).find(t => t.u === cur.uri)?.x || '', late = one?.made_from?.outdated, behind = made.filter(m => m.outdated);
    return top(name, one ? [L(one.type_label), one.app_name?.replace(/['’]s Hoard$| Hoard$/, ''), when(one.updated)].filter(Boolean).join(', ') : '', btn('convert', tr('Convertir en…', 'Turn into…')) + btn('open-thing', tr('Abrir', 'Open'), 'h-btn-1')) +
      `<div class="una"><div class="ver"><hoard-preview uri="${esc(cur.uri)}" data-hoard-thing="${esc(cur.uri)}" data-hoard-title="${esc(name)}"></hoard-preview></div><div class="ficha" data-roll="c">${one?.summary ? `<p style="margin:0 0 6px">${esc(one.summary)}</p>` : ''}
      <h3>${tr('De dónde sale', 'Where it comes from')}</h3>${from.length ? kin(from, 'source', 'from') : one?.made_from ? line(one.made_from.title || '') : `<div class="hace"><small>${cur.line ? tr(`Hecho en ${title(cur.id)}`, `Made in ${title(cur.id)}`) : ''}</small></div>`}${late ? `<div class="hace"><b class="mal">${tr('Su origen ha cambiado después', 'Its origin has changed since')}</b><div class="bot">${btn('redo', tr('Rehacer', 'Make again'), 'h-btn-s')}</div></div>` : ''}
      ${made.length ? `<h3>${tr('Qué ha salido de aquí', 'What came out of it')}</h3>${kin(made, 'result', 'made')}${behind.length ? `<div class="hace"><small>${tr(`${behind.length} se ${behind.length === 1 ? 'ha' : 'han'} quedado ${behind.length === 1 ? 'viejo' : 'viejos'}`, `${behind.length} left behind`)}</small></div>` : ''}` : ''}</div></div>`;
  }
  const table = (use, unit) => use.length ? `<div class="barras">${shares(use).slice(0, 10).map(u => `<b>${esc(title(u.who))}</b>${bar(u.share, u !== use[0])}<small>${Math.round(100 * u.share)} %</small><small>${unit(u)}</small>`).join('')}</div>` : `<div class="hace"><small>${tr('Nadie lo ha usado', 'Nobody has used it')}</small></div>`;
  const turns = () => S.shot.turns.length ? S.shot.turns.map(t => `<div class="hace"><b>${esc([title(t.who), t.x].filter(Boolean).join(', '))}</b><small>${t.position ? tr(`${t.position} por delante`, `${t.position} ahead`) : span(clock() - t.since)}</small><div class="bot"><button class="h-btn h-btn-s" type="button" data-in="halt" data-s="${esc(t.id)}">${tr('Parar', 'Stop')}</button></div></div>`).join('') : `<div class="hace"><small>${tr('Nadie le está pidiendo nada', 'Nobody is asking for anything')}</small></div>`;
  const tokens = u => u.tok ? `${num(u.tok / (u.tok > 1e6 ? 1e6 : 1e3), u.tok > 1e6 ? 1 : 0)} ${u.tok > 1e6 ? 'M' : 'k'} tokens` : times(u.n);
  function other() {
    const s = S.shot, id = cur.id;
    if (id === 'model' || id === 'faustus') {
      const m = s.model, f = s.places.faustus, name = id === 'model' ? m.name || tr('Modelo', 'Model') : 'Faustus', state = id === 'model' ? (m.state === 'off' ? tr('Apagado', 'Off') : m.busy ? tr(`${m.busy} a la vez${m.waiting ? `, ${m.waiting} en espera` : ''}`, `${m.busy} at once${m.waiting ? `, ${m.waiting} waiting` : ''}`) : tr('Libre', 'Free')) : f.state === 'down' ? tr('Apagado', 'Off') : tr(`En marcha en ${f.where === 'PC' ? 'el PC' : f.where}`, `Running on ${f.where === 'PC' ? 'the PC' : f.where}`);
      return top(name, state, btn('go', id === 'model' ? tr('Abrir Prometheus', 'Open Prometheus') : tr('Abrir Faustus', 'Open Faustus'), 'h-btn-1')) + `<div class="v-c"><div data-roll="a"><h3>${tr('Ahora', 'Now')}</h3>${turns()}${id === 'model' && m.servers.length ? `<h3>${tr('Servidores', 'Servers')}</h3>${m.servers.map(x => line(x.name, x.ok ? (x.tps ? `${num(x.tps)} tokens/s` : tr('encendido', 'on')) : tr('apagado', 'off'), `<small>${esc((x.where || []).join(', '))}</small>`)).join('')}` : ''}</div><div data-roll="b"><h3>${tr('Quién lo usa', 'Who uses it')}<small>${tr('última hora', 'last hour')}</small></h3>${table(m.use.hour, tokens)}<h3>${tr('Hoy', 'Today')}<small>${tr('últimas 24 h', 'last 24 h')}</small></h3>${table(m.use.day, tokens)}</div></div>`;
    }
    if (id === 'agora') {
      const by = {}; for (const a of s.agents) (by[a.space] ||= []).push(a);
      return top(tr('Ágora', 'Agora'), s.agents.length ? tr(`${s.agents.length} trabajando`, `${s.agents.length} at work`) : tr('Nadie trabajando', 'Nobody at work'), btn('go', tr('Abrir el Ágora', 'Open the Agora'), 'h-btn-1')) + `<div style="overflow:auto;padding:0 14px 14px" data-roll="a">${Object.entries(by).map(([k, l]) => `<h3>${esc(k)}</h3>${l.map(a => line(a.title, span(clock() - a.since), `<small>${esc([a.name, a.app ? title(a.app) : ''].filter(Boolean).join(', '))}</small>`)).join('')}`).join('') || `<div class="hace"><small>${tr('Ninguna tarea en marcha', 'No task under way')}</small></div>`}</div>`;
    }
    if (id === 'hub') return top('Hub', tr('Pasa los recados entre apps', 'Passes messages between apps'), btn('go', tr('Abrir el Hub', 'Open the Hub'), 'h-btn-1')) + `<div class="v-c"><div data-roll="a"><h3>${tr('Ahora', 'Now')}</h3>${now(s.places.hub) || `<div class="hace"><small>${tr('Nada en marcha', 'Nothing under way')}</small></div>`}</div><div data-roll="b">${talks()}</div></div>`;
    const m = s.machines.find(x => x.id === id); if (!m) return ''; const here = Object.entries(s.places).filter(([, p]) => ['running', 'starting', 'asleep'].includes(p.state) && (m.id === 'pc' ? p.where === 'PC' : p.where === m.name || p.where?.replace(/\s/g, '').toLowerCase() === m.id));
    return top(m.name, m.on ? tr('Encendida', 'On') : tr('Apagada', 'Off'), S.shot.places.prometheus && m.id !== 'pc' ? btn('go', tr('Abrir Prometheus', 'Open Prometheus'), 'h-btn-1') : btn('go', tr('Ver recursos', 'See resources'), 'h-btn-1')) + `<div class="v-c"><div data-roll="a">${(m.gpus || []).map(g => `<h3>${tr('Gráfica', 'GPU')} ${g.i}</h3>${line(`${gb(g.used)} ${tr('de', 'of')} ${gb(g.total)} GB`, g.by.map(title).join(', '), bar(g.used / g.total))}`).join('')}${m.total ? `<h3>${tr('Memoria', 'Memory')}</h3>${line(`${num(m.used / 2 ** 30)} ${tr('de', 'of')} ${num(m.total / 2 ** 30)} GB`, '', bar(m.used / m.total))}<h3>${tr('Gráfica', 'GPU')}</h3>${line(`${num(m.util || 0)} %`, [m.temp ? `${num(m.temp)} °C` : '', m.watts ? `${num(m.watts)} W` : ''].filter(Boolean).join(', '), bar((m.util || 0) / 100))}` : ''}${(m.serves || []).length ? `<h3>${tr('Sirve', 'Serves')}</h3>${m.serves.map(x => line(x)).join('')}` : ''}</div><div data-roll="b"><h3>${tr('Apps encendidas aquí', 'Apps on here')}<small>${here.length}</small></h3><div class="cosas" style="gap:4px 14px">${here.map(([a, p]) => `<button type="button" data-app-id="${esc(a)}"><span style="margin:0">${esc(p.name)}</span></button>`).join('')}</div></div></div>`;
  }

  // -- hands -----------------------------------------------------------------------------------------------------------------------------------------
  async function click(e) {
    const u = e.target.closest('[data-u]'), b = e.target.closest('[data-in]'), a = e.target.closest('[data-app-id]'); if (a) { open(a.dataset.appId); return; }
    if (u) { const uri = u.dataset.u, to = homeOf(uri); if (to && to !== cur.id) open(to, uri); else look(uri); return; } if (!b) return;
    const id = cur.id, k = b.dataset.in, path = `/api/apps/${encodeURIComponent(id)}/`; if (k === 'close') { cur.uri = null; close(); return; } if (k === 'back') { back(); return; }
    if (k === 'convert') { gestures()?.palette?.({things: [{uri: cur.uri, title: cur.line?.one?.title, type: cur.line?.one?.type}]}); return; } if (k === 'open-thing') { gestures()?.openThing?.({uri: cur.uri}); return; }
    if (k === 'go') { const target = id === 'faustus' ? null : id === 'agora' ? '/#hub/projects' : id === 'hub' ? '/' : id === 'pc' ? '/#hub/resources' : null; if (target) { location.assign(target); return; } if (id === 'faustus') { const st = await api('/api/faustus'); const url = st.remote_url || st.url || S.shot.places.faustus.url; if (url) window.open(url, '_blank', 'noopener'); return; } gestures()?.openApp?.('prometheus'); return; }
    if (k === 'open') { b.disabled = true; await gestures()?.openApp?.(id); b.disabled = false; return; }
    if (k === 'log') { const r = await api(path + 'log'); note(String(r.text || (r.lines || []).slice(-3).join(' ') || tr('El registro está vacío', 'The log is empty')).slice(-300), {ms: 9000}); return; }
    b.disabled = true; const r = k === 'start' ? await api(path + 'start', {}) : k === 'stop' ? await api(path + 'stop', {}) : k === 'again' ? await api('/api/stalled-calls/retry', {app: app()?.bad?.via || id}) : k === 'halt' ? await api('/api/map/stop-run', {session: b.dataset.s}) : k === 'redo' ? await api('/api/materials/redo', {uri: cur.uri}) : {ok: true};
    b.disabled = false; note(r.ok ? {start: tr('Encendiendo', 'Starting'), stop: tr('Apagada', 'Turned off'), again: tr('Se vuelve a intentar', 'Trying again'), halt: tr('Parado', 'Stopped'), redo: tr('Se está rehaciendo', 'Being made again')}[k] : L(r.error) || tr('No se ha podido', 'It could not be done'));
  }
  return {enter, leave, back, news: touched => { if (!cur.id || cur.uri) return; if (!touched || touched.has(cur.id) || ['faustus', 'model', 'agora', 'hub'].includes(cur.id)) draw(); if (touched?.has(cur.id) && Date.now() - cur.at > 6000) load(); }, beat: () => { if (cur.id && !cur.uri) draw(); }, get uri() { return cur.uri; }, small};
}
