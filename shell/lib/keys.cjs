'use strict';
// The key that works in any program. If another one already has it, the next free one takes its place and it is said which.
const { globalShortcut } = require('electron');

const SPARE = ['Ctrl+Alt+J', 'Ctrl+Alt+K', 'Ctrl+Alt+Shift+K', 'Ctrl+Alt+Insert'];

class Keys {
  constructor({ log }) { this.log = log; this.inUse = ''; this.taken = []; }

  /** Ask the system for `wanted`; what it gave is in `inUse` ('' for none) and what it refused in `taken`. */
  hold(wanted, press, api = globalShortcut) {
    this.free(api);
    this.taken = [];
    if (!wanted) return '';
    for (const keys of [wanted, ...SPARE.filter((k) => k !== wanted)]) {
      let given = false;
      try { given = api.register(keys, press); } catch (err) { this.log('keys', String(err)); }
      if (given) { this.inUse = keys; break; }
      this.taken.push(keys);
    }
    this.log('keys', this.inUse || 'none', this.taken);
    return this.inUse;
  }

  free(api = globalShortcut) { if (this.inUse) { try { api.unregister(this.inUse); } catch { /* it was not ours any more */ } this.inUse = ''; } }
}

/** A key held down comes many times: only the first counts, until what it opened has gone some other way. */
class Once {
  constructor(ms = 200) { this.ms = ms; this.last = 0; }

  first(now = Date.now()) { const held = now - this.last < this.ms; this.last = now; return !held; }

  again() { this.last = 0; }
}

module.exports = { Keys, Once, SPARE };
