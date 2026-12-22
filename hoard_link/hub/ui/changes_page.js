// «Cambios»: what the agents did, gathered by thing, job, agent or stretch of time, and undoing it with a preview.
import {$, $$, api, appName, ask, el, esc, hour, icon, L, mark, menu, notice, phone, tr, when, whenLong} from '/ui/desk_text.js';
import {on} from '/ui/desk_data.js';
import {act, agentName, changesN, getPlan, many, onUndone, place, planView, reasonOf, stepHtml, whyText} from '/ui/changes_api.js';

const S = {by: 'thing', since: 'hoy', app: '', q: '', agent: '', session: '', project: '', uri: '', to: '', groups: [], apps: new Map(), key: null, rows: [], plan: null, totals: null, cut: [], more: false};
try { const v = JSON.parse(localStorage.getItem('hub.changes') || '{}'); if (['thing', 'job', 'agent', 'time'].includes(v.by)) S.by = v.by; } catch (_) { /* first visit */ }
let host = null, seq = 0, seen = '';
const BY = [['thing', 'Cosa', 'Thing'], ['job', 'Encargo', 'Job'], ['agent', 'Agente', 'Agent'], ['time', 'Rato', 'Time']];
const SINCE = [['hoy', 'Hoy', 'Today'], ['ayer', 'Desde ayer', 'Since yesterday'], ['7d', 'Siete días', 'Seven days'], ['30d', 'Treinta días', 'Thirty days'], ['', 'Todo', 'All']];
const filters = () => Object.fromEntries(Object.entries({since: S.since, app: S.app, q: S.q, agent: S.agent, session: S.session, project: S.project, uri: S.uri}).filter(([, v]) => v));

export function show(box) {
  if (host !== box) { host = box; frame(); }
  let at = location.hash; try { at = decodeURIComponent(at); } catch (_) { /* a loose % */ }
  if (at !== seen) { seen = at; fromHash(); }
  if (!S.plan) load();
}
export const context = () => ({active_objects: (current()?.things || []).slice(0, 5).map(t => t.uri), view: {section: 'changes', by: S.by, since: S.since || 'all', chosen: current()?.title || null}});

// -- the address: #hub/changes?since=…&uri=…&to=…&plan=…&op=… -----------------------------------------------------------
function fromHash() {
  const q = new URLSearchParams((/\?(.*)$/.exec(location.hash) || [])[1] || '');
  if (![...q.keys()].length) return;
  for (const k of ['app', 'agent', 'session', 'project', 'uri', 'q']) S[k] = q.get(k) || '';
  S.since = q.has('since') ? q.get('since') : ['uri', 'session', 'project', 'op'].some(k => q.has(k)) ? '' : 'hoy';
  if (q.get('by')) S.by = q.get('by'); else if (S.session) S.by = 'job'; else if (S.agent) S.by = 'agent';
  S.key = S.uri || S.session || S.agent || null; S.plan = null;
  bar();
  if (q.get('plan')) return openPlan({plan: q.get('plan')});
  if (q.get('to')) return openPlan({to: q.get('to'), ...Object.fromEntries(['app', 'project', 'uri', 'agent', 'session'].filter(k => S[k]).map(k => [k, S[k]]))});
  if (q.get('op')) api('/api/changes/op?id=' + encodeURIComponent(q.get('op'))).then(o => { if (o.ok && o.state === 'cut') load(); });
}

