// The Hub's frame: sections on top, the machine at the bottom, and the older screens loaded when one is opened.
import {$, $$, api, appName, el, esc, icon, L, lang, mark, menu, notice, num, phone, tr, write} from '/ui/desk_text.js';
import {view} from '/api/family/motion.js';
import {D, on, V} from '/ui/desk_data.js';
import * as Desk from '/ui/desk.js';
import * as Line from '/ui/connection.js';
import * as Agenda from '/ui/agenda.js';

const LOGO = '<svg class="logo" viewBox="0 0 17 17" aria-hidden="true" fill="currentColor"><path d="M2 2h3.200v13H2zM6.900 7h3.200v3H6.900zM11.800 2H15v13h-3.200z"/></svg>';
export const SECTIONS = [
  {id: 'mesa', href: '#mesa', icon: 'shelves', name: ['Mesa', 'Desk']},
  {id: 'agenda', href: '#hub/today', icon: 'deadline', name: ['Agenda', 'Calendar'], routes: ['today']},
  {id: 'map', href: '#map', icon: 'map', name: ['Mapa', 'Map'], routes: ['map']},
  {id: 'orders', href: '#orders', icon: 'orders', name: ['Órdenes', 'Orders'], routes: ['making', 'orders']},
  {id: 'projects', href: '#hub/projects', icon: 'agora', name: ['Ágora', 'Agora'], routes: ['projects', 'project', 'agora']},
  {id: 'communication', href: '#hub/pending_decisions', icon: 'bell', name: ['Avisos', 'Inbox'], routes: ['communication', 'pending_decisions', 'summaries', 'changes', 'notify', 'mailgate', 'chats', 'purchases', 'search', 'refs']},
  {id: 'apps', href: '#hub/apps', icon: 'apps', name: ['Apps', 'Apps'], routes: ['apps', 'can', 'app_host']},
  {id: 'automation', href: '#hub/shortcuts', icon: 'bolt', name: ['Automatizar', 'Automate'], routes: ['automation', 'shortcuts', 'jobs', 'rules', 'work', 'flows', 'taste', 'prose']},
  {id: 'system', href: '#hub/home', icon: 'chip', name: ['Sistema', 'System'], routes: []},
];
const route = () => /^#orders\b/.test(location.hash) ? 'making' : /^#map(\?|$)/.test(location.hash) ? 'map' : /^#(hub\/|agora)/.test(location.hash) || /^#agora/.test(location.hash) ? (/^#agora/.test(location.hash) ? 'agora' : /^#hub\/([a-z_]+)/.exec(location.hash)?.[1] || 'home') : 'mesa';
// On a phone what opens Faustus is not here until it is used: what is asked out loud, or from the palette, brings it and is asked then.
addEventListener('hoard:copilot-ask', async e => {
  if (window.__hoardCopilotLauncher) return; e.preventDefault(); notice(tr('Abriendo Faustus', 'Opening Faustus')); await loadSystem();
  if (window.__hoardCopilotLauncher) dispatchEvent(new CustomEvent('hoard:copilot-ask', {cancelable: true, detail: e.detail})); else notice(tr('Faustus no contesta ahora', 'Faustus does not answer now'), null, {bad: true});
});
// Copies of voice.js from before the Hub kept it look for this cookie, the same for every app of a machine: they stay quiet.
document.cookie = 'hoard-hold=1; path=/; max-age=31536000; SameSite=Lax';
export const section = (r = route()) => r === 'mesa' ? 'mesa' : SECTIONS.find(s => s.routes?.includes(r))?.id || 'system';
const badges = {};
export function badge(id, n, on = true) { const v = n ? String(n) : ''; if (badges[id]?.v === v) return; badges[id] = {v, on}; $$(`[data-cuenta="${id}"]`).forEach(b => { b.textContent = v; b.classList.toggle('on', on); }); }

