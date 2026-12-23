// «Cambios»: what the assistants did in the things of every app, with its before and after, and undoing it with a preview
// (GET /api/changes, docs/commons/undo.md). Clashes are settled in the preview: every choice asks the Hub again.
import {api, appIcon, appName, button, choice, dialog, difference, el, empty, field, input, keep, many, node, notice, openThing, placeName, said, segment, text, tr, when} from '/ui/page_parts.js';

const S = {by: 'thing', since: '7d', app: '', q: '', uri: '', session: '', agent: '', project: '', groups: [], open: new Map(), apps: new Map(), cut: [], turn: 0};
let tools = null, list = null, notes = null, was = '', address = '';
const changesN = n => many(n, 'cambio', 'cambios', 'change', 'changes');
const agentName = agent => agent ? agent[0].toUpperCase() + agent.slice(1).replace(/_/g, ' ') : tr('Un asistente', 'An assistant');
const ASKED = /^Requested by \S+ through the Hub$/;
const verb = words => new RegExp(`(^|_)(${words})(_|$)`);
const DID = [[verb('delete|remove|discard|trash'), 'Quitó algo', 'Took something out'], [verb('add|create|new|import|capture|remember|note'), 'Añadió algo', 'Added something'],
  [verb('move|place|assign'), 'Cambió algo de sitio', 'Moved something'], [verb('update|edit|set|save|write|patch|rename|upsert'), 'Cambió algo', 'Changed something'],
  [verb('render|generate|export|convert|build|make'), 'Hizo algo', 'Made something'], [verb('start|run|send'), 'Puso algo en marcha', 'Started something']];
const reasonOf = change => change.reason && !ASKED.test(change.reason) ? change.reason : tr(...(DID.find(([rule]) => rule.test(change.tool || '')) || [0, 'Sin motivo apuntado', 'No reason noted']).slice(1));
const WHY = {
  sent: ['Salió de este ordenador: no vuelve', 'It left this computer: it does not come back'], no_record: ['Su app no apuntó qué cambió', 'Its app did not note what changed'],
  seen_only: ['Vuelve lo que se ve aquí; si hizo algo más, se queda', 'What is shown here goes back; anything else it did stays'], cannot_delete: ['Su app no sabe borrar lo que se creó', 'Its app cannot delete what was made'],
  cannot_restore: ['Su app no sabe volver a crearlo', 'Its app cannot make it again'], too_large: ['Era demasiado grande para guardarlo', 'It was too large to keep'],
  old_app: ['Su app aún no sabe deshacer por partes', 'Its app cannot undo piece by piece yet'], app_down: ['Su app no arranca', 'Its app does not start'], no_kind: ['Su app ya no tiene ese tipo de cosa', 'Its app no longer has that kind of thing'],
  changed: ['Ha cambiado después', 'It changed since'], failed: ['Su app no ha podido', 'Its app could not'], occupied: ['Hay otra cosa en su sitio', 'Something else is in its place'], removed: ['Alguien lo quitó después', 'Somebody took it out later'],
};
const HOW = {leave: ['Dejarlo como está', 'Leave it as it is'], merge: ['Quitar solo lo del asistente', 'Take out only what the assistant did'], force: ['Volver a lo de antes', 'Back to how it was'], also: ['Deshacer también ese otro', 'Undo that other one too']};

export function mount(root) {
  tools = el('div', 'tab-tools'); notes = el('div'); list = el('div', 'pg-list');
  list.append(empty(tr('Cargando…', 'Loading…')));
  root.replaceChildren(tools, notes, list);
  keep(root, load, 20);
}

