// «Cambios propuestos»: what the assistants want to change in the things of every app, with its before and after, to keep
// or discard one by one (GET /api/proposals, docs/commons/proposals.md). Under it, whatever else waits for an answer in
// the Hub (GET /api/waiting). Both are part of the page of the pending decisions.
import {mountNight} from '/ui/night_section.js';
import {api, appIcon, appName, bus, button, choice, difference, el, empty, heading, input, keep, many, node, notice, openThing, plain, said, segment, sure, text, tr, when} from '/ui/page_parts.js';

const WAITS = new Set(['pending', 'stale']);
const OPENED = 6;                  // so many proposals show their changes at once; the rest, when asked
const ELSEWHERE = new Set(['proposal', 'gate', 'notice']);      // each has its own list: above, in Orders and in the inbox
const WHY = {
  changed: ['Lo cambiaste después de la propuesta', 'You changed it after the proposal'], gone: ['Ya no existe', 'It no longer exists'],
  ambiguous: ['El texto aparece en varios sitios', 'The text is in several places'], already: ['Ya está así', 'It is already so'],
  dependency: ['Depende de un cambio que ya no encaja', 'It depends on a change that no longer fits'],
};
const agentName = agent => agent ? agent[0].toUpperCase() + agent.slice(1).replace(/[_-]/g, ' ') : '';
const address = p => `/api/proposals/${encodeURIComponent(p.app)}/${encodeURIComponent(p.id)}`;
/** What a proposal is about can be opened only while it exists: a thing that would be made does not yet, and one taken out no longer does. */
const there = full => Boolean(full) && !full.changes.some(change => !change.path && (!change.uri || change.uri === full.uri) &&
  (change.op === 'insert' && change.status !== 'kept' || change.op === 'delete' && change.status === 'kept'));
const changesN = n => many(n, 'cambio', 'cambios', 'change', 'changes');

/** How many things wait for an answer apart from the orders of production. */
export function watchWaiting(count) {
  const read = async event => {
    if (document.hidden) return;
    const answer = await api('/api/waiting/count' + (event?.type === 'waiting' ? '?fresh=1' : '')).catch(() => null);
    if (answer?.ok) count(Object.entries(answer.by_kind || {}).reduce((sum, [kind, n]) => kind === 'gate' || kind === 'notice' ? sum : sum + n, 0));
  };
  setInterval(read, 15000);
  document.addEventListener('visibilitychange', read);
  bus.addEventListener('waiting', read);
  read();
}
const told = () => bus.dispatchEvent(new Event('waiting'));

/** The page of the pending decisions: the orders of production, the proposed changes and the rest. */
export function mountPending(root, orders) {
  const production = el('div'), proposals = el('section', 'pg-section'), others = el('section', 'pg-section'), night = el('section', 'pg-section');
  const nothing = empty(tr('No tienes decisiones pendientes.', 'You have no pending decisions.'));
  const left = {orders: null, proposals: null, others: null};
  const settle = (part, n) => { left[part] = n; nothing.hidden = Object.values(left).some(value => value !== 0); };
  nothing.hidden = true;
  root.append(production, proposals, others, nothing, night);
  orders(production, n => settle('orders', n));
  mountProposals(proposals, n => settle('proposals', n));
  mountOthers(others, n => settle('others', n));
  mountNight(night);
}