// -- frame ------------------------------------------------------------------------------------------------------------------
function frame() {
  host.innerHTML = `<div class="ca h"><div class="ca-barra"></div><div class="ca-corte" hidden></div><div class="ca-dos"><div class="ca-lista" role="listbox" aria-label="${tr('Cambios de los agentes', "Agents' changes")}"></div><div class="ca-ver" aria-live="off"></div></div></div>`;
  bar();
  $('.ca-lista', host).onclick = e => { const b = e.target.closest('[data-k]'); if (b) choose(b.dataset.k, true); if (e.target.closest('[data-todo]')) { S.since = ''; bar(); load(); } };
  $('.ca-lista', host).onkeydown = e => { const l = $$('[data-k]', e.currentTarget), i = l.indexOf(document.activeElement); if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && i >= 0) { e.preventDefault(); const n = l[i + (e.key === 'ArrowDown' ? 1 : -1)]; if (n) { n.focus(); choose(n.dataset.k); } } };
  host.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.target.closest('input,textarea')) { e.preventDefault(); import('/ui/changes_api.js').then(m => e.shiftKey ? m.redoLast() : m.undoLast()); } });
  $('.ca-corte', host).onclick = e => { const b = e.target.closest('[data-op]'); if (b) { b.disabled = true; act(b.dataset.op, b.dataset.que); } };
  $('.ca-ver', host).addEventListener('click', detailClick);
  onUndone(() => load(true));                                  // a preview that is open stays: its own undo closes it
  addEventListener('focus', () => { if (host.offsetParent && !S.plan) load(true); });
  on('changes', () => { clearTimeout(load.t); load.t = setTimeout(() => { if (host.offsetParent && !S.plan) load(true); }, 600); });
}
function bar() {
  const b = $('.ca-barra', host), only = [['uri', S.uri && (S.groups.find(g => g.uri === S.uri)?.title || tr('una cosa', 'one thing'))], ['session', S.session && tr('un encargo', 'one job')], ['agent', S.agent && agentName(S.agent)], ['project', S.project && tr('un proyecto', 'one project')]].filter(x => x[1]);
  b.innerHTML = `<div class="h-seg" role="group" aria-label="${tr('Juntar por', 'Gather by')}">${BY.map(([k, es, en]) => `<button type="button" data-by="${k}" aria-pressed="${S.by === k}">${tr(es, en)}</button>`).join('')}</div>
    <select class="h-sel" data-f="since" aria-label="${tr('Desde cuándo', 'Since when')}">${SINCE.map(([v, es, en]) => `<option value="${v}" ${v === S.since ? 'selected' : ''}>${tr(es, en)}</option>`).join('')}${SINCE.some(x => x[0] === S.since) ? '' : `<option value="${esc(S.since)}" selected>${tr('Desde', 'Since')} ${esc(S.since)}</option>`}</select>
    <select class="h-sel" data-f="app" aria-label="App"><option value="">${tr('Todas las apps', 'All apps')}</option>${[...S.apps].sort((x, y) => x[1].localeCompare(y[1])).map(([id, n]) => `<option value="${esc(id)}" ${id === S.app ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>
    <input class="h-campo" type="search" data-f="q" value="${esc(S.q)}" placeholder="${tr('Buscar en los cambios', 'Search the changes')}">
    ${only.map(([k, t]) => `<button type="button" class="h-btn h-btn-s" data-quita="${k}" aria-label="${tr('Quitar el filtro', 'Remove the filter')}: ${esc(t)}">${esc(t)}${icon('x')}</button>`).join('')}
    <span class="crece"></span><button type="button" class="h-btn" data-hora>${icon('clock')}${tr('Dejar como estaba', 'Put back as it was')}</button>`;
  b.onclick = e => {
    const t = e.target.closest('button'); if (!t) return;
    if (t.dataset.by) { S.by = t.dataset.by; S.key = null; S.plan = null; try { localStorage.setItem('hub.changes', JSON.stringify({by: S.by})); } catch (_) { /* this page only */ } bar(); load(); $(`[data-by=${S.by}]`, b).focus(); }
    else if (t.dataset.quita) { S[t.dataset.quita] = ''; S.key = null; S.plan = null; bar(); load(); } else if (t.dataset.hora !== undefined) toHour(t);
  };
  b.onchange = e => { const f = e.target.dataset.f; if (f && f !== 'q') { S[f] = e.target.value; S.key = null; S.plan = null; load(); } };
  b.oninput = e => { if (e.target.dataset.f !== 'q') return; S.q = e.target.value.trim(); clearTimeout(bar.t); bar.t = setTimeout(() => { S.plan = null; load(); }, 180); };
}

// -- the list ------------------------------------------------------------------------------------------------------------------
const current = () => S.groups.find(g => g.key === S.key) || null;
async function load(quiet = false) {
  const mine = ++seq, lista = $('.ca-lista', host);
  if (!quiet && !S.groups.length) lista.innerHTML = '<div class="h-fila"><span class="h-esq" style="width:60%;height:12px"></span></div>'.repeat(6);
  const r = await api('/api/changes/groups?' + new URLSearchParams({by: S.by, limit: 300, ...filters()}));
  if (mine !== seq) return;
  if (!r.ok) { lista.innerHTML = `<div class="h-vacio"><b>${esc(L(r.error) || tr('No se ha podido leer', 'It could not be read'))}</b></div>`; return; }
  const apps = S.apps.size; Object.assign(S, {groups: r.groups, totals: r.totals, cut: r.cut || []});
  for (const g of r.groups) for (const t of g.apps) if (!S.apps.has(t)) S.apps.set(t, t === g.app ? appName(g.app_name) : t[0].toUpperCase() + t.slice(1));
  if (apps !== S.apps.size && !host.contains(document.activeElement)) bar();
  if (!current()) S.key = phone.matches ? null : S.groups[0]?.key ?? null;
  list(); cutLine(); badge();
  if (!S.plan) { if (current()) await detail(); else none(); }
}
function badge() { const n = $('#changes-badge'); if (n) n.textContent = ''; }
const titleOf = g => S.by === 'agent' ? agentName(g.key) : S.by === 'time' ? `${when(g.first)}${g.last - g.first > 60 ? tr(' a ', ' to ') + hour(g.last) : ''}` : g.title || (S.by === 'job' ? tr('Sin motivo', 'No reason given') : appName(g.app_name));
function subOf(g) {
  const who = g.agents.map(agentName).join(', '), n = g.things.length;
  const what = S.by === 'thing' ? [appName(g.app_name), who] : [S.by === 'agent' ? '' : who, n === 1 ? g.things[0].title : n ? many(n, 'cosa', 'cosas', 'thing', 'things') : appName(g.app_name)];
  return what.filter(Boolean).join(', ');
}
function list() {
  const box = $('.ca-lista', host), top = box.scrollTop, had = box.contains(document.activeElement) && document.activeElement.dataset.k;
  box.innerHTML = S.groups.length ? S.groups.map(g => `<button type="button" class="h-fila" role="option" data-k="${esc(g.key)}" aria-selected="${g.key === S.key}">${mark(g.app)}<span class="n"><span>${esc(titleOf(g))}</span><span>${esc(subOf(g))}</span></span>${g.undone === g.changes ? `<small>${tr('deshecho', 'undone')}</small>` : g.sent ? `<small>${tr(`${g.changes}, ${g.sent} ${g.sent === 1 ? 'enviado' : 'enviados'}`, `${g.changes}, ${g.sent} sent`)}</small>` : `<small>${g.changes}</small>`}<time>${esc(when(g.last))}</time></button>`).join('')
    : `<div class="h-vacio"><b>${S.q ? tr(`Ningún cambio con «${esc(S.q)}»`, `No change with “${esc(S.q)}”`) : S.since === 'hoy' ? tr('Los agentes no han tocado nada hoy', 'Agents have not touched anything today') : tr('Ningún cambio de agentes', 'No changes by agents')}</b>${S.since ? `<button type="button" class="h-btn" data-todo>${tr('Ver todo', 'See all')}</button>` : ''}</div>`;
  box.scrollTop = top; if (had) $(`[data-k="${CSS.escape(had)}"]`, box)?.focus({preventScroll: true});
}
function cutLine() {
  const c = $('.ca-corte', host), o = S.cut[0]; c.hidden = !o; if (!o) return;
  c.innerHTML = `<span class="crece corta">${esc(tr(`Un deshacer se cortó a mitad, ${when(o.at)}: ${o.title || ''}`, `An undo was cut half way, ${when(o.at)}: ${o.title || ''}`))}</span><button type="button" class="h-btn h-btn-s" data-op="${esc(o.op)}" data-que="resume">${tr('Seguir', 'Go on')}</button><button type="button" class="h-btn h-btn-0 h-btn-s" data-op="${esc(o.op)}" data-que="leave">${tr('Dejarlo así', 'Leave it')}</button>`;
}
function choose(key, tapped = false) {
  if (S.key === key && !S.plan && !phone.matches) return;
  S.key = key; S.plan = null; $$('.ca-lista [data-k]', host).forEach(b => b.setAttribute('aria-selected', b.dataset.k === key));
  if (tapped && phone.matches) $('.ca', host).dataset.ve = 'detalle';
  detail();
}
function none() { $('.ca-ver', host).innerHTML = ''; if (phone.matches) delete $('.ca', host).dataset.ve; }

// -- what is chosen -----------------------------------------------------------------------------------------------------------------
const back = () => `<button type="button" class="h-btn h-btn-0 h-btn-i ca-vuelve" data-v="lista" aria-label="${tr('Volver', 'Back')}">${icon('left')}</button>`;
async function detail() {
  const g = current(), mine = ++detail.n; if (!g) return none();
  const sel = g.select, r = await api('/api/changes?' + new URLSearchParams({limit: 200, ...(sel.ids ? {ids: sel.ids.join(',')} : sel), ...(S.q ? {q: S.q} : {})}));
  if (mine !== detail.n || S.plan) return; S.rows = r.ok ? r.changes : [];
  const v = $('.ca-ver', host), top = $('.ca-rueda', v)?.dataset.k === g.key ? $('.ca-rueda', v).scrollTop : 0;
  const can = g.undoable, title = titleOf(g);
  v.innerHTML = `<div class="ca-cab">${back()}<div class="crece"><h2 class="corta">${esc(title)}</h2><div class="t3 corta">${esc([subOf(g), changesN(g.changes), S.by === 'time' ? '' : tr('desde ', 'since ') + when(g.first)].filter(Boolean).join(', '))}</div></div>
    ${g.uri ? `<button type="button" class="h-btn h-btn-0" data-v="abre">${tr('Abrir', 'Open')}</button>` : ''}<button type="button" class="h-btn ${can ? 'h-btn-1' : ''}" data-v="todo" ${can ? '' : 'disabled'}>${can > 1 ? tr(`Deshacer los ${can}`, `Undo all ${can}`) : tr('Deshacer', 'Undo')}</button></div>
    <div class="ca-rueda" data-k="${esc(g.key)}">${S.rows.map(change).join('')}${r.more ? `<p class="t3">${tr(`Y ${r.total - S.rows.length} anteriores`, `And ${r.total - S.rows.length} before these`)}</p>` : ''}</div>`;
  $('.ca-rueda', v).scrollTop = top; if (g.uri) compare(g, () => mine === detail.n && !S.plan);
}
detail.n = 0;
/** A thing the Hub had seen before these changes is compared with how it is now. */
async function compare(g, here) {
  const G = window.hoardGestures; if (!G?.compare) return;
  const r = await api('/api/things/versions?uri=' + encodeURIComponent(g.uri)), old = (r.versions || []).find(x => !x.now && Date.parse(x.since) / 1000 < g.first - 2); if (!old || !here()) return;
  const b = el(`<button type="button" class="h-btn h-btn-0" data-v="compara">${tr('Comparar', 'Compare')}</button>`); $('[data-v=todo]', host)?.before(b);
  b.onclick = e => { e.stopPropagation(); G.compare(`${g.uri}?revision=${encodeURIComponent(old.revision)}`, g.uri, {title: g.title, labels: [when(Date.parse(old.since) / 1000), tr('Ahora', 'Now')], from: b}); };
}
function change(c) {
  const several = S.by !== 'thing' && c.things.length ? c.things.map(t => t.title).filter(Boolean).join(', ') : '', gone = c.state === 'undone', undo = c.what === 'undo';
  const head = undo ? tr('Se deshizo', 'Undone') + (c.agent ? ' ' + tr('por', 'by') + ' ' + agentName(c.agent) : '') : `${esc(reasonOf(c))}`;
  const steps = c.steps.map(s => stepHtml(s, c.count > 1 && !s.undone && c.undo !== 'no' && !undo ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-solo="${esc(c.id)}#${s.n}">${tr('Solo esto', 'Only this')}</button>` : '')).join('');
  const note = undo ? '' : c.undo !== 'yes' && !gone ? whyText(c.why) : c.took_s ? tr(`Tardó ${c.took_s} s: puede llevar algo tuyo de ese rato`, `It took ${c.took_s} s: it may hold something you did meanwhile`) : '';
  return `<article class="ca-cambio ${gone ? 'ido' : ''}"><header><time title="${esc(whenLong(c.at))}">${esc(when(c.at))}</time><b class="corta">${undo ? esc(head) : head}</b><span class="t3 corta">${esc([S.by === 'agent' || undo ? '' : agentName(c.agent), c.what === 'kept' ? tr('lo conservaste tú', 'you kept it') : '', several].filter(Boolean).join(', '))}</span><span class="crece"></span>
    ${gone ? `<span class="t3">${undo ? tr('Rehecho', 'Redone') : tr('Deshecho', 'Undone')}</span>` : c.undo === 'no' ? '' : `<button type="button" class="h-btn h-btn-s" data-uno="${esc(c.id)}">${undo ? tr('Rehacer', 'Redo') : c.state === 'partly' ? tr('Deshacer el resto', 'Undo the rest') : tr('Deshacer', 'Undo')}</button>`}</header>
    ${note ? `<div class="ca-aviso">${esc(note)}</div>` : ''}${steps}${c.count > c.steps.length ? `<div class="ca-aviso"><button type="button" class="h-btn h-btn-0 h-btn-s" data-entero="${esc(c.id)}">${tr(`Ver los ${c.count}`, `See all ${c.count}`)}</button></div>` : c.steps.some(s => [s.before, s.after].some(t => String(t ?? '').endsWith('…') && String(t).length >= 400)) ? `<div class="ca-aviso"><button type="button" class="h-btn h-btn-0 h-btn-s" data-entero="${esc(c.id)}">${tr('Ver entero', 'See it whole')}</button></div>` : ''}</article>`;
}
async function detailClick(e) {
  const b = e.target.closest('button'); if (!b || b.closest('.ca-pie,.ca-choque')) return;
  const g = current();
  if (b.dataset.v === 'lista') { delete $('.ca', host).dataset.ve; S.plan = null; $(`[data-k="${CSS.escape(S.key || '')}"]`, host)?.focus(); }
  else if (b.dataset.v === 'todo') openPlan({...(g.select.ids ? {ids: g.select.ids} : g.select), ...(S.q ? {q: S.q} : {})}, titleOf(g));
  else if (b.dataset.v === 'abre') window.HubOpenUri ? window.HubOpenUri.open(g.uri, undefined, {title: g.title}) : import('/ui/desk.js').then(m => m.open(g.uri));
  else if (b.dataset.uno) openPlan({ids: [b.dataset.uno]}, S.rows.find(r => r.id === b.dataset.uno)?.things[0]?.title);
  else if (b.dataset.solo) openPlan({ids: [b.dataset.solo]}, S.rows.find(r => r.id === b.dataset.solo.split('#')[0])?.things[0]?.title);
  else if (b.dataset.entero) { const r = await api('/api/changes/one?id=' + encodeURIComponent(b.dataset.entero)); if (r.ok) { S.rows = S.rows.map(x => x.id === r.change.id ? r.change : x); const n = el(change({...r.change, steps: r.change.steps})); b.closest('.ca-cambio').replaceWith(n); $('[data-entero]', n)?.closest('.ca-aviso').remove(); } }
}

