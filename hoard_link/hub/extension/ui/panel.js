// The side panel: what one already has of the page, Faustus with the pages one shows it, and the tabs Faustus uses. The
// tray at the bottom is the family's own (common/gestures.js): what is dropped here is in every app, and the other way.
import { ask, begin, el, fill, gestures } from './base.js';
import { hub } from '../lib/hub.js';
import { say } from '../lib/words.js';

const { set, lang, hubUrl } = await begin(); const w = say(lang); const $ = (id) => document.getElementById(id);
const COLOURS = { amber: '#e7ad3c', green: '#62b86e', blue: '#5ca0de', pink: '#e0769c' };
const ICONS = { page: 'M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2-2a2.6 2.6 0 0 0-3.7-3.7l-.8.8M9.2 6.800a2.6 2.6 0 0 0-3.7 0l-2 2a2.6 2.6 0 0 0 3.7 3.700l.8-.8', contact: 'M8 2.500a2.700 2.700 0 1 0 0 5.400 2.700 2.700 0 0 0 0-5.400M2.800 13.500c.4-2.700 2.400-4.200 5.200-4.200s4.800 1.500 5.200 4.200', product: 'M2 5l6-3 6 3v6l-6 3-6-3zM2 5l6 3 6-3M8 8v6', table: 'M2.500 3h11v10h-11zM2.500 6.300h11M2.500 9.600h11M6.500 3v10', deck: 'M2 3h12v7.500H2zM8 10.500V13M5.500 13.500h5', document: 'M4 2h5.500L12 4.500V14H4zM9.500 2v2.500H12M6 8h4M6 10.500h4', text: 'M3 3.500h10M3 6.500h10M3 9.500h10M3 12.500h6', image: 'M2.500 3h11v10h-11zM2.800 11.500 6.200 8l2.300 2.300L10.300 8.500l3 3', x: 'M4 4l8 8M12 4l-8 8' };
const NS = 'http://www.w3.org/2000/svg';
function icon(name) { const s = document.createElementNS(NS, 'svg'); s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('class', 'h-ic'); s.setAttribute('aria-hidden', 'true'); const p = document.createElementNS(NS, 'path'); p.setAttribute('d', ICONS[String(name || '').split('/')[0]] || ICONS.document); s.append(p); return s; }
const windowId = (await chrome.windows.getCurrent()).id;
const g = await gestures({ off: ['touch', 'talk', 'back'], prepare: (thing) => thing, selection: undefined }, hubUrl);
const note = (text, more) => g.toast(text, more); const trouble = (error) => note(error.message === 'offline' ? `${w.offline}. ${w.offlineMore}` : error.message || w.failed, { bad: true, ms: 7000 });
$('options').title = w.options; $('options').setAttribute('aria-label', w.options); $('options').onclick = () => chrome.runtime.openOptionsPage();

// ------------------------------------------------------------------------------------------------------------ three parts
const parts = ['here', 'faustus', 'tabs']; let part = 'here';
const strip = document.querySelector('[role=tablist]');
strip.append(...parts.map((name) => el('button', { type: 'button', role: 'tab', id: 'tab-' + name, 'aria-controls': name, onclick: () => show(name) }, w[name])));
strip.addEventListener('keydown', (e) => { const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (!step) return; e.preventDefault(); show(parts[(parts.indexOf(part) + step + 3) % 3]); $('tab-' + part).focus(); });
function show(name) {
  part = name; for (const p of parts) { $(p).hidden = p !== name; const tab = $('tab-' + p); tab.setAttribute('aria-selected', String(p === name)); tab.tabIndex = p === name ? 0 : -1; }
  chrome.storage.session.set({ part: name }); if (name === 'here') here(); else if (name === 'faustus') faustus(); else tabs();
}

