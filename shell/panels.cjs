'use strict';
// Hoard Panels — the ambient views of every monitor, in one process with the GPU off.
//
// argv: --hoard-panels=<hub url> --user-data-dir=<data>/profiles/_panels
//
// The Hub says which panels there are, with their place in real pixels:
// GET /api/screens/panels?seq=N&wait=25 answers when something changes. Each
// panel is a window without frame, out of the taskbar, that never takes the
// focus; the Hub sends it under every other window. When there are no panels,
// or the Hub has been gone for a while, the process ends.

const { app, BrowserWindow, ipcMain, screen, shell } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

const arg = (name) => (process.argv.find((a) => a.startsWith(`--${name}=`)) || '').slice(name.length + 3).replace(/^"|"$/g, '');
const hub = new URL(arg('hoard-panels') || 'http://127.0.0.1:8810').origin;
const dataDir = arg('user-data-dir') || path.join(app.getPath('appData'), 'hoard-window', '_panels');
const hubData = path.basename(path.dirname(dataDir)) === 'profiles' ? path.resolve(dataDir, '..', '..') : path.resolve(__dirname, '..', 'data');
const GONE_MS = 45000;
const EMPTY_MS = 20000;

app.setPath('userData', dataDir);
// All of this is text and pictures that change a few times an hour: drawn by the processor, the cards stay free.
app.disableHardwareAcceleration();
app.commandLine.appendSwitch('disable-gpu');
app.commandLine.appendSwitch('disable-software-rasterizer');
app.commandLine.appendSwitch('process-per-site');
// See main.cjs: a window opened from the background would be taken for hidden and never painted.
app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion,SpareRendererForSitePerProcess');
app.commandLine.appendSwitch('disable-backgrounding-occluded-windows');
app.setName('Hoard Hub');
if (process.platform === 'win32') app.setAppUserModelId('hoard._hub');
if (!app.requestSingleInstanceLock({ panels: true })) app.exit(0);

const panels = new Map();
const sleep = (ms) => new Promise((done) => { setTimeout(done, ms); });
function log(...parts) {
  try {
    const file = path.join(dataDir, 'hoard-panels.log');
    fs.mkdirSync(dataDir, { recursive: true });
    if (fs.existsSync(file) && fs.statSync(file).size > 500000) fs.renameSync(file, `${file}.1`);
    fs.appendFileSync(file, `${new Date().toISOString()} ${parts.map((p) => (typeof p === 'string' ? p : JSON.stringify(p))).join(' ')}\n`);
  } catch { /* ignore */ }
}
const token = (name) => fs.promises.readFile(path.join(hubData, name), 'utf8').then((text) => text.trim());

async function ticket() {
  try {
    const response = await fetch(new URL('/api/ui/launch', hub), {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(3000),
      headers: { Authorization: `Bearer ${await token('hub-ui-launch-token')}`, 'Content-Type': 'application/json' }, body: '{}',
    });
    if (response.ok) return (await response.json()).ticket || null;
  } catch { /* the page asks again when it needs it */ }
  return null;
}
ipcMain.handle('hoard:hub-session-ticket', ({ sender, senderFrame }) => (
  senderFrame && senderFrame === sender.mainFrame && senderFrame.url.startsWith(`${hub}/ambient/`) ? ticket() : null));

/** Real pixels to those of Electron, which depend on the scale of the monitor they fall in. */
function bounds([x, y, width, height]) {
  const rect = { x, y, width, height };
  return typeof screen.screenToDipRect === 'function' ? screen.screenToDipRect(null, rect) : rect;
}

function open(panel) {
  const win = new BrowserWindow({
    ...bounds(panel.rect), show: false, frame: false, thickFrame: false, roundedCorners: false, hasShadow: false, resizable: false, movable: false, minimizable: false,
    maximizable: false, fullscreenable: false, focusable: false, skipTaskbar: true, alwaysOnTop: panel.top === true, title: panel.title, backgroundColor: '#000000',
    enableLargerThanScreen: true, autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload-app.cjs'), contextIsolation: true, sandbox: true, additionalArguments: [`--hoard-hub-origin=${hub}`] },
  });
  const wc = win.webContents;
  win.on('page-title-updated', (event) => event.preventDefault());         // the Hub finds the window by its title
  wc.on('did-fail-load', (_event, code, desc, _url, isMain) => {
    if (!isMain || code === -3) return;
    log('did-fail-load', panel.key, desc);
    setTimeout(() => { if (!win.isDestroyed()) wc.loadURL(hub + panel.url); }, 4000);
  });
  wc.on('render-process-gone', (_event, details) => { log('render-process-gone', panel.key, details); setTimeout(() => { if (!win.isDestroyed()) wc.reload(); }, 3000); });
  wc.setWindowOpenHandler(({ url }) => { if (/^https?:/i.test(url)) shell.openExternal(url); return { action: 'deny' }; });
  wc.on('will-navigate', (event, url) => { if (!url.startsWith(`${hub}/ambient/`)) event.preventDefault(); });
  wc.loadURL(hub + panel.url);
  // Shown at once and black: a white flash on a monitor at night is worse than an empty second.
  win.showInactive();
  win.setBounds(bounds(panel.rect));                                      // twice: the first one crosses to a monitor with another scale
  return { win, panel };
}

function draw(wanted) {
  const keys = new Set(wanted.map((p) => p.key));
  for (const [key, { win }] of panels) if (!keys.has(key)) { panels.delete(key); if (!win.isDestroyed()) win.destroy(); }
  for (const panel of wanted) {
    const now = panels.get(panel.key);
    if (!now || now.win.isDestroyed()) { panels.set(panel.key, open(panel)); continue; }
    if (now.panel.url !== panel.url) now.win.loadURL(hub + panel.url);
    if (now.panel.rect.join() !== panel.rect.join()) now.win.setBounds(bounds(panel.rect));
    now.panel = panel;
  }
}

async function follow() {
  let seq = 0;
  let heard = Date.now();
  let empty = 0;
  for (;;) {
    try {
      const response = await fetch(new URL(`/api/screens/panels?seq=${seq}&wait=25`, hub), {
        headers: { Authorization: `Bearer ${await token('mcp-token')}` }, redirect: 'error', signal: AbortSignal.timeout(35000),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const next = await response.json();
      heard = Date.now();
      if (next.bye) { log('bye'); return app.quit(); }
      if (next.seq !== seq) {
        // The seq also moves with the light of the pages: only a different list touches the windows.
        seq = next.seq;
        draw(next.panels);
      }
      if (next.panels.length) empty = 0;
      else if (!empty) empty = Date.now();
      else if (Date.now() - empty > EMPTY_MS) { log('no panels'); return app.quit(); }
    } catch (err) {
      if (Date.now() - heard > GONE_MS) { log('the hub is gone', String(err)); return app.quit(); }
      await sleep(2000);
    }
    if (empty) await sleep(1000);
  }
}

app.on('window-all-closed', () => { /* the monitor may come back: follow() decides when to end */ });
app.on('child-process-gone', (_event, details) => log('child-process-gone', details));
app.whenReady().then(() => {
  log('start', { hub, electron: process.versions.electron, displays: screen.getAllDisplays().map((d) => ({ label: d.label, bounds: d.bounds, scale: d.scaleFactor })) });
  follow();
});
