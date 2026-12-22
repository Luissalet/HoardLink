/* Hoard Hub — what Ctrl/⌘ + K offers besides the common gestures. The palette itself is the family's
   (/api/family/gestures.js); the Hub adds its own rows to it: every page and Agora space, what can be done with each app
   (start, stop, restart, keep alive, its log), everything at once, Faustus, theme and language, saved searches, pins, the
   modes, and the central memory while you type. A memory hit opens the exact place in its app through «Abrir por URI»
   (open_uri.js), or the app's home when the app cannot go there; then Shift+Enter opens the memory's own page of the item.
   Anything that stops something, and opening something of a stopped app, asks first inside the palette. A leading «>»
   brings the actions forward. Every command runs through the paths the page already uses. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const node = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const es = () => (localStorage.getItem('hub.lang') || navigator.language || 'en').startsWith('es');
  const tr = (spanish, english) => es() ? spanish : english;
  const fold = value => String(value || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLocaleLowerCase();
  const RECENT_KEY = 'hub.palette.recent', RECENT_HITS_KEY = 'hub.palette.recent-hits';
  const MEMORY_MIN = 2, MEMORY_LIMIT = 8;
  const isFamilyAddress = value => value.startsWith('hoard://') && !/\s/.test(value);
  const addressLabel = where => where.reason === 'memory_page' ? window.HubOpenUri.memoryLabel()
    : tr('Abrir dirección de familia', 'Open family address');
  let savedSearches = [], savedRequest;
  let pins = [], pinsRequest;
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
    out.push({id: 'go:mesa', mode: 'go', group: tr('Ir a', 'Go to'), title: tr('Mesa', 'Desk'), detail: '', keywords: 'inicio portada home cosas things', icon: 'arrow', run: () => { location.hash = 'mesa'; }});
    out.push({id: 'go:map', mode: 'go', group: tr('Ir a', 'Go to'), title: tr('Mapa', 'Map'), detail: '', keywords: 'que esta haciendo todo quien usa el modelo actividad casa ahora map live activity', icon: 'arrow', run: () => { location.hash = 'map'; }});
    const words = {home: 'inicio pendientes portada home', projects: 'agora proyectos espacios', apps: 'hoards catalogo aplicaciones', summaries: 'avisos bandeja inbox', today: 'calendario hoy agenda', changes: 'agentes deshacer historial undo', help: 'configuracion ayuda settings', resources: 'gpu reservas carriles sistema'};
    for (const page of window.hubPages?.() || []) add(page.id, page.title, page.title === page.section ? '' : page.section, (words[page.id] || '') + ' ' + page.id);
    return out;
  }

  function appCommands() {
    const apps = window.hubApplications?.() || [];
    const out = [];
    for (const app of apps) {
      const running = app.state === 'running', starting = app.state === 'starting';
      const kw = [app.id, app.purpose, window.HubDiscovery?.description(app, es())].join(' ');
      const state = app.asleep ? tr('En reposo', 'Asleep') : running ? tr('En marcha', 'Running') : starting ? tr('Arrancando', 'Starting') : tr('Parada', 'Stopped');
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
  }

  function globalActions() {
    const out = [];
    const add = (id, title, detail, run, extra = {}) => out.push({id, mode: 'actions', group: tr('Hub', 'Hub'), title, detail, run, keywords: '', ...extra});
    add('all:start', tr('Arrancar todas las aplicaciones', 'Start all applications'), tr('Las que se pueden arrancar solas', 'The ones that can start on their own'), () => window.hubBatch?.('start'));
    add('all:stop', tr('Parar todas las aplicaciones', 'Stop all applications'), tr('También Faustus y los servicios', 'Faustus and services too'), () => window.hubBatch?.('stop'),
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
    return out;
  }

  function contentSearch(query, memory) {
    // With the memory's answer for these words: its exact total and the apps that hold the most, as a preview.
    const counted = typeof memory?.total === 'number', n = memory?.total;
    const top = counted ? (Array.isArray(memory.apps) ? memory.apps : []).slice(0, 3).map(a => `${appName(a.app)} ${a.count}`).join(', ') : '';
    const detail = counted ? tr(`${n} ${n === 1 ? 'resultado' : 'resultados'} en la memoria`, `${n} ${n === 1 ? 'result' : 'results'} in the memory`) + (top ? ': ' + top : '')
      : query && memory ? memoryNote(memory) : tr('Correo, chats y aplicaciones', 'Mail, chats and applications');
    return {id: 'search:content', mode: 'both', group: tr('Buscar', 'Search'), title: query ? tr(`Buscar «${query}» en todo el contenido`, `Search “${query}” in all content`) : tr('Buscar en todo el contenido', 'Search all content'),
      detail, keywords: '', always: true, icon: 'search', run: () => searchContent(query)};
  }

  function memoryNote(memory) {
    if (memory.memory === 'down') return tr('La memoria central no está en marcha', 'The central memory is not running');
    if (!memory.ok || memory.memory === 'error') return tr('La memoria central no ha respondido', 'The central memory did not answer');
    return tr('La memoria central no tiene nada con esas palabras', 'Nothing in the central memory matches those words');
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
    if (hit.locator) parts.push(window.HubWords?.where(hit.locator) || hit.locator);
    const exact = !!(where.ok && where.exact), unavailable = where.action === 'unavailable' || where.ok === false;
    const cmd = {id: 'hit:' + hit.uri + (hit.locator ? '#' + hit.locator : ''), mode: 'go', group, title: hit.title || hit.uri,
      detail: [...parts, hit.snippet].filter(Boolean).join(', '), keywords: '', icon: 'memory', hit, always: true,
      badge: unavailable ? tr('no se puede abrir', 'cannot open') : exact ? tr('exacto', 'exact') : tr('portada', 'home page'), after: hit.date ? window.HubOpenUri?.relative(hit.date) || when(hit.date) : '',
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

  // -- the rows -----------------------------------------------------------------------------------------------------------
  let wantActions = false;
  async function rows(text, things, signal) {
    const actions = wantActions || text.startsWith('>'), q = text.replace(/^>\s*/, '').trim(), typed = q.length > 0;
    if (things.length && !typed) return [];
    if (!savedRequest) await Promise.all([loadSavedSearches(), loadPins()]);
    if (isFamilyAddress(q)) {
      const found = await resolveAddress(q, signal);
      if (!found.ok) return [{title: found.error || tr('No se pudo encontrar el destino de esta dirección', 'Could not find a destination for this address'), group: tr('Dirección de familia', 'Family address'), icon: 'x', always: true, run: () => {}}];
      const cmd = hitCommand(found.hits[0], tr('Dirección de familia', 'Family address'), {confirmStart: false});
      return [row({...cmd, title: addressLabel(cmd.hit.open)})];
    }
    const memory = q.length >= MEMORY_MIN && !actions && window.HubOpenUri ? await recallEverywhere(q, signal).catch(error => { if (error?.name === 'AbortError') throw error; return {ok: false}; }) : null;
    const recents = recent(), saved = recentHits(), central = tr('Memoria central', 'Central memory');
    const all = [...pinnedCommands(typed), ...savedSearchCommands(typed), ...(typed ? [] : recents.filter(id => saved[id]).map(id => hitCommand(saved[id], central))), ...pages(), ...projectCommands(),
      ...appCommands().filter(cmd => !cmd.id.startsWith('open:') || cmd.app.state !== 'running'), ...globalActions(), ...(window.HubPaletteSources || []).flatMap(source => source()), ...(memory?.hits || []).map(hit => hitCommand(hit, central))];
    // The words are matched there without the «>».
    const lead = text.startsWith('>') ? words(q) : null;
    const out = all.filter(cmd => !lead || cmd.mode !== 'go' && lead.every(w => fold([cmd.title, cmd.detail, cmd.keywords, cmd.group].join(' ')).includes(w)))
      .map(cmd => row(!typed && recents.includes(cmd.id) ? {...cmd, group: tr('Recientes', 'Recent'), recent: true} : cmd, {actions, always: !!lead}));
    // «>» asks for an action: the content search is there only when none matches.
    return lead && out.length ? out : [...out, row(contentSearch(q, memory))];
  }
  const words = value => fold(value).split(/\s+/).filter(Boolean);
  function row(cmd, {actions = false, always = false} = {}) {
    const content = cmd.id === 'search:content';
    return {id: cmd.id, group: cmd.group, title: cmd.title, detail: cmd.detail || '', keywords: cmd.keywords || '', badge: cmd.badge, after: cmd.after, danger: cmd.danger, confirm: cmd.confirm, confirmLabel: cmd.confirmLabel,
      always: always || !!cmd.always, weight: content ? -60 : cmd.recent ? 9 : cmd.id.startsWith('pin:') ? 7 : cmd.hit ? 2 : cmd.id.startsWith('go:') ? 5 : 1,
      quiet: !cmd.recent && !actions && (cmd.mode === 'actions' || cmd.id.startsWith('open:')), ...(cmd.hit ? {thing: {uri: cmd.hit.uri, title: cmd.hit.title, app: cmd.hit.app}} : {}),
      icon: {search: 'search', projects: 'note', memory: 'data'}[cmd.icon] || (cmd.app ? 'app' : 'go'), run: () => { remember(cmd); return cmd.run(); }, ...(cmd.memory ? {alt: {run: cmd.memory}} : {})};
  }
  function open(mode = 'go') {
    wantActions = mode === 'actions';
    window.hoardGestures?.palette?.({things: wantActions ? [] : null});
    setTimeout(() => { wantActions = false; }, 1500);
  }
  const plug = () => window.hoardGestures?.provide?.('hub', rows);
  if (window.hoardGestures?.provide) plug(); else document.addEventListener('hoard-gestures', plug, {once: true});

  window.HubPalette = {open, openHit,
    commands: () => [...pages(), ...projectCommands(), ...appCommands(), ...globalActions()].map(({run, app, ...rest}) => ({...rest, app: app?.id}))};
})();
