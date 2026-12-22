'use strict';
// The Hub as the windows see it, against a small server that stands for it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { Hub } = require('../lib/hub.cjs');

const once = (emitter, name) => new Promise((done) => { emitter.once(name, done); });

test('it follows what happens, notices that the Hub went and comes back by itself', async (t) => {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'hoard-hub-'));
  fs.writeFileSync(path.join(data, 'mcp-token'), 'secreto\n');
  const streams = [];
  const answer = (req, res) => {
    if (req.headers.authorization !== 'Bearer secreto') { res.writeHead(401).end('{}'); return; }
    if (req.url === '/api/events/stream') { res.writeHead(200, { 'Content-Type': 'text/event-stream' }); streams.push(res); res.write(': hola\n\n'); return; }
    if (req.url === '/api/health') { res.end(JSON.stringify({ service: 'hoard-hub' })); return; }
    res.end('no es json');
  };
  let server = http.createServer(answer).listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { port } = server.address();
  const hub = new Hub({ dataDir: data, url: `http://127.0.0.1:${port}` });
  t.after(() => { hub.close(); server.closeAllConnections(); server.close(); fs.rmSync(data, { recursive: true, force: true }); });

  assert.equal(await hub.answers(), true);
  assert.equal((await hub.ask('/api/other')).data, null);
  hub.follow();
  await once(hub, 'up');
  const event = once(hub, 'event');
  streams[0].write('id: 1\ndata: {"type":"waiting.changed","da');              // half of it now
  streams[0].write('ta":{"total":2}}\n\n');
  assert.deepEqual(await event, { type: 'waiting.changed', data: { total: 2 } });

  const down = once(hub, 'down');
  server.closeAllConnections();
  await new Promise((done) => { server.close(done); });
  await down;
  server = http.createServer(answer).listen(port, '127.0.0.1');
  await once(hub, 'up');
  assert.equal(streams.length, 2);
});

test('it is not started while something already has its port, nor twice in a minute', async (t) => {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'hoard-hub-'));
  const starter = path.join(data, 'start.js');
  fs.writeFileSync(starter, 'require("node:fs").appendFileSync(__dirname + "/ran", process.argv[2] + "\\n")');
  const server = http.createServer().listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { port } = server.address();
  const hub = new Hub({ dataDir: data, url: `http://127.0.0.1:${port}`, starter: `"${process.execPath}" "${starter}"` });
  t.after(() => { hub.close(); fs.rmSync(data, { recursive: true, force: true }); });
  assert.equal(await hub.start(), false);
  await new Promise((done) => { server.close(done); });
  hub.starting = 0;
  assert.equal(await hub.start(), true);
  assert.equal(await hub.start(), false);
  for (let i = 0; i < 60 && !fs.existsSync(path.join(data, 'ran')); i += 1) await new Promise((done) => { setTimeout(done, 100); });
  assert.equal(fs.readFileSync(path.join(data, 'ran'), 'utf8'), '--headless\n');
});
