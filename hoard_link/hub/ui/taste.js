/* Hoard Hub: «Lo que conservas» (facet taste). What was learned from the changes the person keeps and discards: a table,
   the cases behind each one, and the person's hand to correct, pause, make last or delete it, or to write one.
   Plain DOM, every text es + en, nothing from the data is injected as HTML. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/taste.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = CSS;
    document.head.append(link);
  }
  const STATES = [['active', 'Se tienen en cuenta', 'In use'], ['maybe', 'Por confirmar', 'To confirm'], ['paused', 'En pausa', 'Paused'], ['expired', 'Caducadas', 'Expired'], ['deleted', 'Borradas', 'Deleted']];
  let box, data = null, failed = false, view = 'active', chosen = '', detail = null, writing = false, options = false, loadedAt = 0;

  // -- small things ----------------------------------------------------------------------------------------------------
  const locale = () => (lang() === 'es' ? 'es-ES' : undefined);
  const button = (label, cls, onclick) => { const b = el('button', 'h-btn ' + cls, label); b.type = 'button'; b.onclick = onclick; return b; };
  const day = ts => (ts ? new Date(ts * 1000).toLocaleDateString(locale(), {day: 'numeric', month: 'short', ...(Math.abs(Date.now() / 1000 - ts) > 300 * 86400 ? {year: 'numeric'} : {})}) : '');
  const share = v => new Intl.NumberFormat(locale(), {style: 'percent', maximumFractionDigits: 0}).format(v);
  const shown = v => (v === null || v === undefined || v === '' ? tr('vacío', 'empty') : v === true ? tr('sí', 'yes') : v === false ? 'no' : String(v));
  const of = p => data.preferences.filter(x => x.state === p);
  function counted(p) {
    const s = p.stats || {};
    if (!s.total) return p.origin === 'written' ? tr('escrita por ti', 'written by you') : '';
    const n = p.lean === 'keep' ? s.kept : s.total - s.kept;
    return p.lean === 'keep' ? tr(`conservas ${n} de ${s.total}`, `kept ${n} of ${s.total}`) : tr(`descartas ${n} de ${s.total}`, `discarded ${n} of ${s.total}`);
  }

  // -- a text before and after, word by word ---------------------------------------------------------------------------
  function difference(before, after) {
    const cut = s => s.match(/\s+|[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu) || [];
    const a = cut(before), b = cut(after);
    if (a.length * b.length > 250000) return [['-', before], ['+', after]];
    const size = Array.from({length: a.length + 1}, () => new Uint16Array(b.length + 1));
    for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) size[i][j] = a[i] === b[j] ? size[i + 1][j + 1] + 1 : Math.max(size[i + 1][j], size[i][j + 1]);
    const out = [], put = (sign, text) => { const last = out[out.length - 1]; if (last && last[0] === sign) last[1] += text; else out.push([sign, text]); };
    let i = 0, j = 0;
    while (i < a.length || j < b.length) {
      if (i < a.length && j < b.length && a[i] === b[j]) { put(' ', a[i]); i++; j++; }
      else if (i < a.length && (j === b.length || size[i + 1][j] >= size[i][j + 1])) put('-', a[i++]);
      else put('+', b[j++]);
    }
    return out;
  }
  function change(before, after) {
    const p = el('p', 'ta-change');
    if (typeof before === 'string' && typeof after === 'string' && before && after) {
      for (const [sign, text] of difference(before, after)) p.append(sign === ' ' ? text : el(sign === '-' ? 'del' : 'ins', '', text));
    } else {
      if (before !== null && before !== '') p.append(el('del', '', shown(before)), ' ');
      p.append(el('ins', '', shown(after)));
    }
    return p;
  }

  // -- what is done to one ----------------------------------------------------------------------------------------------
  async function save(id, body, done, back) {
    const res = await api(`/api/taste/${encodeURIComponent(id)}`, body).catch(error => ({ok: false, error: String(error)}));
    if (!res?.ok) { toast(res?.error || tr('No se pudo guardar', 'Could not save'), 'err'); return; }
    if (detail?.id === id) detail = res;
    if (box) box.dataset.at = '';
    if (done) said(done, back && (() => save(id, back)));
    await load();
  }
  function said(text, undo) {
    document.querySelector('.ta-toast')?.remove();
    const note = el('div', 'h-toast h-suelto ta-toast', text); note.setAttribute('role', 'status');
    if (undo) note.append(button(tr('Deshacer', 'Undo'), 'h-btn-0 h-btn-s', () => { note.remove(); undo(); }));
    document.body.append(note); setTimeout(() => note.remove(), 6000);
  }
  async function choose(id) {
    chosen = id; writing = false;
    if (detail?.id !== id) detail = null;
    render();
    const res = await api(`/api/taste/${encodeURIComponent(id)}`).catch(() => null);
    if (chosen === id && res?.ok) { detail = res; render(); }
  }

  // -- the table ----------------------------------------------------------------------------------------------------------
  function table(rows) {
    const t = el('table', 'h-tabla ta-table'), head = el('tr');
    for (const [text, cls] of [[tr('Al cambiar tus cosas', 'When changing your things'), ''], [tr('Dónde', 'Where'), 'ta-wide'], [tr('Casos', 'Cases'), ''], [tr('Última vez', 'Last time'), 'ta-wide h-num'], [tr('Caduca', 'Expires'), 'ta-wide h-num']]) head.append(el('th', cls, text));
    const thead = el('thead'), body = el('tbody'); thead.append(head);
    for (const p of rows) {
      const row = el('tr'); row.tabIndex = p.id === chosen || (!rows.some(r => r.id === chosen) && p === rows[0]) ? 0 : -1;
      row.dataset.id = p.id; row.setAttribute('aria-selected', String(p.id === chosen));
      const say = el('td', 'ta-say', L(p.say)); say.title = L(p.say);
      row.append(say, el('td', 'ta-wide ta-soft', L(p.place)), el('td', 'ta-soft', counted(p)), el('td', 'ta-wide ta-soft h-num', day(p.last_at)),
        el('td', 'ta-wide ta-soft h-num', p.expires_at ? day(p.expires_at) : tr('no caduca', 'never')));
      row.onclick = () => choose(p.id);
      row.onkeydown = event => {
        const at = rows.indexOf(p) + ({ArrowDown: 1, ArrowUp: -1}[event.key] || 0);
        if (event.key === 'Enter') choose(p.id);
        else if (rows[at] && rows[at] !== p) { event.preventDefault(); choose(rows[at].id).then(() => box.querySelector(`tr[data-id="${rows[at].id}"]`)?.focus()); box.querySelector(`tr[data-id="${rows[at].id}"]`)?.focus(); }
        else if (event.key === 'Delete') save(p.id, {state: 'deleted'}, tr('Borrada', 'Deleted'), {state: 'active'});
      };
      body.append(row);
    }
    t.append(thead, body);
    return t;
  }

  // -- one, with its cases --------------------------------------------------------------------------------------------------
  function panel(p) {
    const side = el('aside', 'ta-detail'); side.setAttribute('aria-label', L(p.say));
    const form = el('form', 'ta-correct'), input = el('textarea', 'h-campo'); input.rows = 2; input.maxLength = 300; input.value = L(p.say);
    input.setAttribute('aria-label', tr('Cómo se dice', 'How it is said'));
    const keep = button(tr('Guardar', 'Save'), 'h-btn-s', null); keep.type = 'submit'; keep.disabled = true;
    input.oninput = () => { keep.disabled = !input.value.trim() || input.value.trim() === L(p.say); };
    form.onsubmit = event => { event.preventDefault(); if (!keep.disabled) save(p.id, {text: input.value}, tr('Guardada', 'Saved'), {text: p.text}); };
    const line = el('div', 'ta-row'); line.append(el('span', 'ta-soft', L(p.place)), keep);
    form.append(input, line); side.append(form);
    const facts = el('div', 'ta-facts'), s = p.stats || {};
    if (s.total) {
      facts.append(el('p', '', counted(p) + tr(`, en ${s.proposals} ${s.proposals === 1 ? 'propuesta' : 'propuestas'}`, `, in ${s.proposals} ${s.proposals === 1 ? 'proposal' : 'proposals'}`)));
      if (s.rest_total) facts.append(el('p', 'ta-soft', tr(`De los demás cambios de ahí conservas ${s.rest_kept} de ${s.rest_total}`, `Of the other changes there you keep ${s.rest_kept} of ${s.rest_total}`)));
    }
    const e = detail?.id === p.id && detail.effect;
    if (e) facts.append(el('p', 'ta-soft', tr(`Dicha en ${e.proposals} ${e.proposals === 1 ? 'propuesta' : 'propuestas'}: sale en ${e.with_it} de ${e.changes} cambios`, `Told in ${e.proposals} proposals: seen in ${e.with_it} of ${e.changes} changes`)
      + (e.before_changes ? tr(`; antes, en ${e.before_with_it} de ${e.before_changes}`, `; before, in ${e.before_with_it} of ${e.before_changes}`) : '')));
    if (facts.childNodes.length) side.append(facts);
    const acts = el('div', 'ta-row');
    if (p.state === 'maybe') acts.append(button(tr('Sí, es así', 'Yes, that is so'), 'h-btn-1', () => save(p.id, {state: 'active'}, tr('Apuntada', 'Noted'), {state: 'deleted'})), button('No', '', () => save(p.id, {state: 'deleted'}, tr('Borrada', 'Deleted'), {state: 'active'})));
    else if (p.state === 'active') {
      if (p.origin !== 'written') {
        const last = el('label', 'ta-switch'), on = el('input', 'h-int'); on.type = 'checkbox'; on.checked = p.pinned; on.onchange = () => save(p.id, {pinned: on.checked});
        last.append(on, tr('Que no caduque', 'Do not let it expire')); acts.append(last);
      }
      acts.append(button(tr('Pausar', 'Pause'), '', () => save(p.id, {state: 'paused'}, tr('En pausa', 'Paused'), {state: 'active'})));
    } else acts.append(button(p.state === 'paused' ? tr('Reanudar', 'Resume') : tr('Recuperar', 'Bring back'), '', () => save(p.id, {state: 'active', ...(p.state === 'expired' ? {pinned: true} : {})}, tr('Se vuelve a tener en cuenta', 'In use again'), {state: p.state === 'expired' ? 'paused' : p.state})));
    if (!['deleted', 'maybe'].includes(p.state)) acts.append(button(tr('Borrar', 'Delete'), 'h-btn-0 h-btn-x', () => save(p.id, {state: 'deleted'}, tr('Borrada', 'Deleted'), {state: p.state === 'paused' ? 'paused' : 'active'})));
    side.append(acts);
    if (detail?.id === p.id && detail.cases?.length) {
      const list = el('ol', 'ta-cases');
      for (const c of detail.cases) {
        const item = el('li'), top = el('div', 'ta-row');
        const verdict = {kept: tr('conservado', 'kept'), discarded: tr('descartado', 'discarded'), undone: tr('deshecho', 'taken back'), corrected: tr('corregido', 'corrected')}[c.verdict];
        top.append(el('span', 'h-ins' + (c.accepted ? ' h-ins-ok' : ''), verdict));
        const title = c.title || c.label || c.uri;
        if (c.open) { const go = el('a', 'ta-open', title); go.href = '#'; go.onclick = event => { event.preventDefault(); window.HubOpenUri?.open(c.open, undefined, {title}); }; top.append(go); }
        else top.append(el('span', 'ta-open', title));
        top.append(el('span', 'ta-soft', day(c.at)));
        item.append(top, change(c.before, c.after));
        if (c.final !== null && c.final !== undefined) { const f = el('p', 'ta-change'); f.append(el('span', 'ta-soft', tr('Lo dejaste así: ', 'You left it as: ')), shown(c.final)); item.append(f); }
        if (c.why) item.append(el('p', 'ta-soft', `«${c.why}»`));
        list.append(item);
      }
      side.append(list);
    }
    return side;
  }
  function writer() {
    const side = el('aside', 'ta-detail'), form = el('form', 'ta-correct');
    const input = el('textarea', 'h-campo'); input.rows = 2; input.maxLength = 300; input.required = true; input.placeholder = tr('Una idea por diapositiva', 'One idea per slide');
    input.setAttribute('aria-label', tr('Qué prefieres', 'What you prefer'));
    const where = el('select', 'h-sel'); where.setAttribute('aria-label', tr('Dónde', 'Where'));
    const every = el('option', '', tr('En todas las apps', 'In every app')); every.value = ''; where.append(every);
    const apps = new Map();
    for (const p of data.places) { if (!apps.has(p.app)) apps.set(p.app, []); apps.get(p.app).push(p); }
    for (const [app, kinds] of apps) {
      const whole = el('option', '', kinds[0].app_name); whole.value = app; where.append(whole);
      for (const k of kinds) if (k.kind) { const o = el('option', '', `${k.app_name}, ${L(k.kind_name)}`); o.value = `${app}/${k.kind}`; where.append(o); }
    }
    const row = el('div', 'ta-row'), add = button(tr('Apuntar', 'Write down'), 'h-btn-1', null); add.type = 'submit';
    row.append(add, button(tr('Cancelar', 'Cancel'), 'h-btn-0', () => { writing = false; render(); }));
    form.append(input, where, row);
    form.onsubmit = async event => {
      event.preventDefault();
      const [app, kind] = where.value.split('/');
      const res = await api('/api/taste', {text: input.value, app: app || '', kind: kind || ''}).catch(() => null);
      if (!res?.ok) { toast(res?.error || tr('No se pudo guardar', 'Could not save'), 'err'); return; }
      writing = false; view = 'active'; chosen = res.id; detail = res; box.dataset.at = ''; await load();
    };
    side.append(form); queueMicrotask(() => input.focus());
    return side;
  }

  // -- does it help ------------------------------------------------------------------------------------------------------------
  function measured() {
    const m = data.measure || {}, line = el('p', 'ta-measure');
    if (!m.told) return line;
    const other = m[m.against];
    const say = g => `${share(g.share)} (${tr(`${g.kept} de ${g.changes}`, `${g.kept} of ${g.changes}`)})`;
    line.append(tr(`Teniéndolo en cuenta conservas el ${say(m.told)}`, `Taking it into account you keep ${say(m.told)}`));
    if (other) line.append(m.against === 'without' ? tr(`; sin decírselo al agente, el ${say(other)}`, `; without telling the agent, ${say(other)}`) : tr(`; antes, el ${say(other)}`, `; before, ${say(other)}`));
    line.append('. ', el('span', 'ta-soft', m.better === true ? tr('Ayuda.', 'It helps.') : m.better === false ? tr('Empeora: revisa la lista.', 'It makes it worse: check the list.') : tr('Aún no se sabe si ayuda.', 'Not known yet whether it helps.')));
    return line;
  }
  function settings() {
    const area = el('div', 'ta-settings');
    for (const [key, es, en] of [['learn', 'Aprender de lo que decido', 'Learn from what I decide'], ['tell', 'Decírselo a los agentes antes de que propongan', 'Tell agents before they propose'],
      ['compare', 'Dejar una propuesta de cada cinco sin decírselo, para comparar', 'Leave one proposal in five without telling, to compare']]) {
      const label = el('label', 'ta-switch'), on = el('input', 'h-int'); on.type = 'checkbox'; on.checked = data.settings[key];
      on.onchange = async () => { const res = await api('/api/taste/settings', {[key]: on.checked}).catch(() => null); if (res?.ok) data.settings = res.settings; else on.checked = !on.checked; };
      label.append(on, tr(es, en)); area.append(label);
    }
    return area;
  }

  function render() {
    if (!box) return;
    if (document.activeElement?.closest?.('.ta-correct') && box.contains(document.activeElement) && document.activeElement.value !== document.activeElement.defaultValue && box.dataset.at === `${view}/${chosen}/${writing}`) return;
    box.dataset.at = `${view}/${chosen}/${writing}`;
    const focused = document.activeElement?.closest?.('tr')?.dataset.id;
    box.classList.add('ta');
    if (!data) { box.replaceChildren(el('p', 'ta-soft', failed ? tr('El Hub no contesta.', 'The Hub does not answer.') : tr('Cargando…', 'Loading…'))); return; }
    const tools = el('div', 'ta-tools'), seg = el('div', 'h-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', tr('Estado', 'State'));
    const there = STATES.filter(([id]) => id === 'active' || of(id).length);
    if (!there.some(([id]) => id === view)) view = 'active';
    for (const [id, es, en] of there) { const b = el('button', '', `${tr(es, en)} ${of(id).length}`); b.type = 'button'; b.setAttribute('aria-pressed', String(id === view)); b.onclick = () => { view = id; chosen = ''; writing = false; render(); }; seg.append(b); }
    const gear = button(tr('Ajustes', 'Settings'), 'h-btn-0', () => { options = !options; render(); }); gear.setAttribute('aria-expanded', String(options));
    tools.append(seg, el('span', 'h-crece'), gear, button(tr('Escribir una', 'Write one'), '', () => { writing = true; chosen = ''; render(); }));
    const parts = [tools];
    if (options) parts.push(settings());
    const line = measured(); if (line.childNodes.length) parts.push(line);
    const rows = of(view), main = el('div', 'ta-main');
    if (rows.length) {
      if (!writing && !rows.some(p => p.id === chosen) && matchMedia('(min-width: 900px)').matches) { chosen = rows[0].id; detail = null; queueMicrotask(() => choose(chosen)); }
      main.append(table(rows));
    } else {
      const none = el('div', 'h-vacio'), c = data.cases;
      none.append(el('b', '', c.total ? tr(`Nada claro todavía en ${c.total} cambios decididos`, `Nothing clear yet in ${c.total} decided changes`) : tr('Aún no has decidido ningún cambio propuesto', 'You have not decided any proposed change yet')),
        button(tr('Escribir una', 'Write one'), '', () => { writing = true; render(); }));
      main.append(none);
    }
    const one = rows.find(p => p.id === chosen);
    if (writing) main.append(writer()); else if (one) main.append(panel(one));
    parts.push(main);
    box.replaceChildren(...parts);
    if (focused) box.querySelector(`tr[data-id="${focused}"]`)?.focus();
  }

  async function load() {
    const res = await api('/api/taste').catch(() => null);
    failed = !res?.ok;
    if (res?.ok) { data = res; loadedAt = Date.now(); }
    const badge = document.getElementById('taste-badge');
    if (badge && data) badge.textContent = of('maybe').length ? String(of('maybe').length) : '';
    render();
  }

  H.register('taste', {
    placement: 'tab', label: {es: 'Lo que conservas', en: 'What you keep'}, order: 34,
    copilot: {context: () => ({active_objects: chosen && detail ? [{type: 'preference', id: chosen, title: L(detail.say)}] : [], view: {section: 'taste', filter: view}, pending_forms: []}), refresh: load},
    mount(container) { box = container; bus.addEventListener('lang', render); render(); load(); },
    load, tick: () => { if (Date.now() - loadedAt > 60000) load(); },
  });
})();
