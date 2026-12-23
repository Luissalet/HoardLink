// The extension's worker. Nothing runs on a page until the person asks for something there. The only thing done without
// being asked is telling the Hub on this computer the address of the page in front, to say what is already known of it;
// never on the quiet sites (lib/quiet.js), and it can be turned off.
import { DEFAULTS, HubError, cleanBase, hub, langOf, post, settings } from './lib/hub.js';
import { publicAddress, quietReason } from './lib/quiet.js';
import { itemsOf } from './lib/things.js';
import { say } from './lib/words.js';
import { captureTab, foldWithoutHub } from './lib/capture.js';
import { grabPage, pictureBytes, readablePage } from './page/grab.js';
import { closeOverlay, offerKeys, putInPage, shapeOverlay, showOverlay, veilOverlay } from './page/overlay.js';
import { startAgent } from './agent/start.js';

const session = chrome.storage.session;
const words = async () => say(langOf(await settings()));
const quietOf = async (url) => quietReason(url, await settings());
const run = async (tabId, func, args = [], world = 'ISOLATED') => (await chrome.scripting.executeScript({ target: { tabId }, world, func, args }))[0]?.result;
const load = (tabId, ...files) => chrome.scripting.executeScript({ target: { tabId }, files });
const activeTab = async () => (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0];
const originOf = (url) => { try { return new URL(url).origin + '/*'; } catch { return ''; } };
const allowed = async (url) => { const origin = originOf(url); try { return Boolean(origin) && await chrome.permissions.contains({ origins: [origin] }); } catch { return false; } };

// ------------------------------------------------------------------------------------------------------------ Faustus's hands
const agent = startAgent({ lists: settings, onState: (state) => { tell({ what: 'agent:state', ...state }); } });
const tell = (message) => { chrome.runtime.sendMessage(message).catch(() => { /* no window of ours is open */ }); };
async function wake() { if ((await settings()).agent) agent.connect(); else agent.stop(); }
chrome.alarms.onAlarm.addListener((alarm) => { if (alarm.name === 'hoard-relay') wake(); if (alarm.name === 'hoard-hello') hello(); });
chrome.runtime.onStartup.addListener(() => { wake(); hello(); });
chrome.runtime.onInstalled.addListener(async () => { menus(); wake(); hello(); for (const tab of await chrome.tabs.query({ active: true })) look(tab); });
chrome.alarms.create('hoard-relay', { delayInMinutes: 1, periodInMinutes: 1 });
chrome.alarms.create('hoard-hello', { delayInMinutes: 2, periodInMinutes: 30 });
wake();

/** Says to the Hub that it is here, and takes the new code when the Hub has another version of it. */
async function hello() {
  try {
    const mine = chrome.runtime.getManifest().version; const got = await post('/api/browser/hello', { version: mine, browser: browserName(), lang: langOf(await settings()) });
    const open = (await chrome.runtime.getContexts?.({ contextTypes: ['SIDE_PANEL', 'TAB'] }) || []).length;
    if (got.version && got.version !== mine && got.folder_loaded !== false && !open && (await session.get('reloaded')).reloaded !== got.version) { await session.set({ reloaded: got.version }); chrome.runtime.reload(); }
    return got;
  } catch { return null; }
}
const browserName = () => (navigator.brave ? 'Brave' : (navigator.userAgentData?.brands || []).map((b) => b.brand).find((b) => !/Not|Chromium/.test(b)) || 'Chromium');

