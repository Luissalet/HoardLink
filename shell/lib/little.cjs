'use strict';
// A small window of the house over whatever is on the screen: no title bar, no taskbar button, the system's corners, shadow
// and glass. It is made once, with its page loaded, and from then on it only comes and goes.
const { BrowserWindow, shell } = require('electron');
const path = require('node:path');

const CLEAR = '#00000000';
const ROOT = path.join(__dirname, '..');

class Little {
  /** The program is ending: nothing holds on to its window any more. */
  static ends = false;

  /** options: {name, route, local?, width, height, hub, glass, colours(), openExternal(url), log, dress(win), heard(what, data), putAway(), window?} */
  constructor(options) {
    Object.assign(this, options);
    this.waiting = [];
    this.ready = false;
    this.build();
  }

  build() {
    const material = this.glass.material;
    this.win = new BrowserWindow({
      width: this.width, height: this.height, show: false, frame: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false,
      skipTaskbar: true, alwaysOnTop: true, title: 'Hoard', acceptFirstMouse: true, hasShadow: true,
      ...(process.platform === 'win32' ? { type: 'toolbar' } : {}),
      backgroundColor: material === 'none' ? this.colours().bg : CLEAR,
      ...(material !== 'none' ? { backgroundMaterial: material } : {}),
      ...this.window,
      webPreferences: { preload: path.join(ROOT, 'preload-outside.cjs'), contextIsolation: true, sandbox: true, backgroundThrottling: false, spellcheck: false,
        additionalArguments: [`--hoard-glass=${material}`, `--hoard-hub-origin=${this.hub.url}`] },
    });
    const { win } = this;
    win.setAlwaysOnTop(true, 'pop-up-menu');
    if (process.platform === 'win32') this.dress?.(win);
    win.on('close', (e) => { if (!Little.ends) { e.preventDefault(); this.putAway?.(); } });
    const wc = win.webContents;
    wc.on('did-start-navigation', (e) => { if (e.isMainFrame && !e.isSameDocument) this.ready = false; });
    wc.on('did-fail-load', (_e, code, _d, url, isMain) => { if (isMain && code !== -3 && !url.startsWith('file:')) this.fallBack(); });
    wc.on('render-process-gone', (_e, d) => { this.log(this.name, 'gone', d.reason); if (d.reason !== 'clean-exit' && !win.isDestroyed()) setTimeout(() => this.load(), 500); });
    wc.setWindowOpenHandler(({ url }) => { if (/^(https?|mailto):/i.test(url)) this.openExternal(url); return { action: 'deny' }; });
    wc.on('will-navigate', (e, url) => { e.preventDefault(); if (/^(https?|mailto):/i.test(url)) this.openExternal(url); });
  }

  /** Its page of the Hub, or what it can do without one. */
  load() {
    if (this.win.isDestroyed() || !this.route) return;                 // one with nothing of the Hub in it
    this.win.webContents.loadURL(this.hub.url + this.route).catch(() => {});
  }

  fallBack() {
    if (this.local) this.win.webContents.loadFile(path.join(ROOT, 'pages', this.local)).catch(() => {});
  }

  /** A message for the page; it waits until the page says it is ready. */
  tell(message) {
    if (this.win.isDestroyed()) return;
    if (this.ready) this.win.webContents.send('outside:tell', message); else this.waiting.push(message);
  }

  from(sender) { return !this.win.isDestroyed() && sender === this.win.webContents; }

  said(what, data) {
    if (what === 'ready') {
      this.ready = true;
      for (const message of this.waiting.splice(0)) this.win.webContents.send('outside:tell', message);
    }
    this.heard(what, data);
  }

  setGlass(material) {
    if (this.win.isDestroyed()) return;
    if (process.platform === 'win32') { try { this.win.setBackgroundMaterial(material); } catch (err) { this.log(this.name, String(err)); } }
    this.win.setBackgroundColor(material === 'none' ? this.colours().bg : CLEAR);
    this.win.webContents.send('hoard:glass', material);
  }

  get visible() { return !this.win.isDestroyed() && this.win.isVisible(); }

  show(bounds, { focus = true } = {}) {
    const { win } = this;
    if (win.isDestroyed()) return;
    win.setBounds(bounds);
    if (focus) { win.show(); win.focus(); win.webContents.focus(); } else win.showInactive();
  }

  hide() { if (this.visible) this.win.hide(); }

  close() { if (!this.win.isDestroyed()) this.win.destroy(); }
}

module.exports = { Little };
