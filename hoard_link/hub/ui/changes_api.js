// What the agents did, and undoing it: the pieces every screen of the Hub shares. A page can show the last change and take it
// back (undoLast), preview going back to an hour (preview) or list what was done to one thing (changesOf).
import {$, $$, api, appName, el, esc, icon, L, mark, notice, tr, when} from '/ui/desk_text.js';

if (!document.querySelector('link[href="/ui/changes.css"]')) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = '/ui/changes.css'; document.head.append(l); }
let cut = (a, b) => [{type: 'del', text: a}, {type: 'ins', text: b}].filter(p => p.text);       // until the shared word comparison arrives
const ready = import('/api/proposals.js').then(m => { cut = m.words; }, () => {});

// -- words ------------------------------------------------------------------------------------------------------------
const NAMES = {cursor: 'Cursor', codex: 'Codex', faustus: 'Faustus', claude: 'Claude', hub: 'Hub', astra: 'Astra'};
export const agentName = a => !a ? tr('Un agente', 'An agent') : NAMES[a] || a[0].toUpperCase() + a.slice(1).replace(/_/g, ' ');
// A call without a reason of its own says who asked for it, in English and for the log: what was done is told by its tool.
const ASKED = /^Requested by \S+ through the Hub$/, verb = words => new RegExp(`(^|_)(${words})(_|$)`);
const DID = [[verb('known'), 'Preguntó si ya se sabía', 'Asked whether it was known'], [verb('search|find|query|list|get|read|look|status'), 'Buscó algo', 'Looked something up'],
  [verb('delete|remove|discard|trash'), 'Quitó algo', 'Took something out'], [verb('add|create|new|import|capture|remember|note'), 'Añadió algo', 'Added something'], [verb('move|place|assign'), 'Cambió algo de sitio', 'Moved something'],
  [verb('update|edit|set|save|write|patch|rename'), 'Cambió algo', 'Changed something'], [verb('render|generate|export|convert|build|make'), 'Hizo algo', 'Made something'], [verb('start|run|send'), 'Puso algo en marcha', 'Started something']];
export const onItsOwn = c => ASKED.test(c.reason || '');
const didOf = tool => { const d = DID.find(([r]) => r.test(tool)); return d ? tr(d[1], d[2]) : tr('Usó ', 'Used ') + tool.replace(/_/g, ' '); };
export const reasonOf = c => c.reason && !onItsOwn(c) ? c.reason : c.tool ? didOf(String(c.tool)) : tr('Sin motivo', 'No reason given');
export const many = (n, es, ess, en, ens) => `${n.toLocaleString(tr('es-ES', 'en-GB'))} ${n === 1 ? tr(es, en) : tr(ess, ens)}`;
export const changesN = n => many(n, 'cambio', 'cambios', 'change', 'changes');
const WHY = {
  sent: ['Salió de este ordenador: no vuelve', 'It left this computer: it does not come back'], no_record: ['Su app no apuntó qué cambió', 'Its app did not note what changed'],
  seen_only: ['Vuelve lo que se ve aquí; si hizo algo más, se queda', 'What is shown here goes back; anything else it did stays'],
  cannot_delete: ['Su app no sabe borrar lo que se creó', 'Its app cannot delete what was made'], cannot_restore: ['Su app no sabe volver a crearlo', 'Its app cannot make it again'],
  too_large: ['Era demasiado grande para guardarlo', 'It was too large to keep'], old_app: ['Su app aún no sabe deshacer por partes', 'Its app cannot undo piece by piece yet'],
  app_down: ['Su app no arranca', 'Its app does not start'], no_kind: ['Su app ya no tiene ese tipo de cosa', 'Its app no longer has that kind of thing'], changed: ['Ha cambiado después', 'It changed since'],
  failed: ['Su app no ha podido', 'Its app could not'], occupied: ['Hay otra cosa en su sitio', 'Something else is in its place'], removed: ['Alguien lo quitó después', 'Somebody took it out later'],
};
export const whyText = w => WHY[w] ? tr(...WHY[w]) : tr('No se puede', 'It cannot be done');