/** #hub/changes?uri=…&session=…&since=…&plan=…&to=…: the address the apps, the tools and the notices give. */
function fromAddress() {
  if (location.hash === address) return;
  address = location.hash;
  const q = new URLSearchParams((/^#hub\/changes\?(.*)$/.exec(location.hash) || [])[1] || '');
  if (![...q.keys()].length) return;
  for (const key of ['app', 'agent', 'session', 'project', 'uri', 'q']) S[key] = q.get(key) || '';
  S.since = q.has('since') ? q.get('since') : ''; S.open.clear(); was = '';
  if (['thing', 'job', 'agent'].includes(q.get('by'))) S.by = q.get('by'); else if (S.session) S.by = 'job';
  const plan = q.get('plan'), to = q.get('to');
  if (!plan && !to) return;
  q.delete('plan'); q.delete('to');                 // a preview that was seen does not open again on a reload
  history.replaceState(null, '', '#hub/changes' + ([...q.keys()].length ? '?' + q : ''));
  address = location.hash;
  preview(plan ? {plan} : {to, ...only()});
}
const only = () => Object.fromEntries(['app', 'agent', 'session', 'project', 'uri'].filter(key => S[key]).map(key => [key, S[key]]));

function paintTools() {
  const signature = JSON.stringify([S.by, S.since, S.app, [...S.apps], only(), tr('es', 'en')]);
  if (signature === was) return;
  if (was && tools.contains(document.activeElement) && document.activeElement.tagName !== 'BUTTON') return;
  was = signature;
  const search = input('search', S.q, {placeholder: tr('Buscar en los cambios', 'Search the changes')});
  search.setAttribute('aria-label', search.placeholder);
  search.oninput = () => { clearTimeout(search.timer); search.timer = setTimeout(() => { S.q = search.value.trim(); load(); }, 250); };
  const since = [['hoy', tr('Hoy', 'Today')], ['ayer', tr('Desde ayer', 'Since yesterday')], ['7d', tr('Siete días', 'Seven days')], ['30d', tr('Treinta días', 'Thirty days')], ['', tr('Todo', 'All')]];
  if (!since.some(([id]) => id === S.since)) since.push([S.since, tr('Desde ', 'Since ') + (when(S.since) || S.since)]);
  const again = key => value => { S[key] = value; S.open.clear(); load(); };
  tools.replaceChildren(...[
    segment(tr('Juntar por', 'Gather by'), [['thing', tr('Cosa', 'Thing')], ['job', tr('Encargo', 'Job')], ['agent', tr('Asistente', 'Assistant')]], S.by, again('by')),
    choice(tr('Desde cuándo', 'Since when'), since, S.since, again('since')),
    choice(tr('Aplicación', 'Application'), [['', tr('Todas las apps', 'All apps')], ...[...S.apps].sort((a, b) => a[1].localeCompare(b[1]))], S.app, again('app')),
    search,
    S.uri || S.session || S.agent || S.project ? button(tr('Quitar el filtro', 'Remove the filter'), () => { Object.assign(S, {uri: '', session: '', agent: '', project: ''}); address = location.hash; load(); }) : null,
    button(tr('Dejar como estaba a una hora', 'Put back as it was at a time'), toHour, 'ghost small'),
  ].filter(Boolean));
}

export async function load() {
  if (!list) return;
  fromAddress();
  const turn = ++S.turn;
  const filters = Object.fromEntries(Object.entries({since: S.since, q: S.q, ...only()}).filter(([, value]) => value));
  const answer = await api('/api/changes/groups?' + new URLSearchParams({by: S.by, limit: 200, ...filters})).catch(() => null);
  if (turn !== S.turn) return;
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  S.groups = answer.groups; S.cut = answer.cut || [];
  for (const group of answer.groups) if (group.app) S.apps.set(group.app, appName(group.app_name) || group.app);
  paintTools();
  notes.replaceChildren(...S.cut.slice(0, 1).map(op => node('div', 'pg-card', node('div', 'pg-line', el('span', '', tr(`Un deshacer se cortó a mitad: ${op.title || when(op.at)}`, `An undo was cut half way: ${op.title || when(op.at)}`)),
    node('div', 'pg-actions', button(tr('Seguir', 'Go on'), () => follow(op.op, 'resume')), button(tr('Dejarlo así', 'Leave it so'), () => follow(op.op, 'leave'), 'ghost small'))))));
  if (!S.groups.length) { list.replaceChildren(empty(S.q ? tr('Ningún cambio con esas palabras.', 'No change with those words.') : tr('Los asistentes no han cambiado nada en ese tiempo.', 'The assistants changed nothing in that time.'))); return; }
  const known = new Map([...list.querySelectorAll('[data-group]')].map(card => [card.dataset.group, card]));
  list.replaceChildren(...S.groups.map(group => {
    const signature = JSON.stringify([group, S.open.has(group.key), S.by, S.q, tr('es', 'en')]), old = known.get(group.key);
    if (old && old.signature === signature) return old;
    const made = card(group); made.signature = signature; return made;
  }));
}

const titleOf = group => S.by === 'agent' ? agentName(group.key) : text(group.title) || (S.by === 'job' ? tr('Sin motivo apuntado', 'No reason noted') : appName(group.app_name));
function card(group) {
  const box = el('article', 'pg-card'), open = S.open.has(group.key), who = group.agents.map(agentName).join(', ');
  box.dataset.group = group.key;
  const title = el('h3');
  if (group.uri) { const go = el('a', '', titleOf(group)); go.href = '#'; go.onclick = event => { event.preventDefault(); openThing(group.uri, group.title); }; title.append(go); } else title.textContent = titleOf(group);
  const what = S.by === 'thing' ? [appName(group.app_name), who] : [S.by === 'agent' ? '' : who, group.things.length === 1 ? group.things[0].title : many(group.things.length, 'cosa', 'cosas', 'thing', 'things')];
  box.append(node('div', 'pg-head', appIcon(group.apps.length > 1 ? '' : group.app), node('div', 'pg-title', title, el('small', '', [...what, when(group.last)].filter(Boolean).join(' · '))),
    el('span', 'chip', group.undone === group.changes ? tr('Deshecho', 'Undone') : changesN(group.changes))));
  const inside = el('ul', 'pg-lines');
  box.append(node('div', 'pg-actions',
    button(open ? tr('Ocultar', 'Hide') : tr(`Ver ${changesN(group.changes)}`, `See ${changesN(group.changes)}`), async () => { open ? S.open.delete(group.key) : S.open.set(group.key, 40); await load(); }),
    group.undoable ? button(group.undoable > 1 ? tr(`Deshacer los ${group.undoable}`, `Undo all ${group.undoable}`) : tr('Deshacer', 'Undo'), () => preview({...(group.select.ids ? {ids: group.select.ids} : group.select), ...(S.q ? {q: S.q} : {})}), 'ghost small') : null));
  if (open) { box.append(inside); read(group, inside); }
  return box;
}
async function read(group, inside) {
  inside.append(el('li', 'hint', tr('Leyendo los cambios…', 'Reading the changes…')));
  const select = group.select.ids ? {ids: group.select.ids.join(',')} : group.select;
  const answer = await api('/api/changes?' + new URLSearchParams({limit: S.open.get(group.key) || 40, ...select, ...(S.q ? {q: S.q} : {})}));
  if (!answer.ok) { inside.replaceChildren(el('li', 'hint', said(answer))); return; }
  inside.replaceChildren(...answer.changes.map(change => line(change)));
  if (answer.more) inside.append(node('li', '', button(tr('Ver anteriores', 'See earlier ones'), async () => { S.open.set(group.key, (S.open.get(group.key) || 40) + 100); await read(group, inside); }, 'ghost small')));
}
function line(change) {
  const over = change.state === 'undone', undo = change.what === 'undo';
  const facts = [when(change.at), change.agent ? agentName(change.agent) : '', change.what === 'kept' ? tr('lo conservaste tú', 'you kept it') : '', S.by === 'thing' ? '' : change.things.map(one => one.title).filter(Boolean).join(', ')].filter(Boolean).join(' · ');
  const label = undo ? tr('Rehacer', 'Redo') : change.state === 'partly' ? tr('Deshacer el resto', 'Undo the rest') : tr('Deshacer', 'Undo');
  const item = node('li', over ? 'is-over' : '', node('div', 'pg-line',
    node('div', 'pg-title', el('b', '', undo ? tr('Se deshizo', 'It was undone') : reasonOf(change)), el('small', '', facts)),
    node('div', 'pg-actions', change.steps.length ? button(tr('Comparar', 'Compare'), () => import('/ui/compare_dialog.js').then(page => page.compareChange(change, change.things.map(one => one.title).filter(Boolean).join(', ') || reasonOf(change))).catch(error => notice(String(error.message || error), {bad: true})), 'ghost small') : null,
      over ? el('span', 'chip', undo ? tr('Rehecho', 'Redone') : tr('Deshecho', 'Undone')) : change.undo === 'no' ? null : button(label, () => preview({ids: [change.id]}), 'ghost small'))));
  item.append(...steps(change));
  if (change.count > change.steps.length) item.append(node('div', 'pg-actions', button(tr(`Ver los ${change.count}`, `See all ${change.count}`), async target => {
    const whole = await api('/api/changes/one?id=' + encodeURIComponent(change.id));
    if (whole.ok) { const full = whole.change || whole; item.querySelectorAll(':scope > .pg-step').forEach(old => old.remove()); target.parentNode.before(...steps(full)); target.remove(); } else notice(said(whole), {bad: true});
  }, 'ghost small')));
  if (!undo && !over && change.undo !== 'yes' && WHY[change.why]) item.append(el('p', 'hint', tr(...WHY[change.why])));
  return item;
}
const OPS = {insert: ['se añadió', 'added'], delete: ['se quitó', 'removed'], order: ['cambió de sitio', 'moved']};
const steps = change => change.steps.map(step => node('div', 'pg-step', node('div', '', el('b', '', placeName(step.label) || tr('Todo', 'All of it')), OPS[step.op] ? el('span', 'hint', tr(...OPS[step.op])) : null, step.undone && change.state === 'partly' ? el('span', 'chip', tr('Deshecho', 'Undone')) : null),
  difference(step.before, step.after, step.context)));

// -- undoing ---------------------------------------------------------------------------------------------------------
/** What will happen, shown before it does. `select`: ids, a thing, a job, an hour or a plan already made. */
export async function preview(select) {
  const first = await api('/api/changes/plan', select);
  if (!first.ok) { notice(said(first), {bad: true}); return; }
  const op = (crypto.randomUUID?.() || String(Math.random()).slice(2) + Date.now()).replace(/-/g, '');
  const choices = {...first.choices};
  dialog(tr('Deshacer', 'Undo'), (body, close) => {
    const paint = plan => {
      const back = plan.counts.changes ?? plan.counts.back, parts = [];
      for (const one of plan.cannot) parts.push(node('p', 'hint', reasonOf(one), '. ', tr(...(WHY[one.why] || ['No se puede deshacer', 'It cannot be undone']))));
      for (const thing of plan.things.filter(one => one.result.length || one.conflicts.length || one.gone.length || (one.settled || []).length)) {
        const box = node('section', 'pg-list', node('div', 'pg-head', appIcon(thing.app), node('div', 'pg-title', el('h3', '', text(thing.title) || appName(thing.app_name)), el('small', '', appName(thing.app_name)))));
        for (const clash of [...thing.conflicts, ...(thing.settled || [])]) box.append(clashed(clash, async how => {
          choices[clash.id] = how;
          const next = await api('/api/changes/plan', {plan: plan.plan, choices});
          if (next.ok) paint(next); else notice(said(next), {bad: true});
        }));
        for (const step of thing.result) box.append(node('div', 'pg-step', el('b', '', placeName(step.label) || tr('Todo', 'All of it')), difference(step.now, step.then, step.context)));
        for (const gone of thing.gone) box.append(el('p', 'hint', `${placeName(gone.label)}: ${tr('ya no está', 'no longer there')}`));
        parts.push(box);
      }
      for (const yours of plan.yours || []) parts.push(el('p', 'hint', tr(`Lo has cambiado tú, se queda: ${yours.title}`, `You changed it, it stays: ${yours.title}`)));
      if (!parts.length) parts.push(empty(tr('No hay nada que deshacer.', 'There is nothing to undo.')));
      const go = button(back > 1 ? tr(`Deshacer ${changesN(back)}`, `Undo ${changesN(back)}`) : tr('Deshacer', 'Undo'), async () => {
        const answer = await api('/api/changes/undo', {plan: plan.plan, op, choices});
        if (answer.code === 'changed' && answer.plan) { paint(answer.plan); notice(said(answer), {bad: true}); return; }
        if (answer.ok) close();
        told(answer);
      }, 'primary small');
      go.disabled = !back;
      body.replaceChildren(...parts, node('div', 'pg-actions', go, button(tr('Cancelar', 'Cancel'), close, 'ghost small')));
    };
    paint(first);
  });
}
function clashed(clash, settle) {
  const who = clash.by?.who === 'agent' ? agentName(clash.by.agent) : clash.by?.who === 'undo' ? tr('Al deshacer otra cosa', 'By undoing something else') : tr('Tú, después', 'You, later');
  const how = clash.choice || clash.how || 'leave';
  return node('div', 'pg-step', node('div', '', el('b', '', placeName(clash.label) || reasonOf(clash)), el('span', 'chip warn', tr('Cambió después', 'Changed since'))),
    clash.op ? node('dl', 'pg-facts', [[tr('Antes', 'Before'), clash.before], [tr('El asistente', 'The assistant'), clash.after], [who, clash.now]].flatMap(([name, value]) => [el('dt', '', name), node('dd', '', difference(null, value))])) : null,
    segment(tr('Qué hacer', 'What to do'), clash.options.map(id => [id, tr(...HOW[id])]), how, settle));
}
async function follow(op, action, redone = false) { told(await api('/api/changes/op', {id: op, action}), redone); }
function told(answer, redone = false) {
  load();
  if (!answer.ok) { notice(said(answer), {bad: true}); return; }
  if (answer.state === 'cut') { notice(tr('Se ha cortado a mitad.', 'It was cut half way.'), {bad: true, label: tr('Seguir', 'Go on'), run: () => follow(answer.op, 'resume')}); return; }
  if (answer.state === 'running') { notice(tr('Sigue deshaciendo…', 'Still undoing…')); setTimeout(async () => told(await api('/api/changes/op?id=' + encodeURIComponent(answer.op)), redone), 2500); return; }
  const n = (answer.undone || []).length, left = (answer.left || []).length + (answer.failed || []).length;
  const message = (redone ? tr('Rehecho.', 'Redone.') : n ? tr('Deshecho.', 'Undone.') : tr('No había nada que deshacer.', 'There was nothing to undo.')) + (left ? ' ' + tr(`${left} se quedan como estaban.`, `${left} left as they were.`) : '');
  notice(message, {bad: Boolean((answer.failed || []).length), ...(answer.redo ? {label: redone ? tr('Deshacer', 'Undo') : tr('Rehacer', 'Redo'), run: () => follow(answer.op, 'redo', !redone)} : {})});
}
function toHour() {
  dialog(tr('Dejar como estaba', 'Put back as it was'), (body, close) => {
    const at = new Date(Date.now() - 36e5), local = new Date(at - at.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);
    const moment = input('datetime-local', local, {required: true}), form = el('form', 'pg-list');
    const things = S.groups.filter(group => S.by === 'thing' && group.uri).slice(0, 40).map(group => ['uri:' + group.uri, `${titleOf(group)} · ${appName(group.app_name)}`]);
    const what = choice(tr('Qué', 'What'), [...[...S.apps].map(([id, name]) => ['app:' + id, tr(`Todo lo de ${name}`, `Everything in ${name}`)]), ...things], S.uri ? 'uri:' + S.uri : S.app ? 'app:' + S.app : 'app:' + ([...S.apps.keys()][0] || ''), () => {});
    form.append(node('div', 'pg-fields', field(tr('Qué', 'What'), what), field(tr('Como estaba a las', 'As it was at'), moment)), node('div', 'pg-actions', el('button', 'primary small', tr('Ver qué cambiaría', 'See what would change'))));
    form.onsubmit = event => {
      event.preventDefault(); close();
      const cut = what.value.indexOf(':');
      preview({[what.value.slice(0, cut)]: what.value.slice(cut + 1), to: new Date(moment.value).getTime() / 1000});
    };
    body.append(S.apps.size ? form : empty(tr('Ningún asistente ha cambiado nada en ese tiempo.', 'No assistant changed anything in that time.')));
  });
}
