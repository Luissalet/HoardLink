/* Hoard Hub: «Resumen» (facet summaries). What is pending in the notices, one line per thing, from GET /api/summary.
   Every line goes to its place and is settled right there: open, done, put off, set aside, silence its type; any of
   them can be undone. «Qué interrumpe» holds the hours of the two summaries, the ordered rules as sentences, what was
   learned from what the person opens or sets aside, and how the last week would have gone with them.
   window.HubSummaries.mountHome(container) draws the first lines on the Home page.
   Plain DOM, every text es + en, nothing from the data is injected as HTML. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/summaries.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = CSS;
    document.head.append(link);
  }
  let box, body, panel, data = null, rules = null, replay = null, failed = false, homeBox = null, loadedAt = 0, sincePage = null;
  const undone = new Map();            // line id -> {text, line}: a settled line stays a moment, with «Deshacer»

  // -- small things ----------------------------------------------------------------------------------------------------
  const locale = () => (lang() === 'es' ? 'es-ES' : undefined);
  const text = value => (value && typeof value === 'object' ? L(value) : String(value ?? ''));
  function button(label, cls, onclick) { const b = el('button', cls, label); b.type = 'button'; b.onclick = onclick; return b; }
  function clock(ts) { return new Date(ts * 1000).toLocaleTimeString(locale(), {hour: '2-digit', minute: '2-digit'}); }
  function ago(ts) {
    const secs = Math.round(ts - Date.now() / 1000), abs = Math.abs(secs);
    const rtf = new Intl.RelativeTimeFormat(locale(), {numeric: 'auto'});
    return abs < 3600 ? rtf.format(Math.round(secs / 60), 'minute') : abs < 86400 ? rtf.format(Math.round(secs / 3600), 'hour') : rtf.format(Math.round(secs / 86400), 'day');
  }
  function expires(ts) {
    const end = new Date(ts * 1000), today = new Date(), wholeDay = end.getHours() === 23 && end.getMinutes() === 59;
    const sameDay = end.toDateString() === today.toDateString();
    if (sameDay) return wholeDay ? tr('caduca hoy', 'expires today') : tr(`hasta las ${clock(ts)}`, `until ${clock(ts)}`);
    const day = end.toLocaleDateString(locale(), {weekday: 'short', day: 'numeric', month: 'short'});
    return tr(`hasta el ${day}`, `until ${day}`) + (wholeDay ? '' : ', ' + clock(ts));
  }

  // -- a line ------------------------------------------------------------------------------------------------------------
  async function act(line, action, done, extra = {}) {
    const res = await api('/api/summary/act', {ids: line.ids, action, ...extra}).catch(error => ({ok: false, error: String(error)}));
    if (!res?.ok) { toast(res?.error || tr('No se pudo guardar', 'Could not save'), 'err'); return null; }
    if (res.source && !res.source.ok) toast(tr('Aquí está hecho, pero no se pudo marcar en su app', 'Done here, but it could not be marked in its app'), 'err', res.source.error);
    if (done) { undone.set(line.id, {text: done, line}); setTimeout(() => { if (undone.delete(line.id)) load(); }, 8000); }
    await load();
    return res;
  }
  async function open(line) {
    const res = await api('/api/summary/act', {ids: line.ids, action: 'open'}).catch(() => null);
    const url = res?.url || line.url;
    if (!url) return;
    if (url.startsWith('hoard://')) await window.HubOpenUri?.open(url, undefined, {title: text(line.title)});
    else if (new URL(url, location.href).origin === location.origin) location.href = url;
    else window.open(url, '_blank', 'noopener');
    load();
  }
  function lineRow(line, child = false) {
    const li = el('li', 'sm-line' + (line.opened ? ' is-opened' : ''));
    li.dataset.id = String(line.id);
    const settled = undone.get(line.id);
    if (settled) {
      li.classList.add('is-settled');
      li.append(el('span', 'sm-title', text(line.title)), el('span', 'sm-meta', settled.text),
        button(tr('Deshacer', 'Undo'), 'ghost small', () => { undone.delete(line.id); act(line, 'undo'); }));
      return li;
    }
    const main = el('div', 'sm-main');
    if (line.folded) {
      const more = el('details', 'sm-fold');
      const head = el('summary', 'sm-title', text(line.title));
      more.append(head, el('span', 'sm-meta', `${line.app_name}, ${line.detail}`));
      const list = el('ul', 'sm-list');
      for (const item of line.children) list.append(lineRow(item, true));
      more.append(list); main.append(more);
    } else {
      const title = line.url ? button(text(line.title), 'sm-title sm-open', () => open(line)) : el('span', 'sm-title', text(line.title));
      main.append(title);
      const bits = [line.app_name, ago(line.ts)];
      if (line.count > 1) bits.push(tr(`${line.count} cambios`, `${line.count} changes`));
      if (line.told) bits.push(tr('ya te avisé', 'already told you'));
      if (line.snoozed) bits.push(tr('lo pospusiste', 'you put it off'));
      const meta = el('span', 'sm-meta', bits.filter(Boolean).join(', '));
      if (line.expires) meta.prepend(el('b', 'sm-expires', expires(line.expires)), document.createTextNode(' · '));
      main.append(meta);
      if (line.detail) main.append(el('span', 'sm-detail', line.detail.replace(/\s+/g, ' ').slice(0, 220)));
    }
    li.append(main);
    // One button stands out: what the line is for. Done and tomorrow are flat, the rest is in the menu.
    const actions = el('div', 'sm-actions'), opens = line.action && line.url;
    if (opens) actions.append(button(text(line.action), 'small', () => open(line)));
    actions.append(button(tr('Hecho', 'Done'), opens ? 'ghost small' : 'small', () => act(line, 'done', tr('Hecho', 'Done'))));
    const later = (until, label, said) => ({label, run: () => act(line, 'snooze', said, {until})});
    const tomorrow = later('tomorrow', tr('Posponer a mañana', 'Put off to tomorrow'), tr('Pospuesto a mañana', 'Put off to tomorrow'));
    actions.append(button(tomorrow.label, 'ghost small sm-later', tomorrow.run));
    const more = button('…', 'ghost small sm-more', () => menu(text(line.title), [
      later('+3h', tr('Posponer 3 horas', 'Put off for 3 hours'), tr('Pospuesto 3 horas', 'Put off for 3 hours')),
      beforeEvening() && later('evening', tr('Posponer a esta tarde', 'Put off to this evening'), tr('Pospuesto a esta tarde', 'Put off to this evening')),
      later('week', tr('Posponer a la semana que viene', 'Put off to next week'), tr('Pospuesto a la semana que viene', 'Put off to next week')),
      '-', {label: tr('Apartar', 'Set aside'), run: () => act(line, 'dismiss', tr('Apartado', 'Set aside'))},
      !child && {label: tr('Silenciar este tipo', 'Silence this type'), detail: text(line.kind_name), run: () => act(line, 'mute', tr(`«${text(line.kind_name)}» ya no saldrá`, `“${text(line.kind_name)}” will not show again`))},
    ]));
    more.setAttribute('aria-label', tr(`Más para «${text(line.title)}»`, `More for “${text(line.title)}”`)); more.setAttribute('aria-haspopup', 'dialog');
    actions.append(more); li.append(actions);
    return li;
  }
  /** What else can be done with a line. */
  const menu = (title, rows) => import('/ui/page_parts.js').then(({dialog, node, button: made}) => dialog(title, (body, close) => body.append(node('div', 'pg-list', rows.filter(row => row && row !== '-').map(row => node('div', 'pg-actions', made(row.label + (row.detail ? `: ${row.detail}` : ''), () => { close(); return row.run(); })))))));
  const beforeEvening = () => new Date().toTimeString().slice(0, 5) < ((data?.hours || []).find(h => h.sphere === data.sphere)?.evening || '19:00');
  let newsOnly = false;                            // under «Por decidir» what waits is already said above
  const news = () => (data?.sections || []).filter(s => s.lines.length && !(newsOnly && ['due', 'waiting'].includes(s.id)));
  function sections(target, limit = 0) {
    let left = limit || Infinity;
    for (const section of limit ? news() : data.sections) {
      if (left <= 0) break;
      const sec = el('section', 'sm-section'); sec.dataset.section = section.id;
      const head = el('h3', '', text(section.name)); head.id = `sm-${limit ? 'home-' : ''}${section.id}`; sec.setAttribute('aria-labelledby', head.id);
      const list = el('ul', 'sm-list');
      for (const line of section.lines.slice(0, left)) { list.append(lineRow(line)); left -= 1; }
      sec.append(head, list); target.append(sec);
    }
  }
  function settledLines(target) {
    const shown = new Set(data.sections.flatMap(s => s.lines.map(line => line.id)));
    const gone = [...undone.values()].filter(entry => !shown.has(entry.line.id));
    if (!gone.length) return;
    const list = el('ul', 'sm-list sm-gone'); list.setAttribute('role', 'status');
    for (const entry of gone) list.append(lineRow(entry.line));
    target.append(list);
  }
  function countText() {
    const c = data.counts, bits = [];
    if (c.silenced) bits.push(tr(`${c.silenced} al archivo sin molestarte`, `${c.silenced} archived without disturbing you`));
    if (c.handled) bits.push(tr(`${c.handled} ya vistos`, `${c.handled} already handled`));
    if (c.expired) bits.push(tr(`${c.expired} caducados`, `${c.expired} expired`));
    if (c.resolved) bits.push(tr(`${c.resolved} resueltos solos`, `${c.resolved} settled by themselves`));
    return bits.join(' · ');
  }

  function render() {
    if (homeBox?.isConnected) renderHome();
    if (!body) return;
    body.replaceChildren();
    if (!data) { body.append(el('p', 'hint', failed ? tr('No se pudo leer el resumen.', 'The summary could not be read.') : tr('Cargando…', 'Loading…'))); return; }
    const head = el('p', 'sm-head');
    const next = nextTime();
    head.append(document.createTextNode([data.last_sent ? tr(`Último resumen ${ago(data.last_sent)}`, `Last summary ${ago(data.last_sent)}`) : '', next].filter(Boolean).join(' · ')));
    body.append(head);
    settledLines(body);
    if (!data.sections.length) body.append(el('p', 'sm-empty', tr('Nada pendiente.', 'Nothing pending.')));
    sections(body);
    const foot = el('p', 'sm-foot'); const counts = countText();
    if (counts) foot.append(document.createTextNode(counts + '. '));
    const all = el('a', '', tr('Ver todos los avisos', 'See every notice')); all.href = '#hub/notify'; foot.append(all);
    body.append(foot);
  }
  function nextTime() {
    const mine = (data.hours || []).find(h => h.sphere === data.sphere) || data.hours?.[0];
    if (!mine?.enabled) return '';
    const now = new Date().toTimeString().slice(0, 5);
    const at = [mine.morning, mine.evening].filter(Boolean).sort().find(time => time > now);
    return at ? tr(`el siguiente, a las ${at}`, `the next one at ${at}`) : tr(`el siguiente, mañana a las ${mine.morning}`, `the next one tomorrow at ${mine.morning}`);
  }

  // -- what interrupts -----------------------------------------------------------------------------------------------------
  const LANES = {now: ['Interrumpe', 'Interrupts'], summary: ['Al resumen', 'To the summary'], silent: ['Al archivo', 'To the archive']};
  function select(options, value, onchange, label) {
    const s = el('select'); s.setAttribute('aria-label', label);
    for (const [v, name] of options) { const o = el('option', '', name); o.value = v; s.append(o); }
    s.value = value; s.onchange = () => onchange(s.value); return s;
  }
  async function saveRules(payload) {
    const res = await api('/api/summary/rules', payload).catch(error => ({ok: false, error: String(error)}));
    if (!res?.ok) toast(res?.error || 'error', 'err');
    await loadRules(); load();
    return res;
  }
  function hoursBlock() {
    const sec = el('section', 'sm-section'); sec.append(el('h3', '', tr('Los dos resúmenes', 'The two summaries')));
    for (const h of rules.hours) {
      const row = el('div', 'sm-hours');
      const save = async patch => { const res = await api('/api/summary/hours', {sphere: h.sphere, ...patch}); if (!res?.ok) toast(res?.error || 'error', 'err'); await loadRules(); load(); };
      const on = el('label'); const check = el('input'); check.type = 'checkbox'; check.checked = h.enabled; check.onchange = () => save({enabled: check.checked});
      on.append(check, document.createTextNode(' ' + text(h.name))); row.append(on);
      for (const [key, label] of [['morning', tr('Mañana', 'Morning')], ['evening', tr('Tarde', 'Evening')]]) {
        const field = el('label'); const input = el('input'); input.type = 'time'; input.value = h[key]; input.disabled = !h.enabled; input.dataset.part = key;
        input.onchange = () => { if (input.value || key === 'evening') save({[key]: input.value}); };
        field.append(document.createTextNode(label + ' '), input); row.append(field);
      }
      sec.append(row);
    }
    return sec;
  }
  function ruleRow(rule, index) {
    const li = el('li', 'sm-rule' + (rule.enabled ? '' : ' is-off')); li.dataset.rule = rule.id;
    const on = el('input'); on.type = 'checkbox'; on.checked = rule.enabled; on.setAttribute('aria-label', text(rule.name));
    on.onchange = () => saveRules({rule: {id: rule.id, enabled: on.checked}});
    const words = el('span', 'sm-rule-text'); words.append(el('b', '', text(rule.name)), el('span', '', text(rule.text)));
    li.append(on, words, select(Object.entries(LANES).map(([k, v]) => [k, tr(...v)]), rule.then, then => saveRules({rule: {id: rule.id, then}}), tr('Qué hacer', 'What to do')));
    const up = button('↑', 'ghost small', () => saveRules({rule: {id: rule.id}, before: rules.rules[index - 1].id})); up.disabled = !index; up.setAttribute('aria-label', tr('Subir', 'Move up'));
    const last = index === rules.rules.length - 1;
    const down = button('↓', 'ghost small', () => saveRules({rule: {id: rules.rules[index + 1].id}, before: rule.id})); down.disabled = last; down.setAttribute('aria-label', tr('Bajar', 'Move down'));
    li.append(up, down);
    if (rule.user) li.append(button(tr('Quitar', 'Remove'), 'ghost small', () => saveRules({remove: rule.id})));
    return li;
  }
  function addRule() {
    const form = el('form', 'sm-add');
    const name = el('input'); name.type = 'text'; name.required = true; name.placeholder = tr('Nombre', 'Name'); name.setAttribute('aria-label', name.placeholder);
    let value;
    const field = select([['words', tr('dice', 'it says')], ['kind', tr('es del tipo', 'its type is')], ['topic', tr('es', 'it is')], ['app', tr('viene de', 'it comes from')],
      ['expires_within_h', tr('caduca en menos de (horas)', 'it expires within (hours)')]], 'words', () => draw(), tr('Condición', 'Condition'));
    const slot = el('span');
    const draw = () => {
      if (field.value === 'kind') value = select(rules.kinds.map(k => [k.id, text(k.name)]), rules.kinds[0]?.id, () => {}, tr('Tipo', 'Type'));
      else if (field.value === 'topic') value = select(rules.topics.map(k => [k.id, text(k.name)]), 'offer', () => {}, tr('Tema', 'Topic'));
      else { value = el('input'); value.type = field.value === 'expires_within_h' ? 'number' : 'text'; value.required = true; value.setAttribute('aria-label', tr('Valor', 'Value')); }
      slot.replaceChildren(value);
    };
    draw();
    const then = select(Object.entries(LANES).map(([k, v]) => [k, tr(...v)]), 'now', () => {}, tr('Qué hacer', 'What to do'));
    const add = el('button', 'small', tr('Añadir', 'Add')); add.type = 'submit';
    form.append(name, el('span', '', tr('Si', 'If')), field, slot, then, add);
    form.onsubmit = event => {
      event.preventDefault();
      const raw = value.value.trim();
      saveRules({rule: {name: name.value.trim(), when: {[field.value]: field.value === 'expires_within_h' ? Number(raw) : raw.split(',').map(x => x.trim()).filter(Boolean)}, then: then.value}});
    };
    return form;
  }
  function renderPanel() {
    if (panel.hidden) return;
    panel.replaceChildren();
    if (!rules) { panel.append(el('p', 'hint', tr('Cargando…', 'Loading…'))); return; }
    panel.append(hoursBlock());
    const sec = el('section', 'sm-section'); sec.append(el('h3', '', tr('Qué interrumpe', 'What interrupts')));
    sec.append(select([['rules', tr('Solo lo que digan estas reglas', 'Only what these rules say')], ['priority', tr('Lo que pida cada app con su prioridad', 'What each app asks with its priority')]],
      rules.interrupt, async interrupt => { await api('/api/notify/config', {interrupt}); loadRules(); }, tr('Quién decide', 'Who decides')));
    const list = el('ol', 'sm-rules'); rules.rules.forEach((rule, i) => list.append(ruleRow(rule, i)));
    sec.append(list, el('p', 'sm-meta', text(rules.otherwise)), addRule());
    if (replay) sec.append(el('p', 'sm-replay', tr(
      `En los últimos ${replay.days} días, con estas reglas: ${replay.interrupt} interrupciones (hubo ${replay.interrupted_before}), ${replay.summary_lines} líneas de resumen y ${replay.silent} avisos al archivo.`,
      `Over the last ${replay.days} days, with these rules: ${replay.interrupt} interruptions (there were ${replay.interrupted_before}), ${replay.summary_lines} summary lines and ${replay.silent} notices archived.`)));
    panel.append(sec);
    if (rules.learned.length) {
      const learned = el('section', 'sm-section'); learned.append(el('h3', '', tr('Aprendido', 'Learned')));
      const ul = el('ul', 'sm-list');
      for (const habit of rules.learned) {
        const li = el('li', 'sm-rule');
        const words = el('span', 'sm-rule-text'); words.append(el('b', '', text(habit.name)), el('span', '', text(habit.text)));
        li.append(words, button(tr('Olvidar', 'Forget'), 'ghost small', () => saveRules({forget: habit.kind}))); ul.append(li);
      }
      learned.append(ul); panel.append(learned);
    }
  }
  async function loadRules() {
    const [view, week] = await Promise.all([api('/api/summary/rules').catch(() => null), api('/api/summary/replay?days=7').catch(() => null)]);
    if (view?.ok) rules = view;
    if (week?.ok) replay = week;
    renderPanel();
  }

  // -- Home -----------------------------------------------------------------------------------------------------------------------
  function renderHome() {
    homeBox.replaceChildren();
    if (!news().length && !undone.size) { homeBox.hidden = true; return; }
    homeBox.hidden = false;
    const head = el('div', 'hub-section-heading'); head.append(el('h2', '', tr('Resumen', 'Summary')));
    const more = el('a', '', tr('Ver entero', 'See it all')); more.href = '#hub/summaries'; head.append(more); homeBox.append(head);
    settledLines(homeBox); sections(homeBox, 3);        // the page of the summary has them all
  }

  async function load() {
    const sphere = document.documentElement.dataset.sphere || '';
    const res = await api('/api/summary' + (sphere ? '?sphere=' + encodeURIComponent(sphere) : '')).catch(() => null);
    failed = !res?.ok;
    if (res?.ok) { data = {counts: {}, ...res}; loadedAt = Date.now(); }
    const badge = document.getElementById('summaries-badge');
    if (badge && data) badge.textContent = data.counts.lines ? String(data.counts.lines) : '';
    render();
  }
  async function sendNow(target) {
    target.disabled = true;
    const res = await api('/api/today/digest', {sphere: document.documentElement.dataset.sphere || undefined, part: new Date().getHours() >= 14 ? 'evening' : 'morning'}).catch(() => null);
    target.disabled = false;
    toast(res?.ok ? (res.sent?.held === 'empty' ? tr('No hay nada que contar', 'There is nothing to tell') : tr('Resumen enviado', 'Summary sent')) : res?.error || 'error', res?.ok ? 'ok' : 'err');
    load();
  }

  H.register('summaries', {
    placement: 'tab', label: {es: 'Resumen', en: 'Summary'}, order: 29,
    copilot: {context: () => ({active_objects: [], view: {section: 'summaries'}, pending_forms: []}), refresh: load},
    mount(container) {
      box = container;
      const draw = () => {
        const tools = el('div', 'tab-tools');
        const toggle = button(tr('Qué interrumpe', 'What interrupts'), 'ghost small sm-toggle', () => {
          panel.hidden = !panel.hidden; toggle.setAttribute('aria-expanded', String(!panel.hidden)); renderPanel(); if (!panel.hidden) loadRules();
        });
        toggle.setAttribute('aria-expanded', String(panel ? !panel.hidden : false));
        const send = button(tr('Enviar el resumen ahora', 'Send the summary now'), 'ghost small', () => sendNow(send));
        tools.append(toggle, send);
        const wasOpen = panel && !panel.hidden;
        panel = el('div', 'sm-panel'); panel.hidden = !wasOpen;
        body = el('div', 'sm-body');
        const since = el('section', 'pg-section');
        box.replaceChildren(tools, panel, body, since);
        renderPanel(); render();
        import('/ui/since_page.js').then(module => { sincePage = module; if (since.isConnected) module.mount(since); });
      };
      draw();
      bus.addEventListener('lang', draw);
      bus.addEventListener('sphere', load);
      load();
    },
    load: () => { sincePage?.load(); return load(); }, tick: () => { if (Date.now() - loadedAt > 60000) { load(); sincePage?.load(); } },
  });
  window.HubSummaries = {
    mountHome(container, {news = false} = {}) { homeBox = container; newsOnly = news; homeBox.classList.add('sm-home'); if (data) renderHome(); else homeBox.hidden = true; load(); },
    refresh: load,
  };
  const waiting = document.querySelector('#hub-landing section.hub-summary:empty');
  if (waiting) window.HubSummaries.mountHome(waiting);
})();