// ------------------------------------------------------------------------------------------------------------ this page
let now = null;
/** The page may be read only after a press on the extension or with the site's leave: ask for it on this press if it is missing. */
async function access(tab) {
  try { await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: () => true }); return true; } catch { /* not yet */ }
  try { return await chrome.permissions.request({ origins: [new URL(tab.url).origin + '/*'] }); } catch { return false; }
}
const siteOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } };
async function here(fresh = false) {
  try { now = await ask('page:get', { windowId, fresh }); } catch (error) { trouble(error); return; }
  const box = $('here'); if (!now) { box.replaceChildren(); return; } const { tab, known, quiet } = now; const site = siteOf(tab.url);
  const act = (run) => async () => { try { if (await access(tab)) await run(); } catch (error) { trouble(error); } };
  const head = [el('div.titulo', { title: tab.title }, tab.title || site), el('div.donde', null, site)];
  if (quiet) { fill(box, ...head, el('div.quieto', null, w.quiet[quiet], quiet === 'page' ? null : el('div', null, el('button.h-btn', { type: 'button', onclick: async () => { const { allowed, quiet: list } = await chrome.storage.local.get(['allowed', 'quiet']); await chrome.storage.local.set({ allowed: [...new Set([...(allowed || []), site])], quiet: (list || []).filter((s) => s !== site) }); await ask('settings:changed'); here(true); } }, w.allow(site))))); return; }
  const states = new Map(now.states.map((s) => [s.id, s.state])); const marks = known.marks || []; const things = known.things || [];
  const saved = things.some((t) => t.how === 'saved' && t.app === 'links');
  fill(box, ...head,
    el('div.botones', null, el('button.h-btn.h-btn-1', { type: 'button', onclick: act(() => ask('palette:open', { tabId: tab.id })) }, w.act), el('button.h-btn', { type: 'button', onclick: act(async () => { if (!await ask('highlight', { tabId: tab.id, chosen: true })) note(w.chooseText); }) }, w.highlight),
      saved ? null : el('button.h-btn', { type: 'button', onclick: act(async () => { const out = await ask('save', { tabId: tab.id }); note(w.saved); here(true); return out; }) }, w.save)),
    known.offline ? el('div.h-aviso', null, el('span.h-crece', null, w.offline), el('button.h-btn.h-btn-0.h-btn-s', { type: 'button', onclick: () => here(true) }, w.retry)) : null,
    known.offline ? null : el('h2', null, w.have), known.offline ? null : things.length ? el('div.lista', null, things.map((t) => el('button.h-fila', { type: 'button', ...(t.uri ? { 'data-hoard-thing': t.uri, 'data-hoard-type': t.type, 'data-hoard-title': t.title } : {}), title: t.title, onclick: (e) => { if (e.detail === 2 || e.detail === 0) g.openThing({ uri: t.uri, title: t.title }); else if (t.uri) g.preview(e.currentTarget, { from: e.currentTarget }); } }, icon(t.type), el('b.h-crece', null, t.title), el('small', null, [w.how[t.how], t.app_name].filter(Boolean).join(', '))))) : el('div.linea', null, w.nothing),
    el('h2', null, w.marks, marks.length ? el('small', null, String(marks.length)) : null),
    marks.length ? el('div.lista', null, marks.map((m) => row(m, tab, states.get(m.id)))) : el('div.linea', null, w.noMarks),
    marks.length && !now.allowed ? el('label.siempre', null, el('span.h-crece', { title: w.always(site) }, w.always(site)), el('input.h-int', { type: 'checkbox', onchange: async (e) => { const node = e.currentTarget; node.checked = await chrome.permissions.request({ origins: [new URL(tab.url).origin + '/*'] }).catch(() => false); if (node.checked) { await ask('paint', { tabId: tab.id }).catch(() => {}); here(); } } })) : null);
}
const row = (m, tab, state) => el('button.marca', { type: 'button', style: `--c:${COLOURS[m.color] || COLOURS.amber}`, 'data-lost': state === 'lost', ...(m.uri ? { 'data-hoard-thing': m.uri, 'data-hoard-type': 'quote', 'data-hoard-title': m.text.slice(0, 90) } : {}), onclick: async () => { try { if (!await access(tab)) return; if (!now.states.length) await ask('paint', { tabId: tab.id }); if (!await ask('mark:go', { tabId: tab.id, id: m.id })) note(w.lost); } catch (error) { trouble(error); } } },
  el('i'), el('span', null, m.text), m.note ? el('em', null, m.note) : null, state === 'lost' ? el('small', null, w.lost) : state === 'changed' ? el('small', null, w.changed) : null);

