// The inspector: what a thing is, where it came from, what it can become, and its earlier versions.
import {$, $$, api, appName, dayName, el, esc, icon, L, mark, menu, notice, phone, plural, takes, tr, when, whenLong, steps, write} from '/ui/desk_text.js';
import {chosen, convert, D, facts, editProject, goTo, loadJobs, loadQueue, loadThings, newProject, place, running, say, thing, tonight, V} from '/ui/desk_data.js';
import {ask} from '/ui/desk_text.js';
import {gestures} from '/ui/desk.js';
import {working as lit} from '/api/family/motion.js';

let box = null, act = null, shownFor = '';
const S = {route: null, routes: null, when: 'now', other: false, one: null, versions: null, kept: null, agents: null, can: null, agenda: null, touched: null, more: false};
const cache = new Map(); // uri|revision → routes
export function mount(host, actions) { box = host; act = actions; host.addEventListener('click', click); host.addEventListener('change', changed); host.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing && e.target.matches?.('input[data-ask]')) { e.preventDefault(); host.querySelector('.h-btn-1')?.click(); } }); loadAgenda(); touched(); }
export const actions = () => act;

export function draw(force = false) {
  if (!box) return;
  const sel = chosen(), key = [...V.sel].join('|') + '|' + (D.day || '');
  if (key !== shownFor || force) { shownFor = key; Object.assign(S, {route: null, routes: null, other: false, one: null, versions: null, kept: null, agents: null, can: null, more: false}); box.classList.remove('abre'); if (sel.length === 1) details(sel[0]); }
  if (sel.length === 1) D.day ? past(sel[0]) : single(sel[0]); else if (sel.length) several(sel); else idle();
  box.classList.toggle('sube', sel.length > 0);
}
const set = html => { const r = $('.rueda', box), top = r.scrollTop, f = document.activeElement; if (r.contains(f) && /TEXTAREA|INPUT/.test(f.tagName)) return false; if (write(r, html)) r.scrollTop = top; return true; };
const row = (k, v) => v ? `<div class="d"><span>${esc(k)}</span><span>${v}</span></div>` : '';
const uri = (u, title) => `<button type="button" class="uri" data-uri-go="${esc(u)}">${esc(title)}</button>`;

async function details(t) {
  const k = t.uri;
  if (!D.day) {
    api('/api/things/one?uri=' + encodeURIComponent(k)).then(r => { if (V.sel.has(k) && V.sel.size === 1 && r.ok) { S.one = r.thing || r; draw(); } });
    const ck = k + '|' + t.revision, had = cache.get(ck); if (had) S.routes = had;
    else api('/api/materials/routes?uri=' + encodeURIComponent(k) + '&lang=' + tr('es', 'en')).then(r => { if (r.ok) { const l = best(r.routes || []).map((x, i) => [rank(t.type, x) * 100 + i, x]).sort((a, b) => a[0] - b[0]).map(x => x[1]); cache.set(ck, l); if (V.sel.has(k) && V.sel.size === 1) { S.routes = l; draw(); } } else if (V.sel.has(k)) { S.routes = []; draw(); } });
  }
  if (!D.day) agents(k);
  api('/api/desk/versions?uri=' + encodeURIComponent(k)).then(r => { if (V.sel.has(k) && r.ok) { S.versions = r.versions || []; S.can = {title: r.can_title, propose: r.can_propose}; draw(); } });
  api('/api/things/versions?uri=' + encodeURIComponent(k)).then(r => { if (V.sel.has(k) && r.ok) { S.kept = new Set((r.versions || []).filter(v => !v.now).map(v => v.revision)); if (S.kept.size) draw(); } });
}
// What people usually make of each kind of thing comes first; everything else stays reachable below.
const LIKELY = {image: 'image document text deck video page recipe expense', video: 'audio text image document deck', audio: 'text document deck task', text: 'deck audio document page image video task deadline text', document: 'deck audio image text page task deadline table', page: 'audio document deck text quote task image recipe',
  deck: 'document image video audio text', quote: 'deck document text task deadline page', table: 'table deck document image', contact: 'table document task deadline image', expense: 'expense table document', product: 'item table expense document', item: 'document deadline expense table', recipe: 'table document deck image',
  deadline: 'deadline task document', task: 'deadline task document', mesh: 'image mesh document', place: 'image document deck'};
const rank = (from, r) => { const l = (LIKELY[from] || 'document deck text image audio table').split(' '), i = l.indexOf(r.to.split('/')[0]); return (i < 0 ? 20 : i) + (r.steps.length - 1) * 4; };
// One line per destination, the best route first; the others stay a click away.
const best = l => { const by = new Map(); for (const r of l) { const k = r.to + '|' + L(r.to_label); if (by.has(k)) by.get(k).rest.push(r); else by.set(k, {...r, rest: []}); } return [...by.values()]; };