// Past the bars, to the content of the view on screen: each one draws its own.
$('.hub-skip').onclick = event => {
  event.preventDefault(); const to = [$('.mz-grid'), $('#hub-content'), ...$$('main')].find(n => n?.getBoundingClientRect().height); if (!to) return;
  if (!to.hasAttribute('tabindex')) to.tabIndex = -1; to.focus(); if (to.id === 'hub-content') to.scrollIntoView();
};

function frame() {
  const now = section(), c = s => `<span class="cuenta ${badges[s.id]?.on ? 'on' : ''}" data-cuenta="${s.id}">${badges[s.id]?.v || ''}</span>`;
  $('#bar').innerHTML = `<a class="logo-a" href="#mesa" aria-label="${tr('Mesa', 'Desk')}">${LOGO}</a><h1 class="solo-m">${esc(tr(...SECTIONS.find(s => s.id === now).name))}</h1><nav class="mz-secc" aria-label="${tr('Secciones', 'Sections')}">${SECTIONS.map(s => `<a href="${s.href}" ${s.id === now ? 'aria-current="page"' : ''}>${esc(tr(...s.name))}${c(s)}</a>`).join('')}</nav>
  <button type="button" class="h-btn hacer" id="hub-global-search">${icon('search')}<span class="crece corta">${tr('Hacer, ir o buscar', 'Do, go or find')}</span><span class="h-tecl">Ctrl K</span></button>
  <div class="fin"><button type="button" class="h-btn h-btn-0 h-btn-i no-m" id="hub-talk" data-hoard-talk hidden aria-label="${tr('Hablar', 'Talk')}" title="${tr('Mantén pulsado y habla', 'Hold and talk')}">${icon('mic')}</button><span id="sphere-slot"></span><button type="button" class="h-btn h-btn-0 h-btn-i solo-m" id="m-search" aria-label="${tr('Buscar', 'Search')}">${icon('search')}</button><button type="button" class="h-btn h-btn-0 h-btn-i" id="hub-faustus" data-hoard-hold aria-label="Faustus" title="${tr('Preguntar a Faustus', 'Ask Faustus')}">${icon('ask')}</button><button type="button" class="h-btn h-btn-0 h-btn-i no-m" id="hub-theme" aria-label="${tr('Cambiar entre oscuro y claro', 'Switch between dark and light')}" title="${tr('Oscuro o claro', 'Dark or light')}">${icon('theme')}</button><button type="button" class="h-btn h-btn-0 h-btn-s no-m" id="hub-lang" title="Idioma / Language">${lang() === 'es' ? 'EN' : 'ES'}</button><a class="h-btn h-btn-0 h-btn-i no-m" href="#hub/help" aria-label="${tr('Ajustes', 'Settings')}" title="${tr('Ajustes', 'Settings')}">${icon('gear')}</a></div>`;
  $('#nav-m').innerHTML = ['mesa', 'agenda', 'communication', 'projects'].map(id => { const s = SECTIONS.find(x => x.id === id); return `<a href="${s.href}" ${id === now ? 'aria-current="page"' : ''}>${icon(s.icon)}<span>${esc(tr(...s.name))}</span>${c(s)}</a>`; }).join('') + `<button type="button" id="m-more" ${['map', 'orders', 'apps', 'automation', 'system'].includes(now) ? 'aria-current="page"' : ''}>${icon('more')}<span>${tr('Más', 'More')}</span></button>`;
  if (!loading) early();
  if (now === 'mesa' && !loading) try { $('#sphere-slot').style.minWidth = (+localStorage.getItem('hub.sphere.w') || 0) + 'px'; } catch (_) { /* no storage */ }
  $('#hub-faustus').addEventListener('pointerdown', () => void loadSystem(), {once: true});      // it comes while the finger is still down, or while one talks
  $('#hub-faustus').onclick = async e => { const b = e.currentTarget; await loadSystem(); const own = $('.hoard-copilot-toggle'); if (own?.getAttribute('aria-expanded') === 'true') own.click(); else dispatchEvent(new CustomEvent('hoard:copilot-open', {detail: {trigger: b}})); };
  $('#hub-global-search').onclick = $('#m-search').onclick = palette; $('#hub-theme').onclick = () => theme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  $('#hub-lang').onclick = () => speak(lang() === 'es' ? 'en' : 'es', true);
  $('#m-more').onclick = e => menu(e.currentTarget, [...SECTIONS.filter(s => ['map', 'orders', 'apps', 'automation', 'system'].includes(s.id)).map(s => ({label: tr(...s.name), icon: s.icon, detail: badges[s.id]?.v, run: () => { location.hash = s.href; }})), window.hoardAway && {label: tr('Viaje', 'Trip'), icon: 'place', run: () => { location.hash = '#hub/travel'; }}, {label: tr('Modo', 'Mode'), icon: 'mode', run: () => modes($('#m-more'))}, {label: tr('Ajustes', 'Settings'), icon: 'gear', run: () => { location.hash = '#hub/help'; }}, {label: document.documentElement.dataset.theme === 'light' ? tr('Oscuro', 'Dark') : tr('Claro', 'Light'), icon: 'theme', run: () => $('#hub-theme').onclick()}, {label: lang() === 'es' ? 'English' : 'Español', icon: 'text', run: () => $('#hub-lang').onclick()}]);
}
/** The sphere is in the bar from the first moment, on every page: what draws it for good comes with the older screens. */
async function early() {
  let name = ''; try { name = localStorage.getItem('hub.sphere.name') || ''; } catch (_) { /* no storage */ }
  if (!name) { const r = await api('/api/spheres'), s = (r.spheres || []).find(x => x.id === r.active); name = s ? L(s.name) : ''; try { if (name) localStorage.setItem('hub.sphere.name', name); } catch (_) { /* this page only */ } }
  const slot = $('#sphere-slot'); if (!name || !slot || slot.childElementCount) return;
  const b = el(`<button type="button" class="chip btn sphere-chip" id="sphere-early" aria-haspopup="menu"><b>${esc(name)}</b><span class="hint">▾</span></button>`); b.onclick = async () => { await loadSystem(); await window.HubSpheres?.refresh(); $('#sphere-chip')?.click(); }; slot.append(b);
}
/** The mode, for a phone: its bar has no room for it. */
async function modes(at) {
  await loadSystem(); const m = window.HubModes; if (!m) return; if (!m.list().length) await m.refresh();
  menu(at, [{head: tr('Modo', 'Mode')}, ...m.list().map(x => ({label: L(x.name), icon: x.id === m.active() ? 'check' : 'mode', run: () => m.set(x.id)}))]);
}
/** One language for the whole Hub: it is kept there, and every open page takes it. */
async function speak(next, mine = false) {
  if (!next || next === lang()) return; try { localStorage.setItem('hub.lang', next); } catch (_) { /* this page only */ }
  if (mine) await api('/api/language', {language: next}); location.reload();
}
function current() {
  const now = section(); $('#bar h1').textContent = tr(...SECTIONS.find(s => s.id === now).name);
  $$('#bar .mz-secc a').forEach((a, i) => SECTIONS[i].id === now ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  $$('#nav-m a').forEach(a => a.getAttribute('href') === SECTIONS.find(s => s.id === now).href ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  ['map', 'orders', 'apps', 'automation', 'system'].includes(now) ? $('#m-more').setAttribute('aria-current', 'page') : $('#m-more').removeAttribute('aria-current');
}
/** The microphone, where there is something to listen with. On a phone it is the key of the edge. */
function hears() {
  const show = () => window.hoardGestures?.canDictate?.().then(on => { $('#hub-talk').hidden = !on; }, () => {});
  if (window.hoardGestures?.canDictate) show(); else document.addEventListener('hoard-gestures', show, {once: true});
}
// What the older screens put in their own header (the sphere, the mode) moves up here.
function headerSlots() { const bar = $('#sphere-slot'), own = $$('.top-actions .facet-slot'); if (own.length) $('#sphere-early')?.remove(); for (const n of $$('.top-actions .facet-slot')) bar.append(n); bar.style.minWidth = ''; if (section() === 'mesa') requestAnimationFrame(() => { try { localStorage.setItem('hub.sphere.w', bar.offsetWidth); } catch (_) { /* this page only */ } }); }
function palette() { const g = Desk.gestures(); if (g?.palette) g.palette({}); else window.HubPalette?.open(); }
const sees = matchMedia('(prefers-color-scheme: light)');
sees.addEventListener('change', () => { try { if (localStorage.getItem('hub.theme.auto') === '1') view(() => dress('system')); } catch (_) { /* it stays */ } });
/** 'dark', 'light' or 'system'. The desktop windows are told: their glass and their menus go with it. */
export const theme = next => { if (window.hoardWindow) api('/api/outside', {theme: next}).catch(() => {}); return view(() => dress(next)); };      // from dark to light in a blink, not at a stroke
function dress(next) {
  const own = next !== 'system', light = own ? next === 'light' : sees.matches, d = document.documentElement; if (light) { d.dataset.theme = d.dataset.hubTheme = 'light'; } else { d.dataset.theme = 'dark'; delete d.dataset.hubTheme; }
  try { localStorage.setItem('hub.theme.auto', own ? '0' : '1'); localStorage.setItem('hub.theme', light ? 'light' : 'dark'); } catch (_) { /* this page only */ }
  $('meta[name="theme-color"]').content = light ? '#ececea' : '#212120'; dispatchEvent(new CustomEvent('hub:theme', {detail: {theme: light ? 'light' : 'dark'}})); dispatchEvent(new Event('resize'));
}

// -- status bar: small, and only speaks up when there is something to do ---------------------------------
const M = {apps: null, mem: null, att: []};
/** Faustus, wherever it runs: its light, one word, and where it answers. */
function faustus() {
  const f = M.apps?.faustus; if (!f || f.available === false && !f.url) return null; const p = M.apps.placement || {}, far = p.location === 'sparks', node = p.node || 'Spark';
  const on = far ? f.remote_state === 'running' : f.reachable, busy = p.moving || far && f.remote_state === 'starting' || !far && !f.reachable && f.listening;
  const word = p.moving ? tr('trasladándose', 'moving') : on ? tr('en marcha', 'running') : far ? f.remote_state === 'starting' ? tr('arrancando', 'starting') : tr('no responde', 'not answering') : f.listening ? tr('ocupado', 'busy') : tr('apagado', 'off');
  return {f, far, node, on, busy, word, url: far ? f.remote_url : f.url};
}
let late = 0, reading = false;
async function machine() {
  if (reading) { machine.again = true; return; } reading = true;
  try { await look(); } finally { reading = false; } if (machine.again) { machine.again = false; clearTimeout(machine.t); machine.t = setTimeout(machine, 1500); }      // many apps start at once: one reading at a time
}
async function look() {
  const [a, m] = await Promise.all([api('/api/apps?brief=1'), api('/api/memory')]);
  if (a.ok !== false && a.apps) { M.apps = a; const f = a.faustus, was = D.faustus; if (f) D.faustus = !!(f.reachable || f.listening || f.remote_state === 'running'); if (D.faustus && was === false) import('/ui/desk_data.js').then(m => m.loadNight()); } if (m.ok !== false) M.mem = m; status();
  late = a.status_stale ? late + 1 : 0; if (late && late < 5) setTimeout(machine, 400 * late);      // the last look; the new one is coming
}
async function attention() { const r = await api('/api/today/home?block=attention'); trouble(r.blocks?.attention || r.attention || r); }
function trouble(b) { M.att = (b.items || []).filter(x => x && (x.text || x.title || x.name)); status(); }
const fault = x => L(x.brief) || (x.name && L(x.text) ? `${appName(x.name)}: ${L(x.text)}` : L(x.text) || x.title || x.name);      // in one line: who, what, and what to do
addEventListener('hub:attention', e => trouble(e.detail));      // a page has just read the same list
function status() {
  const list = M.apps?.apps || [], real = list.filter(a => a.id !== 'hub' && !a.alias_of), up = real.filter(a => a.state === 'running' && !a.asleep).length, n = Desk.shownNow() ? D.things.length : 0, job = D.jobs.filter(j => j.state === 'running'), night = D.night;
  const gb = v => num(v / 1024, v < 102400 ? 1 : 0), gpus = M.mem?.gpus || M.mem?.cards || [], used = gpus.reduce((s, g) => s + (g.used_mb || g.used || 0), 0), total = gpus.reduce((s, g) => s + (g.total_mb || g.total || 0), 0);
  const turn = !night || night.enabled === false ? '' : ['working', 'planning'].includes(night.state) ? night.waits ? tr('Turno de noche en espera', 'Night turn waiting') : tr('Turno de noche en marcha', 'Night turn under way') : ['skipped', 'stopped'].includes(night.state) && night.ready_at * 1000 > Date.now() ? night.state === 'skipped' ? tr('Esta noche descansa', 'It rests tonight') : tr('Turno de noche parado', 'Night turn stopped') : night.window?.start ? tr('Turno de noche a la ', 'Night turn at ') + night.window.start.replace(/^0/, '') : '';
  const fz = faustus();
  const h = [Line.line(), n ? `<span class="no-m">${num(n)} ${tr('cosas', 'things')}</span>` : '', `<button type="button" data-e="jobs">${job.length ? `<span class="vu h-prog" style="--v:${(job.reduce((s, j) => s + (j.done || 0) / (j.total || 1), 0) / job.length).toFixed(3)};--hasta:1"></span>${job.length} ${tr('en marcha', 'under way')}` : tr('Nada en marcha', 'Nothing under way')}</button>`, '<span class="crece"></span>',
    M.att.length ? `<button type="button" class="toca" data-e="att">${M.att.length === 1 ? esc(fault(M.att[0])) : `${M.att.length} ${tr('averías', 'faults')}`}</button>` : '', turn ? `<button type="button" data-e="night">${icon('moon')}${esc(turn)}</button>` : '',
    fz ? `<button type="button" data-e="faustus" title="Faustus, ${esc(fz.word)}"><i class="luz ${fz.on ? 'si' : fz.busy ? 'va' : ''}"></i>Faustus${fz.on ? '' : ` ${esc(fz.word)}`}</button>` : '',
    total ? `<a href="#hub/resources">${tr('Gráficas', 'GPUs')}<span class="h-prog h-neutro" style="--v:${used / total}"></span>${gb(used)} ${tr('de', 'of')} ${gb(total)} GB</a>` : '', real.length ? `<a href="#hub/apps">${up} ${tr('de', 'of')} ${real.length} ${tr('apps en marcha', 'apps running')}</a>` : ''].join('');
  write($('#est-hub'), h);
}
/** Trying again from the bar what an app failed at. */
async function again(x) { const r = await api(x.act.path, x.act.body || {}); notice(r.ok === false ? r.error || 'error' : tr('Se vuelve a intentar', 'Trying again'), null, {bad: r.ok === false}); attention(); }
async function statusClick(e) {
  const b = e.target.closest('[data-e]'); if (!b) return; const a = b.dataset.e;
  if (a === 'off') return Line.open(b);
  if (a === 'jobs') { const l = D.jobs.slice(0, 10); menu(b, [...(l.length ? l.map(j => ({label: D.by.get(j.from?.uri)?.title ? j.title : j.title, icon: (j.to || 'data').split('/')[0], detail: {running: tr('en marcha', 'under way'), done: tr('hecho', 'done'), failed: tr('falló', 'failed')}[j.state] || tr('te espera', 'needs you'), run: () => j.result?.uri ? Desk.go(j.result.uri) : location.hash = '#hub/flows'})) : [{label: tr('Todavía no has encargado nada', 'Nothing ordered yet'), disabled: true}]), '-', {label: tr('Ver todos los encargos', 'See all errands'), icon: 'open', run: () => { location.hash = '#hub/flows'; }}]); }
  else if (a === 'faustus') {
    const z = faustus(); if (!z) return; const old = how => async () => { await loadSystem(); window.hubFaustus?.(how); };
    let port = ''; try { port = new URL(z.url).port; } catch (_) { /* no address yet */ }
    menu(b, [{head: `Faustus ${z.word}${z.far ? tr(' en ', ' on ') + z.node : ''}${z.on && port ? `, :${port}` : ''}`}, {label: tr('Abrir Faustus', 'Open Faustus'), icon: 'open', disabled: !z.on && !z.busy, run: () => window.open(z.url, '_blank', 'noopener')},
      ...(z.far ? [] : z.on || z.busy ? [{label: tr('Parar Faustus', 'Stop Faustus'), icon: 'x', disabled: !z.f.stoppable, run: old('stop')}] : [{label: tr('Arrancar Faustus', 'Start Faustus'), icon: 'bolt', disabled: !z.f.startable, run: old('start')}]),
      '-', {label: z.far ? tr('Traerlo a este PC…', 'Bring it to this PC…') : tr('Llevarlo a una Spark…', 'Take it to a Spark…'), icon: 'move', run: () => { location.hash = '#hub/resources'; }}]);
  }
  else if (a === 'att') menu(b, M.att.slice(0, 8).map(x => ({label: fault(x), mark: x.app || 'hub', run: x.act?.path && x.brief ? () => again(x) : () => { location.hash = x.href || '#hub/home'; }})).concat(['-', {label: tr('Abrir Averías', 'Open Faults'), icon: 'chip', run: () => { location.hash = '#hub/faults'; }}]));
  else if (a === 'night') { const p = await api('/api/night/plan'), nx = p.next || p.plan?.next || {}; const act = (x, t) => async () => { const r = await api('/api/night/tonight', {action: x}); notice(r.ok ? t : r.error || r.detail || 'error', null, {bad: !r.ok}); const m = await import('/ui/desk_data.js'); m.loadNight(); }; const w = D.night?.window || {}; menu(b, [{head: w.start ? `${w.start} ${tr('a', 'to')} ${w.end}` : ''}, {label: tr('Empezar ahora', 'Start now'), icon: 'moon', run: act('start', tr('Turno en marcha', 'Turn under way'))}, nx.skipped ? {label: tr('Trabajar esta noche', 'Work tonight'), icon: 'check', run: act('resume', tr('Esta noche trabaja', 'It works tonight'))} : {label: tr('Descansar esta noche', 'Rest tonight'), icon: 'x', run: act('skip', tr('Esta noche descansa', 'It rests tonight'))}, ...(['working', 'planning'].includes(D.night?.state) ? [{label: tr('Parar', 'Stop'), icon: 'x', run: act('stop', tr('Turno parado', 'Turn stopped'))}] : [])]); }
}

// -- the older screens ---------------------------------------------------------------------------------------
let loading = null;
$('#sys').dataset.espera = tr('Abriendo', 'Opening');      // said while the older screens come: on a phone's network that is seconds
const SCRIPTS = ['pulse.js', 'discovery.js', 'app.js', 'placement.js', 'automation_form.js', 'family.js', 'facets.js', 'status.js', 'navigation.js', 'palette.js', 'copilot.js'];
export function loadSystem() {
  return loading ||= (async () => {
    const ready = new Promise(ok => addEventListener('hub:facets-ready', () => setTimeout(ok), {once: true}));
    // Fetched together, run in this order.
    await Promise.all([...SCRIPTS.map(n => '/ui/' + n), '/api/copilot/launcher.js'].map(src => new Promise(ok => { const t = document.createElement('script'); t.src = src; t.async = false; t.onload = t.onerror = ok; document.body.append(t); })));
    await ready; headerSlots(); $('#sys').classList.add('listo');
  })();
}
// The living map (map.js) is there only while it is looked at.
let living = null;
async function map(on) {
  const at = $('#vivo'); at.hidden = !on; if (!on) { living?.close(); living = null; return; }
  document.title = tr('Mapa', 'Map') + ' · Hoard Hub'; const q = new URLSearchParams(location.hash.split('?')[1] || ''), app = q.get('app'), uri = q.get('uri'); if (living) { if (app && living.S.focus !== app) living.open(app, uri); return; }
  if (!$('link[href="/ui/map.css"]')) await new Promise(ok => { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = '/ui/map.css'; l.onload = l.onerror = ok; document.head.append(l); });
  const {mount} = await import('/ui/map.js'); if (route() === 'map' && !living) living = mount(at.firstElementChild, {inside: true, app, uri});
}
function here() {
  if (/^#today\b/.test(location.hash)) history.replaceState(history.state, '', '#hub/' + location.hash.slice(1)); // where the digest used to point
  const r = route(), mesa = r === 'mesa', vivo = r === 'map', agenda = r === 'today'; document.body.dataset.section = section(r);
  $('#sys').hidden = mesa || vivo || agenda; Desk.show(mesa); Agenda.show(agenda); map(vivo); current(); status();
  if (mesa) document.title = tr('Mesa', 'Desk') + ' · Hoard Hub'; else if (agenda) document.title = tr('Agenda', 'Calendar') + ' · Hoard Hub'; else if (!vivo) loadSystem();
  const making = r === 'making'; if (making) { $('#sys').hidden = true; document.title = tr('Órdenes', 'Orders') + ' · Hoard Hub'; } orders(making);
}
let od = null;
async function orders(yes) { // the page of orders: loaded the first time it is opened
  if (!od) { if (!yes) return; od = import('/ui/order_desk.js').then(async m => { const host = el('<main id="od" hidden></main>'); $('#mz').after(host); await m.mount(host); return m; }); }
  (await od).show(route() === 'making');
}
export function boot() {
  window.hubSetTheme = theme;
  document.documentElement.lang = lang(); frame(); hears(); $('#est').onclick = statusClick; Desk.mount($('#mz')); Agenda.mount($('#ag')); here();
  addEventListener('hashchange', here); addEventListener('popstate', here);
  on('ordered', n => badge('orders', n));
  on('things jobs night', status); on('machine', () => { clearTimeout(machine.t); machine.t = setTimeout(machine, 400); });
  on('waiting', () => badge('communication', D.waiting?.total || 0, (D.waiting?.expiring || 0) > 0));
  Line.start(status, () => { machine(); import('/ui/desk_data.js').then(m => { m.loadThings(); m.loadDesk(); m.loadNight(); m.loadSummary(); m.loadWaiting(); }); });
  on('language', async () => { const r = await api('/api/language'); if (r.ok) speak(r.language); });
  on('open faustus', () => {}); machine(); attention(); setInterval(() => { if (!document.hidden) machine(); }, 60000); setInterval(() => { if (!document.hidden) attention(); }, 120000);
  addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !window.hoardGestures?.palette && !window.HubPalette) { e.preventDefault(); loadSystem().then(palette); } });
  (window.requestIdleCallback || setTimeout)(() => setTimeout(loadSystem, phone.matches ? 3000 : 1500));      // on a phone, once the Desk has had the line for itself: Notices is one press away
}
boot();
if (window.hoardWindow) api('/api/outside').then(now => { const mine = localStorage.getItem('hub.theme.auto') === '1' ? 'system' : localStorage.getItem('hub.theme') || 'system'; if (now?.ok && now.settings.theme !== mine) return api('/api/outside', {theme: mine}); }).catch(() => {});      // the glass goes with the page
import('/ui/capture.js').then(m => m.hub()).catch(e => console.error('capture', e));
