// The Desk: the Hub's front page. Your things, not your apps, and what each can become.
import {$, $$, addDays, api, appName, ask, closeMenu, dateOf, dayName, el, esc, hour, icon, L, mark, menu, menuOpen, norm, notice, phone, plural, tr, today, write} from '/ui/desk_text.js';
import {all, chosen, convert, D, editProject, errand, forget, goTo, grouping, hiddenThing, hide, inMode, loadThings, mode, newProject, on, place, quiet, remember, running, say, seen, setMode, shown, start, thing, V} from '/ui/desk_data.js';
import * as Board from '/ui/desk_board.js';
import * as News from '/ui/desk_news.js';
import * as Night from '/ui/desk_night.js';
import * as Panel from '/ui/desk_panel.js';
import * as Made from '/ui/order_strip.js';
import * as Time from '/ui/desk_time.js';
import * as Shortcuts from '/ui/shortcuts_desk.js';
import * as Matters from '/ui/desk_matters.js';
import * as Back from '/ui/desk_back.js';

let root, lz, grid, G = null;
export const gestures = () => G;
export const other = {selection: () => [], actions: () => []}; // what another page of this frame has chosen and can do

export function mount(host) {
  root = host;
  host.innerHTML = `
  <aside class="col-izq h-panel" aria-label="${tr('Proyectos y tipos', 'Projects and kinds')}"><div class="rueda"></div><i class="tira" data-ancho="izq"></i></aside>
  <section class="mz-cen">
    <div class="mz-lz" tabindex="-1"><div class="mz-antes" hidden></div><div class="mz-vuelta"></div><div class="mz-noche"></div><div class="mz-nuevo"></div><div class="mz-grid" role="listbox" tabindex="0" aria-multiselectable="true" aria-label="${tr('Mesa', 'Desk')}"></div><div class="mz-nada"></div></div>
    <div class="mz-herr h-barra"></div><div class="mz-flot h-suelto" hidden></div><div class="mz-tiempo h-barra"></div>
  </section>
  <aside class="col-der h-panel insp" aria-label="${tr('Datos y acciones', 'Details and actions')}"><i class="tira" data-ancho="der"></i><div class="asa solo-m"><div></div><button type="button" class="h-btn h-btn-0 h-btn-i" data-m="ve" aria-label="${tr('Vistazo', 'Quick look')}">${icon('eye')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" data-m="abre" aria-label="${tr('Más', 'More')}">${icon('down')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" data-m="x" aria-label="${tr('Cerrar', 'Close')}">${icon('x')}</button></div><div class="rueda"></div></aside>`;
  lz = $('.mz-lz', host); grid = $('.mz-grid', host);
  Board.mount(lz, grid); News.mount($('.mz-nuevo', host), {past: () => !!D.day, mode}); Night.mount($('.mz-noche', host)); Panel.mount($('.col-der', host), {go, open, tray, hide: () => { hide([...V.sel]); clear(); }});
  Time.mount($('.mz-tiempo', host)); Matters.mount($('.col-izq', host), filter); Back.mount($('.mz-vuelta', host)); widths(); pointer(); keys(); drops();
  $('.mz-noche', host).addEventListener('click', e => { const u = e.target.closest('[data-uri-go]'); u ? go(u.dataset.uriGo) : Night.click(e); });
  $('.col-der', host).addEventListener('click', e => { const u = e.target.closest('[data-uri-go]'); if (u) go(u.dataset.uriGo); const m = e.target.closest('[data-m]')?.dataset.m; if (m === 'x') clear(); if (m === 've') look(); if (m === 'abre') $('.col-der', host).classList.toggle('abre'); });
  $('.col-izq', host).addEventListener('click', side); $('.mz-herr', host).addEventListener('click', tools); $('.mz-herr', host).addEventListener('input', slide);
  $('.mz-flot', host).addEventListener('click', e => { const a = e.target.closest('[data-f]')?.dataset.f; if (a) run(a, e.target.closest('button')); });
  $('.mz-antes', host).addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; if (!('agentes' in b.dataset)) return goTo(null); const s = since(); if (s.select) changes(m => m.preview(s.select, {title: tr('Dejar como estaba: ', 'Leave as it was: ') + s.name, sub: dayName(D.day)})); else location.hash = '#hub/changes?since=' + s.to; });
  on('things', () => { left(); bar(); Board.draw({move: true}); empty(); Panel.draw(); }); on('night stale', () => { Night.draw(); Board.draw({move: true}); Panel.draw(); left(); });
  on('matters', () => { left(); bar(); if (V.matter) { Board.draw({move: true}); empty(); } });
  on('day', () => { hours(); if (!D.day) root.classList.remove('dias'); else if (noDays()) root.classList.add('dias'); }); on('modes', () => { hours(); bar(); left(); Night.draw(); Board.draw({move: true}); empty(); if (!V.sel.size) Panel.draw(); }); let ran = '[]'; on('jobs', () => { const now = JSON.stringify(running()); if (now !== ran) { ran = now; Board.draw({move: true}); } Panel.draw(); say('machine'); });
  on('changes', () => { if (!root.hidden) { clearTimeout(changes.t); changes.t = setTimeout(Panel.again, 500); } });
  on('day', () => { const a = $('.mz-antes', root); a.hidden = !D.day; if (D.day) a.innerHTML = `<b>${esc(dayName(D.day))}</b><span class="t2 crece corta">${D.past ? tr(`${D.past.length} cosas`, `${D.past.length} things`) : ''}${D.since && D.day < D.since ? ', ' + tr('por la fecha que da cada app', 'by the date each app gives') : ''}</span><button type="button" class="h-btn h-btn-0 h-btn-s" data-agentes>${since().select ? tr('Dejarlo como estaba', 'Leave it as it was') : tr('Qué hicieron los agentes después', 'What agents did after')}</button><button type="button" class="h-btn h-btn-s">${tr('Volver a hoy', 'Back to today')}</button>`; Night.draw(); Time.follow(); Panel.draw(true); bar(); });
  on('day things', float); on('day modes', () => News.draw()); host.classList.add('naciendo'); on('first', () => host.classList.remove('naciendo'));
  on('ideas things day view', Night.ideas); on('go', go); on('pile', p => filter({pile: p})); on('settled', j => { Panel.settled(j); if (j.state === 'done' && j.result?.uri) { Board.fresh.add(j.result.uri); const t = D.by.get(j.result.uri); if (t && !t.pid) { const s = D.by.get(j.from?.uri); if (s?.pid) place([t.uri], s.pid); } Board.draw({move: true}); Board.done(j.result.uri); notice(tr('Listo: ', 'Ready: ') + (j.result.title || j.title), {label: tr('Ver', 'See'), run: () => go(j.result.uri)}); } else if (j.state !== 'done') notice((j.title || '') + ': ' + (j.error || L(j.steps?.find(s => s.error)?.error) || tr('se ha parado', 'it stopped')), null, {bad: true}); });
  on('open', open); on('review', p => p && Night.review({id: 'p', prop: p, app: p.app, uri: p.uri, title: p.title, type: D.by.get(p.uri)?.type, n: p.counts?.pending, text: p.summary || p.request}));
  phone.addEventListener('change', () => { bar(); Night.draw(); Board.draw(); Panel.draw(true); });
  Shortcuts.start(() => { left(); bar(); }); bar(); left(); Panel.draw(); fromHash(); start().then(() => { Night.draw(); empty(); fromHash(); });
  import('/api/family/gestures.js').then(m => { G = {...window.hoardGestures, ...m}; Board.setPainter(G); Night.setPainter(G); Back.setPainter(G); G.provide?.('asuntos', text => [...Back.rows(text), ...Matters.rows(text)]); Night.draw(); hook(); }).catch(e => console.error('gestures', e));
  Made.start($('.mz-noche', host));
}
/** A mode can do without the time bar; on an earlier day it is the way back. */
function hours() { const b = D.modes?.modes?.find(m => m.id === D.modes.active)?.home?.blocks; root.classList.toggle('sin-tiempo', !D.day && !!b?.length && !b.includes('time')); }
/** Where the bar is not in sight (a phone, a low window, such a mode) it comes when it is asked for, and goes with the day. */
const noDays = () => !$('.mz-tiempo', root).clientHeight;
function days(yes = noDays()) { root.classList.toggle('dias', yes); if (yes) $('.mz-tiempo .pista', root).focus(); }
export const shownNow = () => !root.hidden;
export function show(yes) { root.hidden = !yes; if (yes) { Board.draw(); Time.draw(); fromHash(); } }

