// Hoard Hub: the central memory panel (facet knowledge_status). Read only: where each running app reads its
// knowledge from (local, shadow or the central memory), and the central memory's refresh sources and vectors.
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, lang, L} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/knowledge_status.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = CSS;
    document.head.append(link);
  }
  const STAGES = {
    local: ['Local', 'Local'],
    shadow: ['Sombra', 'Shadow'],
    mopple: ['Memoria central', 'Central memory'],
  };
  const CODES = {
    errors: ['Errores al consultar la memoria central', 'Errors asking the central memory'],
    mopple_unreachable: ['No alcanza la memoria central', 'Cannot reach the central memory'],
    refused: ['Publicaciones rechazadas', 'Publications refused'],
    unreachable: ['La aplicación no responde', 'The application does not answer'],
    mopple_down: ['La memoria central no está en marcha', 'The central memory is not running'],
    mopple_unreachable_api: ['La memoria central no responde a su estado', 'The central memory does not answer its status'],
    refresh_failed: ['Refresco fallido', 'Refresh failed'],
    refresh_conflict: ['Refresco en conflicto', 'Refresh in conflict'],
    refresh_stale: ['Sin refrescar en más de 2 días', 'Not refreshed for more than 2 days'],
    refresh_long: ['Refresco con más de 2 h de retraso', 'Refresh is more than 2 hours overdue'],
    refresh_error: ['El refresco periódico ha fallado', 'The periodic refresh failed'],
    refresh_problems: ['El plan de refresco tiene entradas no válidas', 'The refresh plan has invalid entries'],
    vectors_error: ['El relleno de vectores ha fallado', 'The vector filler failed'],
  };
  const MATCHES = {
    strict: ['todas las palabras', 'every word'], all: ['todas las palabras', 'every word'], any: ['cualquier palabra', 'any word'],
    text: ['por el texto', 'by its text'], phrase: ['la frase exacta', 'the exact phrase'], semantic: ['por el sentido', 'by meaning'],
  };
  // What a lane's figures mean and what to do with them, in one line (knowledge_status.verdict).
  const VERDICTS = {
    unused: ['Preparada, sin usar todavía.', 'Set up, not used yet.'],
    few: ['Pocas comparaciones para juzgar.', 'Too few comparisons to tell.'],
    low: ['Encuentra poco de lo que encuentra la aplicación. No la cambies aún: mira si a la memoria le faltan sus datos.',
      'It finds little of what the application finds. Do not switch yet: check whether the memory lacks its data.'],
    partial: ['Encuentra parte de lo que encuentra la aplicación.', 'It finds part of what the application finds.'],
    ready: ['Encuentra casi lo mismo que la aplicación. Se puede cambiar.', 'It finds nearly the same as the application. It can switch.'],
  };
  const RESULTS = {
    complete: ['Completo', 'Complete'], failed: ['Fallido', 'Failed'], conflict: ['En conflicto', 'In conflict'],
    partial: ['Parcial', 'Partial'], skipped: ['Omitido', 'Skipped'], dry_run: ['Simulación', 'Dry run'],
  };
  const SPACES = {items: ['Elementos', 'Items'], chunks: ['Fragmentos', 'Fragments']};
  const WORKERS = {
    idle: ['en espera', 'idle'], waiting: ['en espera', 'waiting'], running: ['trabajando', 'working'],
    complete: ['al día', 'up to date'], available: ['disponible', 'available'], unavailable: ['sin modelo', 'no model'],
    error: ['con error', 'failed'], no_model: ['sin modelo', 'no model'],
    embedding_unavailable: ['el modelo no contesta', 'the model does not answer'],
  };
  const pick = (table, key) => (table[key] ? tr(...table[key]) : key);
  const locale = () => (lang() === 'es' ? 'es-ES' : 'en-GB');
  const DASH = '\u2014';
  const num = (n) => (n === null || n === undefined ? DASH : Number(n).toLocaleString(locale()));
  const share = (x) => (x === null || x === undefined ? DASH : new Intl.NumberFormat(locale(), {style: 'percent', maximumFractionDigits: 0}).format(x));
  const when = (iso) => {
    if (!iso) return DASH;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return new Intl.DateTimeFormat(locale(), {dateStyle: 'medium', timeStyle: 'short'}).format(d);
  };
  const ago = (seconds) => {
    if (seconds === null || seconds === undefined) return '';
    const days = Math.floor(seconds / 86400);
    if (days >= 1) return tr(days === 1 ? 'hace 1 día' : `hace ${days} días`, days === 1 ? '1 day ago' : `${days} days ago`);
    const hours = Math.floor(seconds / 3600);
    if (hours >= 1) return tr(`hace ${hours} h`, `${hours} h ago`);
    return tr('hace menos de 1 h', 'less than 1 h ago');
  };

  let refresh, notice, stamp, body, request = null, data = null, failed = false, loadedAt = 0;

  function cell(label, value, cls) {
    const td = el('td', cls || '');
    td.dataset.label = label;
    if (value instanceof Node) td.append(value);
    else td.textContent = value;
    return td;
  }
  function sub(text, cls) { return el('span', 'ks-sub' + (cls ? ' ' + cls : ''), text); }
  function table(headers) {
    const t = el('table', 'ks-table');
    const head = el('tr');
    for (const [label, cls] of headers) {
      const th = el('th', cls || '', label);
      th.scope = 'col';
      head.append(th);
    }
    const thead = el('thead');
    thead.append(head);
    const tbody = el('tbody');
    t.append(thead, tbody);
    return [t, tbody];
  }
  function appLink(name, url) {
    if (!url) return el('strong', '', name);
    const a = el('a', '', name);
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener';
    return a;
  }
  function attentionText(item) {
    const where = [item.name || item.app, item.lane && tr(`carril ${item.lane}`, `lane ${item.lane}`),
      item.source && tr(`fuente ${item.source}`, `source ${item.source}`)].filter(Boolean).join(' · ');
    return `${where}: ${pick(CODES, item.code)}${item.detail ? ` (${item.detail})` : ''}`;
  }

  function attentionSection(items) {
    const sec = el('section', 'ks-section ks-attention');
    sec.setAttribute('aria-labelledby', 'ks-attention-title');
    const h = el('h3', '', items.length ? tr(`Necesita atención (${items.length})`, `Needs attention (${items.length})`)
      : tr('Sin avisos', 'Nothing needs attention'));
    h.id = 'ks-attention-title';
    if (items.length) h.dataset.state = 'bad';
    sec.append(h);
    if (items.length) {
      const ul = el('ul');
      for (const item of items) ul.append(el('li', '', attentionText(item)));
      sec.append(ul);
    }
    return sec;
  }

  function laneRow(app, lane, tbody) {
    const tr_ = el('tr');
    if (app.attention.length) tr_.dataset.attention = 'true';
    const head = el('div');
    head.append(appLink(app.name, app.url));
    if (lane && lane.lane) head.append(sub(tr('Carril: ', 'Lane: ') + lane.lane));
    if (lane && [lane.published, lane.pending, lane.refused].some((v) => v !== null && v !== undefined)) {
      const mode = lane.publish === true ? 'on' : lane.publish === false ? 'off' : lane.publish;
      const line = sub(tr('Publicación', 'Publishing') + (mode ? ` (${mode})` : '') + ': ' + [
        `${num(lane.published)} ${tr('publicadas', 'published')}`, `${num(lane.pending)} ${tr('pendientes', 'pending')}`, ''].join(' · '));
      line.append(el('span', lane.refused ? 'ks-bad' : '', `${num(lane.refused)} ${tr('rechazadas', 'refused')}`));
      head.append(line);
    }
    if (!lane && app.modules_off && app.modules_off.length) {
      head.append(sub(tr('Módulos parados, no se consultan: ', 'Stopped modules, not read: ') + app.modules_off.join(', ')));
    }
    if (lane && app.modules_off && app.modules_off.length && lane === app.lanes[app.lanes.length - 1]) {
      head.append(sub(tr('Módulos parados, no se consultan: ', 'Stopped modules, not read: ') + app.modules_off.join(', ')));
    }
    tr_.append(cell(tr('Aplicación', 'Application'), head, 'ks-head'));
    const stage = el('span', 'ks-stage');
    if (app.state === 'unreachable') {
      stage.dataset.stage = 'bad';
      stage.textContent = tr('No responde', 'Not answering');
      const box = el('div');
      box.append(stage);
      if (app.error) box.append(sub(app.error));
      tr_.append(cell(tr('Etapa', 'Stage'), box));
    } else if (lane && lane.kind === 'publish') {
      stage.dataset.stage = 'none';
      stage.textContent = tr('Solo publica en la memoria central', 'Only publishes to the central memory');
      tr_.append(cell(tr('Etapa', 'Stage'), stage));
    } else if (lane && lane.kind === 'unavailable') {
      stage.dataset.stage = 'none';
      stage.textContent = tr('No disponible', 'Not available');
      const box = el('div');
      box.append(stage);
      if (lane.unavailable) box.append(sub(lane.unavailable === 'no block' ? tr('sin bloque de conocimiento', 'no knowledge block') : lane.unavailable));
      tr_.append(cell(tr('Etapa', 'Stage'), box));
    } else if (!lane) {
      stage.dataset.stage = 'none';
      stage.textContent = tr('Sin lectura desde la memoria central', 'Does not read from the central memory');
      tr_.append(cell(tr('Etapa', 'Stage'), stage));
    } else {
      stage.dataset.stage = lane.stage || 'none';
      stage.textContent = lane.stage ? pick(STAGES, lane.stage) : (lane.backend || DASH);
      const box = el('div');
      box.append(stage);
      if (lane.backend && lane.stage && lane.backend !== lane.stage) {
        box.append(sub(tr(`Ajuste: ${lane.backend}`, `Setting: ${lane.backend}`)));
      }
      if (lane.match) box.append(sub(tr('Busca ', 'Searches ') + pick(MATCHES, lane.match)));
      if (VERDICTS[lane.verdict]) box.append(sub(tr(...VERDICTS[lane.verdict]), lane.verdict === 'low' ? 'ks-warn' : ''));
      tr_.append(cell(tr('Etapa', 'Stage'), box));
    }
    const has = Boolean(lane) && lane.kind === 'read';
    tr_.append(cell(tr('Comparaciones', 'Comparisons'), has ? num(lane.comparisons) : DASH, 'num'));
    tr_.append(cell(tr('Coincidencia media', 'Mean overlap'), has ? share(lane.mean_overlap) : DASH, 'num'));
    tr_.append(cell(tr('Cobertura de lo local', 'Local recall'), has ? share(lane.mean_local_recall) : DASH, 'num'));
    const served = el('div');
    served.append(document.createTextNode(has ? num(lane.served_by_mopple) : DASH));
    if (has && lane.last_mopple_ms !== null && lane.last_mopple_ms !== undefined) {
      served.append(sub(tr(`última: ${num(Math.round(lane.last_mopple_ms))} ms`, `last: ${num(Math.round(lane.last_mopple_ms))} ms`)));
    }
    tr_.append(cell(tr('Servidas por la memoria central', 'Served by the central memory'), served, 'num'));
    const back = el('div');
    back.append(document.createTextNode(has ? num(lane.fallbacks) : DASH));
    if (has && lane.last_fallback_reason) back.append(sub(lane.last_fallback_reason));
    tr_.append(cell(tr('Vueltas a local', 'Fell back to local'), back, 'ks-text'));
    const errors = el('div');
    // A cumulative count whose reads work now (or that has not grown for a while) is history: shown, not in red.
    const past = has && lane.errors && lane.errors_past;
    const count = el('span', has && lane.errors && !past ? 'ks-bad' : '', has ? num(lane.errors) : DASH);
    errors.append(count);
    if (past) errors.append(sub(tr('antiguos: la lectura actual funciona', 'past: reading works now')));
    if (has && lane.mopple_reachable === false) errors.append(sub(tr('sin conexión con la memoria central', 'no connection to the central memory'), 'ks-bad'));
    if (has && lane.last_error) errors.append(sub(lane.last_error));
    tr_.append(cell(tr('Errores', 'Errors'), errors, 'ks-text ks-wide'));
    tbody.append(tr_);
  }

  function appsSection(d) {
    const sec = el('section', 'ks-section');
    sec.setAttribute('aria-labelledby', 'ks-apps-title');
    const h = el('h3', '', tr('Aplicaciones en marcha', 'Running applications'));
    h.id = 'ks-apps-title';
    sec.append(h);
    const s = d.summary;
    if (!s.running) {
      sec.append(el('p', 'hint', tr('No hay aplicaciones en marcha que consultar.', 'No running applications to read.')));
    } else {
      const parts = [
        tr(`${s.stages.mopple} en memoria central`, `${s.stages.mopple} on the central memory`),
        tr(`${s.stages.shadow} en sombra`, `${s.stages.shadow} in shadow`),
        tr(`${s.stages.local} en local`, `${s.stages.local} local`),
        tr(`${s.no_block} sin lectura desde la memoria central`, `${s.no_block} not reading from the central memory`),
      ];
      if (s.publish_only) parts.push(tr(`${s.publish_only} solo publican`, `${s.publish_only} only publish`));
      if (s.unreachable) parts.push(tr(`${s.unreachable} sin respuesta`, `${s.unreachable} not answering`));
      sec.append(el('p', 'hint', tr(`${s.running} en marcha: `, `${s.running} running: `) + parts.join(' · ')));
      const [t, tbody] = table([[tr('Aplicación', 'Application')], [tr('Etapa', 'Stage')],
        [tr('Comparaciones', 'Comparisons'), 'num'], [tr('Coincidencia media', 'Mean overlap'), 'num'],
        [tr('Cobertura de lo local', 'Local recall'), 'num'], [tr('Servidas por la memoria central', 'Served by the central memory'), 'num'],
        [tr('Vueltas a local', 'Fell back to local'), 'ks-text'], [tr('Errores', 'Errors'), 'ks-text ks-wide']]);
      t.setAttribute('aria-labelledby', 'ks-apps-title');
      for (const app of d.apps) {
        if (app.lanes.length) for (const lane of app.lanes) laneRow(app, lane, tbody);
        else laneRow(app, null, tbody);
      }
      sec.append(t);
    }
    if (d.hosted && d.hosted.length) {
      const det = el('details', 'ks-stopped');
      const n = d.hosted.length;
      det.append(el('summary', '', n === 1 ? tr('1 aplicación vive dentro de otra y se consulta con ella', '1 application lives inside another and is read with it')
        : tr(`${n} aplicaciones viven dentro de otra y se consultan con ella`, `${n} applications live inside another and are read with it`)));
      det.append(el('p', 'hint', d.hosted.map((a) => (a.name.includes('\u00b7') ? a.name : `${a.name} (${a.host})`)).join(' · ')));
      sec.append(det);
    }
    if (d.stopped.length) {
      const det = el('details', 'ks-stopped');
      const n = d.stopped.length;
      det.append(el('summary', '', n === 1 ? tr('1 aplicación parada no se consulta', '1 stopped application is not read')
        : tr(`${n} aplicaciones paradas no se consultan`, `${n} stopped applications are not read`)));
      det.append(el('p', 'hint', d.stopped.map((a) => a.name).join(' · ')));
      sec.append(det);
    }
    return sec;
  }
  function refreshPart(r) {
    const frag = el('div');
    const h = el('h4', '', tr('Refresco de fuentes', 'Source refresh'));
    h.id = 'ks-refresh-title';
    frag.append(h);
    if (r.error) frag.append(el('p', 'hint ks-bad', tr(`No se ha podido leer el refresco (${r.error}).`, `Could not read the refresh (${r.error}).`)));
    if (!r.available) return frag;
    const facts = [];
    if (!r.enabled) facts.push(tr('Sin plan de refresco en esta instancia.', 'No refresh plan on this instance.'));
    if (r.running) facts.push(tr('Refrescando ahora.', 'Refreshing now.'));
    if (r.background && r.background.status) {
      facts.push(tr('Refresco periódico: ', 'Periodic refresh: ') + pick(WORKERS, r.background.status)
        + (r.background.error ? ` (${r.background.error})` : ''));
    }
    if (r.problems && r.problems.length) facts.push(tr('Entradas no válidas: ', 'Invalid entries: ') + r.problems.join('; '));
    if (facts.length) frag.append(el('p', 'hint', facts.join(' ')));
    if (!r.sources.length) return frag;
    const [t, tbody] = table([[tr('Fuente', 'Source')], [tr('Última ejecución', 'Last run')], [tr('Resultado', 'Result')],
      [tr('Último correcto', 'Last good run')], [tr('Cada', 'Every'), 'num']]);
    t.setAttribute('aria-labelledby', 'ks-refresh-title');
    for (const s of r.sources) {
      const row = el('tr');
      if (s.attention.length) row.dataset.attention = 'true';
      row.append(cell(tr('Fuente', 'Source'), el('strong', '', s.name), 'ks-head'));
      row.append(cell(tr('Última ejecución', 'Last run'), when(s.last_run_at)));
      const result = el('div');
      const bad = s.attention.includes('refresh_failed') || s.attention.includes('refresh_conflict');
      result.append(el('span', 'ks-stage', s.status ? pick(RESULTS, s.status) : DASH));
      result.firstChild.dataset.stage = bad ? 'bad' : s.ok ? 'ok' : 'none';
      if (s.error) result.append(sub(s.error));
      row.append(cell(tr('Resultado', 'Result'), result));
      const good = el('div');
      good.append(document.createTextNode(when(s.last_ok)));
      const stale = s.attention.includes('refresh_stale');
      const age = s.last_ok ? ago(s.age_s) : tr('nunca', 'never');
      if (age) good.append(sub(stale ? `${age} · ${tr('más de 2 días', 'over 2 days')}` : age, stale ? 'ks-bad' : ''));
      row.append(cell(tr('Último correcto', 'Last good run'), good));
      row.append(cell(tr('Cada', 'Every'), s.every_hours === null ? DASH : `${num(s.every_hours)} h`, 'num'));
      tbody.append(row);
    }
    frag.append(t);
    return frag;
  }

  function vectorsPart(v) {
    const frag = el('div');
    const h = el('h4', '', tr('Cobertura de vectores', 'Vector coverage'));
    h.id = 'ks-vectors-title';
    frag.append(h);
    if (v.error) frag.append(el('p', 'hint ks-bad', tr(`No se ha podido leer la cobertura (${v.error}).`, `Could not read the coverage (${v.error}).`)));
    if (!v.available) return frag;
    if (v.filler) {
      const f = v.filler;
      const bits = [tr('Relleno en segundo plano: ', 'Background filler: ') + (f.status ? pick(WORKERS, f.status) : DASH)];
      if (f.embedded !== null && f.embedded !== undefined) bits.push(tr(`${num(f.embedded)} añadidos`, `${num(f.embedded)} added`));
      if (f.model) bits.push(f.model);
      if (f.error) bits.push(f.error);
      frag.append(el('p', 'hint' + (v.attention.length ? ' ks-bad' : ''), bits.join(' · ')));
    }
    if (!v.spaces.length) {
      frag.append(el('p', 'hint', tr('Sin datos de cobertura.', 'No coverage data.')));
      return frag;
    }
    const [t, tbody] = table([[tr('Espacio', 'Space')], [tr('Con texto', 'With text'), 'num'],
      [tr('Con vector', 'With a vector'), 'num'], [tr('Cobertura', 'Coverage'), 'num']]);
    t.setAttribute('aria-labelledby', 'ks-vectors-title');
    for (const s of v.spaces) {
      const row = el('tr');
      row.append(cell(tr('Espacio', 'Space'), el('strong', '', pick(SPACES, s.space)), 'ks-head'));
      row.append(cell(tr('Con texto', 'With text'), num(s.with_text), 'num'));
      const vec = el('div');
      vec.append(document.createTextNode(num(s.with_vector)));
      const models = Object.keys(s.by_model || {});
      if (models.length) vec.append(sub(models.join(', ')));
      row.append(cell(tr('Con vector', 'With a vector'), vec, 'num'));
      row.append(cell(tr('Cobertura', 'Coverage'), s.percent === null ? DASH : share(s.percent / 100), 'num'));
      tbody.append(row);
    }
    frag.append(t);
    return frag;
  }

  function moppleSection(m) {
    const sec = el('section', 'ks-section');
    sec.setAttribute('aria-labelledby', 'ks-mopple-title');
    const h = el('h3', '', tr('Memoria central', 'Central memory'));
    h.id = 'ks-mopple-title';
    sec.append(h);
    if (!m.registered) {
      sec.append(el('p', 'hint', tr('No hay ninguna memoria central registrada en este Hub.', 'No central memory is registered in this Hub.')));
      return sec;
    }
    const line = el('p', 'hint');
    line.append(appLink(m.name, m.url), document.createTextNode(' · '),
      el('span', m.running ? '' : 'ks-bad', m.running ? tr('en marcha', 'running') : tr('parada: no se puede leer su refresco ni sus vectores', 'stopped: its refresh and vectors cannot be read')));
    sec.append(line);
    if (!m.running) return sec;
    sec.append(refreshPart(m.refresh), vectorsPart(m.vectors));
    return sec;
  }

  function render() {
    if (!body) return;
    refresh.textContent = failed && !request ? tr('Reintentar', 'Retry') : tr('Actualizar', 'Refresh');
    refresh.disabled = Boolean(request);
    body.setAttribute('aria-busy', String(Boolean(request)));
    if (request) notice.textContent = tr('Leyendo el estado de las aplicaciones…', 'Reading the applications…');
    else if (failed) notice.textContent = tr('No se ha podido leer el estado. Vuelve a intentarlo.', 'Could not read the status. Try again.');
    else notice.textContent = '';
    stamp.textContent = data ? tr(`Leído: ${when(data.generated_at)}`, `Read: ${when(data.generated_at)}`) : '';
    if (!data) {
      if (!request) body.replaceChildren();
      return;
    }
    body.replaceChildren(attentionSection(data.attention), appsSection(data), moppleSection(data.mopple));
  }

  async function load(fresh) {
    if (request) return;
    request = api('/api/knowledge/status' + (fresh === true ? '?fresh=1' : ''));
    render();
    try {
      const reply = await request;
      failed = !(reply && reply.ok);
      if (!failed) { data = reply; loadedAt = Date.now(); }
    } catch (_) {
      failed = true;
    } finally {
      request = null;
      render();
    }
  }

  H.register('knowledge_status', {
    placement: 'tab',
    label: {es: 'Memoria central', en: 'Central memory'},
    order: 71,
    mount(container) {
      const tools = el('div', 'tab-tools');
      refresh = el('button', 'ghost small', tr('Actualizar', 'Refresh'));
      refresh.type = 'button';
      refresh.onclick = () => load(true);
      notice = el('span', 'hint');
      notice.setAttribute('role', 'status');
      stamp = el('span', 'hint ks-stamp');
      tools.append(refresh, notice, stamp);
      body = el('div', 'ks-body');
      container.append(tools, body);
    },
    load: () => load(false),
    tick: () => { if (Date.now() - loadedAt > 30000) load(false); },
  });
})();