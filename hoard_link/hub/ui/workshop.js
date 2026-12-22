/* Hoard Hub: «Sparks» (facet workshop). The Sparks and the heavy jobs are drawn by Prometheus' own module (/workshop/ui.js), the same one its
   page uses on the phone; here go the orders between them: what is wanted, who does it, how it goes, and keeping it or not. Plain DOM, es + en. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const sheet = href => { if (!document.querySelector(`link[href="${href}"]`)) { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = href; document.head.append(link); } };
  sheet('/ui/workshop.css');
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
  const cap = s => s ? s[0].toUpperCase() + s.slice(1) : '';
  const LIVE = ['waiting', 'preparing', 'working', 'collecting'], ASKS = ['delivered', 'conflict', 'tests_failed'];
  let root = null, list = null, layer = null, shared = null, sharing = null, data = null, at = 0, providers = null, back = null, soon = 0, first = null;
  const open = new Set(), whole = new Map(), drawn = new Map();
  const memory = {get: () => { try { return JSON.parse(localStorage.getItem('hub.workshop') || '{}'); } catch { return {}; } }, set: v => { try { localStorage.setItem('hub.workshop', JSON.stringify({...memory.get(), ...v})); } catch { /* private window */ } }};

  const span = s => { s = Math.max(0, Math.round(s)); if (s < 90) return `${s} s`; const m = Math.round(s / 60); return m < 90 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`; };
  const clock = ts => new Date(ts * 1000).toLocaleTimeString(lang() === 'es' ? 'es-ES' : 'en-GB', {hour: 'numeric', minute: '2-digit'});
  const ago = ts => { const s = Date.now() / 1000 - ts; return s < 5 ? tr('ahora mismo', 'just now') : tr(`hace ${span(s)}`, `${span(s)} ago`); };
  const count = (n, es1, es, en1, en) => `${n} ${n === 1 ? tr(es1, en1) : tr(es, en)}`;

  function pickLang(text) {                    // what the Hub also says to agents comes in both languages, on its first line
    const [first, ...rest] = String(text || '').split('\n'), two = first.split(' / ');
    return [two.length === 2 ? two[lang() === 'es' ? 1 : 0] : first, ...rest].join('\n');
  }
  // ------------------------------------------------------------------ what an agent is doing
  function said(w) {
    if (w.moving) return ({keep: tr('integrando', 'integrating'), discard: tr('descartando', 'discarding'), stop: tr('parando', 'stopping'), continue: tr('avisándole', 'telling it')})[w.moving];
    const n = typeof w.commits === 'number' ? w.commits : (w.commits || []).length, commits = n ? count(n, 'commit', 'commits', 'commit', 'commits') : tr('sin commits', 'no commits');
    return ({waiting: w.why ? L(w.why) : tr('en cola', 'queued'), preparing: tr('llevando el código', 'carrying the code'), working: w.doing || tr('trabajando', 'working'), collecting: tr('recogiendo', 'collecting'),
      delivered: tr(`entregado, ${commits}`, `handed in, ${commits}`), conflict: w.error ? pickLang(w.error).split('\n')[0].replace(/\.$/, '') : tr('choca con lo nuevo del PC', 'clashes with the newest code'), tests_failed: tr('las pruebas no pasan', 'the tests do not pass'),
      kept: tr('conservado', 'kept'), discarded: tr('descartado', 'discarded'), stopped: w.why ? L(w.why) : tr('parado', 'stopped'), failed: w.error ? pickLang(w.error).split('\n')[0] : tr('no ha entregado nada', 'it handed in nothing')})[w.state] || w.state;
  }
  const act = (id, what, label, {worker = '', cls = '', off = false} = {}) => `<button type="button" class="h-btn h-btn-s ${cls}" data-do="${what}" data-id="${esc(id)}" data-w="${esc(worker)}"${off ? ' disabled' : ''}>${esc(label)}</button>`;
  function decisions(id, states, worker = '', moving = false) {
    const has = (...s) => states.some(x => s.includes(x)), out = [];
    if (has(...ASKS)) out.push(act(id, 'keep', states.length > 1 && !worker ? tr('Conservar todo', 'Keep all') : tr('Conservar', 'Keep'), {worker, cls: 'h-btn-1', off: moving}));
    if (has(...LIVE)) out.push(act(id, 'stop', states.length > 1 && !worker ? tr('Parar todo', 'Stop all') : tr('Parar', 'Stop'), {worker, off: moving}));
    if (has(...ASKS, 'stopped', 'failed')) out.push(act(id, 'discard', states.length > 1 && !worker ? tr('Descartar todo', 'Discard all') : tr('Descartar', 'Discard'), {worker, cls: 'h-btn-0', off: moving}));
    return out;
  }
  function bar(w) { return w.state === 'working' && w.progress != null ? `<div class="h-prog" role="progressbar" aria-label="${esc(w.name)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(w.progress * 100)}" style="--v:${w.progress}"></div>` : ''; }
  function agent(o, w, alone) {
    const id = `${o.id}/${w.key}`, shown = alone || open.has(id), full = whole.get(o.id)?.workers.find(x => x.key === w.key);
    const name = (w.part || o.title).split('\n')[0], when = LIVE.includes(w.state) ? (w.started ? span(w.seconds) : '') : w.ended ? ago(w.ended) : '';
    const head = alone ? '' : `<button type="button" class="en-cab is-plain" data-do="open" data-id="${esc(id)}" aria-expanded="${shown}"><b>${esc(name)}</b><span class="en-va">${bar(w)}<span title="${esc(said(w))}">${esc(cap(said(w)))}</span></span><small>${esc(w.node_name || '')}</small><time>${esc(when)}</time></button>`;
    return `<li class="en-ag" data-s="${w.state}">${head}${shown ? inside(o, full || w, alone) : ''}</li>`;
  }
  function changed(stat) {                     // git says it in English, once per repository
    const n = {file: 0, insertion: 0, deletion: 0}; for (const m of stat.matchAll(/(\d+) (file|insertion|deletion)s?\b/g)) n[m[2]] += Number(m[1]);
    return [count(n.file, 'fichero', 'ficheros', 'file', 'files'), n.insertion ? tr(`${n.insertion} líneas nuevas`, `${n.insertion} new lines`) : '', n.deletion ? tr(`${n.deletion} quitadas`, `${n.deletion} removed`) : ''].filter(Boolean).join(', ');
  }
  function inside(o, w, alone) {
    const commits = Array.isArray(w.commits) ? w.commits : [], many = o.repos.length > 1, live = LIVE.includes(w.state);
    const about = [w.node_name, w.copies?.length ? w.copies.join(', ') : '', w.started ? (live ? tr(`desde las ${clock(w.started)}`, `since ${clock(w.started)}`) : tr(`${span(w.seconds)} de trabajo`, `${span(w.seconds)} of work`)) : ''].filter(Boolean).join(', ');
    return `<div class="en-det">${about ? `<p class="en-dato">${esc(about)}</p>` : ''}
      ${w.part && w.part.includes('\n') ? `<p class="en-parte">${esc(w.part)}</p>` : ''}
      ${w.error && !live ? `<p class="en-error">${esc(pickLang(w.error))}</p>` : ''}
      ${w.delivery ? `<hoard-preview class="en-entrega" data-texto="${esc(`${o.id}/${w.key}`)}"></hoard-preview>` : ''}
      ${w.shots?.length ? `<div class="en-fotos">${w.shots.map(s => { const u = `/api/workshop/orders/${o.id}/${encodeURIComponent(w.key)}/shots/${encodeURIComponent(s)}`; return `<a href="${u}" target="_blank" rel="noopener"><img loading="lazy" src="${u}" alt="${esc(s.replace(/^\d+-|\.\w+$/g, ''))}"></a>`; }).join('')}</div>` : ''}
      ${commits.length ? `<ul class="en-commits">${commits.map(c => `<li><code>${esc(c.short)}</code><span>${esc(c.subject)}</span>${many ? `<small>${esc(c.repo)}</small>` : ''}</li>`).join('')}</ul>` : ''}
      ${w.stat ? `<details class="en-mas"><summary>${esc(changed(w.stat))}</summary><pre>${esc(w.stat)}</pre></details>` : ''}
      ${w.dirty && !live ? `<p class="en-dato">${esc(tr(`${count(w.dirty, 'fichero', 'ficheros', 'file', 'files')} sin commit, no cuenta`, `${count(w.dirty, 'fichero', 'ficheros', 'file', 'files')} not committed: not counted`))}</p>` : ''}
      ${w.worker && !['kept', 'discarded'].includes(w.state) && !live ? `<form class="en-sigue" data-id="${esc(o.id)}" data-w="${esc(w.key)}"><input class="h-campo" name="message" autocomplete="off" aria-label="${esc(tr('Qué cambiar', 'What to change'))}" placeholder="${esc(tr('Qué cambiar', 'What to change'))}"><button class="h-btn h-btn-s">${esc(['conflict', 'tests_failed'].includes(w.state) ? tr('Que lo arregle', 'Have it fixed') : tr('Que siga', 'Go on'))}</button></form>` : ''}
      <div class="en-acc">${decisions(o.id, [w.state], w.key, !!w.moving).join('')}${w.session ? act(o.id, 'chat', tr('Ver su chat', 'See its chat'), {worker: w.key, cls: 'h-btn-0'}) : ''}${alone && !LIVE.includes(w.state) && !ASKS.includes(w.state) ? act(o.id, 'remove', tr('Quitar de la lista', 'Take off the list'), {cls: 'h-btn-0'}) : ''}</div></div>`;
  }
  function order(o) {
    const alone = o.workers.length === 1, shown = open.has(o.id), live = o.workers.filter(w => LIVE.includes(w.state)), asks = o.workers.filter(w => ASKS.includes(w.state));
    const share = live.length && o.workers.some(w => w.progress != null) ? o.workers.reduce((n, w) => n + (LIVE.includes(w.state) ? w.progress || 0 : 1), 0) / o.workers.length : null;
    const state = alone ? cap(said(o.workers[0])) : [live.length ? tr(`${live.length} en marcha`, `${live.length} going`) : '', asks.length ? tr(`${asks.length} por decidir`, `${asks.length} to decide`) : '',
      ...[['kept', 'conservado', 'conservados', 'kept'], ['discarded', 'descartado', 'descartados', 'discarded'], ['failed', 'sin entregar', 'sin entregar', 'without handing in']].map(([s, uno, es, en]) => { const n = o.workers.filter(w => w.state === s).length; return n ? `${n} ${tr(n === 1 ? uno : es, en)}` : ''; })].filter(Boolean).join(', ');
    const about = [o.repos.join(', '), alone ? o.workers[0].node_name : count(o.workers.length, 'agente', 'agentes', 'agent', 'agents'), o.until && live.length ? tr(`hasta las ${clock(o.until)}`, `until ${clock(o.until)}`) : ''].filter(Boolean).join(', ');
    return `<button type="button" class="en-cab en-enc is-plain" data-do="open" data-id="${esc(o.id)}" aria-expanded="${shown}"><span><b>${esc(o.title)}</b><small>${esc(about)}</small></span>
      <span class="en-va"${asks.length ? ' data-pide' : ''}>${share != null ? `<div class="h-prog" role="progressbar" aria-label="${esc(o.title)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(share * 100)}" style="--v:${share}"></div>` : ''}<span title="${esc(state)}">${esc(state)}</span></span><time>${esc(ago(o.created))}</time></button>
      ${shown ? `<div class="en-cuerpo">${o.goal && o.goal !== o.title ? `<p class="en-parte">${esc(o.goal)}</p>` : ''}<ul>${o.workers.map(w => agent(o, w, alone)).join('')}</ul>${alone ? '' : `<div class="en-acc">${decisions(o.id, o.workers.map(w => w.state), '', o.workers.some(w => w.moving)).join('')}${live.length || asks.length ? '' : act(o.id, 'remove', tr('Quitar de la lista', 'Take off the list'), {cls: 'h-btn-0'})}</div>`}</div>` : ''}`;
  }

  // ------------------------------------------------------------------ drawing: only the orders that changed, and never one where something is being written
  function draw() {
    if (!list) return;
    if (!data) { list.replaceChildren(el('div', 'h-carga', tr('Leyendo', 'Reading'))); return; }
    list.previousSibling.querySelector('h2').textContent = tr('Encargos', 'Orders');
    if (!data.orders.length) { drawn.clear(); list.innerHTML = `<li class="h-vacio"><b>${esc(tr('Aún no hay encargos', 'No orders yet'))}</b></li>`; return; }
    const ids = new Set(data.orders.map(o => o.id));
    for (const node of [...list.children]) if (!ids.has(node.dataset.id)) { drawn.delete(node.dataset.id); node.remove(); }
    data.orders.forEach((o, i) => {
      let node = [...list.children].find(n => n.dataset.id === o.id);
      if (!node) { node = el('li', 'en-fila'); node.dataset.id = o.id; Object.assign(node.dataset, {hoardThing: `hoard://hub/workshop-order/${o.id}`, hoardType: 'task', hoardTitle: o.title}); }
      if (list.children[i] !== node) list.insertBefore(node, list.children[i] || null);
      const html = order(o), field = node.querySelector('.en-sigue input:focus');
      if (drawn.get(o.id) === html || field) return;
      drawn.set(o.id, html);
      const on = node.contains(document.activeElement) ? document.activeElement.dataset : null, unfolded = [...node.querySelectorAll('details')].map(d => d.open), typed = new Map([...node.querySelectorAll('.en-sigue')].map(f => [f.dataset.w, f.message.value]));
      node.dataset.s = o.state; node.innerHTML = html;
      node.querySelectorAll('details').forEach((d, n) => { d.open = !!unfolded[n]; });
      node.querySelectorAll('.en-sigue').forEach(f => { f.message.value = typed.get(f.dataset.w) || ''; });
      if (on?.do) [...node.querySelectorAll('[data-do]')].find(b => b.dataset.do === on.do && b.dataset.id === on.id && b.dataset.w === on.w)?.focus({preventScroll: true});
      node.querySelectorAll('.en-entrega').forEach(p => write(p, o.id));
    });
  }
  let painter = null;
  function write(p, id) {
    const w = whole.get(id)?.workers.find(x => `${id}/${x.key}` === p.dataset.texto);
    if (!w?.delivery) { p.remove(); return; }
    (painter ||= import('/api/family/gestures.js').catch(() => null)).then(() => {
      if (customElements.get('hoard-preview')) p.data = {blocks: [{as: 'text', format: 'markdown', text: w.delivery}]}; else { const pre = el('pre', 'en-texto', w.delivery); p.replaceWith(pre); }
    });
  }
  async function load() {
    at = Date.now();
    const res = await api('/api/workshop').catch(() => null);
    if (res?.ok) {
      data = res;
      const wanted = data.orders.filter(o => open.has(o.id));
      await Promise.all(wanted.map(async o => { const r = await api(`/api/workshop/orders/${o.id}`).catch(() => null); if (r?.ok) whole.set(o.id, r.order); }));
    } else if (!data) data = {orders: [], repos: [], prometheus: {}};
    draw(); share();
    clearTimeout(soon); if (data.orders.some(o => o.workers.some(w => w.moving))) soon = setTimeout(load, 1500);      // a decision is seen as it happens
  }

  // ------------------------------------------------------------------ the part of Prometheus, by its own module
  async function upload(file, tell) {
    const form = new FormData(); form.append('files', file, file.name); tell?.(0.05);
    const res = await fetch('/api/workshop/files', {method: 'POST', body: form}), d = await res.json().catch(() => ({}));
    if (!d.files?.length) throw new Error(d.error || `HTTP ${res.status}`);
    tell?.(1); return d.files[0];
  }
  async function share() {
    if (shared || sharing || !root) return;
    const up = !!data?.prometheus?.sparks;
    if (!up) { machines(data?.prometheus?.code === 'no_workshop' ? tr('Este Prometheus es de antes del taller: actualízalo', 'This Prometheus is older than the workshop: update it') : tr('Prometheus no contesta', 'Prometheus does not answer')); return; }
    sharing = import('/workshop/ui.js').then(m => {
      sheet('/workshop/ui.css');
      const top = root.querySelector('.en-maq'), bottom = root.querySelector('.en-tra');
      let status = null, asked = 0;                                  // both parts read the same status at the same time: one request
      const call = (name, args = {}) => { if (name !== 'workshop_status') return tool(name, args); if (!status || Date.now() - asked > 900) { asked = Date.now(); status = tool(name, args); } return status; };
      const tool = async (name, args) => { const r = await (name === 'workshop_status' ? api('/api/workshop/status') : api('/api/workshop/call', {name, arguments: args})); if (r?.ok === false || r?.error) throw Object.assign(new Error(r?.error || tr('No se pudo', 'It could not be done')), r); return r; };
      const common = {lang: lang(), call, upload, link: u => `/api/workshop/file?u=${encodeURIComponent(u)}`};
      top.replaceChildren(); bottom.replaceChildren();
      const a = m.mount(top, {...common, parts: ['machines']}), b = m.mount(bottom, {...common, parts: ['tasks']});
      shared = {each: f => [a, b].forEach(f)};
    }).catch(() => machines(tr('No se ha podido leer la página de Prometheus', 'Prometheus’ page could not be read'))).finally(() => { sharing = null; });
  }
  function machines(message) {
    const top = root.querySelector('.en-maq'); if (top.dataset.said === message) return; top.dataset.said = message;
    top.innerHTML = `<div class="h-vacio" role="status"><b>${esc(message)}</b><button type="button" class="h-btn" data-do="again">${esc(tr('Reintentar', 'Try again'))}</button></div>`;
  }

  // ------------------------------------------------------------------ a new order
  const parts = goal => { const rows = goal.split('\n').filter(r => /^\s*(?:[-*•–]|\d{1,2}[.)])\s+.{3,}$/.test(r)); return rows.length > 1 ? rows : []; };
  function shut() { layer.replaceChildren(); back?.focus?.({preventScroll: true}); back = null; }
  async function ask(b) {
    if (!data) {                               // on a slow network the button is there before the repositories
      b?.setAttribute('aria-busy', 'true'); toast(tr('Trayendo los repositorios', 'Bringing the repositories')); await first; b?.removeAttribute('aria-busy');
      if (!root?.isConnected || !data || layer.firstChild) return;
    }
    back = document.activeElement;
    const was = memory.get(), used = [...new Set([...(was.repos || []), ...(data?.orders || []).flatMap(o => o.repos)])].filter(r => data.repos.includes(r));
    const names = [...used, ...data.repos.filter(r => !used.includes(r))], chosen = new Set((was.repos || []).filter(r => data.repos.includes(r)).slice(0, 1));
    const ends = data.prometheus?.returns?.at, sparks = (data.prometheus?.sparks || []).filter(s => !s.reserved);
    const veil = el('div', 'h-velo'), form = el('form', 'en-hoja h-suelto');
    form.setAttribute('role', 'dialog'); form.setAttribute('aria-modal', 'true'); form.setAttribute('aria-label', tr('Mandar agentes', 'Send agents')); form.noValidate = true;
    form.innerHTML = `<header><b>${esc(tr('Mandar agentes', 'Send agents'))}</b><button type="button" class="h-btn h-btn-0 h-btn-i" data-x aria-label="${esc(tr('Cerrar', 'Close'))}"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
      <div class="en-campos"><label class="en-que"><span>${esc(tr('Qué quieres', 'What you want'))}</span><textarea class="h-campo" name="goal" rows="7" placeholder="${esc(tr('Pule la ficha de cada obra\n- La portada, más grande\n- Las notas, con teclado', 'Polish the page of each work\n- A bigger cover\n- Notes with the keyboard'))}"></textarea><small>${esc(tr('Cada línea con guion es el encargo de un agente.', 'Each line with a dash is one agent’s part.'))}</small></label>
      <div class="en-repos"><span>${esc(tr('Dónde', 'Where'))}</span><input class="h-campo" type="search" name="find" autocomplete="off" aria-label="${esc(tr('Buscar repositorio', 'Find a repository'))}" placeholder="${esc(tr('Buscar repositorio', 'Find a repository'))}"><div class="en-elige" role="group" aria-label="${esc(tr('Dónde', 'Where'))}"></div></div>
      <details class="en-otros"><summary>${esc(tr('Más detalles', 'More details'))}<span data-dicho></span></summary><div class="en-tres"><label><span>${esc(tr('Agente', 'Agent'))}</span><select class="h-sel" name="provider"></select></label><label><span>${esc(tr('Modelo', 'Model'))}</span><select class="h-sel" name="model"></select></label><label><span>${esc(tr('Esfuerzo', 'Effort'))}</span><select class="h-sel" name="effort"></select></label></div>
      <div class="en-tres"><label data-n><span>${esc(tr('Cuántos', 'How many'))}</span><input class="h-campo" name="agents" type="number" min="1" max="24" value="1"></label><label><span>${esc(tr('Hasta', 'Until'))}</span><input class="h-campo" name="until" type="time" value="${ends ? new Date(ends * 1000 - 9e5).toTimeString().slice(0, 5) : ''}"></label><label><span>${esc(tr('Máquina', 'Machine'))}</span><select class="h-sel" name="node"><option value="">${esc(tr('La más libre', 'The freest'))}</option>${sparks.map(s => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select></label></div>
      <label class="en-que"><span>${esc(tr('Prueba que debe pasar para conservarlo', 'Test that must pass to keep it'))}</span><input class="h-campo en-mono" name="tests" spellcheck="false" autocomplete="off" placeholder="uv run pytest -q tests/test_notes.py"></label><p class="en-dato" data-faltan></p></details>
      <p class="en-donde" aria-live="polite" hidden></p><p class="en-error" role="alert" hidden></p></div>
      <footer><span class="en-resumen" aria-live="polite"></span><button type="button" class="h-btn" data-x>${esc(tr('Cancelar', 'Cancel'))}</button><button class="h-btn h-btn-1">${esc(tr('Mandar', 'Send'))}</button></footer>`;
    veil.onclick = shut; form.querySelectorAll('[data-x]').forEach(b => { b.onclick = shut; });
    form.onkeydown = e => {
      if (e.key === 'Escape') { e.stopPropagation(); shut(); }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); }
      if (e.key === 'Tab') { const all = [...form.querySelectorAll('button,input,select,textarea')].filter(n => !n.disabled && n.offsetParent), last = all.length - 1, i = all.indexOf(document.activeElement); if (e.shiftKey && i === 0) { e.preventDefault(); all[last].focus(); } else if (!e.shiftKey && i === last) { e.preventDefault(); all[0].focus(); } }
    };
    layer.replaceChildren(veil, form);
    const f = form.elements, pick = form.querySelector('.en-elige'), send = form.querySelector('footer .h-btn-1'), wrong = form.querySelector('p.en-error');
    const few = () => { const q = f.find.value.trim().toLowerCase(), shown = q ? names.filter(n => n.includes(q)) : [...new Set([...chosen, ...names])].slice(0, 9); pick.innerHTML = shown.slice(0, 18).map(n => `<button type="button" class="h-btn h-btn-s" data-r="${esc(n)}" aria-pressed="${chosen.has(n)}">${esc(n)}</button>`).join('') || `<small>${esc(tr('Ninguno', 'None'))}</small>`; };
    const sum = () => {
      const p = parts(f.goal.value), n = p.length || Math.max(1, Math.min(24, Number(f.agents.value) || 1)); f.agents.disabled = p.length > 0; if (p.length) f.agents.value = p.length;
      form.querySelector('.en-resumen').textContent = chosen.size ? `${p.length || n === 1 ? count(n, 'agente', 'agentes', 'agent', 'agents') : tr(`${n} agentes haciendo lo mismo`, `${n} agents doing the same`)}, ${[...chosen].join(', ')}` : '';
      send.disabled = f.goal.value.trim().length < 8 || !chosen.size;
      const who = providers?.find(x => x.id === f.provider.value), named = s => s.value ? s.selectedOptions[0]?.textContent : '';
      form.querySelector('[data-dicho]').textContent = [who?.name, named(f.model), named(f.effort), named(f.node) || tr('la más libre', 'the freest'), f.until.value && tr(`hasta las ${f.until.value}`, `until ${f.until.value}`), f.tests.value.trim()].filter(Boolean).join(', ');
      where(n);
    };
    // before sending: which Spark it goes to (as workshop_orders.py chooses it), how long until it starts, and what happens with what it hands in
    const free = s => s.memory?.available || 0, prepared = new Map(), waits = (data?.orders || []).flatMap(o => o.workers.filter(w => w.started > o.created).map(w => w.started - o.created)).sort((a, b) => a - b);
    const usual = waits.length ? tr(` en unos ${span(waits[waits.length >> 1])}`, ` in about ${span(waits[waits.length >> 1])}`) : tr(' en cuanto llega el código', ' as soon as the code is there');
    const where = n => {
      const can = sparks.filter(s => !f.node.value || s.id === f.node.value), shops = can.filter(s => s.mode === 'workshop').sort((a, b) => (a.agents || 0) - (b.agents || 0) || a.id.localeCompare(b.id));
      const loose = can.filter(s => s.mode === 'free').sort((a, b) => (a.working || 0) - (b.working || 0) || free(b) - free(a) || a.id.localeCompare(b.id))[0], names = shops.slice(0, n).map(s => s.name);
      const say = !can.length ? tr('Prometheus no contesta: el encargo espera a que vuelva.', 'Prometheus does not answer: the order waits until it is back.')
        : shops.length ? (names.length > 1 ? tr(`Se reparten entre ${names.slice(0, -1).join(', ')} y ${names.at(-1)}`, `They are shared among ${names.slice(0, -1).join(', ')} and ${names.at(-1)}`) + tr(` y empiezan${usual}.`, ` and start${usual}.`) : tr(`Va a ${names[0]} y empieza${usual}.`, `It goes to ${names[0]} and starts${usual}.`))
          : loose ? tr(`Antes se prepara ${loose.name}${prepared.get(loose.id) ? `, unos ${span(prepared.get(loose.id))}` : ''}. No se descarga nada.`, `${loose.name} is prepared first${prepared.get(loose.id) ? `, about ${span(prepared.get(loose.id))}` : ''}. Nothing is unloaded.`)
            : tr('El modelo ocupa las Sparks: el encargo espera a que pases una a taller.', 'The model holds the Sparks: the order waits until you turn one into a workshop.');
      const note = form.querySelector('.en-donde'); note.hidden = false;
      note.innerHTML = [say, tr('Lo que entregue no toca el PC hasta que lo conserves.', 'What it hands in does not touch the PC until you keep it.')].map(x => `<span>${esc(x)}</span>`).join('');
      if (!shops.length && loose && !prepared.has(loose.id)) { prepared.set(loose.id, 0); api('/api/workshop/call', {name: 'workshop_plan', arguments: {action: 'open', nodes: [loose.id]}}).catch(() => null).then(p => { if (p?.seconds && form.isConnected) { prepared.set(loose.id, p.seconds); sum(); } }); }
    };
    form.onchange = sum;
    pick.onclick = e => { const b = e.target.closest('[data-r]'); if (!b) return; chosen.has(b.dataset.r) ? chosen.delete(b.dataset.r) : chosen.add(b.dataset.r); b.setAttribute('aria-pressed', chosen.has(b.dataset.r)); sum(); };
    f.find.oninput = few; f.find.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); pick.querySelector('[data-r]')?.click(); } };
    f.goal.oninput = f.agents.oninput = sum;
    const options = (select, rows, value) => { select.innerHTML = rows.map(([v, n, off]) => `<option value="${esc(v)}"${off ? ' disabled' : ''}>${esc(n)}</option>`).join(''); if (rows.some(r => r[0] === value && !r[2])) select.value = value; };
    const EFFORT = {minimal: ['Mínimo', 'Minimal'], low: ['Bajo', 'Low'], medium: ['Medio', 'Medium'], high: ['Alto', 'High'], xhigh: ['Muy alto', 'Very high'], max: ['Máximo', 'Maximum'], ultra: ['Ultra', 'Ultra']}, usualOne = tr('El de siempre', 'The usual');
    const models = keep => { const p = providers?.find(x => x.id === f.provider.value); options(f.model, [['', usualOne], ...(p?.models || []).filter(m => m.id !== 'default').map(m => [m.id, m.name])], keep ? was.model : ''); efforts(keep); };
    const efforts = keep => { const p = providers?.find(x => x.id === f.provider.value), m = p?.models.find(x => x.id === f.model.value) || p?.models.find(x => x.id === p.model), rows = (m?.efforts || []).map(x => typeof x === 'string' ? [x, EFFORT[x] ? tr(...EFFORT[x]) : x] : [x.id || x.value, x.name || x.id || x.value]).filter(x => x[0] !== 'default'); options(f.effort, [['', usualOne], ...rows], keep ? was.effort : ''); f.effort.disabled = f.effort.options.length < 2; };
    f.provider.onchange = () => models(false); f.model.onchange = () => efforts(false);
    few(); sum(); options(f.provider, [['', tr('Mirando quién puede', 'Seeing who can')]], ''); f.goal.focus();
    const able = () => api('/api/workshop/providers').catch(() => null).then(r => {
      if (!form.isConnected) return; wrong.hidden = true;
      if (!r?.providers && !providers?.length) {                 // the Hub is starting again: that is not the same as nobody being signed in
        wrong.hidden = false; wrong.textContent = r?.error ? pickLang(r.error) : tr('El Hub no contesta. Se vuelve a preguntar solo.', 'The Hub does not answer. It is asked again by itself.'); setTimeout(able, 3000); return;
      }
      providers = r?.providers || providers;
      options(f.provider, providers.map(p => [p.id, p.ready ? p.name + (p.left != null ? tr(`, queda el ${p.left} %`, `, ${p.left} % left`) : '') : `${p.name}: ${tr('no puede ahora', 'not available now')}`, !p.ready || p.left === 0]), was.provider || 'claude'); models(true); sum();
      form.querySelector('[data-faltan]').innerHTML = providers.filter(p => !p.ready && p.step).map(p => esc(`${p.name}: ${L(p.step)}`)).join('<br>');
      if (!providers.some(p => p.ready)) { wrong.hidden = false; wrong.textContent = r?.error || tr('Ningún agente tiene la sesión iniciada en este PC. Abre uno e inicia sesión una vez.', 'No agent is signed in on this PC. Open one and sign in once.'); }
    });
    able();
    form.onsubmit = async e => {
      e.preventDefault(); if (send.disabled) return; send.disabled = true; wrong.hidden = true;
      const body = {goal: f.goal.value, repos: [...chosen], agents: Number(f.agents.value) || 1, provider: f.provider.value || 'claude', model: f.model.value, effort: f.effort.value, until: f.until.value || null, node: f.node.value, tests: f.tests.value};
      const res = await api('/api/workshop/orders', body).catch(error => ({ok: false, error: String(error)}));
      if (!res?.ok) { wrong.hidden = false; wrong.textContent = pickLang(res?.error) || tr('No se pudo mandar', 'It could not be sent'); send.disabled = false; return; }
      memory.set({repos: [...chosen], provider: body.provider, model: body.model, effort: body.effort}); open.add(res.order.id); shut(); toast(tr('Mandado', 'Sent'), 'ok'); load();
    };
  }

  // ------------------------------------------------------------------ what is pressed
  async function decide(b, extra = {}) {
    b.disabled = true;
    const res = await api(`/api/workshop/orders/${b.dataset.id}/${b.dataset.do}`, {worker: b.dataset.w || '', ...extra}).catch(error => ({ok: false, error: String(error)}));
    if (!res?.ok) toast(pickLang(res?.error) || tr('No se pudo', 'It could not be done'), 'err');
    drawn.delete(b.dataset.id); await load(); setTimeout(load, 1500);
  }
  function press(e) {
    const b = e.target.closest('[data-do]'); if (!b || b.closest('.en-maq, .en-tra') && b.dataset.do !== 'again') return;
    const what = b.dataset.do, id = b.dataset.id;
    if (what === 'new') ask(b);
    else if (what === 'again') { delete root.querySelector('.en-maq').dataset.said; load(); }
    else if (what === 'open') { const top = id.split('/')[0]; open.has(id) ? open.delete(id) : open.add(id); if (open.has(top) && !whole.has(top)) load(); else draw(); }
    else if (what === 'brief') fetch(`/api/workshop/brief?lang=${lang()}`).then(r => r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))).then(t => navigator.clipboard.writeText(t)).then(() => toast(tr('Copiadas: pégalas en cualquier chat', 'Copied: paste them in any chat'), 'ok')).catch(error => toast(String(error.message || error), 'err'));
    else if (what === 'chat') location.hash = '#hub/agora';
    else if (what === 'discard') confirm(b);
    else if (['keep', 'stop', 'remove'].includes(what)) decide(b);
  }
  function confirm(b) {
    const o = data.orders.find(x => x.id === b.dataset.id), rows = o.workers.filter(w => !b.dataset.w || w.key === b.dataset.w), n = rows.reduce((s, w) => s + (typeof w.commits === 'number' ? w.commits : (w.commits || []).length), 0);
    if (!n) { decide(b); return; }
    back = b; const veil = el('div', 'h-velo'), box = el('form', 'h-dialogo h-suelto'); box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true');
    box.innerHTML = `<h2>${esc(tr('¿Descartar?', 'Discard?'))}</h2>${esc(tr(`Se borra ${count(rows.length, 'su copia', 'copias', '', '')} con ${count(n, 'commit', 'commits', '', '')}. No se puede deshacer.`, `${count(rows.length, '', '', 'copy', 'copies')} with ${count(n, '', '', 'commit', 'commits')} will be deleted. It cannot be undone.`))}<div class="h-pie"><button type="button" class="h-btn">${esc(tr('Cancelar', 'Cancel'))}</button><button class="h-btn h-btn-x h-lleno">${esc(tr('Descartar', 'Discard'))}</button></div>`;
    veil.onclick = shut; box.querySelector('.h-btn').onclick = shut; box.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); shut(); } };
    box.onsubmit = e => { e.preventDefault(); shut(); decide(b); };
    layer.replaceChildren(veil, box); box.querySelector('.h-btn').focus();
  }
  function build() {
    root.innerHTML = `<div class="en-maq"></div><section class="en"><div class="en-sec"><h2>${esc(tr('Encargos', 'Orders'))}</h2><button type="button" class="h-btn h-btn-0" data-do="brief" title="${esc(tr('Las instrucciones del taller, al día, para un chat que no tenga las herramientas del Hub', 'The workshop’s instructions, up to date, for a chat without the Hub’s tools'))}">${esc(tr('Copiar instrucciones', 'Copy instructions'))}</button><button type="button" class="h-btn" data-do="new">${esc(tr('Mandar agentes', 'Send agents'))}</button></div><ul class="en-lista"></ul></section><div class="en-tra"></div><div class="en-capa"></div>`;
    list = root.querySelector('.en-lista'); layer = root.querySelector('.en-capa'); drawn.clear(); draw();
  }
  H.register('workshop', {
    placement: 'tab', label: {es: 'Sparks', en: 'Sparks'}, order: 7,
    copilot: {context: () => ({active_objects: [...open].filter(id => !id.includes('/')).map(id => ({type: 'workshop_order', id})), view: {section: 'workshop'}, pending_forms: []}), refresh: load},
    mount(container) {
      root = el('div', 'en-pagina'); container.replaceChildren(root); build();
      root.addEventListener('click', press);
      root.addEventListener('submit', e => { const f = e.target.closest('.en-sigue'); if (!f) return; e.preventDefault(); const b = f.querySelector('button'); Object.assign(b.dataset, {do: 'continue', id: f.dataset.id, w: f.dataset.w}); const message = f.message.value; f.message.blur(); f.message.value = ''; decide(b, {message}); });
      bus.addEventListener('lang', () => { shared?.each(m => m.setLang(lang())); const keep = shared && [root.querySelector('.en-maq'), root.querySelector('.en-tra')]; build(); if (keep) { root.querySelector('.en-maq').replaceWith(keep[0]); root.querySelector('.en-tra').replaceWith(keep[1]); } });
      first = load();
    },
    load, tick: () => { if (Date.now() - at > (!data?.prometheus?.sparks || data.orders?.some(o => o.state === 'working') ? 4000 : 15000)) load(); },
  });
})();
