'use strict';
// The window of one app: its page under a title bar of our own, with Windows' real buttons over the right edge (Snap
// layouts, double click and drag stay native). A page whose own header spans the window is given the whole of it: its
// header is the title bar. The colours come from the page: the shared theme, else <meta name=theme-color>, else the body.
const { BaseWindow, WebContentsView, Menu, clipboard, ipcMain, nativeImage, screen, shell } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const places = require('./places.cjs');
const { readJson, writeJson } = require('./files.cjs');
const { listens } = require('./hub.cjs');
const { numberOf } = require('./system.cjs');
const { tr } = require('./words.cjs');

const BAR_H = 36;
const CAPTION_W = 138;      // Windows' three buttons
const MENU_W = 34;
const CLEAR = '#00000000';
const PAGES = path.join(__dirname, '..', 'pages');
const ROOT = path.join(__dirname, '..');
const all = new Set();      // the windows of this process: the main one of the app and its small ones

function toHex(css) {
  css = String(css || '').trim();
  if (/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(css)) return css.length === 4 ? '#' + css.slice(1).split('').map((x) => x + x).join('') : css.toLowerCase();
  const m = css.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+))?/i);
  if (!m || (m[4] !== undefined && parseFloat(m[4]) === 0)) return '';
  return '#' + [m[1], m[2], m[3]].map((n) => Number(n).toString(16).padStart(2, '0')).join('');
}

class AppWindow {
  /** options: {args, dataDir, hub, glass, log, hubOrigin, home, openExternal(url), closes: () => bool, closed, waiter, waitDo, arrived, beforeHome, menuExtra} */
  constructor(options) {
    Object.assign(this, options);
    this.stateFile = path.join(this.dataDir, 'hoard-window.json');
    this.state = readJson(this.stateFile);
    this.colours = { bg: '#1c1a14', fg: '#ece9e1', muted: '#bebbb4', accent: '#e2b24c', ...(this.state.colours || {}) };
    this.page = { header: this.state.header || 0, glass: Boolean(this.state.glass) };
    this.waiting = null;
    this.icon = this.args.icon && fs.existsSync(this.args.icon) ? nativeImage.createFromPath(this.args.icon) : null;
    this.origin = new URL(this.args.url).origin;
    this.build();
    all.add(this);
    this.go(this.args.url, { first: true });
  }

  // ---- making it
  build() {
    const displays = screen.getAllDisplays();
    const kept = places.recall(this.state, displays);
    const bounds = kept?.bounds || places.middle({ width: this.args.width, height: this.args.height }, screen.getCursorScreenPoint(), displays);
    const mac = process.platform === 'darwin';
    const win = new BaseWindow({
      ...bounds, minWidth: Math.min(480, this.args.width), minHeight: Math.min(360, this.args.height), title: this.args.name, icon: this.icon || undefined, show: false,
      backgroundColor: this.clear ? CLEAR : this.colours.bg,
      ...(this.glass.material !== 'none' ? { backgroundMaterial: this.glass.material } : {}),
      ...(mac ? { titleBarStyle: 'hiddenInset' } : { titleBarStyle: 'hidden', titleBarOverlay: this.overlay() }),
    });
    this.win = win;
    this.bar = new WebContentsView({ webPreferences: { preload: path.join(ROOT, 'preload-bar.cjs'), contextIsolation: true, sandbox: true, backgroundThrottling: false } });
    this.view = new WebContentsView({ webPreferences: {
      preload: path.join(ROOT, 'preload-app.cjs'), contextIsolation: true, sandbox: true, spellcheck: true, backgroundThrottling: false,
      additionalArguments: [`--hoard-glass=${this.glass.material}`, ...(this.hubOrigin ? [`--hoard-hub-origin=${this.hubOrigin}`] : [])],
    } });
    this.bar.setBackgroundColor(CLEAR);
    this.paintBehind();
    win.contentView.addChildView(this.view);
    win.contentView.addChildView(this.bar);
    this.layout();
    const icon = this.icon ? this.icon.resize({ width: 32, height: 32 }).toDataURL() : '';
    this.bar.webContents.loadFile(path.join(ROOT, 'bar.html'), { query: { name: this.args.name, icon: icon ? '1' : '0', platform: process.platform } });
    this.bar.webContents.once('did-finish-load', () => {
      this.toBar('hoard:init', { name: this.args.name, icon, colours: this.colours });
      this.toBar('hoard:frame', this.frame());
      if (this.status) this.toBar('hoard:status', this.status);
    });
    this.wireWindow(kept);
    this.wirePage();
  }

