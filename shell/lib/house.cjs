'use strict';
// The house next to the clock. The Hub lives in the notification area: closing its window hides it there, and "Cerrar
// Hoard Hub" stops the Hub itself.
const { Menu, Tray } = require('electron');
const { tr } = require('./words.cjs');

class House {
  /** options: {args, dataDir, hubData, hub, glass, log, window, settings(), closeHub(), refresh(), openExternal(url), capture: {open(), key}} */
  constructor(options) {
    Object.assign(this, options);
    this.tray = new Tray(this.window.icon.resize({ width: 32, height: 32, quality: 'best' }));
    this.tray.setToolTip(this.args.name);
    this.tray.setContextMenu(Menu.buildFromTemplate([
      { label: tr(`Abrir ${this.args.name}`, `Open ${this.args.name}`), click: () => this.open() },
      ...(this.capture ? [{ label: tr('Capturar', 'Capture'), accelerator: this.capture.key || undefined, registerAccelerator: false, click: () => this.capture.open() }] : []),
      { type: 'separator' },
      { label: tr(`Cerrar ${this.args.name}`, `Close ${this.args.name}`), click: () => this.closeHub() },
    ]));
    this.tray.on('click', () => this.open());
  }

  open() {
    this.window.show();
    this.refresh();
  }

  setGlass() {}

  changed() {}

  close() { this.tray?.destroy(); this.tray = null; }
}

module.exports = { House };