// -- the preview, in the place of the detail --------------------------------------------------------------------------------------------
async function openPlan(select, title = '') {
  S.plan = select; const v = $('.ca-ver', host); if (phone.matches) $('.ca', host).dataset.ve = 'detalle';
  v.innerHTML = `<div class="ca-cab">${back()}<h2>${tr('Vista previa', 'Preview')}</h2></div><div class="ca-rueda"><div class="h-esq" style="height:14px;width:50%"></div></div>`;
  const p = await getPlan(select); if (S.plan !== select) return;
  if (!p.ok) { S.plan = null; notice(L(p.error) || tr('No se ha podido', 'It could not be done'), null, {bad: true}); return current() ? detail() : load(); }
  const head = p.to ? tr(`Como estaba, ${whenLong(p.to).toLowerCase()}`, `As it was, ${whenLong(p.to)}`) : tr('Vista previa', 'Preview');
  v.innerHTML = `<div class="ca-cab">${back()}<div class="crece"><h2 class="corta">${esc(head)}</h2>${title ? `<div class="t3 corta">${esc(title)}</div>` : ''}</div></div><div class="ca-plan" style="display:contents"></div>`;
  planView($('.ca-plan', v), p, {onCancel: () => { S.plan = null; clean(); current() ? detail() : load(); }, onDone: () => { S.plan = null; clean(); }})();
  if (!S.groups.length) load(true);
}
/** The address stops asking for a preview that is over, so that reloading does not open it again. */
function clean() { if (/[?&](plan|to)=/.test(location.hash)) { const q = new URLSearchParams(location.hash.split('?')[1]); q.delete('plan'); q.delete('to'); const at = '#hub/changes' + ([...q.keys()].length ? '?' + q : ''); seen = decodeURIComponent(at.replace(/\+/g, ' ')); history.replaceState(null, '', at); } }

