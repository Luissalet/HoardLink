/* Hoard Hub: the tray at the edge of the screen (/outside/tray). It is the tray of every page (gestures.js) filling a small
   window that comes out while something is dragged from any program. It takes what is dropped, says where it would go, and
   what it holds can be dragged out to any program as a file. */
import { G, shell, say, tr, layer, dress } from '/ui/outside.js';

const { el } = G;
const main = document.getElementById('outside');
const STAY = 4500;
let on = !shell; let why = 'hand'; let leaving = 0; let over = false; let carrying = false;

const zone = el('div.suelta', null, G.icon('tray'), el('span', null, tr('Suelta aquí', 'Drop here')));
main.append(zone);
if (shell) window.hoardGestures.pathsOf = shell.pathsOf;

/** It goes by itself a moment after there is nothing to do in it. */
function leave(ms = STAY) {
  clearTimeout(leaving);
  if (!shell || why === 'hand') return;
  leaving = setTimeout(() => { if (over || carrying || big) leave(); else say('done'); }, ms);
}
const takes = (e) => [...(e.dataTransfer?.types || [])].some((x) => [G.DRAG_TYPE, 'Files', 'text/plain', 'text/uri-list'].includes(x));
/** The words of a link that a browser drags with only its address. */
const linked = (html) => (html ? new DOMParser().parseFromString(html, 'text/html').body.textContent.replace(/\s+/g, ' ').trim().slice(0, 120) : '');
const lit = (yes) => { document.body.classList.toggle('recibe', yes); };
addEventListener('dragover', (e) => { if (!takes(e) || carrying) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; clearTimeout(leaving); lit(true); }, true);
addEventListener('dragleave', (e) => { if (!e.relatedTarget) lit(false); }, true);
addEventListener('drop', async (e) => {
  if (!takes(e) || carrying) return;
  e.preventDefault(); e.stopPropagation(); lit(false);
  const things = G.dragData(e).filter((x) => x.uri || x.text || x.url || x.path); const files = [...(e.dataTransfer.files || [])];
  const words = e.dataTransfer.getData('text/plain'); const html = e.dataTransfer.getData('text/html'); const web = e.dataTransfer.getData('text/uri-list').split('\n').map((x) => x.trim()).find((x) => /^https?:/i.test(x));
  say('kept');
  if (things.length) await G.tray.add(things); else if (files.length) await G.tray.addFiles(files);
  else if (web) await G.tray.add([{ url: web, title: words && words.trim() !== web ? words.trim().slice(0, 120) : linked(html), type: 'link/url' }]);
  else if (words.trim()) await G.tray.add([{ text: words, title: words.trim().slice(0, 60), type: 'text/plain' }]);
  G.tray.open(); leave();
}, true);
addEventListener('pointerover', () => { over = true; clearTimeout(leaving); });
document.documentElement.addEventListener('mouseleave', () => { over = false; if (on) leave(2600); });
addEventListener('dragstart', () => { carrying = true; });
addEventListener('dragend', () => { carrying = false; leave(1600); });
addEventListener('keydown', (e) => { if (e.key === 'Escape' && !e.defaultPrevented && !big) { e.preventDefault(); say('done'); } });

const place = await layer();
dress(place, `
.bandeja,.bandeja.abierta{position:fixed;inset:0;left:0;bottom:0!important;transform:none;translate:none!important;width:100%;height:100%;max-width:none;border-radius:0;box-shadow:none;-webkit-backdrop-filter:none;backdrop-filter:none;background:var(--hoard-alza);animation:none}
.raiz[data-hoard-glass] .bandeja{background:var(--hoard-cristal-denso)}
.bandeja .cosas{flex:1;padding:10px 10px 8px 12px;gap:10px}.bandeja.recibe{box-shadow:inset 0 0 0 1.5px var(--hoard-acento)}
.bandeja .lado>:first-child{display:none}
.raiz[data-canto=left] .bandeja,.raiz[data-canto=right] .bandeja{flex-direction:column}.raiz:is([data-canto=left],[data-canto=right]) .cosas{flex-direction:column;overflow:hidden auto}
.avisos{bottom:6px}
.pz .qt{opacity:0;width:20px;height:20px;right:2px;top:2px;padding:2px;background:var(--hoard-tecla);filter:none}.pz:hover .qt,.pz:focus-within .qt{opacity:1}
.velo{display:none}.h-vistazo,.h-vistazo[data-bajo],.h-paleta{inset:0;left:0;top:0;transform:none;width:100%;height:100%;max-height:none;border-radius:0;box-shadow:none}
`);
/** The gestures fold their tray after a while; here the window decides. */
function draw() {
  const box = place.raiz.querySelector('.bandeja'); zone.hidden = Boolean(box);
  if (box && !box.classList.contains('abierta')) G.tray.open();
  if (!box && on && why === 'hand' && shell && emptied) say('done');
}
let emptied = false; let big = '';
/** A look, or what can be done with a piece, needs more room than the edge. */
function room() {
  const open = [...place.raiz.querySelectorAll('dialog.capa[open]')].map((d) => d.querySelector('.h-suelto')?.className || '');
  const now = open.some((c) => c.includes('h-vistazo')) ? 'look' : open.length ? 'palette' : '';
  if (now !== big) { big = now; if (now) clearTimeout(leaving); else leave(); say('room', { mode: now }); }
}
new MutationObserver(() => { draw(); room(); }).observe(place.raiz, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'open'] });
document.addEventListener('hoard-tray', (e) => { emptied = e.detail.items.length === 0; });
shell?.on(async (m) => {
  if (m.do === 'open') {
    on = true; why = m.why; over = false; emptied = false; clearTimeout(leaving); place.raiz.dataset.canto = m.edge || 'bottom'; document.documentElement.dataset.canto = m.edge || 'bottom';
    G.tray.refresh(); G.tray.open(); draw(); if (why === 'hand') place.raiz.querySelector('.pz')?.focus();
  } else if (m.do === 'gone') { on = false; lit(false); carrying = false; clearTimeout(leaving); G.default.close(); }
});
await G.tray.refresh(); G.tray.open(); draw();
say('ready');