  /** The desktop shows through only when Windows draws it and the page knows how to stand on it. */
  get clear() { return this.glass.material !== 'none' && this.page.glass; }
  get joined() { return this.page.header >= 32 && !this.waiting && process.platform !== 'darwin'; }
  get barHeight() { return this.joined ? this.page.header : BAR_H; }
  frame() { return { joined: this.joined, right: CAPTION_W + MENU_W, height: this.barHeight, glass: this.clear }; }
  overlay() { return { color: this.joined || this.clear ? 'rgba(0,0,0,0)' : this.colours.bg, symbolColor: this.colours.fg, height: this.barHeight - 1 }; }

  layout() {
    if (!this.win || this.win.isDestroyed()) return;
    const { width, height } = this.win.getContentBounds();
    if (this.joined) {
      this.view.setBounds({ x: 0, y: 0, width, height });
      this.bar.setBounds({ x: Math.max(0, width - CAPTION_W - MENU_W), y: 0, width: MENU_W, height: this.barHeight - 1 });
    } else {
      this.view.setBounds({ x: 0, y: BAR_H, width, height: Math.max(0, height - BAR_H) });
      this.bar.setBounds({ x: 0, y: 0, width, height: BAR_H });
    }
  }

  paintBehind() {
    this.view.setBackgroundColor(this.clear ? CLEAR : this.colours.bg);
    this.win.setBackgroundColor(this.clear ? CLEAR : this.colours.bg);
  }

  reframe() {
    if (!this.win || this.win.isDestroyed()) return;
    if (process.platform !== 'darwin') { try { this.win.setTitleBarOverlay(this.overlay()); } catch { /* no overlay on this system */ } }
    this.paintBehind();
    this.layout();
    this.toBar('hoard:frame', this.frame());
    this.view.webContents.send('hoard:frame', this.frame());
  }

  toBar(channel, data) { if (!this.bar.webContents.isDestroyed()) this.bar.webContents.send(channel, data); }

  setGlass(material) {
    if (!this.win || this.win.isDestroyed()) return;
    if (process.platform === 'win32') { try { this.win.setBackgroundMaterial(material); } catch (err) { this.log('glass', String(err)); } }
    this.view.webContents.send('hoard:glass', material);
    this.reframe();
  }

  // ---- the window and its place
  wireWindow(kept) {
    const { win } = this;
    let timer = 0;
    const later = () => { clearTimeout(timer); timer = setTimeout(() => this.save(), 600); };
    for (const event of ['moved', 'resized', 'move', 'resize', 'maximize', 'unmaximize', 'restore']) win.on(event, later);
    win.on('resize', () => this.layout());
    win.on('maximize', () => this.layout());
    win.on('unmaximize', () => this.layout());
    win.on('system-context-menu', (e, point) => { e.preventDefault(); this.menu(point); });
    win.on('close', (e) => {
      clearTimeout(timer);
      this.save();
      if (this.closes && !this.closes()) { e.preventDefault(); win.hide(); }
    });
    win.on('closed', () => {
      this.win = null;
      all.delete(this);
      for (const v of [this.view, this.bar]) if (!v.webContents.isDestroyed()) v.webContents.close();      // a view outlives its window
      this.closed?.();
    });
    this.toMaximize = Boolean(kept?.maximized);
  }

  save() {
    if (!this.win || this.win.isDestroyed() || this.win.isMinimized()) return;
    const zoom = this.view.webContents.isDestroyed() ? this.state.zoom : this.view.webContents.getZoomFactor();
    const maximized = this.win.isMaximized();
    this.state = { ...places.remember(this.state, { bounds: this.win.getNormalBounds(), maximized, fullScreen: this.win.isFullScreen() }, screen.getAllDisplays()),
      zoom, colours: this.colours, header: this.page.header, glass: this.page.glass };
    writeJson(this.stateFile, this.state);
  }

  show({ quiet = false } = {}) {
    const { win } = this;
    if (!win || win.isDestroyed()) return;
    if (win.isMinimized()) win.restore();
    if (this.toMaximize) { this.toMaximize = false; win.maximize(); }
    if (quiet) { win.showInactive(); return; }
    win.show();
    this.above();
    win.focus();
    this.view.webContents.focus();
    if (process.platform === 'win32') setTimeout(() => this.lead(), 150);
  }

