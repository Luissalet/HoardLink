'use strict';
// What waits for the person, next to the clock: the icon says that there is something, and a press opens the list to answer it
// there and then.
const { nativeImage, screen } = require('electron');
const { Little } = require('./little.cjs');
const { boundsOf, panelOf } = require('./spots.cjs');

const SIZE = 32;

/** Pure: the icon's pixels (BGRA) with a round amber mark in its corner. */
function marked(pixels, size = SIZE, { colour = [0x4f, 0xb8, 0xec], ring = 2.2, radius = size * 0.2 } = {}) {
  const out = Buffer.from(pixels);
  const c = size - radius - 0.5;
  for (let y = 0; y < size; y += 1) for (let x = 0; x < size; x += 1) {
    const far = Math.hypot(x + 0.5 - c, y + 0.5 - c);
    if (far > radius + ring + 0.5) continue;
    const i = (y * size + x) * 4;
    const inner = Math.max(0, Math.min(1, radius + 0.5 - far));                 // the dot, its edge smooth
    const hole = Math.max(0, Math.min(1, radius + ring + 0.5 - far)) * (1 - inner);     // and a gap around it, so it is seen on any icon
    for (let k = 0; k < 3; k += 1) out[i + k] = Math.round(out[i + k] * (1 - hole) * (1 - inner) + colour[k] * inner);
    out[i + 3] = Math.round(out[i + 3] * (1 - hole) * (1 - inner) + 255 * inner);
  }
  return out;
}

class Panel {
  /** options: {hub, glass, log, system, colours, openExternal, icon, does: {desk(), palette(), go(url)}, spot(): the icon's place} */
  constructor(options) {
    Object.assign(this, options);
    this.height = 220;
    this.page = new Little({ name: 'waiting', route: '/outside/waiting', width: 440, height: this.height, hub: this.hub, glass: this.glass, colours: this.colours, openExternal: this.openExternal,
      log: this.log, dress: (win) => this.system.dress(win), heard: (what, data) => this.heard(what, data), putAway: () => this.hide() });
    this.page.win.on('blur', () => setTimeout(() => { if (this.page.visible && !this.page.win.isFocused() && !this.page.win.webContents.isDevToolsFocused()) this.hide(); }, 80));
    this.plain = this.icon.resize({ width: SIZE, height: SIZE, quality: 'best' });
    this.lit = nativeImage.createFromBitmap(marked(this.plain.toBitmap()), { width: SIZE, height: SIZE });
  }

  get bounds() {
    const at = this.spot();
    const area = (at.width ? screen.getDisplayMatching(at) : screen.getPrimaryDisplay()).workArea;
    return this.looking ? boundsOf('look', area) : panelOf(at, area, this.height);
  }

  heard(what, data) {
    if (what === 'done' || what === 'go') this.acted();
    if (what === 'done') this.hide();
    else if (what === 'desk') { this.hide(); this.does.desk(); } else if (what === 'palette') { this.hide(); this.does.palette(); } else if (what === 'go') { this.hide(); this.does.go(data.url); } else if (what === 'size' || what === 'look') {
      if (what === 'size') this.height = Number(data.height) || this.height; else this.looking = data.on;
      if (this.page.visible) this.page.win.setBounds(this.bounds);
    }
  }

  /** The icon again puts it away; it had just lost the keyboard to that press. */
  toggle() { if (this.page.visible || Date.now() - (this.gone || 0) < 350) { this.hide(); this.gone = 0; } else this.open(); }

  open() {
    this.looking = false;
    this.page.tell({ do: 'open' });
    this.page.show(this.bounds);
  }

  hide() {
    if (!this.page.visible) return;
    this.gone = Date.now();
    this.page.hide();
    this.page.tell({ do: 'gone' });
  }

  changed() { if (this.page.visible) this.page.tell({ do: 'changed' }); }

  setGlass(material) { this.page.setGlass(material); }

  close() { this.page.close(); }
}

module.exports = { Panel, marked };
