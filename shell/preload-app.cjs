'use strict';
// Lets an app know it runs inside a Hoard window (no Node access), on real glass or not, and joins its own top bar to
// the window: a header of the shared theme (.h-barra.h-arriba across the page) becomes the title bar.
const { contextBridge, ipcRenderer, webFrame, webUtils } = require('electron');

const said = (name) => (process.argv.find((a) => a.startsWith(`--${name}=`)) || '').slice(name.length + 3);
let glass = said('hoard-glass') || 'none';
const listeners = new Set();

contextBridge.exposeInMainWorld('hoardWindow', {
  shell: 'hoard-window',
  version: '0.3.0',
  platform: process.platform,
  // Drag a local file out of the app as a real file (call it from a dragstart
  // handler after preventDefault): any program accepts the drop.
  startDrag: (file) => ipcRenderer.send('hoard:start-drag', String(file || '')),
  // Where each file of a drop is on this computer: '' for one that is on no disk (a picture of a page).
  pathsOf: (files) => [...files].map((f) => { try { return webUtils.getPathForFile(f); } catch { return ''; } }),
  // 'acrylic' when Windows draws a blurred desktop behind this window, else 'none'.
  glass: () => glass,
  onGlass: (fn) => { listeners.add(fn); return () => listeners.delete(fn); },
});
if (process.isMainFrame && location.protocol === 'file:' && location.pathname.endsWith('/pages/wait.html')) {
  contextBridge.exposeInMainWorld('hoardWait', {
    on: (fn) => { ipcRenderer.on('hoard:wait', (_e, state) => fn(state)); },
    do: (what) => ipcRenderer.send('hoard:wait-do', String(what)),
  });
}
if (process.isMainFrame && process.argv.includes(`--hoard-hub-origin=${location.origin}`)) {
  contextBridge.exposeInMainWorld('hoardHubSession', {
    requestTicket: () => ipcRenderer.invoke('hoard:hub-session-ticket'),
    onRefresh: (refresh) => { ipcRenderer.on('hoard:hub-session-refresh', () => refresh()); },
  });
}

// ---- what the page can read on <html>
function mark() {
  const root = document.documentElement;
  if (!root) return false;
  root.dataset.hoardWindow = '1';
  if (glass === 'none') delete root.dataset.hoardGlass; else root.dataset.hoardGlass = glass;
  return true;
}
if (!mark()) new MutationObserver((_, self) => { if (mark()) self.disconnect(); }).observe(document, { childList: true });

/** The page's theme knows how to stand on real glass: until it says so, the window stays opaque behind it. */
const knowsGlass = () => Boolean(document.body?.classList.contains('h') && getComputedStyle(document.documentElement).getPropertyValue('--hoard-vidrio').trim());
let told = '';
function tell() {
  const page = { header: header(), glass: knowsGlass() };
  const state = JSON.stringify(page);
  if (state === told) return;
  told = state;
  ipcRenderer.send('hoard:page', page);
}

// ---- the focus of a window that has just come
// Windows gives it to the first thing of the page, as if somebody had pressed Tab: a «skip to content» nobody asked for.
let came = 0; let tabbed = -Infinity; let before = null;
const FIRST = 'a[href],button,input,select,textarea,[tabindex]';
const arrives = () => { came = performance.now(); };
addEventListener('focus', (e) => { if (e.target === window) arrives(); }, true);
addEventListener('blur', (e) => { if (e.target === window) before = document.activeElement; }, true);
document.addEventListener('visibilitychange', () => { if (!document.hidden) arrives(); });
addEventListener('keydown', (e) => { if (e.key === 'Tab') tabbed = performance.now(); }, true);
addEventListener('focusin', ({ target }) => {
  const now = performance.now();
  if (now - came < 250 && now - tabbed > 1000 && target !== before && target.matches?.('a[href^="#"]') && target === document.querySelector(FIRST)) target.blur();
}, true);

// ---- the app's own bar as title bar
const BAR = '[data-hoard-titlebar],.h-barra.h-arriba';
let bar = null;
const size = new ResizeObserver(() => later());
function header() {
  for (const node of document.querySelectorAll(BAR)) {
    const r = node.getBoundingClientRect();
    if (r.top <= 1 && r.top > -2 && r.left <= 1 && r.width >= document.documentElement.clientWidth - 2 && r.height >= 32 && r.height <= 64) {
      if (bar !== node) { if (bar) size.unobserve(bar); bar = node; size.observe(node); }
      return Math.round(r.height);
    }
  }
  return 0;
}
const STILL = 'a,button,input,select,textarea,label,summary,[tabindex],[role=button],[role=tab],[role=combobox],[contenteditable],[draggable=true],[data-hoard-thing],dialog,[role=dialog],[role=menu],hoard-gestures';
webFrame.insertCSS(`
html[data-hoard-joined] :is(${BAR}){app-region:drag;padding-right:calc(var(--hoard-window-right,0px) + 8px)!important}
html[data-hoard-joined] :is(${BAR}) :is(${STILL}),html[data-hoard-joined] :is(dialog,[role=dialog],[role=menu],hoard-gestures){app-region:no-drag}
`);
ipcRenderer.on('hoard:frame', (_e, frame) => {
  const root = document.documentElement;
  if (!root) return;
  root.toggleAttribute('data-hoard-joined', Boolean(frame.joined));
  root.style.setProperty('--hoard-window-right', `${frame.joined ? frame.right : 0}px`);
});
ipcRenderer.on('hoard:glass', (_e, material) => {
  glass = material || 'none';
  mark();
  told = '';
  tell();
  for (const fn of listeners) { try { fn(glass); } catch { /* the page's own */ } }
});

let due = 0;
function later() { if (!due) due = requestAnimationFrame(() => { due = 0; tell(); }); }
window.addEventListener('DOMContentLoaded', () => {
  mark();
  tell();
  const watch = new MutationObserver(later);
  watch.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'hidden', 'style'] });
  // An app draws its header soon after loading. From then on, its size (nothing when it leaves) and what is put straight in the body.
  setTimeout(() => { watch.disconnect(); watch.observe(document.body, { childList: true }); }, 20000);
  // Its theme changed, by hand or with the system's: the window's own buttons take the new ink.
  const repaint = () => ipcRenderer.send('hoard:repainted');
  new MutationObserver(repaint).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-hub-theme', 'class'] });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', repaint);
  window.addEventListener('resize', later);
  window.addEventListener('load', later);
});