  /** Windows leaves the window of a program that is not in use right behind the one that is: whoever pressed «open» in the Hub saw
   *  nothing. Being the topmost for an instant puts it over the rest, without the focus, which is asked for in lead(). */
  above() {
    if (process.platform !== 'win32' || this.win.isAlwaysOnTop()) return;
    this.win.setAlwaysOnTop(true);
    this.win.setAlwaysOnTop(false);
  }

  /** Windows only lets the program in use put a window in front. When the person has just asked for this one from the house, the
   *  house does it; if not, it waits in the taskbar as any other. */
  lead() {
    if (!this.win || this.win.isDestroyed() || !this.win.isVisible()) return;      // isFocused() says yes to a window that Windows left behind
    this.hub.ask('/api/outside/front', { method: 'POST', body: { window: numberOf(this.win) }, timeout: 2000 }).then(({ status }) => { if (status !== 200) this.log?.('front', status); }, (err) => this.log?.('front', String(err)));
  }

  // ---- the page
  wirePage() {
    const wc = this.view.webContents;
    if (this.state.zoom && this.state.zoom !== 1) wc.once('did-finish-load', () => wc.setZoomFactor(this.state.zoom));
    wc.on('did-finish-load', () => {
      if (!wc.getURL().startsWith('file:')) { this.log('loaded', wc.getURL()); this.readColours(); setTimeout(() => this.readColours(), 800); }
      wc.send('hoard:frame', this.frame());
    });
    wc.on('did-navigate-in-page', () => this.readColours());
    wc.on('page-title-updated', (_e, title) => {
      const own = title && title !== this.args.name && !/^(https?|file):/.test(title) && !wc.getURL().startsWith('file:') ? title : this.args.name;
      this.win?.setTitle(own.includes(this.args.name) ? own : `${own} — ${this.args.name}`);
      this.toBar('hoard:title', own);
    });
    wc.on('did-fail-load', (_e, code, desc, url, isMain) => {
      this.log('did-fail-load', { code, desc, url, isMain });
      if (!isMain || code === -3 || url.startsWith('file:')) return;      // -3: a new navigation took its place
      this.wait(url);
    });
    wc.on('did-start-loading', () => this.say({ kind: 'loading' }));
    wc.on('did-stop-loading', () => this.say({ kind: 'idle' }));
    // Same-origin links stay here; anything else goes to the real browser.
    wc.setWindowOpenHandler(({ url }) => {
      if (this.mine(url)) return { action: 'allow', overrideBrowserWindowOptions: { autoHideMenuBar: true, icon: this.icon || undefined, backgroundColor: this.colours.bg } };
      if (/^(https?|mailto):/i.test(url)) shell.openExternal(url);
      return { action: 'deny' };
    });
    wc.on('will-navigate', (e, url) => {
      if (this.mine(url)) return;
      e.preventDefault();
      if (/^(https?|mailto):/i.test(url)) shell.openExternal(url);
    });
    // Local apps on loopback: grant what a desktop app would have.
    wc.session.setPermissionRequestHandler((_wc, permission, grant, details) => {
      grant(this.mine(details.requestingUrl || '') && ['clipboard-read', 'clipboard-sanitized-write', 'notifications', 'media', 'fullscreen', 'openExternal', 'fileSystem'].includes(permission));
    });
    wc.on('before-input-event', (e, input) => this.key(e, input));
    wc.on('render-process-gone', (_e, details) => { this.log('page-gone', details); if (details.reason !== 'clean-exit' && this.win) setTimeout(() => wc.reload(), 300); });
  }

  mine(url) { try { return new URL(url).origin === this.origin; } catch { return false; } }

  say(status) { this.status = status; this.toBar('hoard:status', status); }

  /** What the page says of itself: how tall its own header is, and whether its theme stands on real glass. */
  told(page) {
    if (this.waiting) return;
    const next = { header: Number(page?.header) || 0, glass: Boolean(page?.glass) };
    if (next.header === this.page.header && next.glass === this.page.glass) { this.view.webContents.send('hoard:frame', this.frame()); return; }
    this.page = next;
    this.reframe();
  }