// ------------------------------------------------------------------------------------------------------------ Faustus, with the pages the person shows it
let frame = null; let loadedFrame = false; let waitingAsk = null;
async function faustus() {
  const box = $('faustus'); let pages = []; try { pages = await ask('pages:get'); } catch { /* the worker is starting */ }
  const strip2 = box.querySelector('.ve') || el('div.ve'); const page = await ask('page:get', { windowId }).catch(() => null); const seen = page && pages.some((p) => p.tabId === page.tab.id && p.url === cleanUrl(page.tab.url));
  fill(strip2, pages.length ? null : el('p', null, w.seesNone), ...pages.map((p) => el('div.h-fila', null, el('b.h-crece', { title: p.url }, p.title || p.url), el('small', null, w.chars(p.text.length) + (p.cut ? `, ${w.cut}` : '')), el('button.h-btn.h-btn-0.h-btn-i.h-btn-s', { type: 'button', title: w.stopSeeing, 'aria-label': w.stopSeeing, onclick: () => ask('pages:hide', { url: p.url }) }, icon('x')))),
    el('div.pie', null, page && !page.quiet && !seen ? el('button.h-btn.h-btn-s', { type: 'button', onclick: () => showTo(page.tab) }, w.seeThis) : null, el('button.h-btn.h-btn-0.h-btn-s', { type: 'button', 'aria-haspopup': 'menu', onclick: (e) => others(e.currentTarget, pages) }, w.seeOther)));
  if (!box.contains(strip2)) box.append(strip2);
  if (!frame) {
    frame = el('iframe', { title: 'Faustus', allow: 'clipboard-write; microphone' });
    try { const got = await hub('/api/browser/panel', { method: 'POST', body: { lang, theme: document.documentElement.dataset.theme } }); frame.src = got.url; box.append(frame); } catch { frame = null; if (!box.querySelector('.h-aviso')) box.append(el('div.h-aviso', null, el('span.h-crece', null, w.offline), el('button.h-btn.h-btn-0.h-btn-s', { type: 'button', onclick: (e) => { e.currentTarget.closest('.h-aviso').remove(); faustus(); } }, w.retry))); }
  }
  send(pages);
}
const cleanUrl = (u) => { try { const x = new URL(u); x.username = ''; x.password = ''; if (!/^#!?\//.test(x.hash)) x.hash = ''; return x.href; } catch { return ''; } };
/** The chat is a page of the Hub: it is told which pages it sees, and nothing else goes to it. */
function send(pages) { if (frame && loadedFrame) frame.contentWindow.postMessage({ hoard: 'pages', pages: pages.map(({ url, title, text, cut, total, selection }) => ({ url, title, text, cut, total, selection })) }, hubUrl); }
addEventListener('message', async (e) => {
  if (!frame || e.source !== frame.contentWindow || e.origin !== hubUrl || e.data?.hoard !== 'ready') return; loadedFrame = true; send(await ask('pages:get').catch(() => []));
  if (waitingAsk) { frame.contentWindow.postMessage({ hoard: 'ask', ...waitingAsk }, hubUrl); waitingAsk = null; }
});
async function showTo(tab) { try { if (await access(tab)) await ask('pages:show', { tabId: tab.id }); } catch (error) { trouble(error); } }
async function others(button, pages) {
  document.querySelector('.otras')?.remove(); const list = (await chrome.tabs.query({ windowType: 'normal' })).filter((t) => /^https?:/.test(t.url || '') && !t.incognito && !pages.some((p) => p.url === cleanUrl(t.url)));
  const menu = el('div.h-menu.h-suelto.otras', { role: 'menu', style: `top:${button.getBoundingClientRect().bottom + 4}px` }, list.map((t) => el('button.h-fila', { type: 'button', role: 'menuitem', title: t.url, onclick: () => { menu.remove(); showTo(t); } }, el('span.h-crece', null, t.title || t.url), el('small', null, siteOf(t.url)))));
  if (!list.length) menu.append(el('div.linea', null, w.nothing)); document.body.append(menu); menu.querySelector('button')?.focus();
  const away = (e) => { if (e.type === 'keydown' ? e.key === 'Escape' : !menu.contains(e.target)) { menu.remove(); removeEventListener('pointerdown', away, true); removeEventListener('keydown', away, true); if (e.type === 'keydown') button.focus(); } }; addEventListener('pointerdown', away, true); addEventListener('keydown', away, true);
  menu.addEventListener('keydown', (e) => { const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (!step) return; e.preventDefault(); const all = [...menu.querySelectorAll('button')]; all[(all.indexOf(document.activeElement) + step + all.length) % all.length]?.focus(); });
}
async function asked() {
  const it = await ask('faustus:asked').catch(() => null); if (!it) return; waitingAsk = { text: it.text, things: it.things }; const whole = it.things.find((t) => t.what === 'page');
  show('faustus'); if (whole) { const tab = await chrome.tabs.get(whole.tabId).catch(() => null); if (tab) await showTo(tab); }
  if (frame && loadedFrame) { frame.contentWindow.postMessage({ hoard: 'ask', ...waitingAsk }, hubUrl); waitingAsk = null; }
}
addEventListener('hoard:copilot-ask', (e) => {                                                  // «Ask Faustus» from the tray or a row of this panel
  e.preventDefault(); const { text, things } = e.detail || {}; waitingAsk = { text: text || '', things: (things || []).map((t) => ({ ...t, what: t.uri ? 'thing' : 'text' })) }; show('faustus');
  if (frame && loadedFrame) { frame.contentWindow.postMessage({ hoard: 'ask', ...waitingAsk }, hubUrl); waitingAsk = null; }
});

// ------------------------------------------------------------------------------------------------------------ the tabs Faustus uses
/** Finishing a turn and handing over a tab need a real press of the person. */
const pressed = (event) => event.isTrusted === true && navigator.userActivation.isActive;
async function tabs() {
  const box = $('tabs'); let state; try { state = await ask('agent:panel'); } catch (error) { trouble(error); return; } const page = await ask('page:get', { windowId }).catch(() => null); const link = page?.agent?.state || 'off';
  const current = state.tabs.find((t) => t.id === page?.tab.id); const name = el('input.h-campo', { 'aria-label': w.cedeName, placeholder: w.cedeHint, title: w.cedeName, autocomplete: 'off' });
  const hand = (message) => async (event) => { if (!pressed(event)) return; const button = event.currentTarget; button.disabled = true; try { await ask('agent:person', { message }); note(w.ceded); tabs(); } catch (error) { trouble(error); } finally { button.disabled = false; } };
  fill(box,
    el('div.h-aviso', null, el('span.h-crece', null, w.relay[link] || w.relay.disconnected), link === 'ready' ? null : link === 'off' ? el('button.h-btn.h-btn-0.h-btn-s', { type: 'button', onclick: () => chrome.runtime.openOptionsPage() }, w.options) : el('button.h-btn.h-btn-0.h-btn-s', { type: 'button', onclick: async (e) => { if (pressed(e)) { await ask('agent:reconnect'); setTimeout(tabs, 900); } } }, w.reconnect)),
    el('h2', null, w.yourTurn), ...(state.turns.length ? state.turns.map((turn) => el('div.turno', null, el('b', null, turn.title || turn.url), el('p', null, turn.reason || w.turnReason), el('button.h-btn.h-btn-s', { type: 'button', onclick: (e) => { if (pressed(e)) chrome.tabs.update(turn.tab_id, { active: true }); } }, w.showTab), ' ', el('button.h-btn.h-btn-1.h-btn-s', { type: 'button', onclick: hand({ tab_id: turn.tab_id, turn_id: turn.id }) }, turn.kind === 'adoption' ? w.cede : w.goOn))) : [el('div.linea', null, w.noTurns)]),
    el('h2', null, w.cede), current ? el('div.linea', { title: current.url }, current.title || current.url) : el('div.linea', null, w.quiet.page), current && page?.quiet && page.quiet !== 'page' ? el('div.linea', null, w.cedeQuiet) : null,
    el('div.ceder', null, name, el('button.h-btn', { type: 'button', disabled: !current, onclick: (e) => hand({ tab_id: current.id, name: name.value })(e) }, w.cede)),
    el('h2', null, w.sessions), state.sessions.length ? el('div.lista', null, state.sessions.map((s) => el('div.h-fila', null, el('b.h-crece', null, s.name), el('small', null, s.title)))) : el('div.linea', null, w.noSessions));
}

// ------------------------------------------------------------------------------------------------------------ the tray: things in from the page, and out to it
const comes = (e) => !e.dataTransfer.types.includes('application/x-hoard-thing') && ['Files', 'text/uri-list', 'text/plain', 'text/html'].some((x) => e.dataTransfer.types.includes(x)); let inside = 0;
addEventListener('dragenter', (e) => { if (comes(e)) { inside += 1; document.body.dataset.recibe = w.dropHere; } });
addEventListener('dragleave', () => { inside = Math.max(0, inside - 1); if (!inside) delete document.body.dataset.recibe; });
addEventListener('dragover', (e) => { if (comes(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
addEventListener('drop', async (e) => {
  inside = 0; delete document.body.dataset.recibe; if (!comes(e) || e.defaultPrevented) return; e.preventDefault(); const data = e.dataTransfer; const files = [...data.files]; const html = data.getData('text/html'); const words = data.getData('text/plain'); const link = data.getData('text/uri-list').split('\n').find((x) => /^https?:/i.test(x));
  const from = now?.tab && !now.quiet ? now.tab : null; const image = /<img\b[^>]*\bsrc="([^"]+)"/i.exec(html)?.[1];
  try {
    if (files.length) { await g.tray.addFiles(files); return; }
    if (image && from) { const src = new DOMParser().parseFromString(html, 'text/html').querySelector('img')?.src || image; const got = await hub('/api/browser/keep', { method: 'POST', timeout: 60000, body: { what: 'image', page: { url: from.url, title: from.title }, image: { src, title: new DOMParser().parseFromString(html, 'text/html').querySelector('img')?.alt || '' } } }).catch(() => null); await g.tray.add([got ? got.thing : { url: src, title: siteOf(src), type: 'link/url' }]); return; }
    if (link && (!words || words.trim() === link.trim() || /<a\b/i.test(html) && !/<p\b/i.test(html))) { const text = new DOMParser().parseFromString(html || '', 'text/html').body.textContent.trim(); await g.tray.add([{ url: link.trim(), title: text || siteOf(link), type: 'link/url' }]); return; }
    if (words.trim()) { const got = from ? await hub('/api/browser/keep', { method: 'POST', body: { what: 'quote', purpose: 'tray', page: { url: from.url, title: from.title }, quote: { text: words } } }).catch(() => null) : null; await g.tray.add([got ? got.thing : { text: words, title: words.trim().slice(0, 60), type: 'text/plain' }]); }
  } catch (error) { trouble(error); }
});
/** One thing of the tray, on the page: its words where the caret is, its file in the page's file field. */
g.actions = (things) => { const [thing] = things; if (things.length !== 1 || !thing.tray) return []; const item = g.tray.items().find((x) => x.id === thing.tray); if (!item || !(item.text || item.path || item.url)) return [];
  return [{ id: 'put', title: w.put, icon: 'go', group: { es: 'Hacer', en: 'Do' }, keywords: 'poner pegar subir adjuntar insertar put paste upload attach', run: async () => {
    const body = item.path ? await fileOf(item) : { text: item.text || item.url }; if (now?.tab && !await access(now.tab)) return; const how = await ask('put', { windowId, item: body }); note(how === 'nowhere' ? w.putNowhere : w.putText, how === 'nowhere' ? { bad: true } : {});
  } }]; };
async function fileOf(item) {
  const answer = await fetch(`${hubUrl}/api/tray/file/${encodeURIComponent(item.id)}`); if (!answer.ok) throw new Error(w.failed); const blob = await answer.blob(); const data = await new Promise((resolve) => { const r = new FileReader(); r.onload = () => resolve(String(r.result).split(',')[1]); r.readAsDataURL(blob); });
  return { data, mime: blob.type, name: item.path.split(/[\\/]/).pop() };
}

chrome.runtime.onMessage.addListener((message) => {
  if (message?.what === 'tab:changed' && part === 'here') here(); else if (message?.what === 'tab:changed' && part === 'faustus') faustus(); else if (message?.what === 'pages:changed' && part === 'faustus') faustus(); else if (message?.what === 'agent:state' && part === 'tabs') tabs(); else if (message?.what === 'faustus:ask') asked();
});
const kept = (await chrome.storage.session.get('part')).part; show(parts.includes(kept) ? kept : 'here'); asked();
void set;