// ------------------------------------------------------------------------------------------------------------ what is already known of the page in front
const NOTHING = { things: [], marks: [], total: 0 };
const checks = new Map();
async function look(tab, { fresh = false } = {}) {
  if (!tab?.id || !tab.url || tab.incognito) return NOTHING;
  const why = await quietOf(tab.url); const set = await settings();
  if (why || !set.known) { await badge(tab.id, null, why); return { ...NOTHING, quiet: why }; }
  if (/^https?:\/\/(127\.0\.0\.1|localhost)(:|\/)/.test(tab.url) && [cleanBase(set.hubUrl, ''), cleanBase(set.linksUrl, '')].includes(new URL(tab.url).origin)) return NOTHING;
  const address = publicAddress(tab.url); const kept = checks.get(address);
  let got = kept && !fresh && Date.now() - kept.at < 60000 ? kept.got : null;
  if (!got) {
    try { got = await post('/api/browser/known', { url: address }, 6000); } catch (error) { got = { ...NOTHING, offline: !(error instanceof HubError) || error.status === 0, error: error.message }; }
    if (!got.offline) { checks.set(address, { at: Date.now(), got }); if (checks.size > 200) checks.delete(checks.keys().next().value); }
  }
  const now = await chrome.tabs.get(tab.id).catch(() => null); if (!now || publicAddress(now.url) !== address) return got;       // it has gone to another page meanwhile
  await badge(tab.id, got, '');
  if (got.marks?.length && await allowed(tab.url)) paint(tab.id, got.marks).catch(() => {});
  return got;
}
const forget = (url) => checks.delete(publicAddress(url));
async function badge(tabId, got, why) {
  const w = await words(); const total = got?.total || 0;
  const title = why && why !== 'page' ? w.quietShort[why] : total ? got.things.slice(0, 6).map((t) => [w.how[t.how], t.how === 'saved' ? t.app_name : t.title].filter(Boolean).join(': ')).concat(got.marks?.length ? [`${w.marks}: ${got.marks.length}`] : []).join('\n') : 'Hoard';
  await Promise.allSettled([chrome.action.setBadgeText({ tabId, text: total ? String(Math.min(99, total)) : '' }), chrome.action.setBadgeBackgroundColor({ tabId, color: '#2f2c25' }), chrome.action.setBadgeTextColor?.({ tabId, color: '#e2b24c' }), chrome.action.setTitle({ tabId, title: `${title}` })]);
}
let settle = 0;
const soon = (tabId) => { clearTimeout(settle); settle = setTimeout(async () => { const tab = await chrome.tabs.get(tabId).catch(() => null); if (tab?.active) { await look(tab); tell({ what: 'tab:changed', tabId }); } }, 250); };
chrome.tabs.onUpdated.addListener((tabId, change, tab) => { if (tab.active && (change.status === 'complete' || change.url)) soon(tabId); if (change.status === 'loading') session.remove(['grab:' + tabId, 'states:' + tabId]); });
chrome.tabs.onActivated.addListener(({ tabId }) => soon(tabId));
chrome.tabs.onRemoved.addListener((tabId) => session.remove(['grab:' + tabId, 'states:' + tabId]));
chrome.permissions.onAdded.addListener(async () => { const tab = await activeTab(); if (tab) look(tab, { fresh: true }); });

