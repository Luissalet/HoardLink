/* Hoard Hub: the palette over any program (/outside/palette). It is the palette of every app (gestures.js) filling a window of
   its own, with what was chosen in the program in front, and rows that only make sense here: what was copied, the page that
   is open, a note, what waits and the latest things.
   The window learns what is shown, and its size, from what is open here: the palette, a large look, Faustus or only a notice. */
import { G, shell, say, get, post, tr, layer, dress } from '/ui/outside.js';

const { el, both } = G;
let on = !shell;              // the person has it in front
let pal = null;
let asking = false;           // Faustus is in the window
let hand = {};                // {copied, page}: at hand without having been chosen
let drawn = null;             // what the window was last told
let lately = 0;               // when something was last asked for
let place = null;
let rest = null;              // the palette that is ready for the next time: nobody has asked for it yet

window.hoardGestures.calm = () => Boolean(shell) && drawn?.mode === 'notice';

// -- the panel of Faustus lives here, and is asked for when it is first needed
const panel = el('section', { id: 'faustus', hidden: true });
document.body.append(panel);
window.hoardCopilot = { ...window.hoardCopilot, mount: { container: () => panel }, onTurnEnd: () => { if (!on && shell) told(tr('Faustus ha contestado', 'Faustus has answered'), [{ title: tr('Ver', 'Show'), run: () => faustus(true) }]); } };
let launcher = null;
const withFaustus = () => (launcher ||= new Promise((done, fail) => { const s = el('script', { src: '/api/copilot/launcher.js', onload: () => done(), onerror: () => { launcher = null; fail(new Error(tr('No se pudo', 'It could not be done'))); } }); document.head.append(s); }));
function faustus(yes) { asking = yes; panel.hidden = !yes; if (yes) on = true; settle(); }
addEventListener('hoard:copilot-ask', (event) => {
  if (event.detail?.outside) return;
  event.preventDefault(); event.stopImmediatePropagation();
  faustus(true);
  withFaustus().then(() => dispatchEvent(new CustomEvent('hoard:copilot-ask', { cancelable: true, detail: { ...event.detail, outside: true } }))).catch((error) => { faustus(false); G.toast(error.message, { bad: true }); });
}, true);
addEventListener('hoard:copilot-visibility', (event) => { if (event.detail?.container === panel && !event.detail.visible && asking) faustus(false); });

addEventListener('keydown', (e) => { if (e.key === 'Escape' && asking && !e.defaultPrevented) { e.preventDefault(); faustus(false); } });