async function toHour(at) {
  const desk = await api('/api/desk'), projects = (desk.ok ? desk.projects || [] : []).filter(p => !p.archived), now = new Date();
  const iso = d => { const z = n => String(n).padStart(2, '0'); return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`; };
  const g = current(), first = S.app || (g?.apps.length === 1 ? g.apps[0] : ''), early = new Date(now.getTime() - 36e5);
  const w = el(`<div class="mz-dlg h"><div class="h-velo"></div><form class="h-dialogo h-suelto" role="dialog" aria-modal="true" aria-label="${tr('Dejar como estaba', 'Put back as it was')}"><h2>${tr('Dejar como estaba', 'Put back as it was')}</h2>
    <label class="h-dato"><span>${tr('Qué', 'What')}</span><select class="h-sel" name="what" required>${g?.uri ? `<option value="uri:${esc(g.uri)}">${esc(g.title)}</option>` : ''}${projects.length ? `<optgroup label="${tr('Proyectos', 'Projects')}">${projects.map(p => `<option value="project:p:${esc(p.id)}" ${S.project === 'p:' + p.id ? 'selected' : ''}>${esc(p.title)}</option>`).join('')}</optgroup>` : ''}<optgroup label="Apps">${[...S.apps].map(([id, n]) => `<option value="app:${esc(id)}" ${id === first && !g?.uri ? 'selected' : ''}>${esc(n)}</option>`).join('')}</optgroup></select></label>
    <label class="h-dato"><span>${tr('A las', 'At')}</span><input class="h-campo" type="datetime-local" name="to" required max="${iso(now)}" value="${iso(early)}"></label>
    <div class="h-pie"><button type="button" class="h-btn">${tr('Cancelar', 'Cancel')}</button><button class="h-btn h-btn-1">${tr('Ver qué cambia', 'See what changes')}</button></div></form></div>`);
  document.body.append(w); const end = () => { w.remove(); at.focus?.(); };
  $('.h-velo', w).onclick = $('.h-pie button', w).onclick = end; w.addEventListener('keydown', e => { if (e.key === 'Escape') end(); e.stopPropagation(); });
  $('form', w).onsubmit = e => { e.preventDefault(); const f = new FormData(e.target), what = String(f.get('what')), i = what.indexOf(':'), name = e.target.what.selectedOptions[0].textContent; end(); openPlan({[what.slice(0, i)]: what.slice(i + 1), to: new Date(String(f.get('to'))).getTime() / 1000}, name); };
  $('input', w).focus();
}
