// The palette of the family over a web page: the same rows, the same tray and the same notices as in any app, for the
// thing chosen on the page. It is shown in a frame of ours (page/overlay.js) that goes away with the last notice.
import { ask, begin, gestures, pending } from './base.js';
import { citation, exactAddress, itemsOf, tsvOf } from '../lib/things.js';
import { say } from '../lib/words.js';

const query = new URLSearchParams(location.search); const tabId = Number(query.get('tab')); const inWindow = query.has('window') || window.parent === window;
if (!inWindow) document.documentElement.dataset.over = '';
const shape = (what) => ask('overlay', { tabId, ...what }).catch(() => {});
const leave = () => { if (inWindow) window.close(); else shape({ do: 'close' }); };

const start = await ask('palette:get', { tabId, id: query.get('id') || '' });
const { lang, hubUrl } = await begin(); const w = say(lang);
if (query.get('view') === 'mark') (await import('./mark.js')).open({ start, tabId, w, leave });
else await open();

async function open() {
  const { grab } = start; if (!grab) { leave(); return; }
  const items = itemsOf(grab, lang); const things = items.map(({ key, what, type, title, detail, text, url, preview }) => ({ key, what, type, title, detail, text, url, preview }));
  const one = (list) => list.length === 1 && list[0].what ? list[0] : null;
  const copy = async (text) => { await navigator.clipboard.writeText(text); g.toast(w.copied, { iconName: 'copy', ms: 1800 }); };
  const table = (thing) => grab.tables[Number(thing.key.split(':')[1])];
  let g = null;
  g = await gestures({
    off: ['trayUI', 'drag', 'touch', 'space', 'talk', 'back'], ctrlK: true,
    /** Before anything leaves for an app: the thing with all it needs (the page as it is seen, the picture's bytes, the quote with its place). */
    prepare: (thing, purpose) => (thing.what ? ask('keep', { tabId, key: thing.key, purpose }) : thing),
    actions: (list) => {
      const thing = one(list); if (!thing) return []; const has = (...kinds) => kinds.includes(thing.what);
      return [
        has('quote') && grab.quote.anchor && { id: 'highlight', title: w.highlight, icon: 'note', keywords: 'marcar guardar subrayado anotar mark keep underline', run: () => ask('highlight', { tabId }).then((mark) => { if (!mark) throw new Error(w.failed); g.toast(w.highlighted, { iconName: 'note', ms: 6000, actions: [{ title: w.undo, run: () => ask('mark:remove', { tabId, id: mark.id }) }] }); }) },
        has('quote') && { id: 'cite', title: w.copyQuote, icon: 'copy', keywords: 'copiar cita bibliografia referencia cite reference', run: () => copy(citation(grab.page, grab.quote, lang)) },
        has('table') && { id: 'tsv', title: w.copyTable, icon: 'copy', keywords: 'copiar excel hoja pegar paste spreadsheet', run: () => copy(tsvOf(table(thing).rows)) },
        has('page', 'recipe', 'product', 'event', 'person', 'video') && { id: 'fold', title: w.fold, icon: 'link', keywords: 'links guardar leer despues marcador plegar pdf save read later bookmark', run: async () => { const out = await ask('fold', { tabId }); if (out?.ok === false) throw new Error(out.error); } },
        has('page') && { id: 'see', title: w.see, icon: 'eye', keywords: 'faustus panel ver leer resumir see read summarise', run: () => { openPanel(); return ask('pages:show', { tabId }); } },
      ].filter(Boolean).map((row) => ({ ...row, group: { es: 'Hacer', en: 'Do' } }));
    },
    open: () => false,
    prefer: (route, [thing]) => {
      const last = route.steps?.[route.steps.length - 1] || {}; const near = route.steps?.length === 1 ? 0 : -0.5;
      return near + ({ page: last.gives === 'links/link' ? 2 : 0, link: last.gives === 'links/link' ? 2 : 0, product: /watch/.test(last.tool) ? 2 : 0, video: route.to === 'video' ? 2 : 0, recipe: route.to === 'recipe' ? 2 : 0, image: route.to === 'image' ? 2 : 0, event: route.to === 'deadline' ? 2 : 0 }[thing?.what] || 0);
    },
  }, hubUrl);
  // the other things of the same page, one step away
  g.provide('others', (text, list) => { const now = one(list); return things.filter((x) => x.key !== now?.key).map((x) => ({ id: 'take:' + x.key, group: w.other, title: `${w.kinds[x.what]}: ${x.title}`, detail: x.detail, icon: x.type === 'link/url' && x.what !== 'link' && x.what !== 'page' ? { product: 'product', video: 'video' }[x.what] || 'link' : x.type, weight: -1, keywords: `${w.kinds[x.what]} elegir otra cambiar take other`, run: () => { again = true; g.palette({ things: [x] }); } })); });
  g.provide('settings', () => [{ id: 'settings', title: w.settings, icon: 'app', quiet: true, weight: -8, keywords: 'ajustes opciones atajos settings options shortcuts', run: () => chrome.runtime.openOptionsPage() }]);
  addEventListener('hoard:copilot-ask', (event) => {                                              // Faustus answers in the side panel, with the thing in front
    event.preventDefault(); openPanel(); const { text } = event.detail || {}; const asked = one(event.detail?.things?.length ? things.filter((x) => event.detail.things.some((t) => t.title === x.title && t.type === x.type)) : []) || things[0];
    ask('faustus:ask', { text, things: [forFaustus(asked, grab)] });
  });

  let again = false; follow(g); g.palette({ things: [things[0]] });
  function follow() {
    const layer = document.querySelector('hoard-gestures').shadowRoot; let mode = 'full'; let quiet = 0;
    const settle = () => {
      const windows = layer.querySelector('dialog[open]'); const notes = layer.querySelector('.avisos')?.children.length || 0;
      if (windows) { quiet = 0; if (mode !== 'full') { mode = 'full'; shape({ do: 'shape', mode }); } return; }
      if (notes) { quiet = 0; if (mode !== 'strip') { mode = 'strip'; shape({ do: 'shape', mode }); } return; }
      if (pending.count || Date.now() - pending.last < 250 || busy || again) { again = false; quiet = 0; return; }
      quiet += 1; if (quiet === 3) { clearInterval(beat); leave(); }
    };
    const beat = setInterval(settle, 100); new MutationObserver(settle).observe(layer, { childList: true, subtree: true });
  }
}
/** What the worker is still doing for this page counts too. */
let busy = 0; const send = chrome.runtime.sendMessage.bind(chrome.runtime);
chrome.runtime.sendMessage = async (message, ...rest) => { const counts = message?.what !== 'overlay'; if (counts) busy += 1; try { return await send(message, ...rest); } finally { if (counts) { busy -= 1; pending.last = Date.now(); } } };

function openPanel() { chrome.sidePanel.open(start.windowId ? { windowId: start.windowId } : { tabId }).catch(() => {}); }
/** The words of a stranger go to Faustus as a page it is shown, apart from what the person asks. */
function forFaustus(thing, grab) {
  const { page } = grab; const text = thing.what === 'quote' ? grab.quote.text : thing.what === 'table' ? thing.text : thing.what === 'page' ? '' : JSON.stringify(grab[thing.what] || {}, null, 1);
  return { what: thing.what, title: thing.title, url: thing.what === 'quote' ? exactAddress(page.canonical || page.url, grab.quote) : thing.url || page.url, text: String(text).slice(0, 60000), tabId };
}
