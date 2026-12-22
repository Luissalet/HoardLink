'use strict';
// The tray at the edge of the screen: it comes out while something is dragged towards it from any program, takes it, says
// where it would go and leaves. The helper says that something may be coming; a window that is not seen makes sure that it can
// be dropped; only then the tray shows.
const { screen } = require('electron');
const { Little } = require('./little.cjs');
const { STRIP, boundsOf, stripOf, zonesOf } = require('./spots.cjs');

const AWAY_MS = 380;           // how long the pointer is away before it goes
const real = (rect) => (screen.dipToScreenRect ? screen.dipToScreenRect(null, rect) : rect);
const inside = (p, r, air = 0) => p.x >= r.x - air && p.x < r.x + r.width + air && p.y >= r.y - air && p.y < r.y + r.height + air;

class Edge {
  /** options: {hub, glass, log, system, colours, openExternal, edge(): 'bottom' | … | 'off'} */
  constructor(options) {
    Object.assign(this, options);
    const common = { width: STRIP.width, height: STRIP.height, hub: this.hub, colours: this.colours, openExternal: this.openExternal, log: this.log };
    this.page = new Little({ ...common, name: 'tray', route: '/outside/tray', glass: this.glass, dress: (win) => this.system.dress(win), heard: (what, data) => this.heard(what, data) });
    this.catcher = new Little({ ...common, name: 'edge', route: '', local: 'edge.html', glass: { material: 'none' }, colours: () => ({ bg: '#00000000' }), window: { transparent: true, hasShadow: false },
      dress: (win) => this.system.dress(win), heard: (what) => { if (what === 'caught') this.reveal(); } });
    this.state = 'away';          // away, near (nobody sees it), out (with something coming), kept (it has it), open (by hand)

    this.system.on('near', (e) => this.near(e));
    this.system.on('far', () => { if (this.state === 'near') this.hide(); });
    this.system.on('free', () => this.free());
    this.page.win.on('blur', () => { if (this.state === 'open') setTimeout(() => { if (this.state === 'open' && !this.page.win.isFocused()) this.hide(); }, 80); });
    this.page.win.on('close', (e) => { e.preventDefault(); this.hide(); });
  }

  /** What the helper has to watch, in real pixels. */
  zones() {
    return zonesOf(this.edge(), screen.getAllDisplays()).map((z) => { const r = real(z.rect); return { id: z.id, rect: [r.x, r.y, r.x + r.width, r.y + r.height], dwell: z.dwell }; });
  }

  near({ zone }) {
    if (this.state === 'open' || this.state === 'out') return;
    const display = screen.getAllDisplays().find((d) => String(d.id) === zone);
    if (!display) return;
    this.bounds = stripOf(this.edge(), display.workArea);
    if (this.state === 'kept' && this.page.visible) { this.reveal(); return; }
    this.state = 'near';
    this.catcher.tell({});
    this.catcher.show(this.bounds, { focus: false });
  }

  reveal() {
    if (this.state !== 'near' && this.state !== 'kept') return;
    this.state = 'out';
    this.page.tell({ do: 'open', why: 'drag', edge: this.edge() });
    this.page.show(this.bounds, { focus: false });
    this.page.win.moveTop();
    // What is being dragged finds the tray under it. The other one is no longer needed, but X11 does not forgive a window that
    // goes while something is over it.
    if (process.platform !== 'linux') setTimeout(() => this.catcher.hide(), 120);
    this.follow();
  }

  /** While something is being dragged it stays as long as the pointer is near. */
  follow() {
    clearInterval(this.pace);
    let last = Date.now();
    this.pace = setInterval(() => {
      if (this.state !== 'out') { clearInterval(this.pace); return; }
      if (inside(screen.getCursorScreenPoint(), this.bounds, 28)) last = Date.now();
      else if (Date.now() - last > AWAY_MS) this.hide();
    }, 100);
  }

  /** The button was let go: here, and the page says what it has got; anywhere else, there is nothing to wait for. */
  free() {
    if (this.state === 'near') { this.hide(); return; }
    if (this.state === 'out') setTimeout(() => { if (this.state === 'out' && !inside(screen.getCursorScreenPoint(), this.bounds)) this.hide(); }, 500);
  }

  heard(what, data) {
    if (what === 'kept') this.state = 'kept'; else if (what === 'done' && this.state !== 'near') this.hide();
    else if (what === 'room' && this.page.visible) this.room(data.mode);
  }

  /** A look at a piece, or what can be done with it, takes the middle of the screen; then the tray is back in its place. */
  room(mode) {
    const area = screen.getDisplayMatching(this.bounds).workArea;
    if (mode) { this.state = 'open'; this.page.show(boundsOf(mode, area)); } else this.page.win.setBounds(this.bounds);
  }

  /** Open it by hand, where the pointer is. */
  open() {
    const edge = this.edge() === 'off' ? 'bottom' : this.edge();
    this.bounds = stripOf(edge, screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea);
    this.state = 'open';
    this.page.tell({ do: 'open', why: 'hand', edge });
    this.page.show(this.bounds);
  }

  hide() {
    if (this.state === 'away') return;
    this.state = 'away';
    this.catcher.hide();
    this.page.hide();
    this.page.tell({ do: 'gone' });
  }

  setGlass(material) { this.page.setGlass(material); }

  close() { clearInterval(this.pace); this.page.close(); this.catcher.close(); }
}

module.exports = { Edge };