// ------------------------------------------------------------------------------------------------------------ the palette, over the page
let pressed = { at: 0, tabId: 0 };
async function openPalette(tab, target = null) {
  if (!tab?.id) return; const why = await quietOf(tab.url);
  if (why && why !== 'page') { await badge(tab.id, null, why); return; }
  if (why === 'page' && !target) { await windowFor(tab, null); return; }
  const twice = Date.now() - pressed.at < 1500 && pressed.tabId === tab.id; pressed = { at: Date.now(), tabId: tab.id };
  let grab = null;
  try {
    if (!target && await run(tab.id, closeOverlay, ['full'])) return;                            // pressed again: it closes
    if (!target && !twice) { const keys = keysOf((await chrome.commands.getAll()).find((c) => c.name === 'palette')?.shortcut); if (keys && await run(tab.id, offerKeys, [keys], 'MAIN')) return; }
    pressed.at = 0;
    await load(tab.id, 'page/text.js'); grab = await run(tab.id, grabPage, [target]);
  } catch { grab = null; }
  if (!grab) { await windowFor(tab, target); return; }                                         // a PDF, a page of the browser's own
  await session.set({ ['grab:' + tab.id]: grab }); await overlay(tab, 'palette', 'full');
}
/** 'Ctrl+K' as the page would hear it. The browser writes Shift in its own language. */
export function keysOf(shortcut) {
  if (!shortcut) return null; const parts = shortcut.replace(/[⌘⌃⌥⇧]/g, (c) => ({ '⌘': 'Command+', '⌃': 'Ctrl+', '⌥': 'Alt+', '⇧': 'Shift+' }[c])).split('+').filter(Boolean); const last = parts.pop(); const shift = parts.some((p) => !['Ctrl', 'MacCtrl', 'Strg', 'Alt', 'Option', 'Command', 'Search'].includes(p));
  const letter = /^[A-Z]$/.test(last), digit = /^\d$/.test(last); if (!letter && !digit) return null;
  return { key: letter && !shift ? last.toLowerCase() : last, code: (letter ? 'Key' : 'Digit') + last, keyCode: last.charCodeAt(0), ctrlKey: ['Ctrl', 'MacCtrl', 'Strg'].some((p) => parts.includes(p)), altKey: parts.includes('Alt') || parts.includes('Option'), shiftKey: shift, metaKey: parts.includes('Command') };
}
const waiting = new Map();
async function overlay(tab, view, mode, place = null, extra = '') {
  const url = chrome.runtime.getURL('ui/palette.html') + `?view=${view}&tab=${tab.id}${extra}`;
  await run(tab.id, showOverlay, [url, mode, place]);
  const came = await new Promise((resolve) => { waiting.set(tab.id, resolve); setTimeout(() => resolve(false), 4000); }); waiting.delete(tab.id);
  if (!came) { await run(tab.id, closeOverlay).catch(() => {}); await chrome.windows.create({ url, type: 'popup', width: 760, height: 560 }); }         // a page that lets no frame in
}
/** Where nothing can be put on the page: the same palette in a small window of its own. */
async function windowFor(tab, target) {
  const page = { url: tab.url, canonical: '', title: tab.title || tab.url, lang: '', site: (() => { try { return new URL(tab.url).hostname; } catch { return ''; } })(), author: '', published: '', description: '', image: '', license: '', type: '' };
  if (!/^https?:/.test(tab.url || '')) return;
  const grab = { page, chosen: target?.selectionText ? 'quote' : target?.srcUrl ? 'image' : target?.linkUrl ? 'link' : 'page', tables: [], ...(target?.selectionText ? { quote: { text: target.selectionText } } : {}), ...(target?.linkUrl ? { link: { url: target.linkUrl, text: target.linkUrl } } : {}), ...(target?.srcUrl && target.mediaType === 'image' ? { image: { src: target.srcUrl, title: page.title, alt: '', caption: '', author: '' } } : {}) };
  await session.set({ ['grab:' + tab.id]: grab }); await chrome.windows.create({ url: chrome.runtime.getURL('ui/palette.html') + `?view=palette&tab=${tab.id}&window=1`, type: 'popup', width: 760, height: 560 });
}
const grabOf = async (tabId) => (await session.get('grab:' + tabId))['grab:' + tabId] || null;