export function mountProposals(root, count) {
  const state = {view: 'ready', app: '', apps: {}, cards: new Map(), failed: false, turn: 0};
  const tools = el('div', 'tab-tools'), list = el('div', 'pg-list'), message = empty('');
  message.setAttribute('role', 'status');
  root.append(heading(tr('Cambios propuestos', 'Proposed changes')), tools, message, list);

  function paintTools() {
    const names = new Map([...state.cards.values()].map(card => [card.row.app, card.row.app_name]));
    for (const id of Object.keys(state.apps)) if (!names.has(id)) names.set(id, id);
    const signature = JSON.stringify([state.view, state.app, [...names], waiting().length > 1, tr('es', 'en')]);
    if (tools.dataset.was === signature || tools.contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;
    tools.dataset.was = signature;
    tools.replaceChildren(...[
      segment(tr('Qué enseñar', 'What to show'), [['ready', tr('Por decidir', 'To decide')], ['closed', tr('Decididos', 'Decided')]], state.view, view => { state.view = view; state.cards.clear(); list.replaceChildren(); load(); }),
      names.size > 1 || state.app ? choice(tr('Aplicación', 'Application'), [['', tr('Todas las apps', 'All apps')], ...[...names].sort((a, b) => a[1].localeCompare(b[1]))], state.app, app => { state.app = app; state.cards.clear(); list.replaceChildren(); load(); }) : null,
      state.view === 'ready' && waiting().length > 1 ? button(tr('Conservar todo', 'Keep all'), () => all('keep')) : null,
      state.view === 'ready' && waiting().length > 1 ? button(tr('Descartar todo', 'Discard all'), () => all('discard'), 'ghost small') : null,
    ].filter(Boolean));
  }
  const waiting = () => [...state.cards.values()].filter(card => card.row.counts.pending);

  async function all(verb) {
    const cards = waiting(), n = cards.reduce((sum, card) => sum + card.row.counts.pending, 0);
    const where = `${changesN(n)} ${tr('en', 'in')} ${many(cards.length, 'cosa', 'cosas', 'thing', 'things')}`;
    if (!await sure(verb === 'keep' ? tr(`¿Conservar ${where}?`, `Keep ${where}?`) : tr(`¿Descartar ${where}?`, `Discard ${where}?`), verb === 'keep' ? tr('Conservar todo', 'Keep all') : tr('Descartar todo', 'Discard all'), {danger: verb !== 'keep'})) return;
    const done = [];
    for (const card of cards) if (await decide(card, {[verb]: 'all'}, true)) done.push(card);
    notice(verb === 'keep' ? tr('Conservado', 'Kept') : tr('Descartado', 'Discarded'), done.length ? {label: tr('Deshacer', 'Undo'), run: async () => { for (const card of done) await undo(card, {}); }} : {});
  }

  /** Sends a decision and reads the proposal again: the app says what came of each change. */
  async function decide(card, body, quiet = false) {
    const answer = await api(address(card.row) + '/decide', body);
    if (answer.queued) { card.queued = true; notice(tr('Guardado aquí. Sale al volver la conexión.', 'Kept here. It is sent when the connection is back.')); }
    else if (!answer.ok) notice(said(answer), {bad: true});
    else {
      const failed = answer.failed || [], also = [...answer.also_kept || [], ...answer.also_discarded || []];
      if (failed.length) notice((failed[0].code === 'not_kept' && tr('La app no ha guardado este cambio: esa parte no la guarda', 'The app did not keep this change: it does not store that part')) || text(failed[0].error) || tr('No se pudo aplicar', 'It could not be applied'), {bad: true});
      else if ((answer.stale || []).length && !(answer.kept || []).length) notice(tr('Ya no encaja: lo que había debajo ha cambiado.', 'It no longer fits: what was underneath has changed.'), {bad: true});
      else if (also.length && !quiet) notice(tr(`Con él va lo que dependía: ${changesN(also.length)} más`, `What depends on it goes with it: ${changesN(also.length)} more`));
    }
    card.fresh = true;
    await read(card);
    told();
    return answer.ok;
  }
  async function undo(card, body) {
    const answer = await api(address(card.row) + '/undo', body);
    if (!answer.ok) notice(said(answer), {bad: true});
    else if ((answer.conflicts || []).length) notice(text(answer.conflicts[0].error) || tr('Se cambió después: se queda como está.', 'It was changed afterwards: it stays as it is.'), {bad: true});
    card.fresh = true;
    await read(card);
    told();
  }
  async function read(card) {
    const full = await api(address(card.row));
    if (!full.ok) { card.problem = said(full); return paint(card); }
    // A stored call may be the one that makes the thing: whether it exists is asked to its app.
    const called = full.changes.some(change => change.op === 'call' && WAITS.has(change.status));
    card.missing = called && !(await api('/api/things/one?uri=' + encodeURIComponent(full.uri))).ok;
    card.problem = '';
    card.full = full;
    card.row = {...card.row, status: full.status, counts: full.counts, summary: full.summary, updated_at: full.updated_at};
    paint(card);
    paintTools();
  }

  function paint(card) {
    const {row, full} = card, c = row.counts, open = card.open;
    const signature = JSON.stringify([row, full, open, card.problem, card.missing, card.editing, card.saying, tr('es', 'en')]);
    if (card.signature === signature) return;
    card.signature = signature;
    const focus = card.box.contains(document.activeElement) ? document.activeElement.dataset.key : '';
    const title = el('h3');
    const exists = !card.missing && there(full);
    if (exists) {
      const go = el('a', '', row.title || row.app_name); go.href = '#'; go.dataset.key = 'open';
      go.onclick = event => { event.preventDefault(); openThing(row.open, row.title); };
      title.append(go);
    } else title.textContent = row.title || row.app_name;
    const from = [row.app_name, row.agent ? tr(`propuesto por ${agentName(row.agent)}`, `proposed by ${agentName(row.agent)}`) : '', when(row.ready_at || row.updated_at)].filter(Boolean).join(' · ');
    const total = c.pending ? c.pending === c.total ? changesN(c.total) : tr(`${c.pending} de ${c.total} por decidir`, `${c.pending} of ${c.total} to decide`) : c.stale ? tr('Ya no encaja', 'No longer fits') : tr('Decidido', 'Decided');
    card.box.replaceChildren(...[
      node('div', 'pg-head', appIcon(row.app), node('div', 'pg-title', title, el('small', '', from)), el('span', `chip ${c.pending ? 'warn' : ''}`, card.queued ? tr('Por enviar', 'To send') : total)),
      row.request ? el('p', '', row.request) : null,
      row.summary && row.summary !== row.request ? el('p', 'hint', row.summary) : null,
      open && full ? node('ul', 'pg-lines', full.changes.map(change => line(card, change))) : null,
      open && !full ? empty(tr('Leyendo los cambios…', 'Reading the changes…')) : null,
      card.problem ? el('p', 'err', card.problem) : null,
      node('div', 'pg-actions',
        c.pending > 1 ? button(tr('Conservar todo', 'Keep all'), () => decide(card, {keep: 'all'}), 'primary small') : null,
        c.pending + c.stale > 1 ? button(tr('Descartar todo', 'Discard all'), () => decide(card, {discard: 'all'})) : null,
        c.kept + c.discarded > 1 ? button(tr('Deshacer la última decisión', 'Undo the last decision'), () => undo(card, {}), 'ghost small') : null,
        open ? null : button(tr(`Ver ${changesN(c.total)}`, `See ${changesN(c.total)}`), async () => { card.open = true; paint(card); await read(card); }),
        el('span', 'spacer'),
        exists ? button(tr(`Abrir en ${row.app_name}`, `Open in ${row.app_name}`), () => openThing(row.open, row.title), 'ghost small') : null),
    ].filter(Boolean));
    if (focus) card.box.querySelector(`[data-key="${CSS.escape(focus)}"]`)?.focus({preventScroll: true});
  }

  function values(card, change) {
    const file = value => value?.$blob && /^image\//.test(value.mime || '');
    if (file(change.before) || file(change.after)) {
      const box = el('div', 'pg-diff');
      for (const [value, name] of [[change.before, tr('Antes', 'Before')], [change.after, tr('Después', 'After')]]) if (file(value)) {
        const image = el('img'); image.alt = `${name}: ${value.name || ''}`; image.title = name;
        image.src = `/api/proposals/${encodeURIComponent(card.row.app)}/blob/${value.$blob}?mime=${encodeURIComponent(value.mime)}`;
        box.append(image);
      }
      return box;
    }
    if (change.op === 'call') return node('div', '', difference(null, change.arguments, null, true), el('small', 'hint', tr('Se hará al conservarlo', 'It is done when you keep it')));
    if (String(change.path).endsWith('/@after')) return el('p', 'hint', tr('Cambia de sitio en la lista', 'Moves to another place in the list'));
    const around = change.anchor ? [String(change.anchor.prefix || '').slice(-60), String(change.anchor.suffix || '').slice(0, 60)] : null;
    return difference(change.op === 'insert' ? null : change.before, change.op === 'delete' ? null : change.after, around, change.op === 'insert');
  }

  function line(card, change) {
    const waits = WAITS.has(change.status), stale = change.status === 'stale';
    const kind = change.op === 'insert' ? tr('se añade', 'added') : change.op === 'delete' ? tr('se quita', 'removed') : '';
    const decided = {kept: tr('Conservado', 'Kept'), discarded: tr('Descartado', 'Discarded'), stale: tr('Ya no encaja', 'No longer fits')}[change.status];
    const head = node('div', '', el('b', '', placeName(change)), kind ? el('span', 'hint', kind) : null, decided ? el('span', `chip ${change.status === 'kept' ? 'on' : stale ? 'warn' : ''}`, decided) : null);
    const editable = change.status === 'pending' && change.op === 'set' && typeof change.after === 'string' && !String(change.path).endsWith('/@after');
    const acts = node('div', 'pg-actions',
      change.status === 'pending' || stale && change.op === 'call' ? keyed(button(tr('Conservar', 'Keep'), () => decide(card, {keep: [change.id]})), change.id + 'keep') : null,
      waits ? keyed(button(tr('Descartar', 'Discard'), () => decide(card, {discard: [change.id]}), 'ghost small'), change.id + 'discard') : null,
      editable && card.editing !== change.id ? button(tr('Editar', 'Edit'), () => { card.editing = change.id; paint(card); card.box.querySelector('textarea')?.focus(); }, 'ghost small') : null,
      !waits && change.undoable !== false ? keyed(button(tr('Deshacer', 'Undo'), () => undo(card, {changes: [change.id]}), 'ghost small'), change.id + 'keep') : null,
      change.status === 'discarded' && !change.why && card.saying !== change.id ? button(tr('Decir por qué', 'Say why'), () => { card.saying = change.id; paint(card); card.box.querySelector('.pg-why input')?.focus(); }, 'ghost small') : null);
    const item = node('li', waits ? '' : 'is-over', node('div', 'pg-line', head, acts), card.editing === change.id && editable ? editor(card, change) : values(card, change));
    if (stale) item.append(el('p', 'hint', [tr(...(WHY[change.stale_reason] || ['Ya no encaja', 'It no longer fits'])), change.stale_reason === 'changed' && plain(change.current) ? tr('Ahora: ', 'Now: ') + plain(change.current).slice(0, 200) : ''].filter(Boolean).join('. ')));
    if (change.reason && change.reason !== card.row.request) item.append(el('p', 'hint', tr('Motivo: ', 'Reason: ') + change.reason));
    if (change.why) item.append(el('p', 'hint', tr('Dijiste: ', 'You said: ') + change.why));
    if (card.saying === change.id) item.append(saying(card, change));
    return item;
  }
  const keyed = (made, key) => { made.dataset.key = key; return made; };
  const placeName = change => text(change.label) || change.path || tr('Todo', 'All of it');

  /** The person's own version of a change takes its place and is kept. */
  function editor(card, change) {
    const field = input('textarea', change.after, {rows: Math.min(10, Math.max(2, Math.ceil(change.after.length / 70)))});
    field.setAttribute('aria-label', placeName(change));
    const leave = () => { card.editing = ''; paint(card); };
    return node('div', 'pg-list', node('label', 'pg-field', field), node('div', 'pg-actions',
      button(tr('Conservar así', 'Keep it like this'), async () => {
        if (field.value === change.after) { card.editing = ''; return decide(card, {keep: [change.id]}); }
        const answer = await api(address(card.row) + '/changes', {changes: [{uri: change.uri, path: change.path, label: change.label, after: field.value, reason: change.reason, split: false, ...(change.anchor ? {anchor: change.anchor} : {})}]});
        if (!answer.ok) return notice(said(answer), {bad: true});
        const made = (answer.changes || []).map(one => one.id);
        card.editing = '';
        await decide(card, made.length ? {keep: made} : {discard: [change.id]});
      }, 'primary small'), button(tr('Cancelar', 'Cancel'), leave, 'ghost small')));
  }
  function saying(card, change) {
    const form = el('form', 'pg-actions pg-why'), field = input('text', '', {maxLength: 400, required: true, placeholder: tr('Por qué no', 'Why not')});
    field.setAttribute('aria-label', field.placeholder);
    const save = el('button', 'small', tr('Guardar', 'Save'));
    form.append(field, save, button(tr('Cancelar', 'Cancel'), () => { card.saying = ''; paint(card); }, 'ghost small'));
    form.onsubmit = async event => {
      event.preventDefault(); save.disabled = true;
      const answer = await api(address(card.row) + '/why', {why: field.value.trim(), changes: [change.id]});
      save.disabled = false;
      if (!answer.ok) return notice(said(answer), {bad: true});
      card.saying = ''; await read(card);
    };
    return form;
  }

  async function load() {
    const turn = ++state.turn;
    const answer = await api('/api/proposals?' + new URLSearchParams({status: state.view, limit: state.view === 'ready' ? 200 : 50, ...(state.app ? {app: state.app} : {})})).catch(() => null);
    if (turn !== state.turn) return;
    if (!answer?.ok) { message.hidden = false; message.textContent = tr('No se han podido leer los cambios propuestos.', 'The proposed changes could not be read.'); if (state.cards.size === 0) count?.(null); return; }
    const rows = answer.proposals.filter(row => state.view === 'closed' ? row.counts.kept + row.counts.discarded : row.counts.pending + row.counts.stale);
    if (!state.app) state.apps = answer.apps || {};
    const known = new Set(rows.map(row => row.id));
    for (const [id, card] of state.cards) if (!known.has(id) && !card.fresh) { card.box.remove(); state.cards.delete(id); }
    let opened = [...state.cards.values()].filter(card => card.open).length;
    for (const row of rows) {
      let card = state.cards.get(row.id);
      if (!card) {
        card = {row, box: el('article', 'pg-card'), open: state.view === 'ready' && opened < OPENED, full: null, problem: '', editing: '', saying: '', fresh: false};
        card.box.dataset.proposal = row.id;
        if (card.open) opened += 1;
        state.cards.set(row.id, card); list.append(card.box); paint(card);
        if (card.open) read(card);
      } else if (card.row.updated_at !== row.updated_at || JSON.stringify(card.row.counts) !== JSON.stringify(row.counts)) {
        card.row = row; card.open && !card.editing && !card.saying ? read(card) : paint(card);
      }
    }
    message.textContent = rows.length || state.cards.size ? '' : state.view === 'ready' ? tr('No hay cambios propuestos.', 'There are no proposed changes.') : tr('Aún no has decidido ninguno.', 'You have not decided any yet.');
    message.hidden = !message.textContent;
    paintTools();
    count?.(state.view === 'ready' && !state.app ? rows.length : null);
  }
  keep(root, load, 10);
  const relabel = () => { if (!root.isConnected) { bus.removeEventListener('lang', relabel); return; } delete tools.dataset.was; load(); };
  bus.addEventListener('lang', relabel);
}

/** The rest of what waits in the Hub, each answered through its own part of it. */
export function mountOthers(root, count) {
  const list = el('ul', 'pg-lines'), box = node('div', 'pg-card', list);
  root.append(heading(tr('Otras cosas que esperan respuesta', 'Other things that wait for an answer')), box);
  root.hidden = true;
  let was = '', asking = '';
  async function act(row, action, value) {
    const answer = await api('/api/waiting/act', {id: row.id, action: action.id, ...(value === undefined ? {} : {value})});
    if (!answer.ok) notice(said(answer), {bad: true});
    else notice(`${text(action.label)}: ${text(row.title)}`, action.undo ? {label: tr('Deshacer', 'Undo'), run: async () => { const back = await api(action.undo.path, action.undo.body); if (!back.ok) notice(said(back), {bad: true}); await load(true); told(); }} : {});
    asking = ''; was = ''; await load(true); told();
  }
  function form(row, action) {
    const options = action.ask.options || [], made = el('form', 'pg-actions');
    const field = options.length ? choice(text(action.ask.label), options.map(one => [one?.value ?? one?.id ?? one, text(one?.label ?? one)]), options[0]?.value ?? options[0]?.id ?? options[0], () => {}) : input('text', '', {required: true});
    const send = el('button', 'primary small', text(action.label));
    made.append(node('label', 'pg-field', el('span', '', text(action.ask.label)), field), send, button(tr('Cancelar', 'Cancel'), () => { asking = ''; was = ''; load(); }, 'ghost small'));
    made.onsubmit = event => { event.preventDefault(); send.disabled = true; act(row, action, field.value.trim()); };
    return made;
  }
  function line(row) {
    const asked = row.actions.find(action => asking === row.id + ' ' + action.id);
    const detail = text(row.text) === text(row.title) ? '' : text(row.text);
    const title = row.open ? el('a', '', text(row.title)) : el('b', '', text(row.title));
    if (row.open) { title.href = '#'; title.onclick = event => { event.preventDefault(); if (row.open.startsWith('/api/')) window.open(row.open, '_blank', 'noopener'); else openThing(row.open, text(row.title)); }; }       // a page to look at, apart
    const sub = [text(row.kind_name), appName(row.app_name), row.expires ? tr('hasta ', 'until ') + when(row.expires) : when(row.at || '')].filter(Boolean).join(' · ');
    return node('li', '', node('div', 'pg-line', node('div', 'pg-title', title, detail ? el('span', '', detail) : null, el('small', '', sub)),
      asked ? null : node('div', 'pg-actions', row.actions.map((action, i) => button(text(action.label), () => action.ask ? (asking = row.id + ' ' + action.id, was = '', load()) : act(row, action), i ? 'ghost small' : 'small')))),
      asked ? form(row, asked) : null);
  }
  async function load(fresh = false) {
    if (asking && !fresh && list.querySelector('form')?.contains(document.activeElement)) return;
    const answer = await api('/api/waiting?limit=300' + (fresh === true ? '&fresh=1' : '')).catch(() => null);
    if (!answer?.ok) return;
    const rows = answer.waiting.filter(row => !ELSEWHERE.has(row.kind));
    const signature = JSON.stringify([rows, tr('es', 'en')]);
    if (signature !== was) { was = signature; list.replaceChildren(...rows.map(line)); list.querySelector('form')?.querySelector('input,select')?.focus(); }
    root.hidden = !rows.length;
    count?.(rows.length);
  }
  load();
  setInterval(() => { if (root.isConnected && !document.hidden) load(); }, 10000);
}