// -- address: #mesa?u=hoard://…&p=…&t=…&d=… --------------------------------------------------
let pendingUri = '';
function fromHash() {
  const m = /^#mesa\??(.*)$/.exec(location.hash); if (!m) return; const q = new URLSearchParams(m[1]);
  if (q.has('p')) V.project = q.get('p') || null; if (q.has('t')) V.type = q.get('t') || null; if (q.get('d') && q.get('d') !== D.day) goTo(q.get('d'));
  if (q.get('u')) pendingUri = q.get('u'); if (pendingUri && D.by.has(pendingUri)) { const u = pendingUri; pendingUri = ''; go(u); }
}

// -- moving around -----------------------------------------------------------------------------
export function go(uri) {
  const t = thing(uri); if (!t) { open(uri); return; }
  if (!shown().some(x => x.uri === uri)) { V.project = V.matter = null; V.type = V.app = V.pile = null; V.q = ''; if (!inMode(t)) setMode('todo'); }
  pick(uri); Board.draw(); if (!Board.reveal(uri)) { if (V.view !== 'list') V.project = t.pid || 'none'; Board.draw(); if (!Board.reveal(uri)) { V.pile = {key: uri, app: t.app, kind: t.kind, type: t.type, label: plural(t.type, t.type_label), where: ''}; Board.draw(); Board.reveal(uri); } }
  left(); bar();
}
function filter(change) {
  // What stays goes to its new place from where it was seen, so the change and the scroll are made inside the drawing.
  Board.draw({move: true, first: () => { Object.assign(V, change); V.sel.clear(); remember(); lz.scrollTop = Math.min(lz.scrollTop, grid.offsetTop - 80 > 0 ? grid.offsetTop - 80 : 0); }});
  left(); bar(); empty(); Panel.draw(); float(); say('view');
}
const clear = () => { V.sel.clear(); V.focus = null; Board.select(); Panel.draw(); float(); };
function pick(uri, {add = false, range = false} = {}) {
  if (range && V.anchor) { const l = Board.order(), a = l.indexOf(V.anchor), b = l.indexOf(uri); if (a >= 0 && b >= 0) V.sel = new Set(l.slice(Math.min(a, b), Math.max(a, b) + 1)); else V.sel.add(uri); }
  else if (add) { V.sel.has(uri) ? V.sel.delete(uri) : V.sel.add(uri); V.anchor = uri; } else { V.sel = new Set([uri]); V.anchor = uri; }
  V.focus = uri; Board.fresh.delete(uri); Board.select(); Panel.draw(); float();
}
/** Any thing of any app, as from every page of the family (gestures.js): in its window, or in this page on a phone and on a trip. */
export async function open(uri, locator = '', name = '') {
  if (!uri) return; const {openThing} = await import('/api/family/gestures.js'); return openThing({uri, locator, title: D.by.get(uri)?.title || name}, {outside: true});
}
async function memory(uri) {
  const {loadSystem} = await import('/ui/shell.js'); await loadSystem();
  const hit = {uri, open: await window.HubOpenUri.resolve(uri)};
  if (window.HubOpenUri.memoryPage?.(hit.open)) window.HubOpenUri.openMemory(hit); else notice(tr('La memoria central no lo tiene o está parada', 'The central memory does not have it or is stopped'), null, {bad: true});
}
function look() {
  const l = Board.order(), sel = [...V.sel]; let u = V.focus && V.sel.has(V.focus) ? V.focus : sel[0]; if (!u || !G) return;
  const ring = sel.length > 1 ? l.filter(x => V.sel.has(x)) : l;
  const as = x => { const t = thing(x), was = t?.past && t.now !== 'same' && seen(t); return was ? {uri: x, title: t.title, type: t.type, preview: was} : {uri: x}; }; // on an earlier day, as it was
  G.preview(as(u), {from: Board.cellOf(u)?.querySelector('.ob') || undefined, step: d => { const k = ring.indexOf(u) + d; if (k < 0 || k >= ring.length) return null; u = ring[k]; if (sel.length < 2) { pick(u); } Board.reveal(u, {focus: false}); return {...as(u), from: Board.cellOf(u)?.querySelector('.ob') || undefined}; }, onClose: () => Board.cellOf(u)?.focus({preventScroll: true})});
}
const slim = t => ({uri: t.uri, app: t.app, kind: t.kind, title: t.title, type: t.type});
function tray() { const l = chosen().map(slim); if (l.length && G) { G.tray.add(l); } }
function question() { const l = chosen(); if (l.length && G) G.askFaustus(l.map(slim)); }