function head(t, small) {
  const can = !D.day && S.can?.title;
  return `<div class="cuerpo">${can ? `<input class="nom" data-f="title" value="${esc(t.title)}" aria-label="${tr('Título', 'Title')}" maxlength="200">` : `<h2 class="nom">${esc(t.title)}</h2>`}${small}</div>`;
}
const kindOf = t => { const f = t.past ? t.summary : facts(t); return esc([L(t.type_label), f].filter(Boolean).join(', ')); };
function projects(t) {
  const pid = t.length ? (t.every(x => x.pid === t[0].pid) ? t[0].pid : '') : t.pid;
  return `<select class="h-sel" data-f="project" aria-label="${tr('Proyecto', 'Project')}">${pid === '' ? `<option value="" selected disabled>${tr('Varios', 'Several')}</option>` : ''}<option value="none" ${pid === null ? 'selected' : ''}>${tr('Ninguno', 'None')}</option>${D.projects.map(p => `<option value="${esc(p.id)}" ${p.id === pid ? 'selected' : ''}>${esc(p.title)}</option>`).join('')}<option value="new">${tr('Nuevo…', 'New…')}</option></select>`;
}
function single(t) {
  const o = S.one || t, from = o.made_from, made = o.made || [], st = D.stale.get(t.uri), prop = D.proposals.find(p => p.uri === t.uri && p.counts?.pending), job = running().find(j => j.from?.uri === t.uri), st2 = D.apps.get(t.app);
  let h = head(t, row(tr('Qué es', 'What it is'), `<span class="corta">${kindOf(t)}</span>`) + row('App', `${mark(t.app)}<span class="corta">${esc(appName(t.app_name))}</span>${st2 && !st2.running ? `<span class="t3">${tr('parada', 'stopped')}</span>` : ''}`)
    + row(tr('Cambiada', 'Changed'), esc(whenLong(t.at / 1000))) + (from ? row(tr('Viene de', 'Made from'), from.uri ? uri(from.uri, from.title || from.uri) : esc(from.title || '')) : '')
    + (made.length ? row(tr('Ha dado', 'Led to'), made.length === 1 ? uri(made[0].uri, `${L(made[0].type_label) || ''}${made[0].title && made[0].title !== t.title ? ': ' + made[0].title : ''}`) : `<button type="button" class="uri" data-a="made">${made.length} ${tr('cosas', 'things')}</button>`) : '')
    + row(tr('Proyecto', 'Project'), projects(t)));
  if (st) h += `<div class="sec"><h3>${tr('Se ha quedado atrás', 'Out of date')}</h3><p>${tr('Sale de', 'It comes from')} ${st.source?.uri ? uri(st.source.uri, st.source.title || '') : esc(st.source?.title || '')}, ${tr('que ha cambiado después.', 'which has changed since.')}${st.edited ? ' ' + tr('La has tocado a mano: al rehacerla saldrá otra y esta se queda.', 'You edited it by hand: redoing makes a new one and keeps this.') : ''}</p><div class="linea"><button class="h-btn h-btn-s" data-a="redo" type="button" ${st.can_redo === false ? 'disabled' : ''}>${tr('Rehacer', 'Redo')}</button></div></div>`;
  if (prop) h += `<div class="sec"><h3>${tr('Cambios por decidir', 'Changes to decide')} <small>${prop.counts.pending}</small></h3><p>${esc(prop.summary || prop.request || '')}</p><div class="linea"><button class="h-btn h-btn-s" data-a="review" type="button">${tr('Revisar', 'Review')}</button></div></div>`;
  h += `<div class="sec vt-ido"><hoard-place uri="${esc(t.uri)}"></hoard-place></div>`;
  h += job ? working(job) : into(t);
  if (S.agents?.l.length) h += didHere();
  if (S.versions?.length > 1) h += versions(t);
  if (set(h) !== false) bar(t.title, `${L(t.type_label)}, ${appName(t.app_name)}`);
}
function into(t) {
  const l = S.routes; if (!l) return `<div class="sec"><h3>${tr('Convertir en', 'Turn into')}</h3><div class="dest">${'<div class="h-fila"><span class="h-esq" style="width:55%"></span></div>'.repeat(3)}</div></div>`;
  const top = S.more ? l : l.slice(0, 8), r = S.route && l.flatMap(x => [x, ...x.rest]).find(x => x.id === S.route);
  let h = `<div class="sec"><h3>${tr('Convertir en', 'Turn into')}</h3>`;
  if (!l.length) h += `<p>${tr('Ninguna app sabe seguir desde aquí todavía.', 'No app can take it from here yet.')}</p>`;
  h += `<div class="dest" role="listbox" aria-label="${tr('Convertir en', 'Turn into')}">${top.map(x => `<button type="button" class="h-fila" role="option" data-to="${esc(x.id)}" aria-selected="${r && (r.id === x.id || x.rest.includes(r))}">${icon(x.to.split('/')[0])}<span class="n">${esc(L(x.to_label))}</span><small class="h-crece">${esc(x.steps.map(s => appName(s.app_name || s.app)).join(', '))}</small><small class="t">${esc(takes(x.time))}</small></button>`).join('')}`;
  if (l.length > 8 && !S.more) h += `<button type="button" class="h-fila" data-a="more">${icon('down')}<span class="n">${l.length - 8} ${tr('más', 'more')}</span></button>`;
  h += `<button type="button" class="h-fila" data-a="other" aria-selected="${S.other}">${icon('pencil')}<span class="n" style="width:auto">${tr('Pedir otra cosa', 'Ask for something else')}</span></button></div>`;
  if (S.other) h += `<div class="pide"><textarea class="h-campo" data-f="order" placeholder="${tr('Qué hay que hacer con esto', 'What to do with this')}"></textarea></div>${foot(tr('Encargar', 'Order'))}`;
  else if (r) h += chain(t, r) + (r.asks?.length ? `<div class="pide">${r.asks.map(a => `<label>${esc(L(a.label))}${a.required ? '' : ' ' + tr('(opcional)', '(optional)')}<input class="h-campo" data-ask="${esc(a.arg)}" ${a.required ? 'required' : ''}></label>`).join('')}</div>` : '') + foot(r.outside ? tr('Enviar', 'Send') : tr('Encargar', 'Order'), r);
  return h + '</div>';
}
const foot = (label, r) => `<div class="orden"><div class="h-seg" role="group"><button type="button" data-when="now" aria-pressed="${S.when === 'now'}">${tr('Ahora', 'Now')}</button><button type="button" data-when="tonight" aria-pressed="${S.when === 'tonight'}">${tr('Esta noche', 'Tonight')}</button></div><button type="button" class="h-btn h-btn-1" data-a="go">${esc(label)}</button></div>`;
function chain(t, r) {
  return `<div class="ruta"><div class="paso">${icon(t.type)}<span class="corta">${esc(t.title)}</span></div>${r.steps.map(s => `<div class="paso et">${mark(s.app)}<b>${esc(appName(s.app_name || s.app))}</b><span class="t3">${esc(takes(s.time))}</span><span class="q" title="${esc(L(s.does))}">${esc(L(s.does))}</span></div>`).join('')}<div class="paso">${icon(r.to.split('/')[0])}<span class="crece">${esc(L(r.to_label))}</span>${r.rest?.length ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="ways">${tr('Otra ruta', 'Another way')}</button>` : ''}</div></div>${r.starts?.length ? `<p style="padding-top:7px">${tr('Arranca', 'Starts')} ${esc(r.starts.map(a => appName(D.apps.get(a)?.name || a[0].toUpperCase() + a.slice(1))).join(', '))}.</p>` : ''}`;
}
function working(j) {
  const src = D.by.get(j.from?.uri), to = (j.to || 'data').split('/')[0];
  return `<div class="sec"><h3>${tr('En marcha', 'Under way')} <small>${(j.done || 0)}/${j.total || j.steps?.length || 1}</small></h3><div class="ruta"><div class="paso on">${icon(src?.type || 'data')}<span class="corta">${esc(src?.title || j.title || '')}</span></div>${(j.steps || []).map(s => `<div class="paso et ${s.state === 'done' || s.state === 'running' ? 'on' : ''}">${mark(s.app)}<b>${esc(appName(s.app_name || D.apps.get(s.app)?.name || s.app))}</b><span class="t3">${s.state === 'done' ? tr('hecho', 'done') : s.state === 'running' ? tr('ahora', 'now') : ''}</span><span class="q">${esc(L(s.does))}</span>${s.state === 'running' ? steps(0, 1, s.progress) : ''}</div>`).join('')}<div class="paso">${icon(to)}<span>${esc(plural(to, D.labels.get(to)))}</span></div></div></div>`;
}
// What the agents did to this thing, and taking the last of it back (changes_api.js).
const agents = k => import('/ui/changes_api.js').then(async m => { const l = (await m.changesOf(k, 4)).filter(c => c.what !== 'undo'); if (V.sel.has(k) && V.sel.size === 1) { S.agents = {m, l}; draw(); } }).catch(() => {});
export const again = () => { touched(); if (V.sel.size === 1 && !D.day) agents([...V.sel][0]); };
const touched = () => import('/ui/changes_api.js').then(async m => { const r = await api('/api/changes/groups?by=thing&since=hoy&limit=20'); if (r.ok) { S.touched = {m, l: r.groups.filter(g => g.uri || g.title || !(g.reasons || []).every(x => m.onItsOwn({reason: x}))).slice(0, 4), n: r.totals.things}; if (!V.sel.size) draw(); } }).catch(() => {});
function didHere() {
  const {m, l} = S.agents, on = l.find(c => c.state !== 'undone' && c.undo !== 'no');
  return `<div class="sec"><h3>${tr('Agentes', 'Agents')}</h3><div class="vers">${l.slice(0, 3).map(c => `<button type="button" class="h-fila" data-a="agents" title="${esc(m.reasonOf(c))}"><time>${esc(when(c.at))}</time><span class="h-crece">${esc(m.reasonOf(c))}</span><small>${c.state === 'undone' ? tr('deshecho', 'undone') : esc(m.agentName(c.agent))}</small></button>`).join('')}</div>${on ? `<div class="linea"><button type="button" class="h-btn h-btn-s" data-des="${esc(on.id)}">${tr('Deshacer lo último', 'Undo the last one')}</button></div>` : ''}</div>`;
}
// What the Hub kept of an earlier version can be put against the one of now.
const wasOn = () => (S.versions || []).find(v => v.day <= D.day && !v.current && S.kept?.has(v.revision));
const against = v => gestures()?.compare?.(`${chosen()[0].uri}?revision=${encodeURIComponent(v.revision)}`, chosen()[0].uri, {title: chosen()[0].title, labels: [whenLong(v.ts), tr('Ahora', 'Now')]});
function versions(t) {
  const l = S.versions.slice(0, 6), can = v => !v.current && S.kept?.has(v.revision);
  return `<div class="sec"><h3>${tr('Cómo estaba', 'How it was')}</h3><div class="vers">${l.map((v, i) => `<div class="mz-ver"><button type="button" class="h-fila" data-day="${esc(v.day)}"><time>${esc(when(v.ts))}</time><span class="h-crece">${esc(v.title !== t.title ? v.title : v.summary || v.title)}</span>${v.copy ? '' : `<small>${tr('sin copia', 'no copy')}</small>`}</button>${can(v) ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-cmp="${i}" title="${tr('Comparar con la de ahora', 'Compare with the one of now')}">${tr('Comparar', 'Compare')}</button>` : ''}</div>`).join('')}</div></div>`;
}
function past(t) {
  const now = D.by.get(t.uri), st = t.now === 'same' ? tr('Sigue igual', 'Unchanged') : t.now === 'gone' || !now ? tr('Ya no está', 'No longer there') : tr('Ha cambiado después', 'Changed since');
  let h = head(t, row(tr('Qué es', 'What it is'), `<span class="corta">${kindOf(t)}</span>`) + row('App', `${mark(t.app)}${esc(appName(t.app_name))}`) + row(tr('De', 'From'), esc(whenLong(t.at / 1000))) + row(tr('Hoy', 'Today'), esc(now && now.summary !== t.summary ? now.summary : st)));
  h += `<div class="sec"><h3>${tr('Recuperar', 'Bring back')}</h3>`;
  if (t.now === 'same') h += `<p>${tr('Es la misma que tienes ahora.', 'It is the one you have now.')}</p>`;
  else if (S.back) h += `<p>${esc(S.back)}</p><div class="linea" style="padding:0 12px"><div class="crece">${steps(0, 1)}</div></div>`;
  else if (t.copy) h += `<p>${tr('Copia de su app', 'Backup of its app')}: ${esc(whenLong(t.copy.ts).replace(/^./, c => c.toLowerCase()))}. ${tr('Lo que tienes ahora no se toca.', 'What you have now is not touched.')}</p><div class="linea"><button type="button" class="h-btn h-btn-1" data-a="copy">${tr('Sacar una copia', 'Take a copy')}</button>${now && S.can?.propose ? `<button type="button" class="h-btn" data-a="propose">${tr('Proponer volver a esto', 'Propose going back')}</button>` : ''}</div>`;
  else h += `<p>${wasOn() ? tr('Se ve como estaba, pero no se puede recuperar: no hay copia de su app.', 'It is shown as it was, but it cannot be brought back: there is no backup of its app.') : tr('De ese día quedan el título y los datos, no el contenido: no hay copia de su app.', 'Only the title and details of that day remain, not the content: there is no backup of its app.')}</p>`;
  if (now && t.now !== 'same' && wasOn()) h += `<div class="linea"><button type="button" class="h-btn" data-a="since">${tr('Ver qué ha cambiado', 'See what changed')}</button></div>`;
  h += '</div>'; if (S.versions?.length > 1) h += versions(t);
  if (set(h) !== false) bar(t.title, st);
}
function several(l) {
  const types = [...new Set(l.map(t => t.type))];
  set(`<div class="cuerpo"><h2 class="nom">${l.length} ${tr('cosas', 'things')}</h2>${row(tr('Qué son', 'What they are'), esc(types.slice(0, 4).map(t => plural(t, D.labels.get(t))).join(', ') + (types.length > 4 ? '…' : '')))}${row(tr('Proyecto', 'Project'), projects(l))}</div>
  ${D.day ? '' : `<div class="sec"><h3>${tr('Con todas', 'With all of them')}</h3><div class="dest"><button type="button" class="h-fila" data-a="gather">${icon('folder')}<span class="h-crece">${tr('Juntar en un proyecto nuevo', 'Gather in a new project')}</span></button>${l.length === 2 ? `<button type="button" class="h-fila" data-a="compare">${icon('compare')}<span class="h-crece">${tr('Comparar', 'Compare')}</span></button>` : ''}<button type="button" class="h-fila" data-a="tray">${icon('tray')}<span class="h-crece">${tr('Llevar a la bandeja', 'Put in the tray')}</span></button><button type="button" class="h-fila" data-a="hide">${icon('hide')}<span class="h-crece">${tr('Quitar de la mesa', 'Take off the desk')}</span></button><button type="button" class="h-fila" data-a="other" aria-selected="${S.other}">${icon('pencil')}<span class="h-crece">${tr('Pedir algo con ellas', 'Ask for something with them')}</span></button></div>${S.other ? `<div class="pide"><textarea class="h-campo" data-f="order" placeholder="${tr('Qué hay que hacer con todas', 'What to do with them')}"></textarea></div>${foot(tr('Encargar', 'Order'))}` : ''}</div>`}
  <div class="sec"><h3>${tr('Elegidas', 'Chosen')}</h3><div class="dest">${l.slice(0, 40).map(t => `<button type="button" class="h-fila" data-uri-go="${esc(t.uri)}">${icon(t.type)}<span class="h-crece">${esc(t.title)}</span><small>${esc(appName(t.app_name))}</small></button>`).join('')}</div></div>`);
  bar(`${l.length} ${tr('cosas', 'things')}`, types.length === 1 ? plural(types[0], D.labels.get(types[0])) : '');
}
// What has a date: overdue apart from today's, each settled right here in the app that keeps it.
const HOLDS = {followup: 'person', maintenance: 'task'};
const thingOf = x => { const [app, kind, id] = String(x.id || '').split(':'), u = `hoard://${app}/${HOLDS[kind] || kind}/${id}`; return D.by.has(u) ? u : null; };
function dated() {
  const a = S.agenda || {}, late = a.overdue || [], now = a.today || [], known = new Set(), next = [...(a.tomorrow || []), ...(a.week || [])].filter(x => { const k = x.title + '|' + x.start; if (x.kind === 'birthday' && known.has(k)) return false; known.add(k); return true; });      // somebody kept twice has one birthday
  const line = (x, cls) => `<div class="mz-plazo ${cls}" data-id="${esc(x.id)}">${x.kind === 'birthday' ? '<i></i>' : `<button type="button" class="hecho" data-due="done" aria-label="${tr('Hecho', 'Done')}: ${esc(x.title)}" title="${tr('Hecho', 'Done')}"></button>`}<button type="button" class="que" data-due="see" title="${esc([x.detail, x.app_name].filter(Boolean).join(' · '))}">${esc(x.title)}</button><time>${esc(cls === 'hoy' ? (x.all_day ? '' : String(x.start).slice(11, 16)) : when(x.start))}</time>${x.kind === 'birthday' || cls === 'luego' ? '' : `<button type="button" class="manana" data-due="tomorrow">${tr('Mañana', 'Tomorrow')}</button>`}</div>`;
  const sec = (title, l, cls, max) => { if (!l.length) return ''; const top = S.allDue === cls ? l : l.slice(0, max); return `<div class="sec plz ${cls}"><h3>${title} <small>${l.length}</small></h3>${top.map(x => line(x, cls)).join('')}${l.length > top.length ? `<button type="button" class="mz-mas" data-due="all" data-cls="${cls}">${tr(`Ver ${l.length - top.length} más`, `See ${l.length - top.length} more`)}</button>` : ''}</div>`; };
  return sec(tr('Hoy', 'Today'), now, 'hoy', 6) + sec(tr('Vencido', 'Overdue'), late, 'tarde', 5) + sec(tr('Próximos días', 'Coming days'), next, 'luego', 4);
}
async function settle(b) {
  const how = b.dataset.due; if (how === 'all') { S.allDue = b.dataset.cls; return draw(); }
  const n = b.closest('.mz-plazo'), all = Object.values(S.agenda || {}).filter(Array.isArray).flat(), x = all.find(y => y.id === n.dataset.id); if (!x) return;
  if (how === 'see') { const u = thingOf(x); if (u) return act.go(u); if (x.url) window.open(x.url, '_blank', 'noopener'); return; }
  n.classList.add('fuera'); const r = await api('/api/desk/due', {id: x.id, action: how, start: x.start});
  if (!r.ok) { n.classList.remove('fuera'); return notice(L(r.error) || tr('No se ha podido', 'It could not be done'), null, {bad: true}); }
  setTimeout(loadAgenda, 180);
  notice(how === 'done' ? tr('Hecho: ', 'Done: ') + x.title : tr('Para mañana: ', 'For tomorrow: ') + x.title, r.can_undo ? {label: tr('Deshacer', 'Undo'), run: async () => { await api('/api/desk/due', {id: x.id, action: 'undo', of: how, start: x.start, token: r.token}); loadAgenda(); }} : null);
}
// Nothing chosen: what is under way, what is left for tonight, what is due.
async function loadAgenda() { const r = await api('/api/today'); if (r.ok) { S.agenda = r.agenda || null; if (!V.sel.size) draw(); } }
// Where the person was: what is pinned and what was opened last, each at its place. Search has the whole list.
const back = {l: [], at: 0};
async function places() {
  if (Date.now() - back.at < 60000) return; back.at = Date.now();
  const r = await api('/api/today/home?block=resume'), b = r.blocks?.resume; if (!r.ok || !b) return;
  const key = x => x.uri + '#' + (x.locator || ''), pins = b.pins || [], held = new Set(pins.map(key));
  back.l = [...pins, ...(b.items || []).filter(x => !held.has(key(x)))].slice(0, 6); if (!V.sel.size) draw();
}
const said = x => x.locator ? window.HubWords?.where?.(x.locator) || x.locator.replace(/^page:/, tr('página ', 'page ')) : x.ts ? when(x.ts) : tr('fijado', 'pinned');
function idle() {
  places();
  const run = running(), bad = D.jobs.filter(j => j.by !== 'orders' && ['failed', 'needs_input', 'needs_confirm'].includes(j.state)).slice(0, 3), q = D.queue || [];
  let h = '';
  if (run.length || bad.length) h += `<div class="sec"><h3>${tr('En marcha', 'Under way')}</h3>${run.map(j => { const s = j.steps?.find(x => x.state === 'running') || {}; return `<div class="mz-tarea"><div>${mark(s.app || '')}<span class="corta crece">${esc(D.by.get(j.from?.uri)?.title || j.title)}</span><span class="t3">${(j.done || 0) + 1} ${tr('de', 'of')} ${j.total || 1}</span></div>${steps(j.done, j.total, s.progress)}</div>`; }).join('')}${bad.map(j => `<div class="dest"><button type="button" class="h-fila" data-job="${esc(j.id)}">${icon('redo')}<span class="h-crece">${esc(j.title)}</span><small class="h-error">${j.state === 'failed' ? tr('Falló', 'Failed') : tr('Te espera', 'Needs you')}</small></button></div>`).join('')}</div>`;
  if (q.length) h += `<div class="sec"><h3>${tr('Para esta noche', 'For tonight')} <small>${D.night?.window?.start || ''}</small></h3><div class="dest">${q.map(m => `<div class="h-fila">${icon('moon')}<span class="h-crece" title="${esc(m.ask || m.instruction || '')}">${esc(m.title || m.ask || m.instruction || '')}</span>${m.title && (m.ask || m.instruction) ? `<small class="corta" style="max-width:52%">${esc(m.ask || m.instruction)}</small>` : ''}<button type="button" class="h-btn h-btn-0 h-btn-s h-btn-i" data-unq="${esc(m.id)}" aria-label="${tr('Quitar', 'Remove')}">${icon('x')}</button></div>`).join('')}</div></div>`;
  if (S.touched?.l.length) { const {m, l, n} = S.touched; h += `<div class="sec"><h3>${tr('Hoy, los agentes', 'Agents today')} <small>${n || ''}</small></h3><div class="dest">${l.map(g => `<a class="h-fila" href="#hub/changes?since=hoy&${g.uri ? 'uri' : 'app'}=${encodeURIComponent(g.uri || g.app)}" style="text-decoration:none">${mark(g.app || g.apps?.[0] || '')}<span class="h-crece">${esc(g.title || (g.reasons?.length || g.tools?.length ? m.reasonOf({reason: g.reasons?.[0], tool: g.tools?.[0]}) : tr('Algo que ya no está', 'Something that is gone')))}</span><small>${esc((g.agents || []).map(m.agentName).slice(0, 2).join(', '))}</small></a>`).join('')}</div><div class="linea"><a class="h-btn h-btn-s" href="#hub/changes">${tr('Ver y deshacer', 'See and undo')}</a></div></div>`; }
  h += dated();
  const m = D.modes?.modes?.find(x => x.id === D.modes.active)?.home, focus = m?.focus;
  if (!D.day && (back.l.length || focus) && (!m?.blocks?.length || m.blocks.includes('resume'))) h += `<div class="sec"><h3>${tr('Seguir donde lo dejaste', 'Pick up where you left off')}</h3><div class="dest">${focus ? `<button type="button" class="h-fila" data-focus="${esc(focus)}">${mark(focus)}<span class="h-crece">${tr('Abrir', 'Open')} ${esc(appName(window.hubApplications?.().find(a => a.id === focus)?.name || focus))}</span></button>` : ''}${back.l.map((x, i) => `<button type="button" class="h-fila" data-back="${i}" title="${esc(x.app_name || '')}">${mark(x.app)}<span class="h-crece">${esc(x.title || x.uri)}</span><small>${esc(said(x))}</small></button>`).join('')}</div><a class="mz-mas" href="#hub/search">${tr('Ver todo', 'See all')}</a></div>`;
  if (!h) h = `<div class="mz-vacio" style="padding:16px 12px"><b>${tr('Nada en marcha', 'Nothing under way')}</b>${tr('Elige una cosa para ver en qué se puede convertir.', 'Choose a thing to see what it can become.')}</div>`;
  set(h); bar('', '');
}
const bar = (a, b) => { const n = $('.asa>div', box); if (n) n.innerHTML = `<b>${esc(a)}</b><span class="t3">${esc(b)}</span>`; };

