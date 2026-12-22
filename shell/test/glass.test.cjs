'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { decide } = require('../lib/glass.cjs');
const { commandParts, parse } = require('../lib/args.cjs');

const eleven = { platform: 'win32', release: '10.0.26300' };

test('acrylic only where Windows draws it and nothing says no', () => {
  assert.deepEqual(decide(eleven), { material: 'acrylic', why: '' });
  assert.equal(decide({ platform: 'win32', release: '10.0.22000' }).why, 'system');
  assert.equal(decide({ platform: 'linux', release: '6.8.0' }).why, 'system');
  assert.equal(decide({ ...eleven, setting: 'off' }).why, 'setting');
  assert.equal(decide({ ...eleven, battery: true }).why, 'battery');
  assert.equal(decide({ ...eleven, reduced: true }).why, 'transparency');
  assert.equal(decide({ ...eleven, contrast: true }).why, 'contrast');
  assert.equal(decide({ ...eleven, depth: 16 }).why, 'remote');
});

test('the command line of the launcher', () => {
  const line = '"C:\\A b\\pythonw.exe" "C:\\Hoard Hub\\relaunch.py" --app "links"';
  const args = parse(['electron', 'shell', '--hoard-url=http://127.0.0.1:5181/', '--hoard-id=links', '--hoard-name=Links Hoard', '--hoard-size=1000x700', '--hoard-starting',
    `--hoard-relaunch=${Buffer.from(line).toString('base64url')}`]);
  assert.deepEqual([args.id, args.name, args.width, args.height, args.starting, args.hidden, args.outside], ['links', 'Links Hoard', 1000, 700, true, false, true]);
  assert.deepEqual(commandParts(args.relaunch), ['C:\\A b\\pythonw.exe', 'C:\\Hoard Hub\\relaunch.py', '--app', 'links']);
});
