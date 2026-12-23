'use strict';
// The house outside its windows: the icon next to the clock, the palette over any program, the tray at the edge of the screen
// and what waits for a decision. The Hub lives here: closing its window hides it, and "Cerrar Hoard Hub" stops the Hub itself.
const { app, globalShortcut, ipcMain, Menu, screen, Tray } = require('electron');
const path = require('node:path');
const { readJson, writeJson } = require('./files.cjs');
const { Edge } = require('./edge.cjs');
const { Keys, Once } = require('./keys.cjs');
const { Little } = require('./little.cjs');
const { Palette } = require('./palette.cjs');
const { Panel } = require('./panel.cjs');
const { System } = require('./system.cjs');
const { tr } = require('./words.cjs');

const DEFAULTS = { keys: 'Ctrl+Alt+J', edge: 'bottom', notices: true };

class House {
  /** options: {args, dataDir, hubData, hub, glass, log, window, settings(), closeHub(), refresh(), openExternal(url), capture: {open(), key}, reread()} */
  constructor(options) {
    Object.assign(this, options);
    this.notesFile = path.join(this.hubData, 'outside-notes.json');
    this.system = new System({ python: this.hub.starter[0], log: this.log });
    this.keys = new Keys({ log: this.log });
    this.once = new Once();
    this.acted = 0;                // when the person last asked for something in one of these windows
    const common = { acted: () => { this.acted = Date.now(); }, hub: this.hub, glass: this.glass, log: this.log, system: this.system, colours: () => this.window.colours, openExternal: this.openExternal };
    this.palette = new Palette({ ...common, gone: () => this.once.again(), does: { waiting: () => this.waiting.open(), desk: () => this.open('#hub/home'), note: (body) => this.keepNote(body), start: () => this.hub.start(), capture: () => this.capture?.open(), tray: () => this.edge.open() } });
    this.edge = new Edge({ ...common, edge: () => this.now?.edge || 'off' });
    this.waiting = new Panel({ ...common, icon: this.window.icon, spot: () => this.tray?.getBounds() || {}, does: { desk: () => this.open('#hub/home'), palette: () => this.palette.press(), go: (url) => this.go(url) } });
    this.pages = [this.palette.page, this.edge.page, this.edge.catcher, this.waiting.page];
    ipcMain.on('outside:say', (e, what, data) => { for (const page of this.pages) if (page.from(e.sender)) page.said(what, data); });

    this.tray = new Tray(this.waiting.plain);
    this.tray.setToolTip(this.args.name);
    this.tray.on('click', () => { if (this.now?.notices === false) this.open(); else this.waiting.toggle(); });
    this.tray.on('double-click', () => { this.waiting.hide(); this.open(); });

    this.system.on('ready', () => { for (const page of this.pages) this.system.dress(page.win); this.look(); this.tell(); });
    this.system.on('gone', () => this.tell());
    this.system.on('full', ({ on }) => { this.log('full-screen', on); try { globalShortcut.setSuspended(on); } catch { /* not on this system */ } });
    this.system.start();
    app.on('before-quit', () => { Little.ends = true; });

    for (const event of ['display-added', 'display-removed', 'display-metrics-changed']) screen.on(event, () => this.look());
    this.hub.on('up', () => { for (const page of this.pages) page.load(); this.tell(); this.sendNotes(); this.count(); });
    this.hub.on('event', (event) => this.heard(event));
    this.hub.follow();
    for (const page of this.pages) page.fallBack();
    this.set();
  }

  // ---- settings
  set() {
    const now = { ...DEFAULTS, ...this.settings() };
    const same = this.now && JSON.stringify(now) === JSON.stringify(this.now);
    this.now = now;
    if (same) return;
    if (this.asked !== now.keys) { this.asked = now.keys; this.keys.hold(now.keys, () => this.pressed()); }
    this.menu();
    this.count();
    this.look();
    this.tell();
  }

  changed() { this.set(); }

  /** The key of the palette. Held down it comes many times: once is enough. */
  pressed() { if (this.once.first()) this.palette.press(); }

  /** What is watched: a game on the whole screen, and what is dragged to the edges. */
  look() { this.system.watch(this.edge.zones(), true); }

  setGlass(material) { for (const page of [this.palette, this.edge, this.waiting]) page.setGlass(material); this.tell(); }