// -- actions, one list for the bar, the menu and Ctrl K ------------------------------------------
function acts() {
  return [
    {id: 'look', title: {es: 'Vistazo', en: 'Quick look'}, icon: 'eye', keys: tr('Espacio', 'Space'), when: l => l.length > 0, go: look},
    {id: 'open', title: {es: 'Abrir en su app', en: 'Open in its app'}, icon: 'open', keys: tr('Intro', 'Enter'), when: l => l.length === 1 && !D.day, go: () => open([...V.sel][0])},
    {id: 'ask', title: {es: 'Preguntar', en: 'Ask'}, icon: 'ask', keys: 'P', when: l => l.length > 0 && !D.day, go: question},
    {id: 'order', title: {es: 'Encargar…', en: 'Have it done…'}, icon: 'orders', keys: 'E', when: () => !D.day, go: () => { location.hash = '#orders/new' + (V.sel.size ? '?' + new URLSearchParams([...V.sel].slice(0, 30).map(u => ['u', u])) : ''); }},
    {id: 'move', title: {es: 'Llevar a…', en: 'Move to…'}, icon: 'move', keys: 'L', when: l => l.length > 0 && !D.day, go: at => toProject(at)},
    {id: 'matter', title: {es: 'Cambiar de asunto', en: 'Change its matter'}, icon: 'folder', keys: '', when: l => l.length > 0 && !D.day, go: at => Matters.change(at instanceof Element || at?.x ? at : Board.cellOf([...V.sel][0]) || $('.mz-flot', root), [...V.sel])},
    {id: 'tray', title: {es: 'A la bandeja', en: 'To the tray'}, icon: 'tray', keys: 'B', when: l => l.length > 0 && !D.day, go: tray},
    {id: 'memory', title: {es: 'Ver en la memoria', en: 'See in the memory'}, icon: 'data', keys: '', when: l => l.length === 1 && !D.day, go: () => memory([...V.sel][0])},
    {id: 'title', title: {es: 'Cambiar título', en: 'Rename'}, icon: 'pencil', keys: 'F2', when: l => l.length === 1 && !D.day && !!$('.insp input.nom'), go: () => { const i = $('.insp input.nom'); i?.focus(); i?.select(); }},
    {id: 'agents', title: {es: 'Cambios de los agentes', en: "Agents' changes"}, icon: 'undo', keys: '', when: l => l.length === 1 && !D.day, go: () => { location.hash = '#hub/changes?uri=' + encodeURIComponent([...V.sel][0]); }},
    {id: 'prose', title: {es: 'Repasar la prosa', en: 'Go over the prose'}, icon: 'text', keys: '', when: l => l.length === 1 && !D.day && ['text', 'document', 'page'].includes(l[0].type), go: () => { location.hash = '#hub/prose?uri=' + encodeURIComponent([...V.sel][0]); }},
    {id: 'hide', title: {es: 'Quitar de la mesa', en: 'Take off the desk'}, icon: 'hide', keys: tr('Supr', 'Del'), when: l => l.length > 0 && !D.day && l.some(t => !hiddenThing(t)), go: () => { hide([...V.sel]); clear(); }},
    {id: 'show', title: {es: 'Devolver a la mesa', en: 'Back on the desk'}, icon: 'eye', keys: '', when: l => l.some(hiddenThing), go: () => hide([...V.sel], true)},
  ];
}
const run = (id, at) => { if (id === 'x') return clear(); if (id === 'more') return more(at); acts().find(a => a.id === id)?.go(at); };
function more(at) { const l = chosen(); menu(at, acts().filter(a => a.when(l)).map(a => ({label: L(a.title), icon: a.icon, detail: a.keys, run: () => a.go(at)})).concat(l.length === 1 && !D.day ? ['-', {label: tr(`No enseñar «${plural(l[0].type, l[0].type_label)}» de ${appName(l[0].app_name)}`, `Do not show “${plural(l[0].type, l[0].type_label)}” from ${appName(l[0].app_name)}`), icon: 'hide', run: () => { quiet(l[0].app + '/' + l[0].kind); clear(); }}] : [])); }
function toProject(at) {
  const uris = [...V.sel], input = el(`<input class="h-campo" placeholder="${tr('Buscar o crear', 'Find or create')}">`), box = el('<div></div>');
  const m = menu(at instanceof Element ? at : Board.cellOf(uris[0]) || $('.mz-flot', root), [{node: input}, {node: box}], {width: 260});
  const paint = () => { const w = norm(input.value), l = D.projects.filter(p => norm(p.title).includes(w)).slice(0, 9); box.replaceChildren(...[...l.map(p => [p.title, 'folder', () => place(uris, p.id)]), ...(w && !D.projects.some(p => norm(p.title) === w) ? [[tr(`Crear «${input.value.trim()}»`, `Create “${input.value.trim()}”`), 'plus', () => newProject(input.value.trim(), uris)]] : []), ...(w ? [] : [[tr('Ninguno', 'None'), 'x', () => place(uris, null)]])].map(([t, i, f]) => { const b = el(`<button type="button" class="h-fila">${icon(i)}<span class="h-crece">${esc(t)}</span></button>`); b.onclick = () => { closeMenu(); f(); }; return b; })); m._put(); };
  input.oninput = paint; input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('button', box)?.click(); } }; paint(); input.focus();
}
function float() {
  const f = $('.mz-flot', root), l = chosen(); f.hidden = !l.length; if (!l.length) return;
  const h = `<b class="corta">${esc(l.length === 1 ? l[0].title : `${l.length} ${tr('cosas', 'things')}`)}</b>` + acts().filter(a => a.when(l) && ['look', 'ask', 'order', 'move', 'open'].includes(a.id)).filter(a => a.id !== 'open' || l.length === 1).map(a => `<button type="button" class="h-btn h-btn-0" data-f="${a.id}" title="${esc(L(a.title))}">${icon(a.icon)}<span class="pal">${esc(L(a.title).replace(' en su app', '').replace(' in its app', ''))}</span>${a.keys ? `<span class="h-tecl">${esc(a.keys)}</span>` : ''}</button>`).join('') + `<button type="button" class="h-btn h-btn-0 h-btn-i" data-f="more" aria-label="${tr('Más', 'More')}">${icon('more')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" data-f="x" aria-label="${tr('Soltar', 'Clear')}">${icon('x')}</button>`;
  write(f, h);
}