  async readColours() {
    try {
      const read = await this.view.webContents.executeJavaScript(`(() => {
        const cs = getComputedStyle(document.documentElement), v = (...names) => names.map((n) => cs.getPropertyValue(n).trim()).find(Boolean) || '';
        const meta = document.querySelector('meta[name="theme-color"]'), body = getComputedStyle(document.body || document.documentElement).backgroundColor;
        return { bg: v('--hoard-deep', '--hoard-base') || (meta && meta.content) || body || '', fg: v('--hoard-text', '--hoard-tinta'), muted: v('--hoard-text-muted', '--hoard-tinta-2'), accent: v('--hoard-accent', '--hoard-acento') };
      })()`, true);
      const got = Object.fromEntries(Object.entries(read).map(([k, v]) => [k, toHex(v)]).filter(([, v]) => v));
      if (Object.entries(got).every(([k, v]) => this.colours[k] === v)) return;
      this.colours = { ...this.colours, ...got };
      this.toBar('hoard:colours', this.colours);
      this.reframe();
    } catch { /* the page is not ready */ }
  }

  // ---- arriving, and waiting for what is not there
  /** Load an address of this app; if nothing answers yet, say so in the window and load it as soon as it does. */
  async go(url, { first = false } = {}) {
    if (first && !(await listens(url, 160))) { this.wait(url); return; }
    this.waiting = null;
    this.view.webContents.loadURL(url).catch(() => { /* did-fail-load says it */ });
  }

  /** Nothing answers there. The window shows what it is waiting for and what can be done; the address loads as soon as it answers. */
  async wait(url) {
    if (this.waiting) { this.waiting.url = url; return; }
    const mine = this.waiting = { url, since: Date.now() };
    this.reframe();
    const wc = this.view.webContents;
    await wc.loadFile(path.join(PAGES, 'wait.html'), { query: { name: this.args.name, hub: this.home ? '1' : '', bg: this.colours.bg, fg: this.colours.fg } }).catch(() => {});
    this.waiter?.(mine, (state) => { if (this.waiting === mine && !wc.isDestroyed()) wc.send('hoard:wait', state); });
    while (this.waiting === mine && this.win) {
      if (await listens(mine.url, 700) && (!this.home || await this.hub.answers())) {
        if (this.waiting !== mine || !this.win) return;
        this.waiting = null;
        this.log('arrived', { ms: Date.now() - mine.since });
        await wc.loadURL(mine.url).catch(() => {});
        wc.navigationHistory.clear();
        this.reframe();
        this.arrived?.();
        return;
      }
      await new Promise((done) => { setTimeout(done, 150); });
    }
  }

  // ---- menu and keys
  zoom(step) {
    const wc = this.view.webContents;
    wc.setZoomFactor(step === 0 ? 1 : Math.min(3, Math.max(0.5, Math.round((wc.getZoomFactor() + step) * 10) / 10)));
    this.save();
  }

  menu(at) {
    if (!this.win) return;
    const wc = this.view.webContents;
    const history = wc.navigationHistory;
    const here = () => (wc.getURL().startsWith('http') ? wc.getURL() : this.args.url);
    const options = { window: this.win };
    if (at) {
      const b = this.win.getContentBounds();
      // From the bar, a point of the window; from the title, one of the screen.
      Object.assign(options, at.screen === false ? { x: Math.round(at.x), y: Math.round(at.y) } : { x: Math.round(at.x - b.x), y: Math.round(at.y - b.y) });
    }
    Menu.buildFromTemplate([
      { label: tr('Recargar', 'Reload'), accelerator: 'F5', click: () => wc.reload() },
      { label: tr('Recargar sin caché', 'Reload without cache'), accelerator: 'Ctrl+F5', click: () => wc.reloadIgnoringCache() },
      { type: 'separator' },
      { label: tr('Atrás', 'Back'), accelerator: 'Alt+Left', enabled: history.canGoBack(), click: () => history.goBack() },
      { label: tr('Adelante', 'Forward'), accelerator: 'Alt+Right', enabled: history.canGoForward(), click: () => history.goForward() },
      { label: tr('Ir al inicio', 'Go to the start'), click: () => this.goHome() },
      { type: 'separator' },
      { label: tr('Ampliar', 'Zoom in'), accelerator: 'Ctrl+=', click: () => this.zoom(+0.1) },
      { label: tr('Reducir', 'Zoom out'), accelerator: 'Ctrl+-', click: () => this.zoom(-0.1) },
      { label: tr('Tamaño real', 'Actual size'), accelerator: 'Ctrl+0', click: () => this.zoom(0) },
      { type: 'separator' },
      { id: 'browser', label: tr('Abrir en el navegador', 'Open in the browser'), click: () => this.openExternal(here()) },
      { label: tr('Copiar dirección', 'Copy the address'), click: () => clipboard.writeText(here()) },
      { label: tr('Siempre encima', 'Always on top'), type: 'checkbox', checked: this.win.isAlwaysOnTop(), click: (item) => this.win.setAlwaysOnTop(item.checked) },
      { label: tr('Herramientas de desarrollo', 'Developer tools'), accelerator: 'Ctrl+Shift+I', click: () => wc.toggleDevTools() },
      ...(this.menuExtra?.() || []),
      { type: 'separator' },
      { label: tr('Cerrar ventana', 'Close the window'), accelerator: 'Ctrl+W', click: () => this.win.close() },
    ]).popup(options);
  }