function menus() {
  chrome.contextMenus.removeAll(async () => {
    const lang = langOf(await settings());
    chrome.contextMenus.create({ id: 'palette', title: lang === 'es' ? 'Hacer algo con esto' : 'Do something with this', contexts: ['page', 'selection', 'link', 'image', 'video', 'audio'], documentUrlPatterns: ['http://*/*', 'https://*/*'] });
    chrome.contextMenus.create({ id: 'highlight', title: say(lang).highlight, contexts: ['selection'], documentUrlPatterns: ['http://*/*', 'https://*/*'] });
  });
}
chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'highlight') { highlight(tab); return; }
  const { selectionText, linkUrl, srcUrl, mediaType } = info; openPalette(tab, { selectionText, linkUrl, srcUrl, mediaType });
});
chrome.commands.onCommand.addListener((command, tab) => {
  if (command === 'panel') { chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {}); return; }                       // at once: the browser asks for a press of the person
  if (command === 'palette') openPalette(tab); else if (command === 'highlight') highlight(tab); else if (command === 'fold') fold(tab).catch(() => {});
});
chrome.action.onClicked.addListener((tab) => { chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {}); look(tab, { fresh: true }).then(() => paintHere(tab)).then(() => tell({ what: 'tab:changed', tabId: tab.id })); });