// -- before and after ---------------------------------------------------------------------------------------------------
const piece = p => p.type === 'same' ? esc(p.text) : `<${p.type}>${esc(p.text)}</${p.type}>`;
const edge = (t, end) => { t = String(t || '').replace(/\s*\n\s*/g, ' '); if (!t) return ''; const cutAt = end ? t.search(/\s\S*$/) : t.search(/\s/); return end ? (t.length > 47 && cutAt > 0 ? t.slice(0, cutAt) + '…' : t) : t.length > 47 && cutAt >= 0 ? '…' + t.slice(cutAt) : t; };
/** One place, as it was and as it is: words that go crossed out, words that come lit. */
export function diff(before, after, context, op) {
  const has = v => v !== null && v !== undefined && v !== '';
  if (op === 'order') {
    const was = String(before ?? '').split('\n').slice(0, 300), now = String(after ?? '').split('\n').slice(0, 300), [a, b] = moved(was, now);
    const line = (xs, kept, tag) => xs.map((x, i) => kept.has(i) ? esc(x) : `<${tag}>${esc(x)}</${tag}>`).join(', ');
    return `<span class="ca-orden"><span class="t3">${line(was, a, 'del')}</span><span>${line(now, b, 'ins')}</span></span>`;
  }
  if (typeof before === 'boolean' || typeof after === 'boolean') { const v = b => b ? tr('Sí', 'Yes') : tr('No', 'No'); return `<del>${v(before)}</del> <ins>${v(after)}</ins>`; }
  const middle = has(before) && has(after) ? cut(String(before), String(after)).map(piece).join('') : has(after) ? `<ins>${esc(after)}</ins>` : has(before) ? `<del>${esc(before)}</del>` : `<span class="t3">${tr('Vacío', 'Empty')}</span>`;
  return context ? `<span class="t3">${esc(edge(context[0], false))}</span>${middle}<span class="t3">${esc(edge(context[1], true))}</span>` : middle;
}
const FIELDS = {title: ['Título', 'Title'], name: ['Nombre', 'Name'], text: ['Texto', 'Text'], body: ['Texto', 'Text'], content: ['Texto', 'Text'], notes: ['Notas', 'Notes'], note: ['Nota', 'Note'], description: ['Descripción', 'Description'],
  summary: ['Resumen', 'Summary'], subject: ['Asunto', 'Subject'], theme: ['Tema', 'Theme'], tags: ['Etiquetas', 'Labels'], labels: ['Etiquetas', 'Labels'], status: ['Estado', 'Status'], state: ['Estado', 'Status'], date: ['Fecha', 'Date'], due: ['Vence', 'Due'],
  start: ['Empieza', 'Starts'], end: ['Acaba', 'Ends'], place: ['Lugar', 'Place'], location: ['Lugar', 'Place'], amount: ['Importe', 'Amount'], category: ['Categoría', 'Category'], priority: ['Prioridad', 'Priority'], folder: ['Carpeta', 'Folder'],
  done: ['Hecho', 'Done'], archived: ['Archivado', 'Archived'], color: ['Color', 'Colour'], style: ['Estilo', 'Style'], url: ['Dirección', 'Address'], email: ['Correo', 'Email'], phone: ['Teléfono', 'Phone'], file: ['Archivo', 'File']};
