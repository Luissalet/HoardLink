'use strict';
// What the windows cannot ask the system by themselves: which program is in front and what is chosen in it, giving the focus
// back, and what is being dragged towards an edge. win/helper.py does it in a process of its own, started with the Hub's
// interpreter. Without it (another system, no interpreter) every question answers empty and at once.
const { EventEmitter } = require('node:events');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const HELPER = path.join(__dirname, '..', 'win', 'helper.py');
const STUCK_MS = 4000;

/** The number the system knows a window by. */
function numberOf(win) {
  const handle = win.getNativeWindowHandle();
  return handle.length === 8 ? Number(handle.readBigUInt64LE()) : handle.readUInt32LE();
}

class System extends EventEmitter {
  /** `python`: the interpreter without a console. HOARD_DESK names the desk of a test, on any system. */
  constructor({ python = '', log = () => {} } = {}) {
    super();
    this.python = python;
    this.log = log;
    this.wanted = process.platform === 'win32' || Boolean(process.env.HOARD_DESK);
    this.child = null;
    this.ready = false;
    this.next = 1;
    this.parts = new Map();          // "id:part" → what waits for it
    this.watching = null;
    this.falls = [];
  }

  start() {
    if (this.child || this.closed || !this.wanted || !this.python || !fs.existsSync(this.python)) return;
    const child = spawn(this.python, ['-I', HELPER], { stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    this.child = child;
    let rest = '';
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      const lines = (rest + chunk).split('\n');
      rest = lines.pop();
      for (const line of lines) { try { this.heard(JSON.parse(line)); } catch { /* half a line of a process that ended */ } }
    });
    child.stdin.on('error', () => {});
    const gone = (why) => {
      if (this.child !== child) return;
      this.child = null;
      this.ready = false;
      for (const [key, part] of [...this.parts]) { this.parts.delete(key); part(null); }
      this.emit('gone');
      if (this.closed) return;
      this.log('system-gone', String(why));
      const now = Date.now();
      this.falls = [...this.falls.filter((t) => now - t < 3600000), now];
      if (this.falls.length <= 6) setTimeout(() => this.start(), 500 * 3 ** Math.min(4, this.falls.length - 1));
    };
    child.on('error', gone);
    child.on('exit', gone);
  }

  heard(message) {
    if (message.event === 'ready') {
      this.ready = true;
      if (this.watching) this.send({ do: 'watch', ...this.watching });
      this.emit('ready');
    } else if (message.event === 'log') this.log('system', message.text);
    else if (message.event) this.emit(message.event, message);
    else for (const key of Object.keys(message)) this.parts.get(`${message.id}:${key}`)?.(message[key]);
  }

  /** Sends an order; its number, or 0 when nobody is there. */
  send(order) {
    if (!this.child || !this.ready) return 0;
    const id = this.next++;
    this.child.stdin.write(`${JSON.stringify({ ...order, id })}\n`);
    return id;
  }

  /** One part of the answer to an order: null when it does not come within `limit`. */
  part(id, name, limit) {
    if (!id) return Promise.resolve(null);
    return new Promise((resolve) => {
      const key = `${id}:${name}`;
      const timer = setTimeout(() => end(null), limit);
      const end = (value) => { clearTimeout(timer); this.parts.delete(key); resolve(value); };
      this.parts.set(key, end);
    });
  }

  /** The program in front, and then what is chosen in it: {front, chosen}, two promises. */
  grab() {
    const id = this.send({ do: 'grab', shell: process.pid });
    const chosen = this.part(id, 'chosen', STUCK_MS);
    // A program that never answers keeps the helper waiting for it: another one takes its place.
    if (id) chosen.then((got) => { if (got === null && this.child) { this.log('system-stuck'); this.child.kill(); } });
    return { front: this.part(id, 'front', 1000), chosen };
  }

  /** Give the focus back to the program of the last grab. */
  back() { return this.part(this.send({ do: 'back' }), 'ok', 400); }

  /** Put a window of another process in front, by its number; `kin`: only if one of the family is in front now. */
  bring(window, kin = false) { return this.part(this.send({ do: 'bring', window, kin }), 'ok', 600); }

  /** What was copied last: {paths?, text?, image?, age}. */
  clip() { return this.part(this.send({ do: 'clip' }), 'clip', 700); }

  /** The next program that opens a window may put it in front. */
  allow() { this.send({ do: 'allow' }); }

  /** This window appears and goes at once, without the system's animation. */
  dress(win) {
    if (process.platform !== 'win32') return;
    this.send({ do: 'dress', window: numberOf(win) });
  }

  /** From now on 'near', 'far' and 'free' tell of something dragged to a zone, and 'full' of a game on the whole screen. */
  watch(zones, full = true) {
    this.watching = { zones, full, own: process.execPath };
    this.send({ do: 'watch', ...this.watching });
  }

  close() {
    this.closed = true;
    const child = this.child;
    if (!child) return;
    this.send({ do: 'quit' });
    child.stdin.end();
    setTimeout(() => { if (child.exitCode === null) child.kill(); }, 500).unref();
  }
}

module.exports = { System, numberOf };