  /** The Hub knows what this window managed to do with its settings. */
  tell(more = {}) {
    if (!this.hub.up) return;
    this.hub.ask('/api/outside/now', { method: 'POST', body: { keys: this.keys.inUse, taken: this.keys.taken, glass: { material: this.glass.material, why: this.glass.why },
      helper: this.system.ready, version: app.getVersion(), ...more } }).catch(() => {});
  }

  // ---- what happens in the family
  heard({ type, data }) {
    if (type === 'waiting.changed') { this.count(data); this.waiting.changed(); } else if (type === 'outside.changed') this.reread();
    else if (type === 'outside.show') this.show(data || {});
    else if (type === 'outside.front' && data?.window) this.front(data.window);
    else if (type === 'outside.open' && data?.url) { this.go(data.url); this.tell({ shown: data.key }); }
  }

  /** A window of the family wants to be in front: yes, if the person has just asked for something here or is in another of them. */
  front(window) { this.system.bring(window, Date.now() - this.acted > 20000); }

  show({ what, key, things, query }) {
    if (what === 'palette') this.palette.press({ things: things?.length ? things : undefined, query: query || undefined });
    else if (what === 'tray') this.edge.open();
    else if (what === 'waiting') this.waiting.open();
    else return;
    this.tell({ shown: key });
  }

  /** An address that a notice leads to: a page of the Hub here, anything else in the browser. */
  go(url) {
    if (this.window.mine(url)) { this.window.show(); this.window.go(url); } else this.openExternal(url);
  }

  // ---- notes written while the Hub was away
  keepNote(body) {
    const notes = readJson(this.notesFile, []);
    writeJson(this.notesFile, [...(Array.isArray(notes) ? notes : []), { ...body, at: Date.now() }].slice(-200));
    if (this.hub.up) this.sendNotes(); else this.hub.start();
  }

  async sendNotes() {
    if (this.sending) return;
    this.sending = true;
    try {
      let notes = readJson(this.notesFile, []);
      while (Array.isArray(notes) && notes.length) {
        const { at, wait, ...body } = notes[0];
        const { status } = await this.hub.ask('/api/capture/add', { method: 'POST', body, timeout: 20000 });
        if (status >= 500 || status === 401) break;
        notes = readJson(this.notesFile, []).slice(1);                                  // the same key twice is one note
        writeJson(this.notesFile, notes);
      }
    } catch { /* the Hub went away again: they stay */ } finally { this.sending = false; }
  }

  // ---- the icon
  /** How much waits: a mark on the icon, and how many when the pointer rests on it. */
  async count(said) {
    let n = said;
    if (!n) { try { n = (await this.hub.ask('/api/waiting/count')).data || {}; } catch { return; } }
    if (!this.tray) return;
    const { total = 0, expiring = 0 } = n;
    const seen = this.now?.notices === false ? 0 : total;
    this.tray.setImage(seen ? this.waiting.lit : this.waiting.plain);
    this.tray.setToolTip(!seen ? this.args.name : `${this.args.name}\n${total === 1 ? tr('Una cosa espera', 'One thing waits') : tr(`${total} cosas esperan`, `${total} things wait`)}${expiring ? tr(`, ${expiring} con hora`, `, ${expiring} with a deadline`) : ''}`);
    this.waits = total;
  }

  menu() {
    this.tray.setContextMenu(Menu.buildFromTemplate([
      { label: tr(`Abrir ${this.args.name}`, `Open ${this.args.name}`), click: () => this.open() },
      { label: tr('Buscar o hacer', 'Search or do'), accelerator: this.keys.inUse || undefined, registerAccelerator: false, click: () => this.palette.press() },
      { label: tr('Lo que espera', 'What waits'), click: () => this.waiting.open() },
      { label: tr('Bandeja', 'Tray'), click: () => this.edge.open() },
      ...(this.capture ? [{ label: tr('Capturar', 'Capture'), accelerator: this.capture.key || undefined, registerAccelerator: false, click: () => this.capture.open() }] : []),
      { type: 'separator' },
      { label: tr(`Cerrar ${this.args.name}`, `Close ${this.args.name}`), click: () => this.closeHub() },
    ]));
  }

  open(place = '') {
    this.window.show();
    if (place) this.window.go(this.hub.url + '/' + place);
    this.refresh();
  }

  close() {
    this.keys.free();
    this.system.close();
    for (const page of this.pages) page.close();
    this.tray?.destroy();
    this.tray = null;
  }
}

module.exports = { House };