/** An app may leave a place without words: its bare field name is said in the owner's language. */
export const placeName = l => /^[a-z][a-z0-9_]*$/.test(l || '') ? (FIELDS[l] ? tr(...FIELDS[l]) : l[0].toUpperCase() + l.slice(1).replace(/_/g, ' ')) : l;
/** What moved in a list: the ones that kept their turn stay plain. */
function moved(was, now) {
  const n = was.length, m = now.length, t = Array.from({length: n + 1}, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) t[i][j] = was[i] === now[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
  const a = new Set(), b = new Set(); for (let i = 0, j = 0; i < n && j < m;) if (was[i] === now[j]) { a.add(i++); b.add(j++); } else if (t[i + 1][j] >= t[i][j + 1]) i++; else j++;
  return [a, b];
}
const OPS = {insert: ['nuevo', 'new'], delete: ['quitado', 'taken out']};
export const place = s => s.op === 'order' && !(s.label || '').trim() ? tr('Orden', 'Order') : placeName(s.label) || tr('Todo', 'All of it');
export function stepHtml(s, extra = '') {
  return `<div class="ca-sitio ${s.undone ? 'ido' : ''}"><div class="ca-donde"><span class="corta">${esc(place(s))}</span>${OPS[s.op] ? `<small>${tr(...OPS[s.op])}</small>` : ''}${extra}</div><div class="ca-texto">${diff(s.before, s.after, s.context, s.op)}</div></div>`;
}

// -- doing it -------------------------------------------------------------------------------------------------------------
const bus = new EventTarget();
export const onUndone = fn => bus.addEventListener('undone', e => fn(e.detail));
const opId = () => (crypto.randomUUID?.() || String(Math.random()).slice(2) + Date.now()).replace(/-/g, '');
const said = o => L(o.error) || o.error || tr('No se ha podido', 'It could not be done');

/** Say how an undo went, and offer to take it back. */
export function told(o, {redone = false} = {}) {
  bus.dispatchEvent(new CustomEvent('undone', {detail: o}));
  if (!o.ok) return notice(said(o), null, {bad: true});
  if (o.state === 'cut') return notice(tr('Se ha cortado a mitad', 'It was cut half way'), {label: tr('Seguir', 'Go on'), run: () => act(o.op, 'resume')}, {bad: true});
  if (o.state === 'running') { notice(tr('Sigue deshaciendo', 'Still undoing')); return setTimeout(async () => told(await api('/api/changes/op?id=' + encodeURIComponent(o.op)), {redone}), 2500); }
  const n = o.undone.length, left = o.left.length + o.failed.length;
  const text = redone ? tr('Rehecho', 'Redone') : n ? tr(n === 1 ? 'Deshecho' : `${changesN(n)} deshechos`, n === 1 ? 'Undone' : `${changesN(n)} undone`) : tr('No había nada que deshacer', 'There was nothing to undo');
  notice(text + (left ? tr(`. ${left === 1 ? 'Uno se queda' : left + ' se quedan'} como ${left === 1 ? 'estaba' : 'estaban'}`, `. ${left} left as ${left === 1 ? 'it was' : 'they were'}`) : ''),
    o.redo ? {label: redone ? tr('Deshacer', 'Undo') : tr('Rehacer', 'Redo'), run: () => act(o.op, 'redo', {redone: !redone})} : null, {bad: !!o.failed.length});
}
export async function act(op, action, {redone = false} = {}) { told(await api('/api/changes/op', {id: op, action}), {redone}); }
export const getPlan = async select => { await ready; return api('/api/changes/plan', select); };

// -- the preview ------------------------------------------------------------------------------------------------------------
const HOW = {leave: ['Dejarlo como está', 'Leave it as it is'], merge: ['Quitar solo lo del agente', 'Take out only what the agent did'], force: ['Volver a lo de antes', 'Back to how it was'], also: ['Deshacer también ese otro', 'Undo that other one too']};
const by = b => b.who === 'agent' ? agentName(b.agent) : b.who === 'undo' ? tr('Al deshacer otra cosa', 'By undoing something else') : tr('Tú', 'You');
function clash(c, how) {
  const lines = [[tr('Antes', 'Before'), c.before], [tr('El agente', 'The agent'), c.after], [c.by.who === 'person' ? tr('Tú, después', 'You, later') : `${by(c.by)}, ${tr('después', 'later')}`, c.now]];
  return `<div class="ca-choque" data-id="${esc(c.id)}"><div class="ca-donde"><span class="corta">${esc(placeName(c.label) || reasonOf(c))}</span><span class="h-ins h-ins-on">${tr('Cambió después', 'Changed since')}</span></div>
  ${c.op ? `<dl>${lines.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v === null || v === '' || v === undefined ? `<span class="t3">${tr('Nada', 'Nothing')}</span>` : esc(v)}</dd>`).join('')}</dl>` : ''}
  <div class="h-seg" role="group" aria-label="${tr('Qué hacer', 'What to do')}">${c.options.map(o => `<button type="button" data-how="${o}" aria-pressed="${o === how}">${tr(...HOW[o])}</button>`).join('')}</div></div>`;
}
/** The preview inside `host`. Every choice asks the Hub again, so what is shown is what will happen. */
export function planView(host, plan, {onDone, onCancel, cancel = tr('Cancelar', 'Cancel'), before = ''} = {}) {
  const turns = [], turn = id => (turns.includes(id) || turns.push(id), turns.indexOf(id));
  let p = plan, busy = false; const choices = {...plan.choices}, op = opId();
  const paint = () => {
    const back = p.counts.changes ?? p.counts.back, sent = p.cannot, clashes = p.things.reduce((n, t) => n + t.conflicts.length, 0), top = $('.ca-rueda', host)?.scrollTop || 0;
    const things = p.things.filter(t => t.result.length || t.conflicts.length || t.gone.length);
    const open = t => { const l = [...t.conflicts, ...t.settled || []]; l.forEach(c => turn(c.id)); return l.sort((a, b) => turn(a.id) - turn(b.id)); };     // a clash keeps its place once it is settled
    host.innerHTML = `<div class="ca-rueda">${before}
      ${sent.length ? `<section class="ca-no"><h3>${tr('Esto no vuelve', 'This does not come back')}</h3>${sent.map(c => `<div class="ca-fila">${mark(c.app)}<span class="corta">${esc(reasonOf(c))}</span><span class="t3 corta">${esc(c.things.map(t => t.title).filter(Boolean).join(', ') || agentName(c.agent))}</span><small>${esc(c.detail || whyText(c.why))}</small></div>`).join('')}</section>` : ''}
      ${things.map(t => `<section><h3>${mark(t.app)}<span class="corta">${esc(t.title || t.app_name)}</span><small>${esc(t.app_name)}</small></h3>${open(t).map(c => clash(c, choices[c.id] || c.choice || 'leave')).join('')}${t.result.map(r => stepHtml({...r, before: r.now, after: r.then})).join('')}
        ${t.gone.map(g => `<div class="ca-sitio ido"><div class="ca-donde"><span class="corta">${esc(placeName(g.label))}</span><small>${g.by?.who === 'agent' ? tr(`tapado por ${agentName(g.by.agent)}`, `hidden under ${agentName(g.by.agent)}`) : tr('ya no está', 'no longer there')}</small></div></div>`).join('')}</section>`).join('')}
      ${p.yours?.length ? `<section class="ca-tuyo"><h3>${tr('Lo has cambiado tú: se queda', 'You changed these: they stay')}</h3>${p.yours.map(y => `<div class="ca-fila">${mark(y.app)}<span class="corta">${esc(y.title)}</span><small>${esc(when(y.at))}</small>${y.copy ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-copia="${esc(y.uri)}" data-dia="${esc(y.copy.day)}">${tr('Cómo estaba', 'How it was')}</button>` : ''}</div>`).join('')}</section>` : ''}
      ${!things.length && !sent.length ? `<div class="h-vacio"><b>${tr('No hay nada que deshacer', 'There is nothing to undo')}</b></div>` : ''}</div>
      <div class="ca-pie"><span class="t3 crece">${clashes ? many(clashes, 'cosa cambió después', 'cosas cambiaron después', 'thing changed since', 'things changed since') : ''}</span><button type="button" class="h-btn" data-a="no">${esc(cancel)}</button>
      <button type="button" class="h-btn h-btn-1" data-a="si" ${back && !busy ? '' : 'disabled'}>${back > 1 ? tr(`Deshacer ${changesN(back)}`, `Undo ${changesN(back)}`) : tr('Deshacer', 'Undo')}</button></div>`;
    $('.ca-rueda', host).scrollTop = top;
  };
  host.onclick = async e => {
    const b = e.target.closest('button'); if (!b || busy) return;
    if (b.dataset.how) {
      const id = b.closest('[data-id]').dataset.id; choices[id] = b.dataset.how; busy = true; paint();
      const next = await getPlan({plan: p.plan, choices}); busy = false; if (next.ok) p = next; else notice(said(next), null, {bad: true}); paint();
      return $(`[data-id="${CSS.escape(id)}"] [aria-pressed=true]`, host)?.focus();
    }
    if (b.dataset.copia) { location.hash = `#mesa?d=${b.dataset.dia}&u=${encodeURIComponent(b.dataset.copia)}`; return onCancel?.(); }
    if (b.dataset.a === 'no') return onCancel?.();
    if (b.dataset.a !== 'si') return;
    busy = true; b.disabled = true; b.textContent = tr('Deshaciendo', 'Undoing');
    const o = await api('/api/changes/undo', {plan: p.plan, op, choices}); busy = false;
    if (o.code === 'changed' && o.plan) { p = o.plan; paint(); return notice(said(o), null, {bad: true}); }
    if (!o.ok) paint(); told(o); if (o.ok) onDone?.(o);
  };
  paint(); return () => $('[data-a=si]:not([disabled])', host)?.focus({preventScroll: true});
}