// -- rows of this window
const short = (text, n = 60) => { const s = String(text || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
const front = (things) => () => { pal = null; open({ things }); };
const told = (text, actions = [], more = {}) => G.toast(text, { actions, ms: 9000, ...more });

/** Keep a note, or what is in front, at the door of the house: it says where it goes and can be undone. */
async function keep(things, text = '') {
  lately = Date.now();
  const list = things.length ? things : [{ text }];
  for (const x of list) {
    const what = x.path ? { path: x.path } : x.uri ? { text: `${x.title || ''}\n${x.uri}`.trim() } : x.url ? { url: x.url, title: x.title } : { text: x.text, ...(x.page ? { url: x.page, title: x.pageTitle || '' } : {}) };
    if (things.length && text) what.note = text;
    const body = { ...what, source: 'shortcut', key: crypto.randomUUID(), wait: 8 };
    let got;
    try { got = await post('/api/capture/add', body); }
    catch (error) { if (shell && what.text) { say('note', body); told(tr('Apuntado. Se guarda en cuanto vuelva el Hub', 'Noted. It is kept as soon as the Hub is back')); } else G.toast(error.message, { bad: true }); continue; }
    kept(got.entries[0]);
  }
}
function kept(entry) {
  const name = short(entry.title, 48); const done = (entry.placed || []).find((p) => p.state === 'done'); const to = entry.places?.[0];
  const undo = { title: tr('Deshacer', 'Undo'), quiet: true, run: () => post(done ? '/api/capture/undo' : '/api/capture/discard', { id: entry.id }).catch(complain) };
  if (done) { told(`${name}: ${G.appName(done.app)}`, [done.uri && { title: tr('Abrir', 'Open'), run: () => G.openThing(done.uri) }, undo].filter(Boolean)); return; }
  told(tr(`Apuntado: ${name}`, `Noted: ${name}`), [to && { title: both(to.label), run: () => post('/api/capture/place', { id: entry.id, choice: to.id, wait: 30 }).then((r) => kept({ ...r.entry, places: [] })).catch(complain) }, undo].filter(Boolean));
}
const complain = (error) => G.toast(error.message, { bad: true, ms: 9000 });

const recent = async () => ((await get('/api/things?limit=6')).things || []).map((x) => ({
  id: 'recent:' + x.uri, group: { es: 'Lo último', en: 'Latest' }, title: x.title || x.uri, detail: G.appName(x.app), after: x.updated ? G.when(x.updated) : '', icon: x.type || x.kind, weight: 2, thing: x,
  run: () => G.openThing(x), alt: { title: { es: 'Vistazo', en: 'Quick look' }, run: () => G.preview(x) } }));

G.provide('outside', async (text, things, signal) => {
  const rows = []; const words = text.trim(); const loose = things.filter((x) => x.uri || x.text || x.path || x.url);
  const sentence = words.split(/\s+/).length > 3 && !/^¿|\?$/.test(words);
  if (words) rows.push({ id: 'note-text', title: tr(`Apuntar: ${words}`, `Note down: ${words}`), icon: 'note', always: true, weight: sentence ? 26 : -88, run: () => keep([], words) });
  if (loose.length) rows.push({ id: 'note', title: tr('Apuntar', 'Note down'), icon: 'note', weight: 7, keywords: 'apuntar guardar capturar nota note keep save capture', run: () => keep(loose) });
  if (words || things.length) return rows;
  if (hand.copied) rows.push({ id: 'copied', title: tr(`Lo copiado: ${short(hand.copied.title || hand.copied.text)}`, `What was copied: ${short(hand.copied.title || hand.copied.text)}`), icon: 'copy', group: { es: 'A mano', en: 'At hand' }, run: front([hand.copied]) });
  if (hand.page) rows.push({ id: 'page', title: short(hand.page.title), detail: tr('La página abierta', 'The open page'), icon: 'page', group: { es: 'A mano', en: 'At hand' }, run: front([hand.page]) });
  const [things6, count] = await Promise.all([recent().catch(() => []), get('/api/waiting/count').catch(() => null)]);
  if (signal.aborted) return [];
  const waits = count?.counts?.total ?? count?.total ?? 0;
  if (waits) rows.push({ id: 'waiting', title: tr('Lo que espera', 'What waits'), detail: '', after: String(waits), icon: 'task', group: { es: 'A mano', en: 'At hand' }, keywords: 'espera decidir pendiente waiting decide', run: () => (shell ? say('waiting') : location.assign('/outside/waiting')) });
  const held = G.tray.items().length;
  if (held && shell) rows.push({ id: 'tray', title: tr('Bandeja', 'Tray'), after: String(held), icon: 'tray', group: { es: 'A mano', en: 'At hand' }, keywords: 'llevar carry', run: () => say('tray') });
  rows.push(...things6);
  rows.push({ id: 'capture', title: tr('Capturar', 'Capture'), icon: 'plus', group: G.appName('hub'), keywords: 'foto pegar portapapeles archivo capture paste clipboard photo', run: () => (shell ? say('capture') : location.assign('/capture')) });
  rows.push({ id: 'desk', title: tr('Abrir la Mesa', 'Open the Desk'), icon: 'app', group: G.appName('hub'), keywords: 'mesa hub inicio desk home', run: () => (shell ? say('desk') : location.assign('/')) });
  return rows;
});
let carried = null;            // what the tray had last: something new in it is said, when it was put there from here
document.addEventListener('hoard-tray', (e) => {
  const { items } = e.detail; const last = items[items.length - 1];
  if (carried && last && last.id !== carried.last && items.length >= carried.n && Date.now() - lately < 6000) told(tr(`En la bandeja: ${short(last.title, 40)}`, `In the tray: ${short(last.title, 40)}`), [], { ms: 3500 });
  carried = { last: last?.id, n: items.length };
});
G.tray.refresh().then((items) => { carried ||= { last: items[items.length - 1]?.id, n: items.length }; });

// -- opening, and what is seen
function open({ things = [], query = '' } = {}) {
  if (asking) { asking = false; panel.hidden = true; }
  G.default.close();
  pal = G.palette({ things, query });
  rest = null;
  settle();
}
const opened = () => [...place.raiz.querySelectorAll('dialog.capa[open]')];
/** What the window has to show now. Nothing: it goes, and the program that was in front gets the keyboard back. */
function settle() {
  if (!place) return;
  const open = opened().filter((d) => d !== rest).map((d) => d.querySelector('.h-suelto')?.className || ''); const notices = [...place.notices.children].filter((n) => n.dataset.va === undefined);
  if (!on && open.length && drawn?.mode === 'notice') on = true;                          // a button of a notice opened something
  const mode = asking && on ? 'ask' : open.some((c) => c.includes('h-vistazo')) ? 'look' : open.length ? 'palette' : notices.length ? 'notice' : 'none';
  place.raiz.dataset.muestra = mode;
  if (!shell) return;
  const next = { mode };
  if (mode === 'notice') { const r = place.notices.getBoundingClientRect(); next.width = Math.ceil(r.width); next.height = Math.ceil(r.height); }
  if (mode !== 'none' && mode !== 'notice') lately = Date.now();
  if (!on && mode !== 'notice') { if (drawn?.mode === 'notice') say('mode', { mode: 'none' }); drawn = null; return; }
  if (JSON.stringify(next) === JSON.stringify(drawn)) return;
  drawn = next;
  if (mode === 'none') on = false;
  say('mode', next);
}

/** What the program in front had chosen, as things. */
async function chosen(got, from) {
  if (!got || !(got.paths?.length || got.text || got.url)) return [];
  const { things } = await post('/api/outside/look', { paths: got.paths, text: got.text, ...(got.text ? {} : { url: got.url, title: got.title }) });
  return things.map((x) => ({ ...x, from, ...(got.text && got.url ? { page: got.url, pageTitle: got.title } : {}) }));
}
shell?.on(async (m) => {
  if (m.do === 'open') {
    on = true; lately = Date.now(); hand = {}; place.raiz.dataset.quieto = '';
    if (asking && !m.things && !m.query && m.again) { settle(); panel.querySelector('faustus-chat')?.shadowRoot?.querySelector('textarea')?.focus(); return; }
    if (!rest || m.things || m.query) open({ things: m.things || [], query: m.query || '' }); else { rest = null; pal.input.focus(); pal.take([]); }
    settle();
    requestAnimationFrame(() => setTimeout(() => say('seen', { n: m.n }), 0));
  } else if (m.do === 'chosen') {
    const mine = pal; const got = await chosen(m.chosen, m.from).catch(() => []);
    if (!mine || pal !== mine || !on) return;
    if (got.length && m.offered) { hand.page = got[0]; mine.take([]); } else if (got.length) mine.take(got);
  } else if (m.do === 'copied') {
    const mine = pal; const [got] = await chosen(m.clip).catch(() => []);
    if (!mine || pal !== mine || !on || !got) return;
    hand.copied = { ...got, from: { es: 'Copiado', en: 'Copied' } }; if (!mine.things().length) mine.take([]);
  } else if (m.do === 'gone') {
    on = false; hand = {}; drawn = null;
    if (!asking) { G.default.close(); pal = G.palette({ things: [] }); rest = opened()[0] || null; }
    settle();
  }
});

place = await layer();
dress(place, `
.velo{display:none}
.h-paleta,.h-vistazo,.h-vistazo[data-bajo]{inset:0;left:0;top:0;transform:none;width:100%;height:100%;max-height:none;border-radius:0;box-shadow:none;-webkit-backdrop-filter:none;backdrop-filter:none;background:var(--hoard-alza)}
.pal-e input{height:56px;padding-left:18px;font-size:var(--hoard-f4)}.pal-s{padding:10px 10px 0 18px}.pal-s:not([hidden])+.pal-e input{height:46px}
.pal-l{flex:1;padding:4px 8px 8px}
.raiz[data-hoard-glass] :is(.h-paleta,.h-vistazo){background:var(--hoard-cristal-denso)}
.avisos{bottom:10px}.raiz[data-muestra=notice] .h-paleta{display:none}.raiz[data-muestra=look] .h-paleta{visibility:hidden}.raiz[data-quieto] .pal-l{pointer-events:none}
.raiz[data-muestra=notice] .avisos{position:absolute;left:0;top:0;bottom:auto;transform:none;gap:0;align-items:stretch;max-width:560px;width:max-content}
.raiz[data-muestra=notice] .h-toast{border-radius:0;box-shadow:none;max-width:560px;min-height:46px;background:var(--hoard-alza);-webkit-backdrop-filter:none;backdrop-filter:none}
.raiz[data-muestra=notice][data-hoard-glass] .h-toast{background:var(--hoard-cristal-denso)}
.raiz[data-muestra=notice] .h-toast+.h-toast{border-top:1px solid var(--hoard-linea-suave)}
`);
// The pointer was already there: it chooses nothing until it moves.
addEventListener('pointermove', (e) => { if (e.movementX || e.movementY) delete place.raiz.dataset.quieto; }, true);
new MutationObserver(settle).observe(place.raiz, { childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'data-va'] });
new ResizeObserver(settle).observe(place.notices);
open({ query: shell ? '' : new URLSearchParams(location.search).get('q') || '' });
say('ready');