// -- left column ---------------------------------------------------------------------------------
const SIX = 6; // the projects in sight; the others, one touch away
function left() {
  const c = $('.col-izq .rueda', root); if (!c || c.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
  const base = shown({project: false, type: true}), kinds = shown({project: true, type: false}), n = new Map(), k = new Map(); let none = 0;
  for (const t of base) if (t.pid) n.set(t.pid, (n.get(t.pid) || 0) + 1); else none++;
  for (const t of kinds) k.set(t.type, (k.get(t.type) || 0) + 1);
  const line = (id, title, count, on, extra = '') => `<button type="button" class="h-fila" data-pr="${esc(id)}" aria-current="${on}" ${id && id !== 'none' ? `data-hoard-own-drop="1"` : id === 'none' ? 'data-hoard-own-drop="1"' : ''}><span class="h-crece">${esc(title)}</span>${extra}<small>${count || ''}</small></button>`;
  const all = D.projects.filter(p => n.get(p.id) || p.own || V.project === p.id), every = all.filter(p => !errand(p)), errands = all.filter(errand), some = V.allProjects || every.length <= SIX + 1 ? every : every.filter((p, i) => i < SIX || p.id === V.project);
  const h = `${Shortcuts.group()}${Matters.column()}<div class="lado-g"><h3>${tr('Proyectos', 'Projects')}<button type="button" data-s="new" aria-label="${tr('Proyecto nuevo', 'New project')}" title="${tr('Proyecto nuevo', 'New project')}">${icon('plus')}</button></h3>${line('', tr('Todos', 'All'), base.length, !V.project && !V.matter)}${some.map(p => line(p.id, p.title, n.get(p.id), V.project === p.id)).join('')}${every.length > some.length || V.allProjects && every.length > SIX ? `<button type="button" class="h-fila" data-s="projects">${icon('down')}<span class="h-crece">${V.allProjects ? tr('Menos', 'Fewer') : tr(`${every.length - some.length} más`, `${every.length - some.length} more`)}</span></button>` : ''}${errands.length ? `<button type="button" class="h-fila" data-s="errands" aria-expanded="${!!V.errands}">${icon(V.errands ? 'down' : 'right')}<span class="h-crece">${tr('Encargos y pruebas', 'Orders and trials')}</span><small>${errands.length}</small></button>${errands.filter(p => V.errands || p.id === V.project).map(p => line(p.id, p.title, n.get(p.id), V.project === p.id)).join('')}` : ''}${D.projects.length ? line('none', tr('Sin proyecto', 'No project'), none, V.project === 'none') : ''}</div>
  <div class="lado-g"><h3>${tr('Qué es', 'What it is')}</h3>${[...k].sort((a, b) => b[1] - a[1]).map(([t, c2]) => `<button type="button" class="h-fila" data-ty="${esc(t)}" aria-pressed="${V.type === t}">${icon(t)}<span class="h-crece">${esc(plural(t, D.labels.get(t)))}</span><small>${c2}</small></button>`).join('')}</div>
  ${D.desk.quiet?.length || D.desk.hidden?.length ? `<div class="lado-g"><button type="button" class="h-fila" data-s="hidden">${icon('hide')}<span class="h-crece">${tr('Fuera de la mesa', 'Off the desk')}</span></button></div>` : ''}`;
  write(c, h);
}
async function side(e) {
  const b = e.target.closest('button'); if (!b || Matters.click(b)) return;
  if (b.dataset.pr !== undefined) filter({project: b.dataset.pr || null, matter: null, pile: null}); else if (b.dataset.ty) filter({type: V.type === b.dataset.ty ? null : b.dataset.ty, pile: null});
  else if (b.dataset.s === 'new') { const v = await ask(tr('Proyecto nuevo', 'New project'), [{name: 'title', label: tr('Nombre', 'Name')}], {ok: tr('Crear', 'Create')}); if (v) newProject(v.title, [...V.sel]); }
  else if (b.dataset.s === 'projects') { V.allProjects = !V.allProjects; left(); }
  else if (b.dataset.s === 'errands') { V.errands = !V.errands; left(); }
  else if (b.dataset.s === 'hidden') hiddenMenu(b); else if (b.dataset.at) Shortcuts.run(b.dataset.at, b, chosen(), G);
}
function hiddenMenu(at) { const q = D.desk.quiet || [], h = (D.desk.hidden || []).map(u => D.by.get(u)).filter(Boolean); menu(at, [...(q.length ? [{head: tr('Clases', 'Kinds')}] : []), ...q.map(k => { const t = D.things.find(x => x.app + '/' + x.kind === k); return {label: t ? plural(t.type, t.type_label) : k, detail: t ? appName(t.app_name) : '', icon: t?.type || 'data', run: () => quiet(k, true)}; }), ...(h.length ? [{head: tr('Cosas', 'Things')}] : []), ...h.slice(0, 20).map(t => ({label: t.title, detail: tr('Devolver', 'Put back'), icon: t.type, run: () => hide([t.uri], true)}))]); }
function projectMenu(e, id) { const p = D.pby.get(id); if (!p) return; menu({x: e.clientX, y: e.clientY}, [{label: tr('Cambiar nombre', 'Rename'), icon: 'pencil', run: async () => { const v = await ask(tr('Nombre del proyecto', 'Project name'), [{name: 'title', label: tr('Nombre', 'Name'), value: p.title}]); if (v && v.title.trim() !== p.title) editProject(id, {title: v.title.trim()}); }}, {label: tr('Subir', 'Move up'), icon: 'undo', run: () => shift(id, -1)}, {label: tr('Bajar', 'Move down'), icon: 'down', run: () => shift(id, 1)}, ...(p.uri ? [{label: tr('Abrir en su app', 'Open in its app'), icon: 'open', run: () => open(p.uri)}] : []), '-', {label: tr('Deshacer el proyecto', 'Dissolve the project'), detail: tr('las cosas se quedan', 'things stay'), icon: 'trash', danger: true, run: () => { editProject(id, {remove: true}, tr('Proyecto deshecho', 'Project dissolved')); if (V.project === id) filter({project: null}); }}]); }
function shift(id, d) { const l = D.projects.map(p => p.id), i = l.indexOf(id), j = Math.max(0, Math.min(l.length - 1, i + d)); l.splice(j, 0, l.splice(i, 1)[0]); api('/api/desk/order', {projects: l.map(x => { const p = D.pby.get(x); return p.own ? {id: x} : {title: p.title, uri: p.uri}; })}).then(() => import('/ui/desk_data.js')).then(m => m.loadDesk()); }

// -- toolbar ---------------------------------------------------------------------------------------
function bar() {
  const b = $('.mz-herr', root), m = D.modes, crumbs = [], p = V.project && V.project !== 'none' ? D.pby.get(V.project)?.title : V.project === 'none' ? tr('Sin proyecto', 'No project') : null;
  if (V.matter) crumbs.push(['matter', Matters.nameOf(V.matter)]); if (phone.matches && p) crumbs.push(['project', p]); if (phone.matches && V.type) crumbs.push(['type', plural(V.type, D.labels.get(V.type))]);
  if (V.pile) crumbs.push(['pile', [V.pile.label, V.pile.where && V.pile.where.toLowerCase()].filter(Boolean).join(', ')]); if (V.q) crumbs.push(['q', '«' + V.q + '»']);
  const modes = m?.modes?.length ? `<div class="h-seg mz-modos" role="group" aria-label="${tr('Modo', 'Mode')}">${m.modes.map(x => `<button type="button" data-mo="${esc(x.id)}" aria-pressed="${x.id === m.active}">${esc(L(x.name))}</button>`).join('')}</div><button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s no-m" data-t="modes" aria-label="${tr('Ajustar modos', 'Adjust modes')}" title="${tr('Ajustar modos', 'Adjust modes')}">${icon('mode')}</button>` : '';
  const h = `${modes}${crumbs.map(([k, t]) => `<span class="mz-filtro"><span class="corta">${esc(t)}</span><button type="button" data-q="${k}" aria-label="${tr('Quitar', 'Remove')}">${icon('x')}</button></span>`).join('')}<span class="crece no-m"></span>${V.view === 'list' ? '' : `<input class="h-des no-m" type="range" min="104" max="260" value="${V.size}" aria-label="${tr('Tamaño', 'Size')}" style="width:96px"><select class="h-sel no-m" aria-label="${tr('Orden', 'Order')}"><option value="project" ${grouping() === 'project' ? 'selected' : ''}>${tr('Por proyecto', 'By project')}</option><option value="recent" ${grouping() === 'recent' ? 'selected' : ''}>${tr('Por reciente', 'By recent')}</option></select>`}${Shortcuts.some() ? `<button type="button" class="h-btn h-btn-i solo-m" data-t="shortcuts" aria-label="${tr('Atajos', 'Shortcuts')}" title="${tr('Atajos', 'Shortcuts')}">${icon('bolt')}</button>` : ''}<button type="button" class="h-btn h-btn-i solo-m" data-t="filter" aria-label="${tr('Filtrar', 'Filter')}">${icon('filter')}</button><div class="h-seg vis no-m" role="group" aria-label="${tr('Vista', 'View')}"><button type="button" data-v="shelves" aria-pressed="${V.view !== 'list'}" aria-label="${tr('Baldas', 'Shelves')}" title="${tr('Baldas', 'Shelves')}">${icon('shelves')}</button><button type="button" data-v="list" aria-pressed="${V.view === 'list'}" aria-label="${tr('Lista', 'List')}" title="${tr('Lista', 'List')}">${icon('list')}</button></div>`;
  if (b._h !== h && !(b.contains(document.activeElement) && document.activeElement.type === 'range')) { write(b, h); const sel = $('select', b); if (sel) sel.onchange = () => filter({group: sel.value, pile: null}); }
}
function tools(e) {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.mo) setMode(b.dataset.mo === D.modes?.active ? 'todo' : b.dataset.mo); else if (b.dataset.v) { V.view = b.dataset.v; filter({}); }
  else if (b.dataset.q) filter({[b.dataset.q]: b.dataset.q === 'q' ? '' : null});
  else if (b.dataset.t === 'modes') import('/ui/shell.js').then(m => m.loadSystem()).then(() => window.HubModes?.openEditor ? window.HubModes.openEditor(D.modes?.active) : notice(tr('Los modos no están disponibles', 'Modes are not available'), null, {bad: true}));
  else if (b.dataset.t === 'shortcuts') Shortcuts.open(b, chosen(), G);
  else if (b.dataset.t === 'filter') menu(b, [{label: V.view === 'list' ? tr('Baldas', 'Shelves') : tr('Lista', 'List'), icon: V.view === 'list' ? 'shelves' : 'list', run: () => { V.view = V.view === 'list' ? 'shelves' : 'list'; filter({}); }}, {label: tr('Ver otro día', 'See another day'), icon: 'clock', run: () => days()}, ...(D.matters.length ? [{head: tr('Asuntos', 'Matters')}, ...D.matters.map(m => ({label: m.name, icon: 'folder', detail: m.waiting ? tr(`${m.waiting} por decidir`, `${m.waiting} to decide`) : String(m.things), run: () => filter({matter: m.id, project: null})}))] : []), {head: tr('Proyectos', 'Projects')}, {label: tr('Todos', 'All'), icon: 'folder', run: () => filter({project: null})}, ...[false, true].flatMap(e => { const l = D.projects.filter(p => p.n && errand(p) === e); return [...(e && l.length ? [{head: tr('Encargos y pruebas', 'Orders and trials')}] : []), ...l.map(p => ({label: p.title, icon: 'folder', detail: String(p.n), run: () => filter({project: p.id})}))]; }), {head: tr('Qué es', 'What it is')}, {label: tr('De todo', 'Everything'), icon: 'data', run: () => filter({type: null})}, ...[...new Set(D.things.map(t => t.type))].map(t => ({label: plural(t, D.labels.get(t)), icon: t, run: () => filter({type: t})}))]);
}
function slide(e) { if (e.target.type !== 'range') return; V.size = +e.target.value; remember(); cancelAnimationFrame(slide.f); slide.f = requestAnimationFrame(() => Board.draw()); }
function empty() {
  const n = $('.mz-nada', root), none = D.loaded && !shown().length && !running().length; if (!none) { if (n.firstChild) n.replaceChildren(); return; }
  const h = D.error ? `<b>${esc(D.error)}</b><div class="linea"><button type="button" class="h-btn" data-e="retry">${tr('Reintentar', 'Try again')}</button></div>` : V.q || V.type || V.project || V.matter || V.pile ? `<b>${tr('Nada con ese filtro', 'Nothing matches')}</b><div class="linea"><button type="button" class="h-btn" data-e="all">${tr('Quitar filtros', 'Clear filters')}</button></div>` : !all().length ? (D.day ? `<b>${tr('Ese día la mesa estaba vacía', 'The desk was empty that day')}</b>` : `<b>${tr('Aún no hay nada en la mesa', 'Nothing on the desk yet')}</b>${tr('Lo que hagas en cualquier app aparece aquí.', 'What you make in any app shows up here.')}<div class="linea"><a class="h-btn" href="#hub/apps">${tr('Abrir una app', 'Open an app')}</a></div>`) : `<b>${tr('En este modo no hay nada', 'Nothing in this mode')}</b><div class="linea"><button type="button" class="h-btn" data-e="mode">${tr('Ver todo', 'See everything')}</button></div>`;
  n.innerHTML = `<div class="mz-vacio">${h}</div>`; n.onclick = e => { const a = e.target.closest('[data-e]')?.dataset.e; if (a === 'retry') loadThings(true); if (a === 'all') filter({q: '', type: null, project: null, pile: null, app: null}); if (a === 'mode') setMode('todo'); };
}

