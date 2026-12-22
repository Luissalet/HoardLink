'use strict';
// The Hub as the windows see it: whether it answers, its token, what happens in it, and how to start it.
const { EventEmitter } = require('node:events');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { commandParts } = require('./args.cjs');

const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

/** Whether something listens there. A closed port of this computer takes two seconds to say no on Windows, so several
 *  attempts run side by side and the first that connects wins. */
function listens(url, within = 150) {
  const { hostname, port, protocol } = new URL(url);
  const host = hostname.replace(/^\[|\]$/g, '');
  return new Promise((resolve) => {
    const sockets = [];
    let done = false;
    const end = (yes) => {
      if (done) return;
      done = true;
      clearTimeout(limit);
      clearInterval(again);
      for (const s of sockets) s.destroy();
      resolve(yes);
    };
    const attempt = () => {
      const socket = net.connect({ host, port: Number(port) || (protocol === 'https:' ? 443 : 80) });
      sockets.push(socket);
      socket.once('connect', () => end(true));
      socket.once('error', () => {});
    };
    const limit = setTimeout(() => end(false), within);
    const again = setInterval(attempt, 120);
    attempt();
  });
}

class Hub extends EventEmitter {
  /** `dataDir`: the Hub's data folder. `url`: its address, else what the Hub wrote in <data>/url. `starter`: the command that brings it back. */
  constructor({ dataDir, url = '', starter = '', log = () => {} }) {
    super();
    this.dataDir = dataDir;
    this.given = url;
    this.starter = commandParts(starter).slice(0, 2);
    this.log = log;
    this.up = null;
    this.starting = 0;
    this.agent = new http.Agent({ keepAlive: true, maxSockets: 6 });
  }

  get url() {
    if (this.given) return this.given;
    try { return fs.readFileSync(path.join(this.dataDir, 'url'), 'utf8').trim() || 'http://127.0.0.1:8810'; } catch { return 'http://127.0.0.1:8810'; }
  }

  token(name = 'mcp-token') {
    try { return fs.readFileSync(path.join(this.dataDir, name), 'utf8').trim(); } catch { return ''; }
  }

  /** One JSON request. Resolves to {status, data}; rejects when nothing answers in time. */
  ask(route, { method = 'GET', body, timeout = 8000, token = this.token() } = {}) {
    const target = new URL(route, this.url);
    const payload = body === undefined ? null : Buffer.from(JSON.stringify(body));
    return new Promise((resolve, reject) => {
      const req = http.request(target, { method, agent: this.agent, timeout, headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}), Accept: 'application/json',
        ...(payload ? { 'Content-Type': 'application/json', 'Content-Length': payload.length } : {}) } }, (res) => {
        const parts = [];
        res.on('data', (d) => parts.push(d));
        res.on('end', () => {
          let data = null;
          try { data = JSON.parse(Buffer.concat(parts).toString('utf8')); } catch { /* not JSON */ }
          resolve({ status: res.statusCode, data });
        });
        res.on('error', reject);
      });
      req.on('timeout', () => req.destroy(Object.assign(new Error('The Hub did not answer in time'), { name: 'TimeoutError' })));
      req.on('error', reject);
      req.end(payload || undefined);
    });
  }

  async answers(timeout = 3000) {
    try { return (await this.ask('/api/health', { timeout })).data?.service === 'hoard-hub'; } catch { return false; }
  }

  /** A single-use ticket that gives one page of the Hub its session. */
  async ticket() {
    try {
      const { status, data } = await this.ask('/api/ui/launch', { method: 'POST', body: {}, timeout: 3000, token: this.token('hub-ui-launch-token') });
      return status === 200 ? data?.ticket || null : null;
    } catch { return null; }   // the page asks again when the Hub is there
  }

  get canStart() { return this.starter.length === 2 && fs.existsSync(this.starter[0]) && fs.existsSync(this.starter[1]); }

  /** Start the Hub without a window of its own. Once a minute at most, and never while something already has its port. */
  async start() {
    if (!this.canStart || Date.now() - this.starting < 60000) return false;
    this.starting = Date.now();
    if (await listens(this.url, 400)) return false;
    try {
      const child = spawn(this.starter[0], [this.starter[1], '--headless'], { detached: true, stdio: 'ignore', windowsHide: true, cwd: path.dirname(this.starter[1]) });
      child.on('error', (err) => this.log('hub-start-failed', String(err)));
      child.unref();
      this.log('hub-start', this.starter[1]);
      return true;
    } catch (err) {
      this.log('hub-start-failed', String(err));
      return false;
    }
  }

  /** Resolves when it answers, or to false after `limit`. */
  async arrive(limit = 90000) {
    const until = Date.now() + limit;
    while (Date.now() < until) {
      if (await listens(this.url, 600) && await this.answers()) return true;
      await wait(120);
    }
    return false;
  }

  /** Follow what happens in the family. Emits 'event' ({type, data}), and 'up' / 'down' when the Hub comes and goes. */
  follow() {
    if (this.following) return;
    this.following = true;
    let retry = 400;
    const connect = () => {
      if (!this.following) return;
      let alive = null;
      let over = false;
      const lost = () => {
        if (over) return;
        over = true;
        clearTimeout(alive);
        if (this.up !== false) { this.up = false; this.emit('down'); }
        setTimeout(connect, retry);
        retry = Math.min(5000, retry * 1.6);
      };
      const req = http.get(new URL('/api/events/stream', this.url), { headers: { Authorization: `Bearer ${this.token()}`, Accept: 'text/event-stream' } }, (res) => {
        if (res.statusCode !== 200) { res.resume(); lost(); return; }
        retry = 400;
        if (this.up !== true) { this.up = true; this.starting = 0; this.emit('up'); }
        const beat = () => { clearTimeout(alive); alive = setTimeout(() => req.destroy(), 65000); };   // it says something every 20 s
        beat();
        let rest = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          beat();
          rest += chunk;
          const blocks = rest.split('\n\n');
          rest = blocks.pop();
          for (const block of blocks) {
            const line = block.split('\n').find((x) => x.startsWith('data: '));
            if (!line) continue;
            try { this.emit('event', JSON.parse(line.slice(6))); } catch { /* not for us */ }
          }
        });
        res.on('end', lost);
        res.on('error', lost);
      });
      req.on('error', lost);
      req.on('close', lost);
      this.stream = req;
    };
    connect();
  }

  close() {
    this.following = false;
    this.stream?.destroy();
    this.agent.destroy();
  }
}

/** <data>/profiles/<id> to <data>. A window opened by hand uses the repository's own folder. */
function dataFolder(profile, id) {
  return path.basename(profile) === id && path.basename(path.dirname(profile)) === 'profiles'
    ? path.resolve(profile, '..', '..') : path.resolve(__dirname, '..', '..', 'data');
}

module.exports = { Hub, dataFolder, listens, wait };
