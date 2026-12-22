/* Hoard Hub: «Hoy», the front of the Home page (facet today_home). Six cards from GET /api/today/home: what needs
   attention, what is new in the central memory (the last 24 hours or 7 days, by app with the memory's own counts, each
   item new or changed and how long ago), the freshness of its refresh sources and the last write of each app, where
   you left off, the applications and the family activity. An item whose app has no exact place for it also offers the
   memory's own page («Ver en la memoria»). Each card has its own loading / empty / unavailable state, the page refreshes
   quietly every 60 s while it is visible, every action is a link or a button (keyboard first), an item opens at its
   exact place through «Abrir por URI», and a stopped app is only started after an inline confirmation.
   Plain DOM, every text es + en, nothing from the data is injected as HTML. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/today_home.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = CSS;
    document.head.append(link);
  }
  const REFRESH_MS = 60000;
  const WARMING_MS = 4000;     // while the memory panel's first report is on its way, ask again this soon
  const PERIOD_KEY = 'hub.today.period';
  const PERIOD_LABEL = {'24h': ['24 h', '24 h'], '7d': ['7 días', '7 days']};
  const PERIOD_TEXT = {'24h': ['en las últimas 24 horas', 'in the last 24 hours'], '7d': ['en los últimos 7 días', 'in the last 7 days']};
  function period() { try { const p = localStorage.getItem(PERIOD_KEY); return PERIOD_LABEL[p] ? p : '24h'; } catch (_) { return '24h'; } }
  const TITLES = {
    attention: ['Averías', 'Faults'],
    memory: ['Novedades en la memoria', 'New in the memory'],
    resume: ['Seguir donde lo dejaste', 'Pick up where you left off'],
    freshness: ['Frescura de la memoria', 'Memory freshness'],
    apps: ['Aplicaciones', 'Applications'],
    activity: ['Actividad en 24 h', 'Activity in 24 h'],
  };
  const MACHINE = ['attention', 'memory', 'freshness', 'apps', 'activity'];
  let ORDER = MACHINE;        // what the place that is on show asks for: the machine in State, «resume» in Search
  const EMPTY = {
    attention: ['Nada pendiente: la memoria central y las aplicaciones que vigilas están bien.', 'Nothing pending: the central memory and the apps you watch are fine.'],
    memory: ['La memoria central no ha registrado nada en este periodo.', 'The central memory recorded nothing in this period.'],
    resume: ['Aún no has abierto nada desde el Hub. Lo que abras desde la paleta o desde aquí aparecerá en esta lista.', 'You have not opened anything from the Hub yet. What you open from the palette or from here shows up in this list.'],
    freshness: ['La memoria central no tiene fuentes de refresco configuradas.', 'The central memory has no refresh sources configured.'],
    apps: ['No hay aplicaciones en el catálogo.', 'There are no applications in the catalogue.'],
    activity: ['Ninguna aplicación ha registrado cambios en tus cosas en las últimas 24 horas.', 'No application recorded changes to your things in the last 24 hours.'],
  };
  const REASONS = {
    memory_missing: ['La memoria central no está instalada.', 'The central memory is not installed.'],
    memory_down: ['La memoria central no está en marcha.', 'The central memory is not running.'],
    memory_error: ['La memoria central no ha podido contestar.', 'The central memory could not answer.'],
    no_listing: ['La memoria central todavía no sabe listar lo último que ha registrado (falta su herramienta de recientes).', 'The central memory cannot list what it recorded last yet (its recent-items tool is missing).'],
    no_panel: ['El panel de memoria central no está disponible.', 'The central memory panel is not available.'],
    refresh_unreadable: ['La memoria central no ha devuelto el estado de su refresco.', 'The central memory did not return its refresh state.'],
    no_sources: ['No se ha podido consultar ninguna fuente de avisos.', 'No warning source could be read.'],
    no_bus: ['El bus de eventos no está disponible.', 'The event bus is not available.'],
    timeout: ['No ha contestado a tiempo; se reintenta en el próximo refresco.', 'It did not answer in time; it is retried on the next refresh.'],
    error: ['Ha fallado al prepararse.', 'It failed while being prepared.'],
    failed: ['No se ha podido cargar.', 'It could not be loaded.'],
  };
  const pick = (table, key, fallback) => table[key] ? tr(...table[key]) : (fallback ?? key);
  const say = note => (note && typeof note === 'object') ? (note[lang()] || note.en || note.es || '') : '';

  const data = {blocks: {}, settings: {}, period: period(), periods: Object.keys(PERIOD_LABEL)};
  let lastFailed = false, inflight = null, loadedAt = 0, host = null, timer = null, warmTimer = 0;
  let resumeChanged = false;
  const markResumeChanged = () => { resumeChanged = true; };
  let pendingConfirm = null;   // {key, text, label, run} for the one inline confirmation shown

  // -- time ----------------------------------------------------------------------------------------------------------
  const locale = () => (lang() === 'es' ? 'es-ES' : undefined);
  function ago(value) {
    if (value === null || value === undefined || value === '') return '';
    const ts = typeof value === 'number' ? value * 1000 : Date.parse(value);
    if (!isFinite(ts)) return String(value).slice(0, 16);
    const secs = Math.round((ts - Date.now()) / 1000);
    const rtf = new Intl.RelativeTimeFormat(locale(), {numeric: 'auto'});
    const abs = Math.abs(secs);
    if (abs < 60) return rtf.format(Math.round(secs), 'second');
    if (abs < 3600) return rtf.format(Math.round(secs / 60), 'minute');
    if (abs < 86400) return rtf.format(Math.round(secs / 3600), 'hour');
    return rtf.format(Math.round(secs / 86400), 'day');
  }
  function agoSeconds(age) { return typeof age === 'number' ? ago(Date.now() / 1000 - age) : ''; }

  // -- small builders ---------------------------------------------------------------------------------------------------
  function toast(msg, kind, detail) { (window.hubToast || H.ctx.toast)(msg, kind, detail); }
  function row(cls = '') { return el('li', 'ht-row ' + cls); }
  function meta(text, cls = '') { return el('span', 'ht-meta ' + cls, text); }
  function tag(text, cls = '') { return el('span', 'ht-tag ' + cls, text); }
  function linkTo(text, href, cls = 'ht-main') { const a = el('a', cls, text); a.href = href; return a; }
  function button(text, cls, onclick) { const b = el('button', cls, text); b.type = 'button'; b.onclick = onclick; return b; }

  function confirmRow(key, li) {
    if (!pendingConfirm || pendingConfirm.key !== key) return false;
    li.classList.add('is-confirm');
    li.setAttribute('role', 'group');
    li.setAttribute('aria-label', pendingConfirm.text);
    const yes = button(pendingConfirm.label, 'hub-btn ht-yes', () => { const run = pendingConfirm.run; pendingConfirm = null; render(); run(); });
    const no = button(tr('Cancelar', 'Cancel'), 'ghost ht-no', () => { pendingConfirm = null; render(); host?.querySelector(`[data-key="${CSS_ESCAPE(key)}"] .ht-main`)?.focus(); });
    li.append(el('span', 'ht-ask', pendingConfirm.text), yes, no);
    li.onkeydown = event => { if (event.key === 'Escape') { event.stopPropagation(); no.click(); } };
    queueMicrotask(() => yes.focus());
    return true;
  }
  const CSS_ESCAPE = s => (window.CSS && CSS.escape ? CSS.escape(s) : String(s).replace(/"/g, '\\"'));
  function ask(key, text, label, run) { pendingConfirm = {key, text, label, run}; render(); }

  // -- actions --------------------------------------------------------------------------------------------------------------
  async function openItem(item, key, confirmed = false) {
    const where = item.open || {};
    if (!window.HubOpenUri) { toast(tr('Abrir por URI no está disponible', 'Open by URI is not available'), 'err'); return; }
    if (where.ok === false || where.action === 'unavailable') { toast(say(where.note) || tr('No se puede abrir', 'Cannot open'), 'err'); return; }
    const name = where.app_name || where.app || item.app;
    if (where.action === 'start' && !confirmed) {
      ask(key, tr(`${name} está parada. ¿Arrancarla y abrir «${item.title}»?`, `${name} is stopped. Start it and open “${item.title}”?`),
        tr(`Arrancar ${name} y abrir`, `Start ${name} and open`), () => openItem(item, key, true));
      return;
    }
    let res = null;
    try { res = await window.HubOpenUri.open(item.uri, item.locator, {start: where.action === 'start', title: item.title, origin: item.origin || {view: 'today', hash: '#hub/search', label: ''}}); }
    catch (error) { toast(String(error), 'err'); return; }
    if (!res?.ok) toast(res?.error || tr('No se pudo abrir', 'Could not open'), 'err', say(res?.note));
    else toast(res.exact ? tr(`Abierto en ${res.app_name}`, `Opened in ${res.app_name}`) : say(res.note), res.exact ? 'ok' : 'info');
    refresh();
  }
  function openApp(app, key, confirmed = false) {
    const stopped = app.bucket ? app.bucket === 'stopped' : !['running', 'foreign', 'starting'].includes(app.state) && !app.where;
    if (stopped && !app.launchable) { location.hash = 'hub/apps'; window.hubFocusApplication?.(app.id); return; }
    if (stopped && !confirmed) {
      ask(key, tr(`${app.name} está parada. ¿Arrancarla y abrirla?`, `${app.name} is stopped. Start and open it?`),
        tr(`Arrancar ${app.name}`, `Start ${app.name}`), () => openApp(app, key, true));
      return;
    }
    Promise.resolve(window.hubOpenApplication?.(app.id)).finally(refresh);
  }

  // -- cards ----------------------------------------------------------------------------------------------------------------
  function attentionCard(block, list) {
    const all = block.items || [], few = all.length > 5 ? all.slice(0, 4) : all;      // the whole list is one page: Averías
    for (const item of few) {
      const li = row('is-bad');
      const label = item.kind === 'memory' && item.app === 'mopple' && item.source ? `${item.name} · ${item.source}` : item.lane ? `${item.name} · ${item.lane}` : item.name;
      li.append(linkTo(label, item.href || '#hub/knowledge_status'), meta(say(item.text)));
      const why = say(item.reason_text) || item.detail;
      if (why) li.append(meta(why, 'ht-detail'));
      list.append(li);
    }
    if (few.length < all.length) { const li = row(); li.append(linkTo(tr(`Ver las ${all.length}`, `See all ${all.length}`), '#hub/faults')); list.append(li); }
    if (block.partial?.memory === 'warming') {
      const li = el('li', 'ht-note ht-warming', tr('Comprobando la memoria central y las aplicaciones… Los avisos de la memoria aparecen en unos segundos.', 'Checking the central memory and the applications… Memory warnings show up in a few seconds.'));
      li.setAttribute('aria-busy', 'true');
      list.append(li);
    } else if (block.partial) list.append(el('li', 'ht-note', tr('Algunas fuentes de avisos no se han podido leer.', 'Some warning sources could not be read.')));
    if (typeof block.memory_age_s === 'number') list.append(el('li', 'ht-note ht-stale-note', tr(`Avisos de la memoria de ${agoSeconds(block.memory_age_s)}; se está leyendo de nuevo.`, `Memory warnings from ${agoSeconds(block.memory_age_s)}; being read again.`)));
  }
  function itemRow(item, key, list, when, pinned = false) {
    const li = row(); li.dataset.key = key;
    if (!confirmRow(key, li)) {
      const where = item.open || {};
      const main = button(item.title || item.uri, 'ht-main ht-link', () => openItem(item, key));
      main.title = item.uri;
      li.append(main);
      if (item.last) li.append(meta(say(item.last), 'ht-detail'));
      if (item.locator) li.append(tag(window.HubWords?.where(item.locator) || item.locator));
      if (item.kind) li.append(tag(window.HubWords?.kind(item.kind) || item.kind));
      if (item.change) li.append(tag(item.change === 'new' ? tr('nuevo', 'new') : tr('cambiado', 'changed'), item.change === 'new' ? 'is-new' : 'is-changed'));
      if (when) { const w = meta(when, 'ht-when'); if (item.when) w.title = window.HubOpenUri?.absolute(item.when) || item.when; li.append(w); }
      const how = where.ok === false || where.action === 'unavailable' ? tr('no se puede abrir', 'cannot open')
        : where.action === 'start' ? tr('app parada', 'app stopped') : where.exact ? tr('sitio exacto', 'exact place') : tr('portada', 'home page');
      li.append(tag(how, where.exact ? 'is-exact' : where.action === 'start' ? 'is-warn' : ''));
      // Its app has no exact place for it and the memory runs: the memory's own page of the item, as well.
      if (window.HubOpenUri?.memoryPage(where)) {
        li.append(button(window.HubOpenUri.memoryLabel(), 'ghost ht-memory-page', () => window.HubOpenUri.openMemory({uri: item.uri, locator: item.locator || '', title: item.title, open: where})));
      }
      if (window.HubHandoffs && (pinned || key.startsWith('res:'))) {
        li.append(button(window.HubHandoffs.title(), 'ghost ht-handoff', () => window.HubHandoffs.openFromHome(item)));
      }
      if (pinned) {
        if (window.HubRelated) li.append(button(window.HubRelated.title(), 'ghost ht-related', () => window.HubRelated.show(item)));
        const remove = button(tr('Desfijar', 'Unpin'), 'ghost ht-unpin', async () => {
          remove.disabled = true;
          if (await window.HubOpenUri?.setPin(item, false)) refresh();
          else {
            remove.disabled = false;
            toast(tr('No se pudo quitar el elemento fijado.', 'Could not remove the pinned item.'), 'err');
          }
        });
        remove.setAttribute('aria-label', tr(`Desfijar ${item.title || item.uri}`, `Unpin ${item.title || item.uri}`));
        li.append(remove);
      }
    }
    list.append(li);
  }
  function periodSwitch(block) {
    const box = el('div', 'ht-period'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', tr('Periodo', 'Period'));
    const current = block?.period || data?.period || period();
    for (const p of block?.periods || data?.periods || Object.keys(PERIOD_LABEL)) {
      const b = button(tr(...(PERIOD_LABEL[p] || [p, p])), 'ht-period-btn', () => {
        if (p === current) return;
        try { localStorage.setItem(PERIOD_KEY, p); } catch (_) { /* private mode */ }
        refresh();
      });
      b.dataset.period = p; b.setAttribute('aria-pressed', String(p === current));
      box.append(b);
    }
    return box;
  }
  function memoryCard(block, list, card) {
    card.insertBefore(periodSwitch(block), list);
    if (block.state === 'ok') {
      const n = block.total ?? block.count ?? 0;
      const where = block.period ? ' ' + tr(...(PERIOD_TEXT[block.period] || ['', ''])) : '';
      const sum = el('p', 'ht-counts ht-summary');
      sum.append(el('b', '', String(n)), document.createTextNode(' ' + tr(n === 1 ? 'elemento' : 'elementos', n === 1 ? 'item' : 'items') + where));
      for (const k of block.kinds || []) sum.append(tag(window.HubWords?.kind(k.kind, k.count) || `${k.kind} ${k.count}`));
      card.insertBefore(sum, list);
    }
    for (const group of block.groups || []) {
      const head = el('li', 'ht-group', group.name);
      if (group.count) head.append(el('span', 'ht-group-count', String(group.count)));
      list.append(head);
      group.items.forEach((item, i) => itemRow(item, `mem:${group.app}:${i}`, list, ago(item.when)));
      if (group.more) list.append(el('li', 'ht-note', tr(`y ${group.more} más`, `and ${group.more} more`)));
    }
    if (block.more_groups) list.append(el('li', 'ht-note', tr(`y ${block.more_groups} aplicaciones más`, `and ${block.more_groups} more applications`)));
  }
  function resumeCard(block, list, card) {
    if (block.pins?.length) {
      list.append(el('li', 'ht-group', tr('Fijados', 'Pinned')));
      for (const item of block.pins) {
        const key = 'pin:' + JSON.stringify([item.uri, item.locator || '']);
        itemRow(item, key, list, item.app_name, true);
      }
    }
    if (block.deliveries?.length) {
      list.append(el('li', 'ht-group', tr('Encargos entre apps', 'Cross-app deliveries')));
      for (const flow of block.deliveries) {
        const li = row('ht-delivery');
        const key = 'flow:' + flow.id;
        li.dataset.key = key;
        if (!confirmRow(key, li)) {
          li.append(linkTo(flow.title, '#hub/flows?' + new URLSearchParams({flow_id: flow.id})));
          li.append(meta(tr(`${flow.completed} de ${flow.total} pasos`, `${flow.completed} of ${flow.total} steps`)));
          if (flow.status === 'failed') li.append(tag(tr('Revisar encargo', 'Check delivery'), 'is-warn'));
          if (flow.result?.open?.action === 'open') {
            li.append(button(tr('Abrir resultado', 'Open result'), 'ghost ht-more',
              () => openItem({...flow.result, title: flow.title}, key)));
          }
        }
        list.append(li);
      }
    }
    if (block.state === 'off') {
      list.append(el('li', 'ht-note', tr('El historial está apagado: el Hub no apunta lo que abres.', 'History is off: the Hub does not note what you open.')));
    }
    (block.items || []).forEach((item, i) => {
      itemRow({...item, app: item.app}, `res:${i}`, list, `${item.app_name || item.app} · ${ago(item.ts)}`);
      // Opened from a Hub page (a search): the way back to it, with its query, filters and the row.
      const back = item.origin;
      const li = list.lastElementChild;
      if (back && typeof back.hash === 'string' && back.hash.startsWith('#hub/') && !['#hub/home', '#hub/search'].includes(back.hash) && li && !li.classList.contains('is-confirm')) {
        const text = back.view === 'search'
          ? tr(`Volver a la búsqueda «${back.label || '…'}»`, `Back to the search “${back.label || '…'}”`)
          : tr('Volver a donde estaba', 'Back to where it was');
        li.append(linkTo('← ' + text, back.hash, 'ht-back'));
      }
    });
    if ((block.apps || []).length) {
      list.append(el('li', 'ht-group', tr('Aplicaciones usadas hace poco', 'Recently used applications')));
      for (const app of block.apps) appRow(app, `rapp:${app.id}`, list, ago(app.last_ts));
    }
    const foot = el('div', 'ht-foot');
    const label = el('label', 'ht-switch');
    const box = document.createElement('input'); box.type = 'checkbox'; box.checked = data?.settings?.history !== false;
    box.onchange = async () => {
      const res = await api('/api/today/home/settings', {history: box.checked});
      toast(res?.ok ? (box.checked ? tr('El Hub apuntará lo que abras', 'The Hub will note what you open') : tr('Historial apagado y borrado', 'History turned off and cleared')) : res?.error || 'error', res?.ok ? 'ok' : 'err');
      refresh();
    };
    label.append(box, document.createTextNode(' ' + tr('Recordar lo que abro', 'Remember what I open')));
    foot.append(label);
    if ((block.items || []).length || (block.apps || []).length) {
      const key = 'clear-history';
      if (pendingConfirm?.key === key) {
        const li = row(); li.dataset.key = key; confirmRow(key, li); const ul = el('ul', 'ht-list'); ul.append(li); foot.append(ul);
      } else {
        foot.append(button(tr('Borrar historial', 'Clear history'), 'ghost ht-clear', () => ask(key,
          tr('¿Borrar la lista de lo abierto y de las apps usadas?', 'Clear the list of opened items and used apps?'),
          tr('Borrar historial', 'Clear history'), async () => {
            const res = await api('/api/today/home/history/clear', {});
            toast(res?.ok ? tr('Historial borrado', 'History cleared') : res?.error || 'error', res?.ok ? 'ok' : 'err');
            refresh();
          })));
      }
    }
    card.append(foot);
  }
  function freshnessCard(block, list) {
    for (const s of block.sources || []) {
      const li = row(s.late || s.failed ? 'is-bad' : '');
      li.append(linkTo(s.name || '?', '#hub/knowledge_status'));
      li.append(meta(s.last_ok ? tr(`último correcto ${agoSeconds(s.age_s) || ago(s.last_ok)}`, `last good ${agoSeconds(s.age_s) || ago(s.last_ok)}`) : tr('nunca ha ido bien', 'never succeeded')));
      if (s.every_hours) li.append(meta(tr(`cada ${s.every_hours} h`, `every ${s.every_hours} h`), 'ht-when'));
      if (s.failed) li.append(tag(tr('falló', 'failed'), 'is-bad'));
      else if (s.late) li.append(tag(tr('atrasada', 'late'), 'is-bad'));
      else li.append(tag(tr('al día', 'up to date'), 'is-ok'));
      list.append(li);
    }
    if ((block.apps || []).length) {
      list.append(el('li', 'ht-group', tr('Última escritura por aplicación', 'Last write by application')));
      for (const a of block.apps) {
        const li = row(a.stale ? 'is-bad ht-app-fresh' : 'ht-app-fresh');
        li.append(el('span', 'ht-main', a.name || a.app));
        const w = meta(a.last_recorded ? tr(`último dato ${ago(a.last_recorded)}`, `latest item ${ago(a.last_recorded)}`) : tr('sin datos', 'no items'));
        if (a.last_recorded) w.title = window.HubOpenUri?.absolute(a.last_recorded) || a.last_recorded;
        li.append(w);
        if (a.stale) li.append(tag(a.failing ? tr('importación fallida', 'import failed') : tr('importación atrasada', 'import behind'), 'is-bad'));
        list.append(li);
      }
    }
    if (block.partial) list.append(el('li', 'ht-note', tr('Parte de la frescura no se ha podido leer.', 'Part of the freshness could not be read.')));
  }
  function appRow(app, key, list, when) {
    const li = row(); li.dataset.key = key;
    if (!confirmRow(key, li)) {
      const where = app.where;
      const state = where ? tr(`en ${where}`, `on ${where}`) : app.bucket === 'asleep' ? tr('en reposo', 'asleep') : ['running', 'foreign', 'starting'].includes(app.state) ? tr('en marcha', 'running') : tr('parada', 'stopped');
      const stopped = !where && !['running', 'foreign', 'starting'].includes(app.state);
      li.append(button(app.name, 'ht-main ht-link', () => openApp(app, key)));
      if (when) li.append(meta(when, 'ht-when'));
      li.append(tag(state, stopped ? '' : 'is-ok'));
    }
    list.append(li);
  }
  function appsCard(block, list, card) {
    const c = block.counts || {};
    const counts = el('p', 'ht-counts');
    const chip = (n, es, en, cls) => { const a = linkTo('', '#hub/apps', 'ht-count ' + cls); a.append(el('b', '', String(n || 0)), document.createTextNode(' ' + tr(es, en))); counts.append(a); };
    chip(c.running, 'en marcha', 'running', 'is-ok');
    if (c.asleep) chip(c.asleep, 'en reposo', 'asleep', '');
    chip(c.stopped, c.stopped === 1 ? 'parada' : 'paradas', 'stopped', '');
    chip(c.elsewhere, 'en otra máquina', 'on another machine', 'is-info');
    card.insertBefore(counts, list);
    for (const app of block.shortcuts || []) appRow(app, `app:${app.id}`, list);
  }
  function activityCard(block, list) {
    // First the things themselves, each with a way in; then how much happened in each application.
    (block.things || []).forEach((item, i) => itemRow(item, `act:${i}`, list, `${item.app_name || item.app}, ${ago(item.ts)}`));
    const say = (t) => window.HubWords?.event(t.type, t.count) || '';
    for (const a of block.apps || []) {
      const li = row('ht-activity');
      const name = linkTo(a.name, '#hub/apps');
      name.onclick = () => window.hubFocusApplication?.(a.app);
      li.append(name, meta(tr(`${a.total} ${a.total === 1 ? 'cambio' : 'cambios'}`, `${a.total} ${a.total === 1 ? 'change' : 'changes'}`), 'ht-when'));
      const types = el('span', 'ht-types');
      const told = a.types.filter(say), others = a.types.filter(t => !say(t)), more = others.length + a.more_types;
      for (const t of told) { const chip = tag(say(t)); chip.title = t.type; types.append(chip); }
      if (more) {      // no words for them: how many kinds, and their names for whoever asks
        const rest = meta(told.length ? tr(`y ${more} ${more === 1 ? 'clase' : 'clases'} más`, `and ${more} more ${more === 1 ? 'kind' : 'kinds'}`)
          : tr(`de ${more} ${more === 1 ? 'clase' : 'clases'}`, `of ${more} ${more === 1 ? 'kind' : 'kinds'}`));
        rest.title = others.map(t => `${t.type} ×${t.count}`).join(' · '); types.append(rest);
      }
      li.append(types);
      list.append(li);
    }
    if (block.more_apps) list.append(el('li', 'ht-note', tr(`y ${block.more_apps} aplicaciones más`, `and ${block.more_apps} more applications`)));
    if (block.capped) list.append(el('li', 'ht-note', tr('Recuento de los 2000 eventos más recientes.', 'Counts of the 2000 most recent events.')));
    // The plumbing (tool calls, fetches, progress ticks) is counted apart, below what happened to your things.
    const inner = block.internal;
    if (inner?.total) {
      const n = inner.total.toLocaleString(locale());
      const li = el('li', 'ht-note ht-internal', tr(`Además, ${n} llamadas internas entre aplicaciones`, `Also ${n} internal calls between applications`));
      if ((inner.types || []).length) li.title = inner.types.map(t => `${t.type} ×${t.count}`).join(' · ');
      list.append(li);
    }
  }
  const FILL = {attention: attentionCard, memory: memoryCard, resume: resumeCard, freshness: freshnessCard, apps: appsCard, activity: activityCard};

  function card(name) {
    const sec = el('section', 'ht-card');
    sec.dataset.block = name;
    const id = 'ht-title-' + name;
    sec.setAttribute('aria-labelledby', id);
    const head = el('h3', '', tr(...TITLES[name])); head.id = id;
    sec.append(head);
    let block = data.blocks[name];
    const list = el('ul', 'ht-list');
    if (!block) {
      sec.dataset.state = 'loading';
      sec.setAttribute('aria-busy', 'true');
      sec.append(el('p', 'ht-empty', tr('Cargando…', 'Loading…')));
      return sec;
    }
    sec.dataset.state = block.state || 'unavailable';
    // The source fails now but the card has an earlier good answer: draw that one, saying clearly how old it is and why.
    const stale = block.state === 'unavailable' && block.stale && block.last && ['ok', 'empty', 'off'].includes(block.last.state);
    if ((block.state === 'unavailable' && !stale) || block.state === 'unsupported') {
      // Without the central memory neither card has anything to say: the first one says it for both.
      sec.hidden = name === 'freshness' && block.reason === 'memory_down' && data.blocks.memory?.reason === 'memory_down';
      const p = el('p', 'ht-empty ht-unavailable', pick(REASONS, block?.reason || 'failed', tr('No disponible.', 'Not available.')));
      if (name === 'memory' && block) sec.append(periodSwitch(block));
      sec.append(p);
      if (name === 'memory' && block?.reason === 'memory_down') sec.append(linkTo(tr('Ver la memoria central', 'See the central memory'), '#hub/knowledge_status', 'ht-more'));
      return sec;
    }
    if (stale) {
      sec.dataset.stale = 'true';
      const note = el('p', 'ht-stale');
      note.setAttribute('role', 'status');
      note.append(el('b', '', tr(`Sin actualizar · dato de ${ago(block.updated_at)}`, `Not updated · data from ${ago(block.updated_at)}`)),
        document.createTextNode(' · ' + pick(REASONS, block.reason || 'failed', tr('No disponible.', 'Not available.'))));
      if (block.updated_at) note.title = new Date(block.updated_at * 1000).toLocaleString(locale());
      sec.append(note);
      if (name === 'memory' && block.reason === 'memory_down') note.append(document.createTextNode(' '), linkTo(tr('Ver la memoria central', 'See the central memory'), '#hub/knowledge_status', 'ht-more'));
      block = block.last;
    }
    const count = name === 'attention' ? (block.items || []).length : name === 'freshness' ? (block.late || 0) + (block.failed || 0) + (block.apps_late || 0) : 0;
    if (count) head.append(el('span', 'ht-badge', String(count)));
    sec.append(list);
    if (block.state === 'empty' || block.state === 'off') {
      // «Nothing pending» is only said once every source was read: not while the memory's report is on its way.
      const warming = name === 'attention' && block.partial?.memory === 'warming';
      if (block.state === 'empty' && !warming) list.append(el('li', 'ht-empty', tr(...EMPTY[name])));
    }
    FILL[name](block, list, sec);
    return sec;
  }

  function drawStamp(stamp) {
    if (!stamp) return;
    const failed = lastFailed && !inflight;
    stamp.classList.toggle('is-stale', failed);
    stamp.textContent = inflight ? (loadedAt ? tr('Actualizando…', 'Updating…') : '')
      : failed ? (loadedAt ? tr(`El Hub no ha contestado · datos de ${ago(loadedAt / 1000)}`, `The Hub did not answer · data from ${ago(loadedAt / 1000)}`) : tr('El Hub no ha contestado', 'The Hub did not answer'))
      : loadedAt ? tr(`Actualizado ${ago(loadedAt / 1000)}`, `Updated ${ago(loadedAt / 1000)}`) : '';
  }
  function render(name) {
    if (!host || !host.isConnected) return;
    const focusKey = document.activeElement?.closest?.('.ht-row')?.dataset.key;
    const wasHere = host.contains(document.activeElement);
    const focusClass = wasHere ? [...(document.activeElement.classList || [])].find(c => c.startsWith('ht-')) : null;
    const existing = name && host.querySelector(`.ht-card[data-block="${name}"]`);
    if (existing) {
      const focused = existing.contains(document.activeElement);
      existing.replaceWith(card(name));
      if (!focused) return;
    } else {
      host.replaceChildren();
      host.classList.add('hub-today');
      if (ORDER === MACHINE) host.setAttribute('aria-labelledby', 'hub-page-title'); else host.setAttribute('aria-labelledby', 'ht-title-' + ORDER[0]);
      const head = el('div', 'hub-today-head');
      const stamp = el('span', 'hub-today-stamp');
      stamp.setAttribute('role', 'status');
      drawStamp(stamp);
      const again = button(tr('Actualizar', 'Refresh'), 'ghost hub-today-refresh', refresh);
      head.append(el('span', 'spacer'), stamp, again);
      const grid = el('div', 'hub-today-grid');
      for (const key of ORDER) grid.append(card(key));
      if (ORDER === MACHINE) host.append(head);
      host.append(grid);
    }
    if (wasHere && !pendingConfirm) {
      const target = focusKey ? host.querySelector(`[data-key="${CSS_ESCAPE(focusKey)}"] .ht-main`) : focusClass ? host.querySelector('.' + focusClass) : null;
      target?.focus({preventScroll: true});
    }
  }

  async function load(fresh = false) {
    if (inflight) return inflight;
    if (ORDER.includes('resume')) resumeChanged = false;
    const requestedPeriod = period();
    if (data.period !== requestedPeriod) delete data.blocks.memory;
    data.period = requestedPeriod;
    let answered = 0;
    inflight = Promise.all(ORDER.map(async name => {
      const query = new URLSearchParams({period: requestedPeriod, block: name});
      if (fresh) query.set('fresh', '1');
      const reply = await api('/api/today/home?' + query).catch(() => null);
      if (reply?.ok) answered += 1;
      const incoming = reply?.blocks?.[name] || {state: 'unavailable', reason: 'failed'};
      const before = data.blocks[name];
      const last = before?.last || before;
      if (incoming.state === 'unavailable' && !incoming.last && last && ['ok', 'empty', 'off'].includes(last.state)) {
        // The Hub did not answer (or forgot): the card keeps what it was showing, with its age and the reason.
        data.blocks[name] = {...incoming, stale: true, last, updated_at: before.updated_at};
      } else {
        data.blocks[name] = {...incoming, updated_at: incoming.updated_at ?? reply?.generated_ts};
      }
      if (name === 'resume' && reply?.settings) data.settings = reply.settings;
      if (name === 'attention') {
        if (reply?.ok) window.dispatchEvent(new CustomEvent('hub:attention', {detail: incoming}));
        clearTimeout(warmTimer);
        if (incoming.partial?.memory === 'warming' || incoming.memory_age_s != null) {
          warmTimer = setTimeout(() => { if (visible() && !pendingConfirm) load(false); }, WARMING_MS);
        }
      }
      render(name);
    })).finally(() => {
      inflight = null;
      lastFailed = !answered;
      if (answered) loadedAt = Date.now();
      drawStamp(host?.querySelector('.hub-today-stamp'));
    });
    render();
    return inflight;
  }
  function refresh() { return Promise.resolve(inflight).then(() => load(true)); }
  function visible() { return !!host && host.isConnected && !document.hidden && host.offsetParent !== null; }
  function tick() { if (visible() && Date.now() - loadedAt >= REFRESH_MS - 500 && !pendingConfirm) load(false); }

  window.HubTodayHome = {
    /** Mount the cards into ``container`` (the page rebuilds often: the last answer renders at once); ``names``, only those. */
    mount(container, names = MACHINE) {
      host = container; ORDER = names; pendingConfirm = null;
      render();
      if (resumeChanged && names.includes('resume') || names.some(name => !data.blocks[name])) refresh();
      else if (Date.now() - loadedAt > REFRESH_MS) load(false);
      if (!timer) {
        timer = window.hubPulse ? hubPulse(5000, tick) : setInterval(tick, 5000);
        document.addEventListener('visibilitychange', tick);
      }
    },
    refresh: () => load(true),
    deliveriesChanged: markResumeChanged,
    resumeChanged: markResumeChanged,
  };
  // The Home page may have been drawn before this script ran: fill its empty slot.
  const waiting = document.querySelector('section.hub-today:empty');
  if (waiting) window.HubTodayHome.mount(waiting, waiting.dataset.only?.split(' ') || undefined);
  window.dispatchEvent(new CustomEvent('hub:today-home-ready'));
})();