async function click(e) {
  const t = chosen()[0], b = e.target.closest('button'); if (!b) return;
  if (b.dataset.due) return settle(b);
  if (b.dataset.back) { const x = back.l[+b.dataset.back]; back.at = 0; return act.open(x.uri, x.locator || '', x.title); }
  if (b.dataset.focus) return window.hubOpenApplication?.(b.dataset.focus);
  if (b.dataset.to) { S.route = S.route === b.dataset.to ? null : b.dataset.to; S.other = false; draw(); $(`[data-to="${CSS.escape(b.dataset.to)}"]`, box)?.focus({preventScroll: true}); if (S.route) $('.orden', box)?.scrollIntoView({block: 'nearest'}); return; }
  if (b.dataset.when) { S.when = b.dataset.when; $$('[data-when]', box).forEach(x => x.setAttribute('aria-pressed', x.dataset.when === S.when)); return; }
  if (b.dataset.cmp) return against(S.versions[+b.dataset.cmp]);
  if (b.dataset.day) return goTo(b.dataset.day);
  if (b.dataset.des) { const c = S.agents.l.find(x => x.id === b.dataset.des); return S.agents.m.preview({ids: [c.id]}, {title: t.title, sub: `${S.agents.m.agentName(c.agent)}, ${when(c.at)}. ${S.agents.m.reasonOf(c)}`}); }
  if (b.dataset.unq) { await api(`/api/night/queue/${encodeURIComponent(b.dataset.unq)}/remove`, {}); return loadQueue(); }
  if (b.dataset.job) return broken(D.jobs.find(j => j.id === b.dataset.job), b);
  const a = b.dataset.a; if (!a || b.hasAttribute('aria-busy')) return;
  if (a === 'more') { S.more = true; draw(); } else if (a === 'other') { S.other = !S.other; S.route = null; draw(); $('[data-f=order]', box)?.focus(); }
  else if (a === 'ways') { const r = S.routes.find(x => x.id === S.route); menu(b, r.rest.map(x => ({label: x.steps.map(s => appName(s.app_name || s.app)).join(', '), detail: takes(x.time), run: () => { S.routes = S.routes.map(y => y === r ? {...x, rest: [r, ...r.rest.filter(z => z !== x)].map(({rest, ...z}) => z)} : y); S.route = x.id; draw(); }}))); }
  else if (a === 'go') lit(b, order(t)); else if (a === 'redo') { const r = await lit(b, api('/api/materials/redo', {uri: t.uri})); notice(!r.ok ? r.error || 'error' : r.state === 'waiting_decision' ? tr('Ya hay una versión nueva. Elige con cuál te quedas.', 'There is a new version already. Choose which one stays.') : tr('Rehaciendo. La nueva saldrá al lado de esta.', 'Making it again. The new one will be beside this one.'), null, {bad: !r.ok}); loadJobs(); import('/ui/desk_data.js').then(m => m.loadStale()); }
  else if (a === 'review') say('review', D.proposals.find(p => p.uri === t.uri)); else if (a === 'made') menu(b, (S.one?.made || []).map(x => ({label: x.title, icon: x.type, detail: appName(x.app_name), run: () => act.go(x.uri)})));
  else if (a === 'gather') { const v = await ask(tr('Proyecto nuevo', 'New project'), [{name: 'title', label: tr('Nombre', 'Name')}], {ok: tr('Crear', 'Create')}); if (v) newProject(v.title, [...V.sel]); }
  else if (a === 'agents') location.hash = '#hub/changes?uri=' + encodeURIComponent(t.uri); else if (a === 'tray' || a === 'hide') act[a](); else if (a === 'copy' || a === 'propose') recover(t, a); else if (a === 'since') against(wasOn());
  else if (a === 'compare') { const [x, y] = chosen(); gestures()?.compare?.(x.uri, y.uri, {labels: [x.title, y.title]}); }
}
async function order(t) {
  const text = $('[data-f=order]', box)?.value.trim();
  if (S.other) {
    if (!text) return $('[data-f=order]', box)?.focus();
    const l = chosen(), extra = {when: S.when, ...(l.length > 1 ? {uris: l.map(x => x.uri)} : {})};
    const ok = await tonight(l.length > 1 ? {uri: l[0].uri, title: tr(`${l.length} cosas`, `${l.length} things`)} : t, l.length > 1 ? text + '\n' + l.map(x => `${x.title} (${x.uri})`).join('\n') : text, extra);
    if (ok) { document.activeElement?.blur(); S.other = false; draw(); notice(S.when === 'now' ? tr('En marcha. Saldrá en la mesa al acabar.', 'Under way. It will show up on the desk.') : tr('Queda para esta noche', 'Left for tonight')); } return;
  }
  const r = S.routes.flatMap(x => [x, ...x.rest]).find(x => x.id === S.route); if (!r) return;
  const args = {}; for (const i of $$('[data-ask]', box)) { if (i.required && !i.value.trim()) return i.focus(); if (i.value.trim()) args[i.dataset.ask] = i.value.trim(); }
  if (S.when === 'tonight') { const ok = await tonight(t, tr('Convertir en ', 'Turn into ') + L(r.to_label).toLowerCase(), {convert: {to: r.to, route: r.id, args}}); if (ok) { S.route = null; draw(); notice(tr('Queda para esta noche', 'Left for tonight')); } return; }
  document.activeElement?.blur(); const j = await convert(t, r, {args: Object.keys(args).length ? args : undefined}); if (j) { S.route = null; draw(); }
}
function broken(j, at) {
  menu(at, [{head: j.error || j.detail || L(j.steps?.find(s => s.error)?.error) || j.title}, {label: tr('Seguir donde se quedó', 'Resume where it stopped'), icon: 'redo', run: async () => { const r = await api('/api/materials/convert/resume', {id: j.id}); if (!r.ok) notice(r.error || 'error', null, {bad: true}); loadJobs(); }}, {label: tr('Verlo en Encargos', 'See it in Errands'), icon: 'open', run: () => { location.hash = '#hub/flows'; }}]);
}
async function recover(t, as) {
  S.back = tr('Abriendo la copia…', 'Opening the backup…'); draw();
  let r = await api('/api/desk/recover', {uri: t.uri, day: D.day, as: as === 'copy' ? 'copy' : 'proposal'});
  while (r.ok && r.state === 'running') { S.back = L(r.step) || S.back; draw(); await new Promise(ok => setTimeout(ok, 900)); r = await api('/api/desk/recover?id=' + encodeURIComponent(r.id)); }
  S.back = null; draw();
  if (!r.ok || r.state === 'failed') return notice(L(r.error) || tr('No se ha podido recuperar', 'It could not be brought back'), null, {bad: true});
  if (r.result?.proposal) { await goTo(null); const m = await import('/ui/desk_data.js'); await m.loadNight(); const p = D.proposals.find(x => x.id === r.result.proposal); if (p) say('review', p); return; }
  notice(tr('Copia guardada: ', 'Copy saved: ') + (r.result?.name || ''), r.result?.path ? {label: tr('Abrir carpeta', 'Open folder'), run: () => api('/api/desk/recover/open', {id: r.id})} : null);
}
async function changed(e) {
  const f = e.target.dataset.f, l = chosen();
  if (f === 'project') { const v = e.target.value; e.target.blur(); if (v === 'new') { const a = await ask(tr('Proyecto nuevo', 'New project'), [{name: 'title', label: tr('Nombre', 'Name')}], {ok: tr('Crear', 'Create')}); if (a) newProject(a.title, l.map(t => t.uri)); else draw(true); } else place(l.map(t => t.uri), v === 'none' ? null : v); }
  if (f === 'title' && l[0] && e.target.value.trim() && e.target.value.trim() !== l[0].title) { const v = e.target.value.trim(), t = l[0], r = await api('/api/desk/title', {uri: t.uri, title: v}); if (r.ok) { notice(tr('Título cambiado', 'Title changed')); loadThings(true); } else { e.target.value = t.title; notice(L(r.error) || tr('Su app no deja cambiarlo desde aquí', 'Its app does not allow changing it here'), null, {bad: true}); } }
}
/** A conversion has ended: what this thing led to is asked for again. */
export function settled(j) { if (V.sel.size === 1 && V.sel.has(j.from?.uri) && D.by.has(j.from.uri)) details(D.by.get(j.from.uri)); }
export function pickRoute(id) { S.route = id; S.other = false; draw(); }
export const routes = () => S.routes;