  goHome() { this.beforeHome?.(); this.go(this.args.home || this.args.url); }

  /** The keys the menu shows, also when the page has the focus. */
  key(e, input) {
    if (input.type !== 'keyDown') return;
    const wc = this.view.webContents;
    const history = wc.navigationHistory;
    const ctrl = input.control || input.meta;
    const k = input.key.toLowerCase();
    const does = k === 'f5' ? () => (ctrl ? wc.reloadIgnoringCache() : wc.reload())
      : ctrl && input.shift && k === 'i' ? () => wc.toggleDevTools()
        : ctrl && input.alt ? null                                  // AltGr types on a Spanish keyboard
          : ctrl && (k === '=' || k === '+') ? () => this.zoom(+0.1)
            : ctrl && k === '-' ? () => this.zoom(-0.1)
              : ctrl && k === '0' ? () => this.zoom(0)
                : ctrl && k === 'w' ? () => this.win.close()
                  : input.alt && k === 'arrowleft' && history.canGoBack() ? () => history.goBack()
                    : input.alt && k === 'arrowright' && history.canGoForward() ? () => history.goForward() : null;
    if (does) { e.preventDefault(); does(); }
  }
}

/** The messages of the pages, answered by the window they come from. */
function wire() {
  const of = (e, page = true) => [...all].find((w) => w.win && (e.sender === w.view.webContents || (!page && e.sender === w.bar.webContents)));
  ipcMain.on('hoard:menu', (e, pos) => {
    const window = of(e, false);
    if (!window) return;
    const b = window.bar.getBounds();
    window.menu({ screen: false, x: b.x + Math.round(pos?.x ?? 8), y: b.y + Math.round(pos?.y ?? BAR_H) });
  });
  ipcMain.on('hoard:home', (e) => of(e, false)?.goHome());
  ipcMain.on('hoard:reload', (e) => of(e, false)?.view.webContents.reload());
  ipcMain.on('hoard:page', (e, page) => of(e)?.told(page));
  ipcMain.on('hoard:repainted', (e) => { const w = of(e); if (w && !w.waiting) { clearTimeout(w.repaint); w.repaint = setTimeout(() => w.readColours(), 40); } });
  ipcMain.on('hoard:wait-do', (e, what) => { const window = of(e); if (window?.waiting) window.waitDo?.(what); });
  // A file dragged out of the app (hoardWindow.startDrag): only from its page, only a local file that exists.
  ipcMain.on('hoard:start-drag', (e, file) => {
    const window = of(e);
    if (!window) return;
    try { if (typeof file !== 'string' || !path.isAbsolute(file) || !fs.statSync(file).isFile()) return; } catch { return; }
    e.sender.startDrag({ file, icon: dragPicture(file, window.args.icon) });
    window.log('drag', file);
  });
}

/** What goes under the pointer: the picture itself, else the app's icon, else one clear pixel. */
function dragPicture(file, icon) {
  let picture = /\.(png|jpe?g|gif|webp|bmp)$/i.test(file) ? nativeImage.createFromPath(file) : null;
  if ((!picture || picture.isEmpty()) && icon) picture = nativeImage.createFromPath(icon);
  if (!picture || picture.isEmpty()) picture = nativeImage.createFromDataURL('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==');
  return picture.getSize().width > 96 ? picture.resize({ width: 96 }) : picture;
}

module.exports = { AppWindow, BAR_H, dragPicture, wire };
