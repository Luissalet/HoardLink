/* Hoard Hub — command palette (Ctrl/⌘ + K, or the search field in the header).
   Two modes over one list: «Ir a» (pages, tabs, apps, projects, the central memory while you type, a content search)
   and «Acciones» (open, start, stop, restart and keep alive an app; start or stop everything; Faustus; theme and
   language; the central memory panel). A leading «>» switches to actions, Backspace on an empty box goes back. Tab and
   Shift+Tab jump between groups. Anything that stops something asks first, inside the palette. Every command runs
   through the paths the page already uses (hubAppAction, hubOpenApplication, hubBatch…); a memory hit opens the exact
   place in its app through «Abrir por URI» (open_uri.js), or the app's home when the app cannot go there; then the
   row also offers the memory's own page of the item («Ver en la memoria», Shift+Enter). Each hit says how long ago it
   is from and marks the words it matched; the memory's exact total and its counts per app go with the content search. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const node = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const es = () => (localStorage.getItem('hub.lang') || navigator.language || 'en').startsWith('es');
  const tr = (spanish, english) => es() ? spanish : english;
  const fold = value => String(value || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLocaleLowerCase();
  const RECENT_KEY = 'hub.palette.recent', RECENT_HITS_KEY = 'hub.palette.recent-hits';
  const MEMORY_MIN = 2, MEMORY_WAIT_MS = 250, MEMORY_LIMIT = 8;
  const isFamilyAddress = value => value.startsWith('hoard://') && !/\s/.test(value);
  const addressLabel = where => where.reason === 'memory_page' ? window.HubOpenUri.memoryLabel()
    : tr('Abrir dirección de familia', 'Open family address');
  // Theme: dark is the family's default; light is a choice kept in this browser (index.html applies it before paint).
  window.hubSetTheme = theme => {
    const next = theme === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.hubTheme = next;
    try { localStorage.setItem('hub.theme', next); } catch (_) { /* private mode */ }
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', next === 'light' ? '#f6f3ec' : '#1c1a14');
    window.dispatchEvent(new CustomEvent('hub:theme', {detail: {theme: next}}));
  };
  let dialog, input, list, modeButtons, hint, live, items = [], active = 0, mode = 'go', pending = null, moved = false;
  let savedSearches = [], savedRequest;
  let pins = [], pinsRequest;
  let queuedAddress = '';
  // The central memory, asked while typing: one request at a time, the previous one cancelled.
  const memory = {q: '', status: 'idle', hits: [], error: '', timer: 0, controller: null, seq: 0, total: null, apps: []};

  // Recent commands live for this browser session only (sessionStorage), memory hits with what is needed to show them.
  const store = () => { try { return window.sessionStorage; } catch (_) { return null; } };
  function recent() { try { return JSON.parse(store()?.getItem(RECENT_KEY) || '[]'); } catch (_) { return []; } }
  function recentHits() { try { return JSON.parse(store()?.getItem(RECENT_HITS_KEY) || '{}'); } catch (_) { return {}; } }
  function remember(cmd) {
    try {
      const ids = [cmd.id, ...recent().filter(x => x !== cmd.id)].slice(0, 8);
      store()?.setItem(RECENT_KEY, JSON.stringify(ids));
      const hits = recentHits();
      if (cmd.hit) hits[cmd.id] = cmd.hit;
      for (const id of Object.keys(hits)) if (!ids.includes(id)) delete hits[id];
      store()?.setItem(RECENT_HITS_KEY, JSON.stringify(hits));
    } catch (_) { /* private mode */ }
  }

  // -- commands ---------------------------------------------------------------------------------------------------
  function pages() {
    const out = [];
    const add = (id, title, section, keywords = '') => out.push({id: 'go:' + id, mode: 'go', group: tr('Ir a', 'Go to'), title, detail: section,
      keywords, icon: 'arrow', run: () => { location.hash = 'hub/' + id; }});
    add('home', tr('Inicio', 'Home'), '', 'resumen pendientes');
    add('projects', tr('Proyectos', 'Projects'), '', 'agora espacios');
    add('apps', tr('Aplicaciones', 'Applications'), '', 'hoards catalogo');
    add('communication', tr('Bandeja', 'Inbox'), '', 'avisos correo');
    add('automation', tr('Automatización', 'Automation'), '', 'reglas programaciones');
    add('system', tr('Sistema', 'System'), '', 'estado recursos');
    add('today', tr('Agenda y resumen', 'Agenda and digest'), tr('Inicio', 'Home'), 'calendario hoy');
    add('help', tr('Ayuda y ajustes', 'Help and settings'), '', 'configuracion');
    for (const tab of document.querySelectorAll('#family-tabs .tab[data-tab]')) {
      const id = tab.dataset.tab;
      if (id === 'agora') continue;
      const title = window.hubFacetLabel?.(id) || tab.querySelector('b')?.textContent || id;
      add(id, title, tr('Pestaña', 'Tab'), id === 'workshop' ? 'workshop sparks trabajos agentes jobs' : id);
    }
    add('resources', tr('Estado y conexiones', 'Status and connections'), tr('Sistema', 'System'), 'gpu reservas carriles');
    return out;
  }

  function appCommands() {
    const apps = window.hubApplications?.() || [];
    const out = [];
    for (const app of apps) {
      const running = app.state === 'running', starting = app.state === 'starting';
      const kw = [app.id, app.purpose, window.HubDiscovery?.description(app, es())].join(' ');
      const state = running ? tr('En marcha', 'Running') : starting ? tr('Arrancando', 'Starting') : tr('Parada', 'Stopped');
      const opener = {id: 'open:' + app.id, mode: 'both', group: tr('Aplicaciones', 'Applications'), title: (running ? tr('Abrir ', 'Open ') : tr('Arrancar y abrir ', 'Start and open ')) + app.name,
        detail: state, keywords: kw, app, run: () => window.hubOpenApplication?.(app.id)};
      if (running || app.launchable) out.push(opener);
      const act = (verb, title, extra = {}) => out.push({id: verb + ':' + app.id, mode: 'actions', group: tr('Aplicaciones', 'Applications'), title: title + ' ' + app.name,
        detail: state, keywords: kw, app, run: () => window.hubAppAction?.(app.id, verb), ...extra});
      if (!running && !starting && app.launchable) act('start', tr('Arrancar', 'Start'));
      if (running || starting) act('stop', tr('Parar', 'Stop'), {danger: true, confirm: tr(`¿Parar ${app.name}?`, `Stop ${app.name}?`)});
      if (running && app.launchable) act('restart', tr('Reiniciar', 'Restart'), {confirm: tr(`¿Reiniciar ${app.name}? Se para y vuelve a arrancar.`, `Restart ${app.name}? It stops and starts again.`)});
      const manualOnly = app.family?.auto_start === false || app.id === 'baird';
      if (app.keep_alive || (app.launchable && !manualOnly)) {
        out.push({id: 'keep:' + app.id, mode: 'actions', group: tr('Aplicaciones', 'Applications'),
          title: (app.keep_alive ? tr('Dejar de mantener viva ', 'Stop keeping alive ') : tr('Mantener viva ', 'Keep alive ')) + app.name,
          detail: app.keep_alive ? tr('El Hub la arranca y la relanza si cae', 'The Hub starts it and restarts it if it falls') : state,
          keywords: kw + ' siempre relanzar keep alive', app, run: () => window.hubKeepAlive?.(app.id, !app.keep_alive)});
      }
      out.push({id: 'log:' + app.id, mode: 'actions', group: tr('Aplicaciones', 'Applications'), title: tr('Ver registro de ', 'View log of ') + app.name,
        detail: state, keywords: kw + ' log', app, run: () => window.hubOpenLog?.(app.id)});
    }
    return out;
  }

  function projectCommands() {
    return (window.hubProjects?.() || []).map(space => ({id: 'project:' + space.id, mode: 'go', group: tr('Proyectos', 'Projects'),
      title: space.title, detail: space.counts?.waiting ? tr(`${space.counts.waiting} te esperan`, `${space.counts.waiting} waiting for you`) : tr('Proyecto', 'Project'),
      keywords: [space.id, space.description].join(' '), icon: 'projects', run: () => { location.href = '?space_id=' + encodeURIComponent(space.id) + '#hub/project'; }}));
  }

  function savedSearchCommands(typed) {
    const group = tr('Búsquedas guardadas', 'Saved searches');
    return (typed ? savedSearches : savedSearches.slice(0, 5)).map(search => ({
      id: 'saved:' + search.id, mode: 'go', group, title: search.query, detail: '', icon: 'search',
      run: () => { location.hash = search.href; },
    }));
  }

  async function loadSavedSearches() {
    const request = window.HubFacets.ctx.api('/api/search/saved').catch(() => null);
    savedRequest = request;
    const answer = await request;
    if (request !== savedRequest || !answer?.ok) return;
    const searches = answer.searches;
    if (searches.length === savedSearches.length && searches.every((search, i) => search.id === savedSearches[i].id)) return;
    savedSearches = searches;
    if (dialog.open && mode === 'go' && !pending) render(true);
  }

  function pinnedCommands(typed) {
    const group = tr('Fijados', 'Pinned');
    return (typed ? pins : pins.slice(0, 5)).map(pin => {
      const cmd = hitCommand({...pin, app: pin.app || pin.open?.app}, group);
      return {...cmd, id: 'pin:' + cmd.id, always: true};
    });
  }

  async function loadPins() {
    const request = window.HubFacets.ctx.api('/api/today/home?block=resume').catch(() => null);
    pinsRequest = request;
    const answer = await request;
    if (request !== pinsRequest || !answer?.ok) return;
    const latest = answer.blocks?.resume?.pins || [];
    if (JSON.stringify(pins) === JSON.stringify(latest)) return;
    pins = latest;
    if (dialog.open && mode === 'go' && !pending) render(true);
  }

  // What other scripts of the page can do from here (anywhere.js): `source(typed)` gives rows {id, title, detail, run, group?, keywords?, always?}.
  const sources = [];
  function globalActions(typed = '') {
    const out = [];
    const add = (id, title, detail, run, extra = {}) => out.push({id, mode: 'actions', group: tr('Hub', 'Hub'), title, detail, run, keywords: '', ...extra});
    add('all:start', tr('Arrancar todas las aplicaciones', 'Start all applications'), tr('Las que se pueden arrancar solas', 'The ones that can start on their own'), () => window.hubBatch?.('start'));
    add('all:stop', tr('Parar todas las aplicaciones', 'Stop all applications'), tr('También Faustus y los servicios', 'Faustus and services too'), () => window.hubBatch?.('stop', true),
      {danger: true, confirm: tr('¿Parar todas las aplicaciones, Faustus y los servicios?', 'Stop every application, Faustus and the services?')});
    add('all:rescan', tr('Volver a leer el catálogo', 'Rescan the catalogue'), tr('Busca apps nuevas en las carpetas', 'Look for new apps in the folders'), () => $('#btn-rescan')?.click());
    add('memory:panel', tr('Abrir el panel de la memoria central', 'Open the central memory panel'), tr('De dónde lee cada app, refrescos y vectores', 'Where each app reads from, refreshes and vectors'),
      () => { location.hash = 'hub/knowledge_status'; }, {group: tr('Memoria central', 'Central memory'), keywords: 'memoria central conocimiento mopple knowledge memory', icon: 'memory'});
    const snap = window.hubSnapshot?.(), faustus = snap?.faustus;
    if (faustus && faustus.available !== false && snap?.placement?.location !== 'sparks') {
      const on = !!(faustus.reachable || faustus.listening);
      add('faustus:toggle', on ? tr('Parar Faustus', 'Stop Faustus') : tr('Arrancar Faustus', 'Start Faustus'), 'Faustus', () => window.hubFaustus?.(on ? 'stop' : 'start'),
        on ? {danger: true, confirm: tr('¿Parar Faustus?', 'Stop Faustus?')} : {});
    }
    const dark = document.documentElement.dataset.hubTheme !== 'light';
    add('theme', dark ? tr('Cambiar a tema claro', 'Switch to light theme') : tr('Cambiar a tema oscuro', 'Switch to dark theme'), tr('Apariencia', 'Appearance'), () => window.hubSetTheme?.(dark ? 'light' : 'dark'), {keywords: 'tema claro oscuro theme'});
    add('lang', es() ? 'Switch to English' : 'Cambiar a español', tr('Idioma', 'Language'), () => $('#btn-lang')?.click(), {keywords: 'idioma language'});
    for (const source of sources) for (const row of source(typed) || []) add(row.id, row.title, row.detail || '', row.run, row);
    return out;
  }

  function contentSearch(query) {
    // With the memory's answer for these words: its exact total and the apps that hold the most, as a preview.
    const counted = query && memory.q === query && memory.status === 'up' && typeof memory.total === 'number';
    const top = counted ? memory.apps.slice(0, 3).map(a => `${appName(a.app)} ${a.count}`).join(' · ') : '';
    const detail = counted ? tr(`${memory.total} ${memory.total === 1 ? 'resultado' : 'resultados'} en la memoria`, `${memory.total} ${memory.total === 1 ? 'result' : 'results'} in the memory`) + (top ? ' · ' + top : '')
      : tr('Correo, chats y aplicaciones', 'Mail, chats and applications');
    return {id: 'search:content', mode: 'both', group: tr('Buscar', 'Search'), title: query ? tr(`Buscar «${query}» en todo el contenido`, `Search “${query}” in all content`) : tr('Buscar en todo el contenido', 'Search all content'),
      detail, keywords: '', always: true, icon: 'search', run: () => searchContent(query)};
  }

  function searchContent(query) {
    // The Search tab keeps its state in the hash (#hub/search?q=…): it reads it and searches.
    location.hash = 'hub/search' + (query ? '?q=' + encodeURIComponent(query) : '');
  }

  // -- the central memory ----------------------------------------------------------------------------------------------
  const appName = id => (window.hubApplications?.() || []).find(a => a.id === id)?.name || id;
  function when(value) {
    if (!value) return '';
    const d = new Date(value);
    return isNaN(d) ? String(value).slice(0, 10) : d.toLocaleDateString(es() ? 'es-ES' : undefined, {day: 'numeric', month: 'short', year: 'numeric'});
  }

  function hitCommand(hit, group, {confirmStart = true} = {}) {
    const where = hit.open || {};
    // The origin app; an app hosted inside another is named with its host (it is hidden from the app list).
    const origin = where.hosted_in ? `${where.guest_name || hit.app} · ${where.app_name || where.hosted_in}` : appName(hit.app);
    const parts = [origin];
    if (hit.scope?.sphere) {
      const {sphere, project, world} = hit.scope;
      const name = sphere === 'personal' ? 'Personal' : sphere === 'work' ? tr('Trabajo', 'Work') : sphere;
      parts.push([name, project, world].filter(Boolean).join(' · '));
    }
    if (hit.locator) parts.push(hit.locator);
    if (hit.date) parts.push(window.HubOpenUri?.relative(hit.date) || when(hit.date));
    const exact = !!(where.ok && where.exact), unavailable = where.action === 'unavailable' || where.ok === false;
    parts.push(unavailable ? tr('No se puede abrir', 'Cannot open') : exact ? tr('Abre el sitio exacto', 'Opens the exact place') : tr('Abre la app', 'Opens the app'));
    if (where.action === 'start') parts.push(tr('la app está parada: se arranca antes', 'the app is stopped: it starts first'));
    const cmd = {id: 'hit:' + hit.uri + (hit.locator ? '#' + hit.locator : ''), mode: 'go', group, title: hit.title || hit.uri,
      detail: parts.filter(Boolean).join(' · '), snippet: hit.snippet || '', keywords: '', icon: 'memory', hit, exact, unavailable,
      appIcon: where.app || hit.app, run: () => openHit(hit)};
    // Its app cannot go to the exact place and the memory runs: the memory's own page of the item, as a second way in.
    if (where.reason !== 'memory_page' && window.HubOpenUri?.memoryPage(where)) cmd.memory = () => window.HubOpenUri.openMemory(hit);
    if (where.action === 'start' && confirmStart) {
      cmd.confirm = tr(`${where.app_name || where.app} está parada. ¿Arrancarla y abrir el resultado?`, `${where.app_name || where.app} is stopped. Start it and open the result?`);
      cmd.confirmLabel = tr(`Arrancar ${where.app_name || where.app} y abrir`, `Start ${where.app_name || where.app} and open`);
    }
    return cmd;
  }

  async function openHit(hit) {
    // Shared with the Search tab (open_uri.js): one way to open a hit and say how it went.
    if (!window.HubOpenUri) { (window.hubToast || (() => {}))(tr('Abrir por URI no está disponible', 'Open by URI is not available'), 'err'); return null; }
    const res = await window.HubOpenUri.openHit(hit);
    window.dispatchEvent(new CustomEvent('hub:palette-opened-uri', {detail: {uri: hit.uri, locator: hit.locator || '', result: res}}));
    return res;
  }

  async function recallEverywhere(q, signal) {
    const params = new URLSearchParams({q, limit: MEMORY_LIMIT, sources: 'memory', scope_mode: 'all',
      passages: 1, facets: 1, dates: 1, matched_terms: 1});
    const response = await fetch('/api/search?' + params, {signal});
    const result = await response.json();
    const group = result.groups?.find(g => g.knowledge);
    const hits = await Promise.all((group?.results || []).map(async h => {
      const uri = h.ref || h.id;
      const open = h.ref && !h.open?.action ? await window.HubOpenUri.resolve(uri, h.locator, signal) : h.open;
      return {...h, uri, open};
    }));
    return {...result, hits, apps: result.facets?.apps};
  }

  async function resolveAddress(address, signal) {
    const open = await window.HubOpenUri.resolve(address, undefined, signal);
    if (!open?.ok || open.action === 'unavailable') {
      return {ok: false, error: open?.note?.[es() ? 'es' : 'en']};
    }
    return {ok: true, hits: [{
      uri: (open.uri || address).split('#', 1)[0],
      locator: open.locator,
      app: open.uri_app || open.app,
      open,
    }]};
  }

  function askMemory(text) {
    queuedAddress = '';
    clearTimeout(memory.timer);
    memory.controller?.abort();
    memory.controller = null;
    if (mode !== 'go' || text.length < MEMORY_MIN) {
      memory.seq++;
      Object.assign(memory, {q: '', status: 'idle', hits: [], error: '', total: null, apps: []});
      return;
    }
    Object.assign(memory, {q: text, status: 'loading', hits: [], error: '', total: null, apps: []});
    const seq = ++memory.seq;
    memory.timer = setTimeout(async () => {
      const controller = new AbortController();
      memory.controller = controller;
      try {
        const find = isFamilyAddress(text) ? resolveAddress : recallEverywhere;
        const res = window.HubOpenUri ? await find(text, controller.signal)
          : {ok: false, error: 'open_uri.js not loaded'};
        if (seq !== memory.seq) return;
        if (!res.ok) Object.assign(memory, {status: 'error', error: res.error || ''});
        else if (res.memory === 'down') Object.assign(memory, {status: 'down', error: res.reason || ''});
        else if (res.memory === 'error') Object.assign(memory, {status: 'error', error: res.error || ''});
        else Object.assign(memory, {status: res.hits?.length ? 'up' : res.memory === 'absent' ? 'absent' : 'empty', hits: res.hits || [],
          total: typeof res.total === 'number' ? res.total : null, apps: Array.isArray(res.apps) ? res.apps : []});
      } catch (error) {
        if (error?.name === 'AbortError' || seq !== memory.seq) return;
        Object.assign(memory, {status: 'error', error: isFamilyAddress(text) ? '' : String(error)});
      }
      if (dialog?.open && !pending) {
        render(true);
        announce();
        if (queuedAddress === text) {
          queuedAddress = '';
          if (memory.status === 'up') run(0);
        }
      }
    }, MEMORY_WAIT_MS);
  }

  function memoryNote() {
    if (isFamilyAddress(memory.q)) {
      if (memory.status === 'loading') return tr('Buscando el destino de la dirección…', 'Looking up the address…');
      return memory.error || tr('No se pudo encontrar el destino de esta dirección.', 'Could not find a destination for this address.');
    }
    switch (memory.status) {
      case 'loading': return tr('Buscando en la memoria central…', 'Searching the central memory…');
      case 'empty': return tr('La memoria central no tiene nada con esas palabras.', 'Nothing in the central memory matches those words.');
      case 'absent': return tr('La memoria central no está instalada. Las apps y las pestañas siguen aquí.', 'The central memory is not installed. Apps and tabs are still here.');
      case 'down': return tr('La memoria central no está en marcha. Las apps y las pestañas siguen aquí.', 'The central memory is not running. Apps and tabs are still here.');
      case 'error': return tr('La memoria central no ha respondido. Las apps y las pestañas siguen aquí.', 'The central memory did not answer. Apps and tabs are still here.');
      default: return '';
    }
  }

  function announce() {
    if (!live) return;
    const of = typeof memory.total === 'number' && memory.total > memory.hits.length ? tr(` de ${memory.total}`, ` of ${memory.total}`) : '';
    live.textContent = memory.status === 'up'
      ? isFamilyAddress(memory.q) ? addressLabel(memory.hits[0].open)
        : tr(`${memory.hits.length}${of} resultados de la memoria central`, `${memory.hits.length}${of} results from the central memory`)
      : memoryNote();
  }

  // -- matching ----------------------------------------------------------------------------------------------------
  function score(cmd, words) {
    if (!words.length) return 1;
    const title = fold(cmd.title), hay = title + ' ' + fold(cmd.detail) + ' ' + fold(cmd.keywords) + ' ' + fold(cmd.app?.name);
    let total = 0;
    for (const word of words) {
      if (!hay.includes(word)) return 0;
      total += title.startsWith(word) ? 6 : title.split(/\s+/).some(part => part.startsWith(word)) ? 4 : title.includes(word) ? 2 : 1;
    }
    return total;
  }

  function query() {
    const raw = input.value;
    return (raw.startsWith('>') ? raw.slice(1) : raw).trim();
  }

  function compute() {
    if (input.value.startsWith('>') && mode !== 'actions') setMode('actions', false);
    const q = query(), words = fold(q).split(/\s+/).filter(Boolean);
    if (mode === 'go' && isFamilyAddress(q)) {
      if (memory.q !== q || memory.status !== 'up') return [];
      const cmd = hitCommand(memory.hits[0], tr('Dirección de familia', 'Family address'), {confirmStart: false});
      return [{...cmd, title: addressLabel(cmd.hit.open), address: true, always: true}];
    }
    const all = [...pinnedCommands(words.length > 0), ...savedSearchCommands(words.length > 0),
      ...pages(), ...projectCommands(), ...appCommands(), ...globalActions(q)];
    const pool = all.filter(c => c.mode === 'both' || c.mode === mode);
    const recents = recent();
    if (!words.length && mode === 'go') {
      const saved = recentHits();
      for (const id of recents) if (saved[id]) pool.push(hitCommand(saved[id], tr('Memoria central', 'Central memory')));
    }
    let ranked = pool.map(c => [c.last ? 0.5 : score(c, words), c]).filter(([s]) => s > 0);
    if (!words.length) {
      // Empty: what you ran last, then the most useful entries of this mode.
      ranked = ranked.map(([s, c]) => {
        const recentIndex = recents.indexOf(c.id);
        const prefix = c.id.split(':', 1)[0];
        const priority = {pin: 6, saved: 5, go: 4, project: 3}[prefix] || (c.app?.state === 'running' ? 2 : s);
        return [recentIndex < 0 ? priority : 100 - recentIndex, c];
      });
    }
    ranked.sort((a, b) => b[0] - a[0] || a[1].title.localeCompare(b[1].title));
    // One block per group, in the order each group's best entry ranks, so a heading never repeats.
    const blocks = new Map();
    for (const [, c] of ranked.slice(0, 40)) {
      const cmd = {...c, recent: !words.length && recents.includes(c.id)};
      const key = cmd.recent ? ' recent' : cmd.group;
      if (!blocks.has(key)) blocks.set(key, []);
      blocks.get(key).push(cmd);
    }
    const out = [...blocks.values()].flat();
    if (mode === 'go' && words.length && memory.q === q && memory.status === 'up') {
      const group = tr('Memoria central', 'Central memory');
      out.push(...memory.hits.map(hit => hitCommand(hit, group)).filter(c => !out.some(o => o.id === c.id)));
    }
    if (mode === 'go') out.push(contentSearch(q));
    return out;
  }

  // -- rendering -------------------------------------------------------------------------------------------------------
  const groupOf = cmd => cmd.recent ? tr('Recientes', 'Recent') : cmd.group;

  function icon(cmd) {
    const appId = cmd.app?.id || cmd.appIcon;
    if (appId) {
      const img = node('img'); img.alt = ''; img.width = img.height = 24; img.loading = 'lazy';
      img.src = window.hubAppIcon ? window.hubAppIcon(appId) : '/ui/fallback-icon.svg';
      img.onerror = () => { if (!img.src.endsWith('/ui/fallback-icon.svg')) img.src = '/ui/fallback-icon.svg'; };
      return img;
    }
    const glyph = cmd.icon === 'search' ? '⌕' : cmd.icon === 'memory' ? '◈' : cmd.icon === 'confirm' ? '!' : cmd.icon === 'back' ? '←' : cmd.mode === 'actions' ? '›' : '→';
    const span = node('span', 'hub-palette-glyph', glyph); span.setAttribute('aria-hidden', 'true');
    return span;
  }

  function noteRow(text, kind) {
    const row = node('li', 'hub-palette-note is-' + kind, text); row.setAttribute('role', 'presentation');
    if (kind === 'loading') row.setAttribute('aria-busy', 'true');
    return row;
  }

  function heading(text) {
    const head = node('li', 'hub-palette-group', text); head.setAttribute('role', 'presentation');
    return head;
  }

  function render(keep = false) {
    // Late memory results keep the row the person moved to; untouched, the selection stays on the first row.
    const previous = keep && moved ? items[active]?.id : null;
    if (keep && !moved) active = 0;
    items = pending ? confirmItems() : compute();
    if (previous) { const again = items.findIndex(c => c.id === previous); if (again >= 0) active = again; }
    active = Math.min(active, Math.max(0, items.length - 1));
    list.replaceChildren();
    list.classList.toggle('is-confirm', !!pending);
    let lastGroup = '', memoryShown = false;
    const memoryGroup = isFamilyAddress(query()) ? tr('Dirección de familia', 'Family address')
      : tr('Memoria central', 'Central memory');
    const showMemoryNote = () => {
      if (memoryShown || pending || mode !== 'go' || memory.status === 'idle' || memory.status === 'up' || memory.q !== query()) return;
      if (lastGroup !== memoryGroup) list.append(heading(memoryGroup));
      list.append(noteRow(memoryNote(), memory.status));
      memoryShown = true; lastGroup = memoryGroup;
    };
    items.forEach((cmd, index) => {
      if (cmd.id === 'search:content') showMemoryNote();
      const group = groupOf(cmd);
      if (group !== lastGroup) { list.append(heading(group)); lastGroup = group; }
      const row = node('li', 'hub-palette-item' + (cmd.danger ? ' is-danger' : '') + (cmd.hit ? ' is-hit' : '') + (cmd.hit && !cmd.exact ? ' is-inexact' : ''));
      row.id = 'hub-palette-opt-' + index; row.setAttribute('role', 'option'); row.setAttribute('aria-selected', String(index === active));
      row.dataset.group = group;
      row.append(icon(cmd));
      const text = node('span', 'hub-palette-text');
      // A memory hit marks the words it matched (the memory's own matched_words; the typed words when it sends none).
      const marked = value => (cmd.hit && window.HubOpenUri ? window.HubOpenUri.markedHit(value, cmd.hit, query().split(/\s+/)) : document.createTextNode(value));
      const strong = node('strong'); strong.append(marked(cmd.title)); text.append(strong);
      if (cmd.detail) text.append(node('small', '', cmd.detail));
      if (cmd.snippet) { const snippet = node('small', 'hub-palette-snippet'); snippet.append(marked(cmd.snippet)); text.append(snippet); }
      row.append(text);
      const actions = node('span', 'hub-palette-item-actions');
      if (cmd.hit && !cmd.address && window.HubOpenUri) {
        const preview = node('button', 'hub-palette-preview', tr('Vista previa', 'Preview'));
        preview.type = 'button'; preview.tabIndex = -1; preview.setAttribute('aria-haspopup', 'dialog');
        preview.onclick = event => { event.stopPropagation(); previewHit(cmd); };
        actions.append(preview);
      }
      if (cmd.memory) {
        const alt = node('button', 'hub-palette-alt', window.HubOpenUri.memoryLabel()); alt.type = 'button'; alt.tabIndex = -1;
        alt.title = tr('Abre la página de este elemento en la memoria central (Mayús+Intro)', 'Opens the page of this item in the central memory (Shift+Enter)');
        alt.onclick = event => { event.stopPropagation(); runMemory(index); };
        actions.append(alt);
      }
      if (actions.children.length) row.append(actions);
      if (cmd.hit) row.append(node('span', 'hub-palette-badge' + (cmd.exact ? ' is-exact' : ''), cmd.unavailable ? tr('no disponible', 'unavailable') : cmd.exact ? tr('exacto', 'exact') : tr('portada', 'home')));
      if (cmd.app) { const dot = node('span', 'hub-palette-state is-' + cmd.app.state, ''); dot.setAttribute('aria-hidden', 'true'); row.append(dot); }
      row.onmousemove = () => { if (active !== index) { active = index; moved = true; mark(); } };
      row.onclick = () => run(index);
      list.append(row);
    });
    showMemoryNote();
    if (!items.length && !memoryShown) list.append(node('li', 'hub-palette-empty', tr('Nada coincide. Prueba otra palabra o cambia de modo.', 'Nothing matches. Try another word or switch mode.')));
    mark();
  }

  function mark() {
    for (const row of list.querySelectorAll('.hub-palette-item')) row.setAttribute('aria-selected', String(row.id === 'hub-palette-opt-' + active));
    const current = list.querySelector('#hub-palette-opt-' + active);
    input.setAttribute('aria-activedescendant', current ? current.id : '');
    current?.scrollIntoView({block: 'nearest'});
  }

  // Tab / Shift+Tab: the first entry of the next / previous group.
  function jumpGroup(step) {
    const starts = items.map((c, i) => [groupOf(c), i]).filter(([g], i, all) => i === 0 || all[i - 1][0] !== g).map(([, i]) => i);
    if (starts.length < 2) return;
    const current = starts.filter(i => i <= active).length - 1;
    active = starts[(current + step + starts.length) % starts.length];
    mark();
  }

  // -- confirmation (inside the palette) ---------------------------------------------------------------------------
  function confirmItems() {
    const group = pending.confirm;
    return [
      {id: 'confirm:yes', group, title: pending.confirmLabel || pending.title, detail: pending.hit ? pending.title : pending.detail || '', icon: 'confirm', danger: !!pending.danger,
        run: () => { const cmd = pending; pending = null; close(); try { cmd.run(); } catch (error) { window.hubToast?.(String(error), 'err'); } }},
      {id: 'confirm:no', group, title: tr('Cancelar', 'Cancel'), detail: tr('Vuelve a la lista', 'Back to the list'), icon: 'back', run: () => cancelConfirm()},
    ];
  }

  function cancelConfirm() { pending = null; active = 0; render(); input.focus(); }

  function run(index) {
    const cmd = items[index];
    if (!cmd) return;
    if (cmd.id.startsWith('confirm:')) { cmd.run(); return; }
    if (!cmd.always) remember(cmd);
    if (cmd.confirm) {
      pending = cmd; active = 0; render();
      live.textContent = cmd.confirm;
      input.focus();
      return;
    }
    close();
    try { cmd.run(); } catch (error) { window.hubToast?.(String(error), 'err'); }
  }

  function previewHit(cmd) {
    if (!cmd?.hit || cmd.address || !window.HubOpenUri) return false;
    const index = () => items.findIndex(item => item.id === cmd.id);
    window.HubOpenUri.showPreview(cmd.hit, {origin: appName(cmd.hit.app), terms: query().split(/\s+/),
      open: cmd.unavailable ? null : () => run(index()), openMemory: cmd.memory ? () => runMemory(index()) : null,
      onClose: () => { if (dialog.open) input.focus(); }});
    return true;
  }

  // The second way into a hit: the memory's own page of the item (the row's button, or Shift+Enter).
  function runMemory(index) {
    const cmd = items[index];
    if (!cmd?.memory) return false;
    remember(cmd);
    close();
    Promise.resolve(cmd.memory()).then(res => window.dispatchEvent(new CustomEvent('hub:palette-opened-uri', {detail: {uri: cmd.hit.uri, locator: cmd.hit.locator || '', target: 'memory', result: res}})))
      .catch(error => window.hubToast?.(String(error), 'err'));
    return true;
  }

  function setMode(next, rerender = true) {
    mode = next;
    for (const b of modeButtons) b.setAttribute('aria-pressed', String(b.dataset.mode === mode));
    input.placeholder = mode === 'actions' ? tr('Arrancar, parar, mantener viva… (escribe una app)', 'Start, stop, keep alive… (type an app)') : tr('Ir a una app, una pestaña o buscar en la memoria…', 'Go to an app, a tab or search the memory…');
    if (mode !== 'go') askMemory('');
    if (rerender) { active = 0; render(); }
  }

  function build() {
    dialog = node('dialog', 'hub-palette'); dialog.id = 'hub-palette'; dialog.setAttribute('aria-label', tr('Paleta de comandos', 'Command palette'));
    const head = node('div', 'hub-palette-head');
    const modes = node('div', 'hub-palette-modes'); modes.setAttribute('role', 'group'); modes.setAttribute('aria-label', tr('Modo', 'Mode'));
    modeButtons = [['go', tr('Ir a', 'Go to')], ['actions', tr('Acciones', 'Actions')]].map(([id, label]) => {
      const b = node('button', '', label); b.type = 'button'; b.dataset.mode = id; b.tabIndex = -1; b.onclick = () => { setMode(id); input.focus(); }; modes.append(b); return b;
    });
    input = node('input', 'hub-palette-input'); input.type = 'text'; input.autocomplete = 'off'; input.spellcheck = false;
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-expanded', 'true'); input.setAttribute('aria-controls', 'hub-palette-list'); input.setAttribute('aria-autocomplete', 'list');
    const closer = node('button', 'hub-palette-close', '×'); closer.type = 'button'; closer.tabIndex = -1; closer.onclick = () => close();
    head.append(input, modes, closer);
    list = node('ul', 'hub-palette-list'); list.id = 'hub-palette-list'; list.setAttribute('role', 'listbox');
    hint = node('p', 'hub-palette-hint');
    live = node('p', 'hub-palette-live'); live.setAttribute('aria-live', 'polite'); live.setAttribute('role', 'status');
    dialog.append(head, list, hint, live);
    document.body.append(dialog);
    input.addEventListener('input', () => { active = 0; moved = false; pending = null; askMemory(mode === 'go' && !input.value.startsWith('>') ? query() : ''); render(); });
    // On the dialog, so the keys keep working after a click on a row moved the focus away from the box.
    dialog.addEventListener('keydown', event => {
      if (event.target instanceof HTMLButtonElement && event.key === 'Enter') return;          // a mode or close button
      if (event.target !== input && event.key.length === 1 && !event.ctrlKey && !event.metaKey) input.focus();   // typing goes to the box
      if (event.key === 'ArrowDown') { event.preventDefault(); moved = true; active = Math.min(items.length - 1, active + 1); mark(); }
      else if (event.key === 'ArrowUp') { event.preventDefault(); moved = true; active = Math.max(0, active - 1); mark(); }
      else if (event.key === 'Home' && event.ctrlKey) { active = 0; mark(); }
      else if (event.key === 'End' && event.ctrlKey) { active = Math.max(0, items.length - 1); mark(); }
      else if (event.key === ' ' && event.altKey && !pending && previewHit(items[active])) event.preventDefault();
      else if (event.key === 'Enter' && event.shiftKey && !pending && items[active]?.memory) { event.preventDefault(); runMemory(active); }
      else if (event.key === 'Enter') {
        event.preventDefault();
        if (!event.shiftKey && mode === 'go' && isFamilyAddress(query()) && memory.status === 'loading') {
          queuedAddress = query();
        } else run(active);
      }
      else if (event.key === 'Tab') { event.preventDefault(); moved = true; jumpGroup(event.shiftKey ? -1 : 1); }
      else if (event.key === 'Backspace' && !input.value && mode === 'actions') { setMode('go'); }
    });
    // Esc in a confirmation goes back to the list; otherwise it closes the palette.
    dialog.addEventListener('cancel', event => { if (pending) { event.preventDefault(); cancelConfirm(); } });
    dialog.addEventListener('click', event => { if (event.target === dialog) close(); });
    dialog.addEventListener('close', () => {
      document.documentElement.classList.remove('hub-palette-open');
      pending = null; queuedAddress = ''; clearTimeout(memory.timer); memory.controller?.abort(); memory.seq++;
      Object.assign(memory, {q: '', status: 'idle', hits: [], error: '', controller: null, total: null, apps: []});
    });
  }

  function open(nextMode = 'go') {
    if (!dialog) build();
    dialog.setAttribute('aria-label', tr('Paleta de comandos', 'Command palette'));
    input.setAttribute('aria-label', tr('Ir a, ejecutar o buscar en la memoria', 'Go to, run or search the memory'));
    list.setAttribute('aria-label', tr('Resultados', 'Results'));
    dialog.querySelector('.hub-palette-close').setAttribute('aria-label', tr('Cerrar', 'Close'));
    hint.textContent = tr('↑↓ elegir · Intro abrir · Alt+Espacio vista previa · Mayús+Intro ver en la memoria · Tab salta de grupo · Esc cerrar', '↑↓ choose · Enter open · Alt+Space preview · Shift+Enter see in the memory · Tab jumps group · Esc close');
    for (const b of modeButtons) b.textContent = b.dataset.mode === 'go' ? tr('Ir a', 'Go to') : tr('Acciones', 'Actions');
    input.value = ''; active = 0; moved = false; pending = null; live.textContent = ''; setMode(nextMode, false); render();
    if (!dialog.open) dialog.showModal();
    document.documentElement.classList.add('hub-palette-open');
    input.focus();
    loadSavedSearches();
    loadPins();
  }

  function close() { if (dialog?.open) dialog.close(); }

  // Ctrl/⌘+K anywhere opens it; this listener runs before the content search's own shortcut.
  window.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase() === 'k') {
      event.preventDefault(); event.stopImmediatePropagation();
      if (dialog?.open) close(); else open();
    }
  }, true);

  window.HubPalette = {open, close, openHit, provide: source => { sources.push(source); },
    refresh: () => { if (dialog?.open && !pending) render(true); },
    commands: () => [...pages(), ...projectCommands(), ...appCommands(), ...globalActions()].map(({run, app, ...rest}) => ({...rest, app: app?.id}))};
})();