// ------------------------------------------------------------------------------------------------------------ what leaves the page, once the person has said what for
/** A thing of the page, ready for the apps: an address of the family when there is one, or a file, a text or a link. */
async function keep(tabId, key, purpose) {
  const tab = await chrome.tabs.get(tabId); const grab = await grabOf(tabId); const set = await settings(); const item = itemsOf(grab, langOf(set)).find((x) => x.key === key);
  if (!item) throw new Error('gone'); const why = await quietOf(tab.url); if (why && why !== 'page') throw new Error(say(langOf(set)).quietShort[why]);
  const { page } = grab; const plain = { type: item.type, title: item.title, ...(item.text ? { text: item.text } : { url: item.url }), source: sourceOf(page, grab, item) };
  if (item.what === 'page') { const taken = await captureTab(tab).catch(() => null); return (await post('/api/browser/keep', { what: 'page', page, ...(taken || {}), purpose }, 120000)).thing; }
  if (item.what === 'quote') { const got = await post('/api/browser/keep', { what: 'quote', page, quote: grab.quote, purpose }, 90000); if (got.mark) { forget(tab.url); } return got.thing; }
  if (item.what === 'image') {
    const local = (u) => { try { return /^(localhost|\[|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)|\.local$/.test(new URL(u).hostname); } catch { return true; } };      // a page may name an address of this network
    const bytes = await run(tabId, pictureBytes, [grab.image.src]).catch(() => null) || (local(grab.image.src) && !local(tab.url) ? null : await pictureBytes(grab.image.src)) || (grab.image.shown !== grab.image.src ? await run(tabId, pictureBytes, [grab.image.shown]).catch(() => null) : null);
    const send = (extra) => post('/api/browser/keep', { what: 'image', page, image: grab.image, purpose, ...extra }, 120000);
    try { return (await send(bytes ? { data: bytes.data, content_type: bytes.type } : {})).thing; } catch (error) {
      if (bytes) throw error; const shot = await snapshot(tab, grab.image.box).catch(() => null); if (!shot) throw new Error((await words()).noImage); return (await send({ data: shot, content_type: 'image/png', seen: true })).thing;       // as it is seen on the screen
    }
  }
  if (purpose === 'night') { const got = await post('/api/browser/keep', { what: 'page', page, purpose }, 90000); return { ...got.thing, instruction: item.what === 'link' ? item.url : `${item.title}. ${item.detail}` }; }
  return plain;
}
const sourceOf = (page, grab, item) => ({ url: item.what === 'image' ? page.url : page.canonical || page.url, title: page.title, author: (item.what === 'image' && grab.image?.author) || page.author || '', site: page.site, published: page.published, license: (item.what === 'image' && grab.image?.license) || page.license || '' });
async function snapshot(tab, box) {
  if (!box || box.width < 8 || box.y + box.height < 8) return null; let wide = 0; let seen = '';
  try { wide = await run(tab.id, veilOverlay, [true]); seen = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' }); } finally { await run(tab.id, veilOverlay, [false]); }
  const all = await createImageBitmap(await (await fetch(seen)).blob()); const k = all.width / wide; const x = Math.max(0, box.x * k), y = Math.max(0, box.y * k); const w = Math.min(all.width - x, box.width * k), h = Math.min(all.height - y, box.height * k); if (w < 8 || h < 8) return null;
  const canvas = new OffscreenCanvas(Math.round(w), Math.round(h)); canvas.getContext('2d').drawImage(all, x, y, w, h, 0, 0, canvas.width, canvas.height); const bytes = new Uint8Array(await (await canvas.convertToBlob({ type: 'image/png' })).arrayBuffer());
  let out = ''; for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(out);
}

/** Saves the page as it is seen (signed in) in Links and opens it there, folded. */
async function fold(tab) {
  const why = await quietOf(tab.url); if (why) { await badge(tab.id, null, why); return { ok: false, error: (await words()).quietShort[why] }; }
  const flag = (text, color) => { chrome.action.setBadgeBackgroundColor({ tabId: tab.id, color }); chrome.action.setBadgeText({ tabId: tab.id, text }); };
  flag('…', '#2f2c25');
  try {
    const taken = await captureTab(tab); let out;
    try { out = await post('/api/browser/keep', { what: 'page', page: { url: tab.url, title: tab.title || '' }, ...taken, purpose: 'fold' }, 120000); if (!out.open) throw new HubError('no links', 0); await chrome.tabs.create({ url: out.open, index: tab.index + 1, active: true }); }
    catch (error) { if (!(error instanceof HubError) || error.status) throw error; out = await foldWithoutHub(tab, taken, cleanBase((await settings()).linksUrl, DEFAULTS.linksUrl)); if (!out.ok) throw new Error(out.error); }
    forget(tab.url); await look(await chrome.tabs.get(tab.id), { fresh: true }); return { ok: true, id: out.id || out.thing?.uri, title: out.title || out.thing?.title, existing: out.existing };
  } catch (error) { flag('!', '#c4463a'); await chrome.action.setTitle({ tabId: tab.id, title: `Links: ${error.message}` }); return { ok: false, error: error.message }; }
}

// ------------------------------------------------------------------------------------------------------------ highlights
async function paint(tabId, marks) {
  await chrome.scripting.insertCSS({ target: { tabId }, files: ['page/marks.css'] }); await load(tabId, 'page/text.js', 'page/marks.js');
  const states = await run(tabId, (list) => globalThis.hoardMarks.paint(list), [marks]); await session.set({ ['states:' + tabId]: states }); return states;
}
/** Paints with the access the person has just given by pressing something of ours. */
async function paintHere(tab) { const got = checks.get(publicAddress(tab.url))?.got; if (got?.marks?.length) await paint(tab.id, got.marks).catch(() => {}); }
const newId = () => { const t = Date.now().toString(16).padStart(12, '0'); const r = crypto.getRandomValues(new Uint8Array(10)); return `${t.slice(0, 8)}-${t.slice(8)}-7${[...r.slice(0, 2)].map((b) => b.toString(16).padStart(2, '0')).join('').slice(1)}-${(0x80 | (r[2] & 0x3f)).toString(16)}${r[3].toString(16).padStart(2, '0')}-${[...r.slice(4)].map((b) => b.toString(16).padStart(2, '0')).join('')}`; };
async function highlight(tab, given = null) {
  if (await quietOf(tab.url)) return null; let grab = await grabOf(tab.id);
  if (!given) { await load(tab.id, 'page/text.js', 'page/marks.js'); const picked = await run(tab.id, () => globalThis.hoardMarks.chosen()); if (!picked) return null; given = picked; grab = grab && publicAddress(grab.page.url) === publicAddress(tab.url) ? grab : await run(tab.id, grabPage, [null]); }
  const mark = { id: newId(), text: given.text, note: '', color: 'amber', anchor: given.anchor, created: new Date().toISOString() };
  const known = checks.get(publicAddress(tab.url))?.got; const marks = [...(known?.marks || []), mark];
  await paint(tab.id, marks);                                                                  // seen at once; kept right after
  try { await post('/api/browser/marks/save', { page: grab?.page || { url: tab.url, title: tab.title }, mark }, 20000); }
  catch (error) { await paint(tab.id, known?.marks || []).catch(() => {}); await chrome.action.setBadgeText({ tabId: tab.id, text: '!' }); await chrome.action.setTitle({ tabId: tab.id, title: error.status ? error.message : (await words()).offline }); return null; }
  forget(tab.url); await look(await chrome.tabs.get(tab.id), { fresh: true }); tell({ what: 'tab:changed', tabId: tab.id });
  if (!(await allowed(tab.url)) && given.place) await overlay(tab, 'mark', 'by', { ...given.place, width: 336, height: 236 }, `&id=${mark.id}`);        // once per site: whether they show by themselves
  return mark;
}
const markOf = async (tab, id) => { const got = checks.get(publicAddress(tab.url))?.got || await look(tab); return (got.marks || []).find((m) => m.id === id) || null; };

// ------------------------------------------------------------------------------------------------------------ the pages Faustus sees: the ones the person picks
const pagesOf = async () => (await session.get('pages')).pages || [];
async function showPage(tab) {
  const why = await quietOf(tab.url); if (why) throw new Error((await words()).quietShort[why]);
  const got = await run(tab.id, readablePage, [60000]); const page = { tabId: tab.id, url: publicAddress(got.url), title: got.title || tab.title, text: got.text, cut: got.cut, total: got.total, selection: got.selection, at: Date.now() };
  const pages = [...(await pagesOf()).filter((p) => p.url !== page.url), page].slice(-6); await session.set({ pages }); tell({ what: 'pages:changed' }); return page;
}

// ------------------------------------------------------------------------------------------------------------ what our own pages ask
const OURS = chrome.runtime.getURL('');
const answers = {
  'palette:get': async (m) => { waiting.get(m.tabId)?.(true); const set = await settings(); const tab = await chrome.tabs.get(m.tabId).catch(() => null); return { grab: await grabOf(m.tabId), lang: langOf(set), theme: set.theme, hubUrl: cleanBase(set.hubUrl, DEFAULTS.hubUrl), mark: m.id && tab ? await markOf(tab, m.id) : null, url: tab?.url || '', allowed: tab ? await allowed(tab.url) : false, windowId: tab?.windowId }; },
  'overlay': (m) => (m.do === 'close' ? run(m.tabId, closeOverlay) : run(m.tabId, shapeOverlay, [m.mode, m.place || null])).catch(() => false),
  'keep': (m) => keep(m.tabId, m.key, m.purpose),
  'fold': async (m) => fold(await chrome.tabs.get(m.tabId)),
  'save': async (m) => { const tab = await chrome.tabs.get(m.tabId); await session.set({ ['grab:' + tab.id]: await run(tab.id, grabPage, [null]) }); const thing = await keep(tab.id, 'page', 'save'); forget(tab.url); await look(tab, { fresh: true }); return thing; },
  'highlight': async (m) => { const tab = await chrome.tabs.get(m.tabId); const grab = await grabOf(m.tabId); if (m.chosen || !grab?.quote?.anchor) return highlight(tab); return highlight(tab, { text: grab.quote.anchor.exact, anchor: grab.quote.anchor }); },
  'palette:open': async (m) => openPalette(await chrome.tabs.get(m.tabId), m.target || {}),
  'mark:save': async (m) => { const tab = await chrome.tabs.get(m.tabId); const mark = { ...(await markOf(tab, m.id)), ...m.patch }; await post('/api/browser/marks/save', { page: { url: tab.url, title: tab.title }, mark }); forget(tab.url); const got = await look(tab, { fresh: true }); await paint(tab.id, got.marks || []).catch(() => {}); tell({ what: 'tab:changed', tabId: tab.id }); return mark; },
  'mark:remove': async (m) => { const tab = await chrome.tabs.get(m.tabId); await post('/api/browser/marks/remove', { id: m.id }); forget(tab.url); const got = await look(tab, { fresh: true }); await paint(tab.id, got.marks || []).catch(() => {}); tell({ what: 'tab:changed', tabId: tab.id }); return true; },
  'mark:go': async (m) => run(m.tabId, (id) => globalThis.hoardMarks?.go(id) || false, [m.id]),
  'page:get': async (m) => {
    const tab = m.tabId ? await chrome.tabs.get(m.tabId) : (await chrome.tabs.query({ active: true, windowId: m.windowId }))[0]; if (!tab) return null; const why = await quietOf(tab.url); const got = why ? NOTHING : await look(tab, { fresh: Boolean(m.fresh) });
    return { tab: { id: tab.id, url: tab.url, title: tab.title, windowId: tab.windowId }, quiet: why, known: got, allowed: await allowed(tab.url), states: (await session.get('states:' + tab.id))['states:' + tab.id] || [], agent: agent.state() };
  },
  'paint': async (m) => { const tab = await chrome.tabs.get(m.tabId); const got = await look(tab); return paint(tab.id, got.marks || []); },
  'pages:get': pagesOf,
  'pages:show': async (m) => showPage(await chrome.tabs.get(m.tabId)),
  'pages:hide': async (m) => { const pages = (await pagesOf()).filter((p) => p.url !== m.url); await session.set({ pages }); tell({ what: 'pages:changed' }); return pages; },
  'faustus:ask': async (m) => { await session.set({ ask: { text: m.text || '', things: m.things || [], at: Date.now() } }); tell({ what: 'faustus:ask' }); return true; },
  'faustus:asked': async () => { const { ask } = await session.get('ask'); await session.remove('ask'); return ask && Date.now() - ask.at < 60000 ? ask : null; },
  'put': async (m) => { const tab = (await chrome.tabs.query({ active: true, windowId: m.windowId }))[0]; if (await quietOf(tab.url)) return 'nowhere'; return run(tab.id, putInPage, [m.item]); },
  'hello': hello,
  'settings:changed': async () => { checks.clear(); menus(); await wake(); const tab = await activeTab(); if (tab) look(tab); return true; },
};
/** Only the panel, pressed by the person, finishes a turn or hands over a tab. */
const byHand = { 'agent:panel': () => agent.panel(), 'agent:person': (m) => agent.person({ ...m.message, action: 'person' }), 'agent:reconnect': async () => { await wake(); return true; } };
/** All that a page's side may say. */
const fromPage = {
  'mark:open': async (m, sender) => { const tab = await chrome.tabs.get(sender.tab.id); if (await markOf(tab, m.id)) await overlay(tab, 'mark', 'by', { ...m.place, width: 336, height: 236 }, `&id=${encodeURIComponent(m.id)}`); },
  'marks:state': async (m, sender) => { await session.set({ ['states:' + sender.tab.id]: m.marks }); tell({ what: 'tab:changed', tabId: sender.tab.id }); },
};
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !message?.what) return undefined;
  const ours = sender.origin ? sender.origin + '/' === OURS || /^chrome-extension:/.test(sender.origin) : String(sender.url || '').startsWith(OURS);
  const answer = ours ? answers[message.what] || (String(sender.url || '').startsWith(OURS + 'ui/panel.html') ? byHand[message.what] : null) : fromPage[message.what];
  if (!answer) return undefined;
  Promise.resolve().then(() => answer(message, sender)).then((result) => reply({ ok: true, result }), (error) => reply({ ok: false, error: error instanceof HubError && !error.status ? 'offline' : String(error?.message || error), status: error?.status }));
  return true;
});

// for tests and for scripted use, as the extension of Links had it
Object.assign(self, { captureTab: fold, hoardExtension: { openPalette, highlight, fold, look, showPage, agent, settings, hub, keep, paint } });
