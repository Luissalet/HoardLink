/* Hoard Hub status: Faustus, the Hoards and the GPUs on every page, the Hoards status table and the
   compact launcher. Everything is drawn from the snapshot app.js already polls (/api/apps every 5 s)
   and the GPU lease poll, so this file adds no requests of its own. */
(() => {
  'use strict';
  const es = () => (window.hubLang ? window.hubLang() : (localStorage.getItem('hub.lang') || navigator.language || 'en')).startsWith('es');
  const tr = (spanish, english) => es() ? spanish : english;
  const node = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = text; return n; };
  const gb = mb => (mb / 1024).toFixed(1);
  let snap = null, apps = [], busy = new Set(), fPending = new Set(), batchBusy = false, gpu = null;
  const mounts = new Set();
  const STATES = {running: ['En marcha', 'Running'], starting: ['Arrancando', 'Starting'], unknown: ['Comprobando', 'Checking'], foreign: ['Puerto ocupado', 'Port busy'], down: ['Parada', 'Stopped'], unavailable: ['No disponible', 'Unavailable']};
  const stateOf = app => app.state === 'down' && !app.launchable ? 'unavailable' : app.state;
  const stateText = state => tr(...(STATES[state] || [state, state]));
  const place = where => String(where || '').replace(/^spark\s*(\d)/i, 'Spark $1');
  const stateSaid = app => app.where ? stateText(app.state === 'down' ? 'down' : stateOf(app)) + ' · ' + place(app.where) : stateText(stateOf(app));      // stopped on another machine is stopped, not missing here
  const rank = {running: 0, starting: 1, unknown: 2, foreign: 3, down: 4, unavailable: 5};
  const sorted = list => [...list].sort((a, b) => (rank[stateOf(a)] - rank[stateOf(b)]) || a.name.localeCompare(b.name));
  const icon = app => window.hubAppIcon ? window.hubAppIcon(app.id) : '/api/apps/' + encodeURIComponent(app.id) + '/icon';
  function img(app, size) {
    const i = node('img'); i.src = icon(app); i.alt = ''; i.width = i.height = size; i.loading = 'lazy';
    i.onerror = () => { if (!i.src.endsWith('/ui/fallback-icon.svg')) i.src = '/ui/fallback-icon.svg'; };
    return i;
  }
  function tally() {
    const c = {total: apps.length, running: 0, starting: 0, attention: 0, stopped: 0, unavailable: 0};
    for (const a of apps) {
      const s = stateOf(a);
      if (s === 'running') c.running++;
      else if (s === 'starting') { c.starting++; c.attention++; }
      else if (s === 'foreign') c.attention++;
      else if (s === 'unavailable') c.unavailable++;
      else if (s === 'down') c.stopped++;
    }
    return c;
  }
  function faustus() {
    const f = snap?.faustus || {};
    const pl = snap?.placement || {};
    // On a Spark (moved there so the PC can be off) it is not "off": it runs elsewhere and is reached there.
    const elsewhere = pl.location === 'sparks' || pl.job?.running;
    const state = elsewhere ? 'elsewhere' : fPending.has('stop') ? 'stopping' : fPending.has('start') ? 'starting' : f.reachable ? 'running' : f.listening ? 'busy' : 'down';
    // On the Spark: what the Spark itself says (service up and answering), not this PC's empty port.
    const remote = elsewhere && !pl.job?.running ? (f.remote_state || 'starting') : '';
    const node = place(f.where || pl.node || 'Spark');          // another Spark may have gone on with it while its own was off
    const remoteLabel = {running: tr('En marcha en ', 'Running on ') + node, starting: (pl.remote?.checked ? tr('Arrancando en ', 'Starting on ') : tr('Comprobando en ', 'Checking on ')) + node, down: tr('No responde en ', 'Not answering on ') + node};
    const label = {elsewhere: pl.job?.running ? tr('Trasladándose…', 'Moving…') : (remoteLabel[remote] || tr('En ', 'On ') + node), running: tr('En marcha', 'Running'), busy: tr('Ocupado, no responde', 'Busy, not answering'), starting: tr('Arrancando…', 'Starting…'), stopping: tr('Parando…', 'Stopping…'), down: f.available === false ? tr('No instalado', 'Not installed') : tr('Apagado', 'Off')}[state];
    let port = '';
    try { port = f.url ? ':' + new URL(f.url).port : ''; } catch (_) { /* keep empty */ }
    // The dot and border follow the Spark's state while it runs there (is-elsewhere keeps the Spark-only buttons).
    const cls = 'is-' + state + (remote ? ' is-' + remote : pl.job?.running ? ' is-starting' : '');
    return {f, state, label, port, cls, remote};
  }
  // Its own Spark was off and another went on with Faustus and Hermes: which, since when, and what comes next.
  function relayed(pl) {
    const r = pl?.remote?.relay; if (!r) return '';
    const at = new Date(r.since * 1000).toLocaleTimeString(es() ? 'es-ES' : 'en-GB', {hour: '2-digit', minute: '2-digit'}), on = place(r.holder), home = place(r.home);
    if (r.failed) return tr(`La ${home} no responde y la ${on} no pudo seguir con Faustus y Hermes.`, `${home} does not answer and ${on} could not go on with Faustus and Hermes.`);
    const now = tr(`Faustus y Hermes están en la ${on} desde las ${at}.`, `Faustus and Hermes are on ${on} since ${at}.`);
    if (r.planned) return now + ' ' + tr('Vuelven cuando lo digas, desde Prometheus.', 'They come back when you say so, from Prometheus.');
    return now + ' ' + (r.home_on ? tr(`La ${home} ya está encendida y los recupera sola cuando no los uses.`, `${home} is on again and takes them back by itself when they are quiet.`) : shut(pl) ? tr(`La ${home} está apagada: para abrirlos desde aquí hay que encenderla.`, `${home} is off: it has to be switched on to open them from here.`) : tr(`La ${home} está apagada.`, `${home} is off.`));
  }
  const shut = pl => { const r = pl?.remote?.relay; return !!r && !r.home_on && !r.url; };      // they work, at an address nobody can reach from here
  function button(label, cls, onclick, {disabled = false, title = ''} = {}) {
    const b = node('button', cls, label); b.type = 'button'; b.onclick = onclick; b.disabled = disabled; if (title) b.title = title; return b;
  }
  function faustusButtons(compact) {
    const {f, state} = faustus();
    const out = [];
    if (state === 'elsewhere') {
      const url = f.remote_url || snap?.placement?.urls?.faustus;
      if (url && !shut(snap?.placement)) { const open = node('a', 'hub-btn hub-btn-primary', tr('Abrir', 'Open')); open.href = url; open.target = '_blank'; open.rel = 'noopener'; open.title = url; out.push(open); }
      return out;
    }
    if ((f.reachable || f.listening) && f.url) {
      const open = node('a', 'hub-btn hub-btn-primary', tr('Abrir', 'Open')); open.href = f.url; open.target = '_blank'; open.rel = 'noopener';
      open.title = tr('Abrir Faustus en ', 'Open Faustus at ') + f.url; out.push(open);
    }
    const busyNow = fPending.size > 0 || batchBusy;
    if (state === 'down' || state === 'starting') out.push(button(tr('Arrancar', 'Start'), 'hub-btn' + (f.reachable ? '' : ' hub-btn-primary'), () => window.hubFaustus?.('start'), {disabled: busyNow || !f.startable, title: tr('Arrancar Faustus', 'Start Faustus')}));
    if (state === 'running' || state === 'stopping' || state === 'busy') out.push(button(compact ? tr('Parar', 'Stop') : tr('Parar Faustus', 'Stop Faustus'), 'hub-btn hub-btn-danger', () => window.hubFaustus?.('stop'), {disabled: busyNow || !f.stoppable}));
    return out;
  }

  // ---- header status bar ------------------------------------------------------------------------------------
  // The driver already counts allocations made within a lease.
  function gpuUsage(x) {
    const extra = Math.max(0, Math.min(x.total_mb - x.used_mb,
      (x.base_used_mb || 0) + (x.reserved_mb || 0) - x.used_mb));
    const available = x.available_mb == null ? '' : tr(`${gb(x.available_mb)} GiB disponibles`, `${gb(x.available_mb)} GiB available`);
    const labels = (gpu.leases || []).filter(l => l.gpu === x.index).map(l => {
      const owner = apps.find(a => a.id === l.owner)?.name || l.owner;
      const purpose = {'resident speech recognition': tr('dictado', 'dictation'),
        'resident voice synthesis': tr('síntesis de voz', 'speech synthesis')}[l.purpose] || l.purpose;
      return [owner, purpose, `${gb(l.vram_mb)} GiB`].filter(Boolean).join(' · ');
    });
    const title = [`GPU ${x.index} · ${gb(x.used_mb)} / ${gb(x.total_mb)} GiB`, available, ...labels].filter(Boolean).join('\n');
    return {extra, available, labels, title};
  }
  function statusbar() {
    const bar = document.getElementById('hub-statusbar'); if (!bar) return;
    bar.replaceChildren();
    if (!snap) { bar.append(node('span', 'hub-sb-item hub-sb-loading', tr('Consultando estado…', 'Checking status…'))); return; }
    const {state, label, port, cls} = faustus();
    const fz = node('div', 'hub-sb-item hub-sb-faustus ' + cls);
    fz.append(node('span', 'hub-dot'), node('strong', '', 'Faustus'), node('span', 'hub-sb-text', label + ((state === 'running' || state === 'busy') && port ? ' · ' + port : '')));
    fz.append(...faustusButtons(true));
    // Quick switch PC ⇄ Spark (placement.js fills and refreshes it).
    const arrowSlot = node('span', 'hub-sb-placement'); arrowSlot.dataset.placementArrowSlot = '1';
    if (window.HubPlacement?.arrow) arrowSlot.append(window.HubPlacement.arrow());
    fz.append(arrowSlot);
    const c = tally();
    const hoards = node('a', 'hub-sb-item hub-sb-link' + (c.attention ? ' has-attention' : ''));
    hoards.href = '#hub/system'; hoards.title = tr('Estado de los Hoards', 'Hoards status');
    hoards.append(node('span', 'hub-dot ' + (c.running ? 'is-running' : 'is-down')), node('strong', '', `${c.running}/${c.total}`), node('span', 'hub-sb-text', tr('Hoards en marcha', 'Hoards running')));
    if (c.attention) hoards.append(node('span', 'hub-sb-warn', `${c.attention} ⚠`));
    bar.append(fz, hoards);
    if (gpu?.gpus?.length) {
      const g = node('a', 'hub-sb-item hub-sb-link hub-sb-gpu'); g.href = '#hub/system'; g.title = gpu.gpus.map(x => gpuUsage(x).title).join('\n');
      g.append(node('strong', '', 'GPU'));
      for (const x of gpu.gpus) {
        const meter = node('span', 'hub-mini-meter'); const fill = node('span'); fill.style.height = Math.min(100, (x.used_mb + gpuUsage(x).extra) / x.total_mb * 100) + '%'; meter.append(fill); g.append(meter);
      }
      const used = gpu.gpus.reduce((s, x) => s + x.used_mb, 0), total = gpu.gpus.reduce((s, x) => s + x.total_mb, 0);
      g.append(node('span', 'hub-sb-text', `${gb(used)}/${gb(total)} GB`));
      bar.append(g);
    }
    const dot = document.querySelector('.hub-connection-dot'); if (dot) dot.classList.add('is-on');
  }

  // ---- the Sparks, one line each (snapshot.sparks) -----------------------------------------------------------
  const USE = {workshop: ['Taller', 'Workshop'], preparing: ['Preparando el taller', 'Preparing the workshop'], closing: ['Cerrando el taller', 'Closing the workshop'], loading: ['Cargando el modelo', 'Loading the model'], unloading: ['Descargando el modelo', 'Unloading the model']};
  function sparksTile() {
    const data = snap?.sparks, rows = data?.sparks || []; if (!rows.length) return null;
    const tile = node('section', 'hub-tile hub-tile-sparks'), head = node('div', 'hub-tile-head');
    const on = rows.filter(s => s.on).length, whole = b => Math.round(b / 2 ** 30);
    head.append(node('h2', '', 'Sparks'), node('span', 'hub-tile-state', data.checked ? `${on} ${tr('de', 'of')} ${rows.length} ${tr(on === 1 ? 'encendida' : 'encendidas', 'on')}` : tr('Consultando…', 'Checking…')));
    const list = node('div', 'hub-spark-rows');
    for (const s of rows) {
      const state = s.on == null ? 'unknown' : s.on ? 'running' : 'down', row = node('a', 'hub-spark is-' + state); row.href = '#hub/workshop'; row.dataset.spark = s.id;
      const m = s.memory || {}, known = m.used != null && m.total, track = node('span', 'hub-bar');
      if (known) { const u = node('span', 'u'); u.style.width = Math.min(100, m.used / m.total * 100) + '%'; track.append(u); }
      const carries = (s.carries || []).join(', ').replace(/, ([^,]*)$/, tr(' y $1', ' and $1'));
      const work = s.work || {}, late = work.late_s ? work.late_s < 5400 ? `${Math.round(work.late_s / 60)} min` : `${Math.round(work.late_s / 3600)} h` : '';
      const on_it = late ? ` · ${late} ${tr('sin trabajo', 'without work')}` : work.pieces?.length ? ` · ${work.pieces.join(', ')}` : '';
      const use = s.model || (USE[s.mode] ? tr(...USE[s.mode]) + (s.mode === 'workshop' && s.agents ? ` · ${s.agents} ${tr(s.agents === 1 ? 'agente' : 'agentes', s.agents === 1 ? 'agent' : 'agents')}` : '') + on_it : '');
      const says = s.on == null ? tr('Comprobando', 'Checking') : !s.on ? tr('Apagada o sin red', 'Off or out of reach') : [carries, use].filter(Boolean).join(' · ') || tr('Libre', 'Free');
      const figures = s.on ? [s.temp_c != null ? `${Math.round(s.temp_c)} °C` : '', s.cpu != null ? `CPU ${Math.round(s.cpu)} %` : '', s.gpu != null ? `GPU ${Math.round(s.gpu)} %` : '', known ? `${whole(m.used)}/${whole(m.total)} GiB` : ''] : ['', '', '', ''];
      row.title = [place(s.name), says, ...figures.filter(Boolean), s.power_w != null && s.on ? `${Math.round(s.power_w)} W` : ''].filter(Boolean).join('\n');
      row.append(node('span', 'hub-dot is-' + state), node('b', '', place(s.name)), node('span', 'hub-spark-says' + (late && !s.model ? ' is-late' : ''), says), track, ...figures.map((f, i) => node('span', 'hub-gpu-num hub-spark-n' + i + (i === 0 && s.temp_c >= 85 ? ' is-hot' : ''), f)));
      list.append(row);
    }
    tile.append(head, list);
    return tile;
  }

  // ---- home overview ------------------------------------------------------------------------------------------
  function overview(box) {
    box.replaceChildren();
    if (!snap) { box.append(node('p', 'hub-tile-sub', tr('Consultando…', 'Checking…'))); return; }      // nothing read yet is not zero apps nor a Faustus that is off
    const {f, state, label, cls} = faustus();
    const fz = node('section', 'hub-tile hub-tile-faustus ' + cls);
    const head = node('div', 'hub-tile-head'); head.append(node('span', 'hub-dot'), node('h2', '', 'Faustus'), node('span', 'hub-tile-state', label));
    const moving = snap?.placement?.job?.running;
    const sub = state === 'elsewhere' ? (moving ? tr('Cambiando de ubicación junto a Hermes y Prometheus; abajo ves cada paso.', 'Changing place with Hermes and Prometheus; each step shows below.')
      : relayed(snap?.placement) || tr('Corre en la Spark junto a Hermes y Prometheus.', 'Runs on the Spark with Hermes and Prometheus.'))
      : f.reachable ? (f.url || '').replace(/^https?:\/\//, '')
      : f.listening ? tr(`Su puerto sigue abierto (PID ${f.pid}) pero no contesta en 3 s: suele ser un turno largo bloqueándolo. Espera o páralo.`, `Its port is still open (PID ${f.pid}) but it does not answer within 3 s, usually a long turn blocking it. Wait or stop it.`)
      : tr('Tu espacio de trabajo con modelos. Arráncalo desde aquí.', 'Your model workspace. Start it from here.');
    fz.append(head, node('p', 'hub-tile-sub', sub));
    const fa = node('div', 'hub-tile-actions'); fa.append(...faustusButtons(false)); fz.append(fa);
    if (window.HubPlacement) { const slot = node('div', 'hub-tile-placement'); slot.dataset.placementSlot = '1'; slot.append(window.HubPlacement.controls()); fz.append(slot); }

    const c = tally();
    const hz = node('section', 'hub-tile hub-tile-hoards');
    const hh = node('div', 'hub-tile-head'); hh.append(node('span', 'hub-dot ' + (c.running ? 'is-running' : 'is-down')), node('h2', '', 'Hoards'), node('span', 'hub-tile-state', `${c.running} ${tr('de', 'of')} ${c.total} ${tr('en marcha', 'running')}`));
    hz.append(hh);
    const chips = node('div', 'hub-tile-chips');
    const chip = (n, text, cls, filter) => { if (!n) return; const a = node('a', 'hub-count ' + cls); a.href = '#hub/system'; a.onclick = () => { try { localStorage.setItem('hub.status.filter', filter); } catch (_) {} }; a.append(node('b', '', String(n)), document.createTextNode(' ' + text)); chips.append(a); };
    chip(c.running, tr('en marcha', 'running'), 'is-running', 'running');
    chip(c.attention, tr('con incidencias', 'need attention'), 'is-attention', 'attention');
    chip(c.stopped, tr('paradas', 'stopped'), 'is-down', 'stopped');
    chip(c.unavailable, tr('no disponibles', 'unavailable'), 'is-unavailable', 'unavailable');
    hz.append(chips);
    const ha = node('div', 'hub-tile-actions');
    const see = node('a', 'hub-btn', tr('Ver estado', 'View status')); see.href = '#hub/system'; ha.append(see);
    ha.append(button(tr('Arrancar todo', 'Start all'), 'hub-btn', () => window.hubBatch?.('start'), {disabled: batchBusy}));
    hz.append(ha);

    const gz = node('section', 'hub-tile hub-tile-gpu');
    const gh = node('div', 'hub-tile-head'); gh.append(node('h2', '', 'GPU'));
    const leases = (gpu?.leases || []).length, queued = (gpu?.queue || []).length;
    gh.append(node('span', 'hub-tile-state', gpu ? `${leases} ${tr(leases === 1 ? 'reserva' : 'reservas', leases === 1 ? 'lease' : 'leases')}${queued ? ` · ${queued} ${tr('en cola', 'queued')}` : ''}` : tr('Consultando…', 'Checking…')));
    gz.append(gh);
    const bars = node('div', 'hub-gpu-bars');
    for (const x of gpu?.gpus || []) {
      const row = node('a', 'hub-gpu-bar'); row.href = '#hub/system';
      const {extra, available, labels, title} = gpuUsage(x);
      row.title = title;
      const pct = Math.min(100, x.used_mb / x.total_mb * 100), res = extra / x.total_mb * 100;
      const track = node('span', 'hub-bar'); const u = node('span', 'u'); u.style.width = pct + '%'; const r = node('span', 'r'); r.style.width = res + '%'; track.append(u, r);
      row.append(node('b', '', String(x.index)), track, node('span', 'hub-gpu-num', `${gb(x.used_mb)}/${gb(x.total_mb)} GiB`));
      if (labels.length) {
        const detail = node('span', 'hub-gpu-detail');
        detail.append(node('span', 'hub-gpu-free', available));
        for (const label of labels) detail.append(node('span', '', label));
        row.append(detail);
      }
      bars.append(row);
    }
    if (gpu && !(gpu.gpus || []).length) bars.append(node('p', 'hub-tile-sub', tr('Sin GPU NVIDIA detectada.', 'No NVIDIA GPU detected.')));
    gz.append(bars);
    if (leases) gz.append(node('p', 'hub-tile-sub', tr('Azul: en uso · Morado: reserva sin usar', 'Blue: in use · Purple: unused reservation')));
    box.append(fz, hz, gz);
    const sz = sparksTile(); if (sz) box.append(sz);
  }

  // ---- compact launcher -------------------------------------------------------------------------------------
  // ---- app actions: what a person does with an app ---------------------------------------------------------
  const ICONS = {
    window: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
    tab: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    play: '<path d="M7 4.5v15l12-7.5Z"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    restart: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    more: '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>',
    log: '<path d="M6 3h9l4 4v14H6Z"/><path d="M9 11h7M9 15h7M9 7h4"/>',
    folder: '<path d="M3 6h7l2 3h9v10H3Z"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  };
  function svg(name) {
    const n = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    n.setAttribute('viewBox', '0 0 24 24'); n.setAttribute('aria-hidden', 'true'); n.innerHTML = ICONS[name] || ''; return n;
  }
  function iconButton(name, label, onclick, cls = '') {
    const b = node('button', 'hub-ibtn ' + cls); b.type = 'button'; b.title = label; b.setAttribute('aria-label', label);
    b.append(svg(name)); b.onclick = event => { event.stopPropagation(); onclick(event); }; return b;
  }
  const appById = id => apps.find(a => a.id === id);
  const canOpen = a => stateOf(a) === 'running' || (a.launchable && stateOf(a) !== 'unavailable');
  const act = {
    window: a => window.hubOpenApplication?.(a.id),
    // A running app opens in a tab right away (synchronous, so the browser allows it); a stopped one is
    // started by the Hub, which then opens it in the default browser.
    tab: a => {
      if (stateOf(a) === 'running' && a.url) { const w = window.open(a.url, '_blank'); if (w) { try { w.opener = null; } catch (_) { /* cross-origin */ } return; } }
      window.hubAppAction?.(a.id, 'open', {mode: 'browser'}, tr('abierta en el navegador', 'opened in the browser'));
    },
    start: a => window.hubAppAction?.(a.id, 'start'),
    stop: a => window.hubAppAction?.(a.id, 'stop'),
    restart: a => window.hubAppAction?.(a.id, 'restart'),
    closeWindows: a => window.hubAppAction?.(a.id, 'close-windows'),
    log: a => window.hubOpenLog?.(a.id),
    folder: a => window.hubAppFolder?.(a.id),
    copy: a => { try { navigator.clipboard.writeText(a.url); } catch (_) { window.prompt(tr('Dirección', 'Address'), a.url); } },
    details: a => { location.hash = 'hub/apps'; setTimeout(() => window.hubFocusApplication?.(a.id), 0); },
  };
  // The one power control: start what is stopped, stop what runs.
  function powerButton(a) {
    const s = stateOf(a), working = busy.has(a.id) || batchBusy;
    if (s === 'running' || s === 'starting') return iconButton('stop', tr('Parar', 'Stop') + ' ' + a.name, () => act.stop(a), 'is-stop' + (working || (!a.stoppable && s !== 'starting') ? ' is-disabled' : ''));
    if (s === 'down' || (s === 'foreign' && a.port_adaptable)) return iconButton('play', tr('Arrancar sin abrir', 'Start without opening') + ' · ' + a.name, () => act.start(a), 'is-play' + (working || !a.launchable ? ' is-disabled' : ''));
    return null;
  }

  // ---- actions menu (⋯ and right click) ----------------------------------------------------------------------
  let menuEl = null, menuFor = null;
  function closeMenu() { if (menuEl) { menuEl.remove(); menuEl = null; const back = menuFor; menuFor = null; back?.focus?.(); } }
  function openMenu(a, anchor, point) {
    closeMenu();
    const s = stateOf(a), p = a.process, working = busy.has(a.id) || batchBusy;
    const m = node('div', 'hub-menu'); m.setAttribute('role', 'menu'); m.setAttribute('aria-label', a.name);
    const head = node('div', 'hub-menu-head');
    head.append(img(a, 24));
    const t = node('span'); t.append(node('strong', '', a.name));
    t.append(node('small', '', [stateSaid(a) + (s === 'down' && a.launchable ? tr(' · arranca al abrir', ' · starts on open') : ''), a.port ? ':' + a.port : '', p?.uptime_s != null && window.hubFmtUptime ? window.hubFmtUptime(p.uptime_s) : '', p?.rss_mb != null ? Math.round(p.rss_mb) + ' MB' : ''].filter(Boolean).join(' · ')));
    head.append(t); m.append(head);
    if (s === 'unavailable') m.append(node('p', 'hub-menu-note', window.HubDiscovery?.launchMessage(a, es()) || a.launch_reason || tr('No se puede arrancar desde aquí.', 'Cannot be started from here.')));
    const item = (icon, label, fn, {disabled = false, danger = false, hint = ''} = {}) => {
      const b = node('button', 'hub-menu-item' + (danger ? ' is-danger' : '')); b.type = 'button'; b.setAttribute('role', 'menuitem');
      b.disabled = disabled; b.append(svg(icon), node('span', '', label)); if (hint) b.append(node('kbd', '', hint));
      b.onclick = () => { closeMenu(); fn(a); }; m.append(b); return b;
    };
    const sep = () => m.append(node('hr'));
    const opening = '';
    item('window', tr('Abrir en ventana', 'Open in a window') + opening, act.window, {disabled: working || !canOpen(a), hint: tr('Clic', 'Click')});
    item('tab', tr('Abrir en pestaña del navegador', 'Open in a browser tab') + opening, act.tab, {disabled: working || !canOpen(a), hint: tr('Clic central', 'Middle click')});
    if (a.url) item('copy', tr('Copiar dirección', 'Copy address'), act.copy);
    sep();
    if (s === 'down' || (s === 'foreign' && a.port_adaptable)) item('play', s === 'foreign' ? tr('Arrancar en otro puerto', 'Start on another port') : tr('Arrancar sin abrir', 'Start without opening'), act.start, {disabled: working || !a.launchable});
    if (s === 'running') item('restart', tr('Reiniciar', 'Restart'), act.restart, {disabled: working || !a.launchable});
    if (s === 'running' || s === 'starting') item('stop', tr('Parar', 'Stop'), act.stop, {disabled: working || (!a.stoppable && s !== 'starting'), danger: true});
    const wins = (a.windows || []).length;
    if (wins) item('close', tr(`Cerrar sus ventanas (${wins})`, `Close its windows (${wins})`), act.closeWindows, {disabled: working});
    sep();
    item('log', tr('Ver registro', 'View log'), act.log);
    item('folder', tr('Abrir carpeta', 'Open folder'), act.folder);
    item('info', tr('Detalles en Aplicaciones', 'Details in Applications'), act.details);
    document.body.append(m); menuEl = m; menuFor = anchor;
    const r = point ? {left: point.x, bottom: point.y, right: point.x, top: point.y} : anchor.getBoundingClientRect();
    const w = m.offsetWidth, h = m.offsetHeight;
    let x = point ? r.left : r.right - w, y = r.bottom + 4;
    if (y + h > innerHeight - 8) y = Math.max(8, r.top - h - 4);
    x = Math.max(8, Math.min(x, innerWidth - w - 8));
    m.style.left = x + 'px'; m.style.top = y + 'px';
    m.querySelector('.hub-menu-item:not(:disabled)')?.focus();
    m.addEventListener('keydown', event => {
      const items = [...m.querySelectorAll('.hub-menu-item:not(:disabled)')]; const i = items.indexOf(document.activeElement);
      if (event.key === 'ArrowDown') { event.preventDefault(); items[(i + 1) % items.length]?.focus(); }
      if (event.key === 'ArrowUp') { event.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
      if (event.key === 'Tab') closeMenu();
    });
  }
  document.addEventListener('pointerdown', event => { if (menuEl && !menuEl.contains(event.target) && !event.target.closest?.('.hub-ibtn-more')) closeMenu(); }, true);
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && menuEl) closeMenu(); });
  window.addEventListener('scroll', () => { if (menuEl) closeMenu(); }, true);
  window.addEventListener('resize', closeMenu);
  window.addEventListener('hashchange', closeMenu);
  function bindAppGestures(target, id, anchorFor) {
    target.addEventListener('contextmenu', event => { const a = appById(id); if (!a) return; event.preventDefault(); openMenu(a, anchorFor(), {x: event.clientX, y: event.clientY}); });
    target.addEventListener('auxclick', event => { if (event.button !== 1) return; const a = appById(id); if (a && canOpen(a)) { event.preventDefault(); act.tab(a); } });
    target.addEventListener('mousedown', event => { if (event.button === 1) event.preventDefault(); });  // no autoscroll on middle click
    target.addEventListener('keydown', event => { if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) { const a = appById(id); if (a) { event.preventDefault(); openMenu(a, anchorFor()); } } });
  }

  // ---- compact launcher -------------------------------------------------------------------------------------
  function launcher(box) {
    const list = sorted(apps);
    const known = new Map([...box.children].map(n => [n.dataset.id, n]));
    const order = [];
    for (const app of list) {
      let tile = known.get(app.id);
      if (!tile) {
        tile = node('div', 'hub-launch'); tile.dataset.id = app.id;
        const main = node('button', 'hub-launch-main'); main.type = 'button';
        const pic = node('span', 'hub-launch-pic'); pic.append(img(app, 28), node('span', 'hub-dot'));
        main.append(pic, node('span', 'hub-launch-name'));
        main.onclick = () => { const a = appById(tile.dataset.id); if (!a) return; if (stateOf(a) === 'unavailable') act.details(a); else act.window(a); };
        const tools = node('span', 'hub-launch-tools');
        tile.append(main, tools);
        bindAppGestures(tile, app.id, () => tile.querySelector('.hub-ibtn-more') || main);
      }
      const s = stateOf(app), working = busy.has(app.id);
      tile.className = 'hub-launch is-' + s + (working ? ' is-busy' : '');
      tile.querySelector('.hub-launch-name').textContent = app.name;
      tile.querySelector('.hub-launch-pic .hub-dot').className = 'hub-dot is-' + s;
      const desc = window.HubDiscovery ? window.HubDiscovery.description(app, es()) : (app.purpose || '');
      const main = tile.querySelector('.hub-launch-main');
      main.title = `${app.name} · ${stateSaid(app)}${app.where ? '' : app.port ? ' · :' + app.port : ''}\n${desc}\n` + (app.where ? (app.health?.detail || '') + '\n' : '') + (s === 'unavailable' ? tr('Clic: ver por qué no arranca', 'Click: see why it cannot start')
        : tr('Clic: abrir en ventana · Clic central: abrir en pestaña · Clic derecho: más opciones', 'Click: open in a window · Middle click: open in a tab · Right click: more'));
      main.setAttribute('aria-label', `${app.name}, ${stateText(s)}. ${s === 'unavailable' ? tr('Ver por qué', 'See why') : tr('Abrir en ventana', 'Open in a window')}`);
      const tools = tile.querySelector('.hub-launch-tools');
      const sig = [s, working, batchBusy, app.launchable, app.stoppable, app.where || '', app.health?.detail || '', es()].join('|');
      if (tools.dataset.sig !== sig) {
        tools.dataset.sig = sig; tools.replaceChildren();
        if (canOpen(app)) tools.append(iconButton('tab', tr('Abrir en pestaña', 'Open in a tab') + ' · ' + app.name, () => act.tab(appById(app.id) || app), 'is-hover'));
        // Running on a Spark: say where instead of a start/stop that does not apply here.
        if (app.where) { const w = node('span', 'hub-where', place(app.where)); w.title = app.health?.detail || ''; tools.append(w); }
        const power = app.where ? null : powerButton(app); if (power) tools.append(power);
        tools.append(iconButton('more', tr('Más opciones', 'More options') + ' · ' + app.name, event => {
          const a = appById(app.id); if (!a) return; if (menuEl && menuFor === event.currentTarget) closeMenu(); else openMenu(a, event.currentTarget);
        }, 'hub-ibtn-more'));
      }
      order.push(tile); known.delete(app.id);
    }
    known.forEach(n => n.remove());
    order.forEach(n => box.append(n));
    if (!list.length && !box.querySelector('.hub-loading')) box.append(node('p', 'hub-loading', tr('Cargando Hoards…', 'Loading Hoards…')));
    if (list.length) box.querySelector('.hub-loading')?.remove();
  }

  // ---- status table ------------------------------------------------------------------------------------------
  const FILTERS = [['all', ['Todos', 'All']], ['running', ['En marcha', 'Running']], ['attention', ['Incidencias', 'Attention']], ['stopped', ['Parados', 'Stopped']], ['unavailable', ['No disponibles', 'Unavailable']]];
  const matches = (app, filter) => {
    const s = stateOf(app);
    return filter === 'all' || (filter === 'running' && s === 'running') || (filter === 'attention' && (s === 'foreign' || s === 'starting')) || (filter === 'stopped' && s === 'down') || (filter === 'unavailable' && s === 'unavailable');
  };
  function savedFilter() { try { return localStorage.getItem('hub.status.filter') || 'all'; } catch (_) { return 'all'; } }
  function table(box) {
    if (!box._built) {
      box._built = true; box.classList.add('hub-status-table');
      const tools = node('div', 'hub-status-tools');
      const seg = node('div', 'hub-seg'); seg.setAttribute('role', 'group');
      for (const [id] of FILTERS) { const b = node('button', ''); b.type = 'button'; b.dataset.filter = id; b.onclick = () => { try { localStorage.setItem('hub.status.filter', id); } catch (_) {} renderAll(); }; seg.append(b); }
      const q = node('input', 'hub-status-q'); q.type = 'search'; q.oninput = () => table(box);
      const bulk = node('div', 'hub-status-bulk');
      bulk.append(button('', 'hub-btn hub-bulk-start', () => window.hubBatch?.('start')), button('', 'hub-btn hub-btn-danger hub-bulk-stop', () => window.hubBatch?.('stop')));
      tools.append(seg, q, bulk);
      const wrap = node('div', 'hub-table-wrap');
      const t = node('table', 'hub-table'); t.append(node('thead'), node('tbody')); wrap.append(t);
      const empty = node('p', 'hub-empty hub-status-empty'); empty.hidden = true;
      box.append(tools, wrap, empty);
    }
    const filter = savedFilter(); const c = tally();
    const n = {all: c.total, running: c.running, attention: c.attention, stopped: c.stopped, unavailable: c.unavailable};
    for (const b of box.querySelectorAll('.hub-seg button')) {
      const [id, label] = FILTERS.find(x => x[0] === b.dataset.filter);
      b.textContent = tr(...label) + (snap ? ' ' + n[id] : ''); b.setAttribute('aria-pressed', String(id === filter)); b.hidden = id !== 'all' && !n[id] && id !== filter;
    }
    const q = box.querySelector('.hub-status-q'); q.placeholder = tr('Filtrar Hoards…', 'Filter Hoards…'); q.setAttribute('aria-label', q.placeholder);
    box.querySelector('.hub-bulk-start').textContent = tr('Arrancar todo', 'Start all');
    box.querySelector('.hub-bulk-stop').textContent = tr('Parar todo', 'Stop all');
    box.querySelectorAll('.hub-status-bulk button').forEach(b => { b.disabled = batchBusy; });
    const head = box.querySelector('thead');
    const labels = [tr('Estado', 'State'), 'Hoard', tr('Puerto', 'Port'), 'PID', tr('Activo', 'Uptime'), 'RAM', tr('Ventanas', 'Windows'), ''];
    if (head.dataset.lang !== String(es())) { head.dataset.lang = String(es()); const tr0 = node('tr'); labels.forEach((l, i) => { const th = node('th', i >= 2 && i <= 6 ? 'num' : '', l); th.scope = 'col'; tr0.append(th); }); head.replaceChildren(tr0); }
    const query = q.value.trim().toLocaleLowerCase();
    const list = sorted(apps).filter(a => matches(a, filter) && (!query || [a.name, a.id, a.purpose, String(a.port || '')].join(' ').toLocaleLowerCase().includes(query)));
    const body = box.querySelector('tbody');
    const known = new Map([...body.children].map(r => [r.dataset.id, r]));
    const order = [];
    for (const a of list) {
      let row = known.get(a.id);
      if (!row) {
        row = node('tr'); row.dataset.id = a.id;
        const st = node('td', 'st'); st.append(node('span', 'hub-dot'), node('span', 'st-label'));
        const nm = node('td', 'nm'); const name = node('span', 'nm-wrap'); name.append(img(a, 22), node('strong'), node('small')); nm.append(name);
        row.append(st, nm, node('td', 'num port'), node('td', 'num pid'), node('td', 'num up'), node('td', 'num mem'), node('td', 'num win'), node('td', 'acts'));
        bindAppGestures(row, a.id, () => row.querySelector('.hub-ibtn-more'));
      }
      const s = stateOf(a), p = a.process || null;
      row.className = 'is-' + s + (busy.has(a.id) ? ' is-busy' : '');
      row.querySelector('.st .hub-dot').className = 'hub-dot is-' + s;
      row.querySelector('.st-label').textContent = busy.has(a.id) ? tr('Trabajando…', 'Working…') : stateSaid(a);
      row.querySelector('.st').title = a.health?.detail || (a.launchable ? '' : (window.HubDiscovery?.launchMessage(a, es()) || ''));
      row.querySelector('.nm strong').textContent = a.name;
      const desc = window.HubDiscovery ? window.HubDiscovery.description(a, es()) : (a.purpose || '');
      row.querySelector('.nm small').textContent = desc; row.querySelector('.nm').title = `${a.id}\n${a.purpose || ''}`;
      row.querySelector('.port').textContent = a.port ? String(a.port) : '—';
      row.querySelector('.pid').textContent = p ? String(p.pid) : '—';
      row.querySelector('.up').textContent = p && p.uptime_s != null ? (window.hubFmtUptime ? window.hubFmtUptime(p.uptime_s) : p.uptime_s + 's') : '—';
      row.querySelector('.mem').textContent = p && p.rss_mb != null ? `${Math.round(p.rss_mb)} MB` : '—';
      const wins = (a.windows || []).length; row.querySelector('.win').textContent = wins ? String(wins) : '—';
      const acts = row.querySelector('.acts'); const sig = [s, busy.has(a.id), a.launchable, a.stoppable, wins, es()].join('|');
      if (acts.dataset.sig !== sig) {
        acts.dataset.sig = sig; acts.replaceChildren();
        const dis = busy.has(a.id) || batchBusy;
        if (canOpen(a)) {
          acts.append(button(s === 'running' ? tr('Abrir', 'Open') : tr('Arrancar y abrir', 'Start & open'), 'hub-btn hub-btn-sm' + (s === 'running' ? ' hub-btn-primary' : ''), () => act.window(a), {disabled: dis, title: tr('Abrir en ventana', 'Open in a window')}));
          acts.append(iconButton('tab', tr('Abrir en pestaña', 'Open in a tab') + ' · ' + a.name, () => act.tab(appById(a.id) || a)));
        }
        const power = a.where ? null : powerButton(a); if (power) acts.append(power);
        if (s === 'unavailable') acts.append(button(tr('Por qué', 'Why'), 'hub-btn hub-btn-sm hub-btn-ghost', () => act.details(a)));
        acts.append(iconButton('more', tr('Más opciones', 'More options') + ' · ' + a.name, event => {
          const cur = appById(a.id); if (!cur) return; if (menuEl && menuFor === event.currentTarget) closeMenu(); else openMenu(cur, event.currentTarget);
        }, 'hub-ibtn-more'));
      }
      order.push(row); known.delete(a.id);
    }
    known.forEach(r => r.remove());
    order.forEach(r => body.append(r));
    const empty = box.querySelector('.hub-status-empty');
    empty.hidden = !!list.length || !snap; empty.textContent = tr('No hay Hoards con este filtro.', 'No Hoards match this filter.');
  }

  // ---- mounting ---------------------------------------------------------------------------------------------
  const kinds = {overview, launcher, table};
  function mount(box, kind) { box.dataset.hubStatus = kind; mounts.add(box); kinds[kind](box); return box; }
  function renderAll() {
    statusbar();
    // The Applications tiles get the same gestures: right click for the menu, middle click for a tab.
    for (const card of document.querySelectorAll('#grid .card[data-id]:not([data-gestures])')) {
      card.dataset.gestures = '1'; bindAppGestures(card, card.dataset.id, () => card.querySelector('summary') || card);
    }
    for (const box of [...mounts]) { if (!box.isConnected && box.dataset.keep !== '1') { mounts.delete(box); continue; } kinds[box.dataset.hubStatus](box); }
  }
  window.addEventListener('hub:snapshot', event => {
    const d = event.detail; snap = d.snapshot; apps = d.apps || []; busy = new Set(d.busy || []); fPending = new Set(d.faustusPending || []); batchBusy = !!d.batchBusy;
    renderAll();
  });
  window.addEventListener('hub:leases', event => { gpu = event.detail; renderAll(); });
  document.addEventListener('click', event => { if (event.target.closest?.('#btn-lang')) setTimeout(renderAll, 0); });
  // An app's Manage menu floats over the grid: close it when the click lands elsewhere or on Escape.
  document.addEventListener('click', event => { for (const d of document.querySelectorAll('#hub-apps details.app-management[open]')) if (!d.contains(event.target)) d.open = false; });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') for (const d of document.querySelectorAll('#hub-apps details.app-management[open]')) { d.open = false; d.querySelector('summary')?.focus(); } });
  window.HubStatus = {
    overview: box => mount(box, 'overview'),
    launcher: box => mount(box, 'launcher'),
    table: (box, {keep = false} = {}) => { if (keep) box.dataset.keep = '1'; return mount(box, 'table'); },
    counts: tally,
  };
  statusbar();
})();
