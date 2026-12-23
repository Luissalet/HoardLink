/* Hoard Hub: «Modelo» (facet model). Who has the language model now and who waits, from GET /api/model/queue, and what each
   app spends of it with what came of that, from GET /api/model/spend, with a way to slow one down. Plain DOM, es + en. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/model_queue.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = CSS; document.head.append(link); }
  let box, queue = null, spend = null, days = 1, busy = false, looked = 0, counted = 0;
  const NEED = {person: ['Alguien espera', 'Somebody waits'], sight: ['En pantalla', 'On screen'], due: ['Con hora', 'With a time'], back: ['De fondo', 'Background'], night: ['De noche', 'At night']};
  const PACE = {normal: ['Normal', 'Normal'], slow: ['Despacio', 'Slowly'], night: ['Solo de noche', 'Only at night'], off: ['Parado', 'Stopped']};
  const number = (n, d = 0) => Number(n || 0).toLocaleString(lang() === 'es' ? 'es-ES' : 'en-GB', {maximumFractionDigits: d, useGrouping: 'always'});
  const span = s => s < 1 ? '0 s' : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${number(s / 3600, 1)} h`;
  // What was asked while the model was not there got no answer: it is not one.
  const unanswered = row => row.failed || 0, answered = row => Math.max(0, (row.calls || 0) - unanswered(row) - (row.cancelled || 0));
  const left = n => tr(`${number(n)} sin atender`, `${number(n)} not answered`), cancelled = n => tr(`${number(n)} cancelada${n > 1 ? 's' : ''}`, `${number(n)} cancelled`);
  function today(t) {
    const n = answered(t), rest = [unanswered(t) && left(unanswered(t)), t.cancelled && cancelled(t.cancelled)].filter(Boolean).join(tr(' y ', ' and '));
    if (n) return tr(`Hoy ${number(n)} respuesta${n > 1 ? 's' : ''} en ${span(t.seconds)}`, `${number(n)} answer${n > 1 ? 's' : ''} today in ${span(t.seconds)}`) + (rest ? `, ${rest}` : '');
    return rest ? tr(`Hoy ninguna respuesta: ${rest}`, `No answers today: ${rest}`) : '';
  }
  const app = row => { const n = el('span', 'mq-app'), mark = el('img', 'pg-icon'); mark.alt = ''; mark.src = window.hubAppIcon ? window.hubAppIcon(row.app) : '/ui/fallback-icon.svg'; mark.onerror = () => { mark.onerror = null; mark.src = '/ui/fallback-icon.svg'; }; n.append(mark, document.createTextNode(row.app_name || row.app)); return n; };
  const what = (row, more = '') => { const n = el('span', 'mq-que'); n.append(el('b', '', L(row.label || {es: row.task, en: row.task}))); if (more) n.append(el('small', '', more)); n.title = [L(row.label || {}), more].filter(Boolean).join('. '); return n; };
  const state = row => row.state === 'running' ? (row.phase === 'reading' ? tr('Leyendo', 'Reading') : tr('En marcha', 'Running')) + (row.eta_s ? `, ${span(row.eta_s)}` : '') : L({es: row.es, en: row.en});
  const HELD = {slow: ['va despacio', 'goes slowly'], night: ['espera a la noche', 'waits for the night'], off: ['parado', 'stopped']};

  function now() {
    const part = el('section', 'mq-ahora'), head = el('div', 'mq-cabeza'); head.append(el('h3', '', tr('Ahora', 'Now'))); part.append(head);
    const list = el('ul', 'mq-lista');
    const rows = [...(queue.running || []).map(r => ({...r, state: 'running'})), ...(queue.waiting || []).map(r => ({...r, state: 'waiting'})), ...(queue.paused || []).map(r => ({...r, state: 'paused'}))];
    for (const row of rows) {
      const li = el('li', 'mq-fila'); li.dataset.ticket = row.ticket;
      const stop = el('button', 'ghost small mq-acto', tr('Cancelar', 'Cancel')); stop.type = 'button'; stop.setAttribute('aria-label', `${tr('Cancelar', 'Cancel')}: ${row.app_name}, ${L(row.label)}`);
      stop.onclick = async () => { stop.disabled = true; const r = await api('/api/model/cancel', {ticket: row.ticket}).catch(e => ({ok: false, error: String(e)})); if (!r?.ok && r?.status !== 404) toast(r?.error || tr('No se pudo', 'It could not be done'), 'err'); look(); };
      const held = HELD[row.held]; li.append(app(row), what(row, row.title || (row.shared ? tr(`para ${row.shared + 1} a la vez`, `for ${row.shared + 1} at once`) : '')), el('span', 'mq-dato mq-clase', tr(...(NEED[row.class] || NEED.back))), el('span', 'mq-dato', held ? tr(...held).replace(/^./, c => c.toUpperCase()) : state(row)), stop);
      list.append(li);
    }
    if (!rows.length) return null;
    part.append(list); return part;
  }
  function pace(row) {
    const pick = el('select', 'mq-ritmo'); pick.setAttribute('aria-label', `${tr('Ritmo', 'Pace')}: ${row.app_name}, ${L(row.label)}`);
    for (const [id, names] of Object.entries(PACE)) { const o = el('option', '', tr(...names)); o.value = id; o.selected = id === (row.pace || 'normal'); pick.append(o); }
    pick.onchange = async () => {
      const r = await api('/api/model/pace', {app: row.app, task: row.task, pace: pick.value}).catch(e => ({ok: false, error: String(e)}));
      if (!r?.ok) toast(r?.error || tr('No se pudo', 'It could not be done'), 'err'); counted = 0; look();
    };
    return pick;
  }
  function account() {
    const part = el('section', 'mq-gasto'), head = el('div', 'mq-cabeza'); head.append(el('h3', '', tr('En qué se va', 'Where it goes')));
    const seg = el('div', 'hub-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', tr('Desde cuándo', 'Since when'));
    for (const [n, es, en] of [[1, 'Hoy', 'Today'], [7, '7 días', '7 days'], [30, '30 días', '30 days']]) { const b = el('button', '', tr(es, en)); b.type = 'button'; b.setAttribute('aria-pressed', String(days === n)); b.onclick = () => { days = n; counted = 0; look(); }; seg.append(b); }
    head.append(seg); part.append(head);
    const rows = spend?.rows || []; if (!rows.length) { part.append(el('div', 'mq-nada', tr('Nadie lo ha usado', 'Nobody has used it'))); return part; }
    const list = el('ul', 'mq-lista'), titles = el('li', 'mq-fila mq-titulos'); titles.append(...[['', ''], ['', ''], ['', ''], [tr('Tiempo', 'Time'), 'mq-num'], [tr('Respuestas', 'Answers'), 'mq-num'], [tr('Qué fue de ello', 'What came of it'), ''], [tr('Ritmo', 'Pace'), '']].map(([t, c]) => el('span', c, t))); titles.setAttribute('aria-hidden', 'true'); list.append(titles);
    const most = Math.max(1, ...rows.map(r => r.seconds)); let last = '';
    // The functions of an app go together, and the apps by what they spend.
    const of = {}; for (const r of rows) of[r.app] = (of[r.app] || 0) + r.seconds;
    for (const row of [...rows].sort((a, b) => of[b.app] - of[a.app] || a.app.localeCompare(b.app) || b.seconds - a.seconds)) {
      const li = el('li', 'mq-fila'); li.dataset.ritmo = row.pace; const name = app(row); if (row.app === last && matchMedia('(min-width:861px)').matches) name.style.visibility = 'hidden'; last = row.app;
      const bar = el('span', 'mq-ve'), fill = el('i'); fill.style.width = `${Math.max(row.seconds ? 1 : 0, row.seconds / most * 100)}%`; bar.append(fill);
      const came = [row.kept ? tr(`${number(row.kept)} conservado${row.kept > 1 ? 's' : ''}`, `${number(row.kept)} kept`) : '', row.discarded ? tr(`${number(row.discarded)} descartado${row.discarded > 1 ? 's' : ''}`, `${number(row.discarded)} discarded`) : '', unanswered(row) ? left(unanswered(row)) : '', row.cancelled ? cancelled(row.cancelled) : ''].filter(Boolean).join(', ');
      const times = el('span', 'mq-dato mq-num mq-veces', number(answered(row))); times.title = tr(`${number(row.tokens_in)} fichas leídas, ${number(row.tokens_out)} escritas`, `${number(row.tokens_in)} tokens read, ${number(row.tokens_out)} written`);
      li.append(name, what(row), bar, el('span', 'mq-dato mq-num', span(row.seconds)), times, el('span', 'mq-dato mq-sirvio', came), pace(row)); list.append(li);
    }
    part.append(list); return part;
  }
  function render() {
    if (!box) return; const held = document.activeElement?.closest?.('.mq select'); if (held) return;
    const top = el('div', 'mq-estado');
    if (!queue) { top.append(el('span', 'hint', tr('Cargando', 'Loading'))); box.replaceChildren(top); return; }
    if (!queue.ok) { top.append(el('b', '', L(queue.text || {es: queue.error, en: queue.error}))); box.replaceChildren(top); return; }
    top.append(el('b', '', L(queue.text))); if (queue.model) top.append(el('span', '', queue.model)); const t = queue.today || {};
    if (today(t)) top.append(el('span', '', today(t)));
    box.replaceChildren(top, ...[now(), account()].filter(Boolean));
  }
  async function look() {
    if (busy || !box) return; busy = true; looked = Date.now();
    try {
      const again = Date.now() - counted > 20000; const [q, s] = await Promise.all([api('/api/model/queue').catch(() => ({ok: false, text: {es: 'El Hub no contesta', en: 'The Hub does not answer'}})), again ? api(`/api/model/spend?days=${days}`).catch(() => null) : null]);
      queue = q; if (again && s?.ok) { spend = s; counted = Date.now(); } render();
    } finally { busy = false; }
  }
  H.register('model', {
    placement: 'tab', label: {es: 'Modelo', en: 'Model'}, order: 57,
    copilot: {context: () => ({view: {section: 'model'}, active_objects: [], pending_forms: []}), refresh: look},
    mount(container) { box = el('div', 'mq'); container.replaceChildren(box); bus.addEventListener('lang', render); render(); look(); },
    load: look, tick: () => { if (Date.now() - looked > 2500) look(); },
  });
})();
