'use strict';
// The bridge of the small windows outside (/outside/…): what the window tells its page and what the page asks of it.
const { contextBridge, ipcRenderer, webUtils } = require('electron');

const said = (name) => (process.argv.find((a) => a.startsWith(`--${name}=`)) || '').slice(name.length + 3);
let glass = said('hoard-glass') || 'none';

contextBridge.exposeInMainWorld('hoardOutside', {
  on: (fn) => { ipcRenderer.on('outside:tell', (_e, message) => fn(message)); },
  say: (what, data) => ipcRenderer.send('outside:say', String(what), data || {}),
  /** The real path of each file of a drop: '' for one that is not on the disk (a picture of a page). */
  pathsOf: (files) => [...files].map((f) => { try { return webUtils.getPathForFile(f); } catch { return ''; } }),
});
if (process.isMainFrame && process.argv.includes(`--hoard-hub-origin=${location.origin}`)) {
  contextBridge.exposeInMainWorld('hoardHubSession', {
    requestTicket: () => ipcRenderer.invoke('hoard:hub-session-ticket'),
    onRefresh: (refresh) => { ipcRenderer.on('hoard:hub-session-refresh', () => refresh()); },
  });
}

function mark() {
  const root = document.documentElement;
  if (!root) return false;
  root.dataset.hoardWindow = '1';
  if (glass === 'none') delete root.dataset.hoardGlass; else root.dataset.hoardGlass = glass;
  return true;
}
if (!mark()) new MutationObserver((_, self) => { if (mark()) self.disconnect(); }).observe(document, { childList: true });
ipcRenderer.on('hoard:glass', (_e, material) => { glass = material || 'none'; mark(); });
