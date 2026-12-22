'use strict';
// The palette over any program: a key, and it is there with what was chosen in the program in front. Escape, and that
// program has the keyboard again.
const { screen } = require('electron');
const { Little } = require('./little.cjs');
const { SIZES, boundsOf } = require('./spots.cjs');
const { numberOf } = require('./system.cjs');

const FRONT_MS = 45;            // what the program in front may take to be known before the palette is shown anyway
const COPIED_S = 90;            // what was copied this long ago is still at hand

const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });
/** What a person would call the program: its description, else its file without the extension. */
const called = (front, chosen) => chosen?.program || (front?.exe || '').replace(/^.*[\\/]/, '').replace(/\.exe$/i, '').replace(/^./, (c) => c.toUpperCase());

class Palette {
  /** options: {hub, glass, log, system, colours, openExternal, gone(), does: {waiting(), desk(), note(body), start(), capture(), tray()}} */
  constructor(options) {
    Object.assign(this, options);
    this.mode = 'hidden';
    this.turn = 0;
    this.page = new Little({ name: 'palette', route: '/outside/palette', local: 'palette.html', width: SIZES.palette[0], height: SIZES.palette[1], hub: this.hub, glass: this.glass,
      colours: this.colours, openExternal: this.openExternal, log: this.log, dress: (win) => this.system.dress(win), heard: (what, data) => this.heard(what, data), putAway: () => this.hide() });
    this.page.win.on('blur', () => { if (this.mode !== 'hidden' && this.mode !== 'notice') setTimeout(() => this.lost(), 60); });
  }

  /** The key. Again, and it goes. */
  async press(more = {}) {
    if (this.mode !== 'hidden' && this.mode !== 'notice' && !more.things && !more.query) { this.hide({ keyed: true }); return; }
    const began = performance.now();
    const turn = this.turn = this.turn + 1;
    const asked = this.system.grab();
    const front = await Promise.race([asked.front, wait(FRONT_MS)]);
    if (turn !== this.turn) return;
    this.mode = 'palette';
    this.area = this.where(front);
    this.page.show(boundsOf('palette', this.area));
    this.began = began;
    // Should Windows leave the keyboard where it was, it is brought here.
    setTimeout(() => { if (turn === this.turn && this.mode !== 'hidden' && !this.page.win.isFocused()) this.system.bring(numberOf(this.page.win)); }, 70);
    this.page.tell({ do: 'open', n: turn, again: true, ...more });
    if (more.things) return;
    const chosen = await asked.chosen;
    // How much and from where, never what: it tells whether this works with a program.
    this.log('chosen', { exe: front?.exe || '', files: chosen?.paths?.length || 0, letters: chosen?.text?.length || 0, page: Boolean(chosen?.url), ms: Math.round(performance.now() - began) });
    if (turn !== this.turn || this.mode === 'hidden') return;
    const name = called(front, chosen);
    if (chosen && (chosen.paths?.length || chosen.text || chosen.url)) this.page.tell({ do: 'chosen', chosen, offered: !chosen.paths?.length && !chosen.text, from: name });
    const clip = await this.system.clip();
    const same = clip && ((clip.text && clip.text === chosen?.text) || (clip.paths && String(clip.paths) === String(chosen?.paths)));
    if (turn === this.turn && clip && !same && clip.age !== null && clip.age < COPIED_S && (clip.text || clip.paths)) this.page.tell({ do: 'copied', clip });
  }

  /** The screen of the program in front, where the person is looking; without it, the one of the pointer. */
  where(front) {
    const [left, top, right, bottom] = front?.rect || [];
    if (right > left && !front.kind?.startsWith('desktop')) {
      const rect = { x: left, y: top, width: right - left, height: bottom - top };
      return screen.getDisplayMatching(screen.screenToDipRect ? screen.screenToDipRect(null, rect) : rect).workArea;
    }
    return screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
  }

  heard(what, data) {
    if (what === 'seen') { if (this.began) { this.took = Math.round(performance.now() - this.began); this.log('palette', `${this.took} ms`); this.began = 0; } } else if (what === 'mode') this.turnTo(data);
    else if (what === 'waiting') this.does.waiting();
    else if (what === 'desk') this.does.desk();
    else if (what === 'note') this.does.note(data);
    else if (what === 'start') this.does.start();
    else if (what === 'capture') this.does.capture();
    else if (what === 'tray') this.does.tray();
  }

  turnTo({ mode, width, height }) {
    if (mode === 'none') { this.hide(); return; }
    if (this.mode === 'hidden' && mode !== 'notice' && mode !== 'ask') return;          // it came after the person had gone
    const was = this.mode;
    this.mode = mode;
    if (mode === 'notice') {
      const area = this.area || screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
      if (was !== 'notice' && was !== 'hidden') this.giveBack();
      this.page.show(boundsOf('notice', area, { width, height }), { focus: false });
      return;
    }
    if (!this.area) this.area = this.where(null);
    if (was === 'notice' || was === 'hidden') this.page.show(boundsOf(mode, this.area)); else this.page.win.setBounds(boundsOf(mode, this.area));
  }

  giveBack() { this.acted(); this.system.allow(); return this.system.back(); }

  hide({ back = true, keyed = false } = {}) {
    if (this.mode === 'hidden') return;
    if (!keyed) this.gone();                  // the next press opens it, however soon it comes
    const had = this.mode;
    this.mode = 'hidden';
    this.turn += 1;
    // The keyboard goes back while this still has it to give.
    const given = back && had !== 'notice' ? Promise.race([this.giveBack(), wait(80)]) : Promise.resolve();
    given.then(() => { if (this.mode === 'hidden') { this.page.hide(); this.page.tell({ do: 'gone' }); } });
  }

  /** Something else was clicked: it goes, and what was clicked keeps the keyboard. */
  lost() {
    if (this.mode === 'hidden' || this.mode === 'notice' || this.page.win.isDestroyed() || this.page.win.isFocused() || this.page.win.webContents.isDevToolsFocused()) return;
    this.hide({ back: false });
  }

  setGlass(material) { this.page.setGlass(material); }

  close() { this.page.close(); }
}

module.exports = { Palette, called };