// -- pointer, keyboard, dragging -----------------------------------------------------------------------
function pointer() {
  grid.addEventListener('click', e => {
    const c = e.target.closest('[data-uri]'), p = e.target.closest('[data-pile]'), g = e.target.closest('[data-ir]'), r = e.target.closest('[data-resto]');
    if (r) { const x = r.closest('.mz-resto')._rest[+r.dataset.resto]; return x.one ? pick(x.t.uri) : filter({pile: x.pile}); }
    if (g) return filter({project: g.dataset.ir, pile: null}); if (p) return filter({pile: Board.sections().flatMap(s => s.items).find(i => i.pile?.key === p.dataset.pile)?.pile || null});
    if (c) { if (phone.matches && V.sel.size === 1 && V.sel.has(c.dataset.uri)) return look(); pick(c.dataset.uri, {add: e.ctrlKey || e.metaKey, range: e.shiftKey}); }
  });
  grid.addEventListener('dblclick', e => { const c = e.target.closest('[data-uri]'); if (c && !D.day) open(c.dataset.uri); });
  grid.addEventListener('contextmenu', e => { const c = e.target.closest('[data-uri]'); if (!c || phone.matches) return; e.preventDefault(); if (!V.sel.has(c.dataset.uri)) pick(c.dataset.uri); more({x: e.clientX, y: e.clientY}); });
  $('.col-izq', root).addEventListener('contextmenu', e => { const b = e.target.closest('[data-pr]'); if (b?.dataset.pr && b.dataset.pr !== 'none') { e.preventDefault(); projectMenu(e, b.dataset.pr); } });
  let band = null; // rubber band from any empty spot of the table
  lz.addEventListener('pointerdown', e => {
    if (e.button || phone.matches || e.target.closest('[data-uri],[data-pile],button,a,.nf,.mz-idea,input') || e.offsetX > lz.clientWidth) return;
    const keep = e.ctrlKey || e.shiftKey ? new Set(V.sel) : new Set(); if (!keep.size) clear();
    band = {x: e.clientX, y: e.clientY + lz.scrollTop, keep, node: null}; lz.setPointerCapture(e.pointerId);
  });
  lz.addEventListener('pointermove', e => {
    if (!band) return; const y0 = band.y - lz.scrollTop; if (!band.node) { if (Math.hypot(e.clientX - band.x, e.clientY - y0) < 6) return; band.node = el('<i class="mz-goma"></i>'); lz.parentElement.append(band.node); }
    const r = lz.getBoundingClientRect(), a = [Math.min(band.x, e.clientX), Math.min(y0, e.clientY), Math.max(band.x, e.clientX), Math.max(y0, e.clientY)];
    Object.assign(band.node.style, {left: a[0] - r.left + 'px', top: a[1] - r.top + 'px', width: a[2] - a[0] + 'px', height: a[3] - a[1] + 'px'});
    if (e.clientY > r.bottom - 60) lz.scrollTop += 12; else if (e.clientY < r.top + 90) lz.scrollTop -= 12;
    V.sel = new Set([...band.keep, ...Board.within(...a)]); Board.select();
  });
  const done = () => { if (!band) return; band.node?.remove(); if (band.node) { V.focus = V.anchor = [...V.sel][0] || null; Panel.draw(); float(); } band = null; };
  lz.addEventListener('pointerup', done); lz.addEventListener('pointercancel', done);
}
// What the agents did and undoing it (changes_api.js) is fetched the first time it is asked for.
const changes = use => import('/ui/changes_api.js').then(use).catch(e => console.error('changes', e));
/** The agents' work since the end of the day on screen, in the project or app being looked at. */
const since = () => { const to = dateOf(addDays(D.day, 1)).getTime() / 1000, p = V.project && V.project !== 'none' ? D.pby.get(V.project) : null; return {to, name: p ? p.title : V.app ? appName(D.apps.get(V.app)?.name || V.app) : '', select: p ? {project: p.own ? 'p:' + p.id : p.title, to} : V.app ? {app: V.app, to} : null}; };
function keys() {
  document.addEventListener('keydown', e => {
    if (root.hidden || menuOpen() || document.querySelector('.mz-rev,.mz-dlg,dialog[open],.h-vistazo,[data-hoard-open]')) return;
    const f = e.target.closest?.('input,textarea,select,[contenteditable]'); if (f) { if (e.key === 'Escape') f.blur(); if (e.key === 'Enter' && f.matches('.nom')) f.blur(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.altKey) { e.preventDefault(); changes(m => e.shiftKey ? m.redoLast() : m.undoLast({own: D.did.at(-1)})); return; }
    if (e.target.closest?.('.pista,.nf,.col-der,.col-izq,.mz-herr,.mz-top,.mz-est') && e.key !== 'Escape') { if (e.key === ' ' && e.target.matches?.('.nf')) { e.preventDefault(); Night.review(e.target._x); } if (e.target.closest('.nf') && !e.target.closest('button')) { const n = e.target.closest('.nf'), k = e.key.toLowerCase(); if (k === 'a' || k === 'x') { e.preventDefault(); $(`[data-n=${k === 'a' ? 'si' : 'no'}]`, n).click(); } else if (k === 'enter') { e.preventDefault(); Night.review(n._x); } else if (k === 'j' || k === 'arrowdown' || k === 'k' || k === 'arrowup') { e.preventDefault(); const l = $$('.nf', root), i = l.indexOf(n) + (k === 'j' || k === 'arrowdown' ? 1 : -1); if (l[i]) l[i].focus(); else if (i > 0) { const u = Board.order()[0]; if (u) { pick(u); Board.reveal(u); } } } } return; }
    const k = e.key, mod = e.ctrlKey || e.metaKey;
    if (/^Arrow|^Home$|^End$/.test(k) && !e.altKey) { e.preventDefault(); const u = Board.next(V.focus || [...V.sel][0], k); if (u) { if (e.shiftKey) pick(u, {range: true}); else pick(u); Board.reveal(u); } return; }
    if (mod && k.toLowerCase() === 'a') { e.preventDefault(); V.sel = new Set(shown().map(t => t.uri)); Board.select(); Panel.draw(); float(); return; }
    if (mod && k.toLowerCase() === 'f' || k === '/') { e.preventDefault(); find(); return; }
    if (mod || e.altKey) return;
    if (k === 'Escape') { if (V.sel.size) clear(); else if (V.pile || V.q) filter({pile: null, q: ''}); else if (D.day) goTo(null); return; }
    const l = chosen(); if (!l.length) return; const hit = {' ': 'look', Enter: 'open', p: 'ask', l: 'move', b: 'tray', e: 'order', F2: 'title', Delete: 'hide'}[k] || {P: 'ask', L: 'move', B: 'tray', E: 'order'}[k]; const a = hit && acts().find(x => x.id === hit);
    if (a?.when(l)) { e.preventDefault(); a.go($(`.mz-flot [data-f=${a.id}]`, root)); }
  });
}
export function find(text) { const h = $('.mz-herr', root); let i = $('.mz-busca', h); if (!i) { i = el(`<input class="h-campo mz-busca" data-queda type="search" placeholder="${tr('Filtrar la mesa', 'Filter the desk')}" style="width:190px;height:26px;flex:none">`); h.insertBefore(i, $('.crece', h)); h._h = ''; i.oninput = () => { V.q = i.value; clearTimeout(find.t); find.t = setTimeout(() => { V.pile = null; left(); Board.draw(); empty(); lz.scrollTop = Math.min(lz.scrollTop, grid.offsetTop - 80); }, 120); }; i.onblur = () => { if (!i.value) { i.remove(); h._h = ''; } bar(); }; i.onkeydown = e => { if (e.key === 'Escape') { i.value = ''; i.oninput(); i.blur(); } if (e.key === 'Enter' || e.key === 'ArrowDown') { e.preventDefault(); const u = Board.order()[0]; if (u) { pick(u); Board.reveal(u); } } }; } if (text !== undefined) { i.value = text; i.oninput(); } i.focus(); }
function drops() {
  let lit = null; const light = n => { if (lit !== n) { lit?.classList.remove('cae'); n?.classList.add('cae'); lit = n; } }, ours = e => e.dataTransfer && [...e.dataTransfer.types].includes('application/x-hoard-thing');
  let dragged = [];
  document.addEventListener('dragstart', e => { const c = e.target.closest?.('#mz [data-uri]'); if (!c) return; const u = c.dataset.uri; dragged = V.sel.has(u) ? [...V.sel] : [u]; if (!V.sel.has(u)) pick(u); for (const x of dragged) Board.cellOf(x)?.classList.add('lleva'); });
  document.addEventListener('dragend', () => { light(null); $$('.lleva', root).forEach(n => n.classList.remove('lleva')); dragged = []; });
  const target = e => { const pr = e.target.closest?.('[data-pr]'); if (pr && pr.dataset.pr) return pr; const c = e.target.closest?.('.mz-cel[data-uri],.mz-lf[data-uri]'); if (c && !dragged.includes(c.dataset.uri)) return c; if (V.view !== 'list' && Board.byProject()) { const g = grid.getBoundingClientRect(), y = e.clientY - g.top; if (e.clientX > g.left - 20 && e.clientX < g.right + 20) return $$('.mz-zona', grid).find(z => { const r = z.getBoundingClientRect(); return e.clientY >= r.top && e.clientY <= r.bottom; }) || null; } return null; };
  root.addEventListener('dragover', e => { if (!ours(e) || D.day) return; const t = target(e); light(t); if (t) { e.preventDefault(); e.dataTransfer.dropEffect = 'link'; } });
  root.addEventListener('dragleave', e => { if (!root.contains(e.relatedTarget)) light(null); });
  root.addEventListener('drop', e => {
    if (!ours(e)) return; const t = target(e); light(null); if (!t) return; e.preventDefault(); e.stopPropagation();
    const list = (G?.dragData(e) || []).map(x => x.uri).filter(Boolean), uris = list.length ? list : dragged; if (!uris.length) return;
    if (t.dataset.uri) onto(uris, t.dataset.uri, {x: e.clientX, y: e.clientY}); else { const id = t.dataset.pr ?? t.dataset.zona, pid = id === 'none' ? null : id; if (uris.some(u => (D.by.get(u)?.pid ?? null) !== pid)) place(uris, pid); }
  });
}
// One thing dropped on another: what its app can do with it, or a project for both.
async function onto(uris, target, at) {
  const t = D.by.get(target), one = uris.length === 1 && D.by.get(uris[0]); let routes = [];
  if (one) { const r = await api(`/api/materials/routes?uri=${encodeURIComponent(one.uri)}&into=${encodeURIComponent(target)}`); routes = r.ok ? r.routes || [] : []; }
  const both = [...uris, target];
  menu(at, [...routes.slice(0, 5).map(r => ({label: L(r.does), icon: r.to.split('/')[0], detail: r.steps?.length > 1 ? r.steps.map(s => appName(s.app_name || s.app)).join(', ') : '', run: async () => { if (await convert(one, r, {into: target})) notice(tr('En marcha', 'Under way')); }})), ...(routes.length ? ['-'] : []),
    ...(t.pid ? [{label: tr(`Llevar a «${D.pby.get(t.pid).title}»`, `Move to “${D.pby.get(t.pid).title}”`), icon: 'move', run: () => place(uris, t.pid)}] : []), {label: tr('Juntar en un proyecto nuevo', 'Gather in a new project'), icon: 'folder', run: async () => { const v = await ask(tr('Proyecto nuevo', 'New project'), [{name: 'title', label: tr('Nombre', 'Name'), value: t.title}], {ok: tr('Crear', 'Create')}); if (v) newProject(v.title, both); }}]);
}
function widths() {
  try { for (const k of ['izq', 'der']) { const w = +localStorage.getItem('hub.w.' + k); if (w && !phone.matches && innerWidth > 1240) document.documentElement.style.setProperty('--' + k, w + 'px'); } } catch (_) { /* default widths */ }
  for (const h of $$('.tira', root)) { const k = h.dataset.ancho; h.onpointerdown = e => { h.setPointerCapture(e.pointerId); h.classList.add('on'); }; h.onpointermove = e => { if (!h.classList.contains('on')) return; const w = Math.round(Math.max(k === 'izq' ? 160 : 260, Math.min(k === 'izq' ? 360 : 560, k === 'izq' ? e.clientX : innerWidth - e.clientX))); document.documentElement.style.setProperty('--' + k, w + 'px'); try { localStorage.setItem('hub.w.' + k, w); } catch (_) { /* session only */ } }; h.onpointerup = () => { h.classList.remove('on'); Board.draw(); Time.draw(); }; h.ondblclick = () => { document.documentElement.style.removeProperty('--' + k); try { localStorage.removeItem('hub.w.' + k); } catch (_) { /* nothing stored */ } Board.draw(); }; }
}
// What Ctrl K sees: the chosen things and the Desk's own actions.
function hook() {
  const g = window.hoardGestures || (window.hoardGestures = {});
  g.off = [...(Array.isArray(g.off) ? g.off : []), 'search']; // the memory answers through palette.js, with more to say about each hit
  g.ctrlK = true; // the Hub has one palette: this one, with every command of the older one inside (palette.js)
  g.selection = () => root.hidden ? other.selection() : [...V.sel];
  // What Ctrl K finds is shown on the table; what is already chosen opens in its app.
  g.open = t => { if (!root.hidden && !V.sel.has(t.uri) && D.by.has(t.uri)) go(t.uri); else open(t.uri); return true; };
  g.actions = () => root.hidden ? other.actions() : acts().filter(a => !['look', 'open', 'ask', 'tray'].includes(a.id)).map(a => ({id: 'desk:' + a.id, title: a.title, icon: a.icon, keys: a.keys, when: () => a.when(chosen()), run: () => a.go()})).concat({id: 'desk:days', title: {es: 'Ver otro día', en: 'See another day'}, icon: 'clock', when: noDays, run: () => days(true)});
}