/** The preview in a dialog, from any screen: `preview({uri, to: '18:00'})`, `preview({ids: [...]})`. */
export async function preview(select, {title = '', sub = '', also = null} = {}) {
  const w = el(`<div class="mz-dlg h ca-dlg" data-hoard-open><div class="h-velo"></div><div class="h-dialogo h-suelto" role="dialog" aria-modal="true" aria-label="${tr('Deshacer', 'Undo')}"><h2 class="corta"></h2><p class="t2 ca-sub"></p><div class="ca-cuerpo"><div class="ca-rueda"><div class="h-esq" style="height:18px;width:70%"></div></div></div></div></div>`);
  const back = document.activeElement, close = () => { w.remove(); back?.focus?.({preventScroll: true}); };
  $('.h-velo', w).onclick = close; w.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } if (e.key === 'Tab') trap(e, w); e.stopPropagation(); });
  document.body.append(w); const box = $('.ca-cuerpo', w), dlg = $('.h-dialogo', w); dlg.tabIndex = -1; dlg.focus();
  const show = async (sel, head, line) => {
    $('h2', w).textContent = head; $('.ca-sub', w).textContent = line; $('.ca-sub', w).hidden = !line;
    const p = await getPlan(sel); if (!w.isConnected) return; if (!p.ok) { close(); return notice(said(p), null, {bad: true}); }
    const swap = also ? `<div class="h-seg ca-alcance" role="group" aria-label="${tr('Cuánto', 'How much')}">${also.map((a, i) => `<button type="button" data-al="${i}" aria-pressed="${a.select === sel}">${esc(a.label)}</button>`).join('')}</div>` : '';
    planView(box, p, {onDone: close, onCancel: close, before: swap})();
    if (also) box.addEventListener('click', e => { const a = e.target.closest('[data-al]'); if (a) { e.stopImmediatePropagation(); show(also[+a.dataset.al].select, head, line); } }, {capture: true, once: false, signal: (show.stop?.abort(), show.stop = new AbortController()).signal});
  };
  await show(select, title || tr('Deshacer', 'Undo'), sub);
}
function trap(e, w) { const l = $$('button:not([disabled]),input,select', w), i = l.indexOf(document.activeElement); if (!l.length) return; if (e.shiftKey && i <= 0) { e.preventDefault(); l.at(-1).focus(); } else if (!e.shiftKey && i === l.length - 1) { e.preventDefault(); l[0].focus(); } }

// -- Ctrl Z -----------------------------------------------------------------------------------------------------------------
export const last = (select = {}) => api('/api/changes/last?' + new URLSearchParams(select));
export const changesOf = async (uri, limit = 20) => { await ready; const r = await api(`/api/changes?uri=${encodeURIComponent(uri)}&limit=${limit}`); return r.ok ? r.changes : []; };
let opening = false;
/** What Ctrl Z does on the front page. `own` is the page's own last action ({at, run}): the newest of the two goes back. */
export async function undoLast({own = null, select = {}} = {}) {
  if (opening || $('.ca-dlg')) return; opening = true;
  try {
    const r = await last(select), c = r.ok ? r.change : null;
    if (own && (!c || own.at >= c.at)) return own.run();
    if (!c) return notice(r.passed?.length ? tr('Lo último no se puede deshacer: ', 'The last thing cannot be undone: ') + reasonOf(r.passed[0]) : tr('No hay nada que deshacer', 'There is nothing to undo'));
    const one = {ids: [c.id]}, name = c.things.map(t => t.title).filter(Boolean).join(', ') || appName(c.app_name);
    const sub = `${agentName(c.agent)}, ${when(c.at)}. ${reasonOf(c)}` + (r.passed.length ? '. ' + tr('Lo que hizo después no vuelve: ', 'What came after does not come back: ') + r.passed.map(reasonOf).join(', ') : '');
    await preview(one, {title: name, sub, also: r.job > 1 && c.session ? [{label: tr('Este cambio', 'This change'), select: one}, {label: tr(`Todo el encargo, ${changesN(r.job)}`, `The whole job, ${changesN(r.job)}`), select: {session: c.session}}] : null});
  } finally { opening = false; }
}
/** Ctrl Mayús Z: the last undo, taken back. */
export async function redoLast() {
  const r = await api('/api/changes/op?limit=5'), o = r.ok && r.ops.find(x => x.redo && !x.redoes);
  if (!o) return notice(tr('No hay nada que rehacer', 'There is nothing to redo')); await act(o.op, 'redo', {redone: true});
}
