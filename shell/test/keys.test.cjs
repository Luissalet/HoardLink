'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Module = require('node:module');

const load = Module._load;
Module._load = function (id, ...rest) { return id === 'electron' ? {} : load.call(this, id, ...rest); };
const { Keys, Once } = require('../lib/keys.cjs');

const system = (taken) => ({ held: new Set(), register(k) { if (k === 'Nope') throw new TypeError('accelerator'); if (taken.includes(k)) return false; this.held.add(k); return true; }, unregister(k) { this.held.delete(k); } });

test('a key that another program has gives way to the next free one, and it is said', () => {
  const api = system(['Ctrl+Alt+J', 'Ctrl+Alt+K']);
  const keys = new Keys({ log: () => {} });
  assert.equal(keys.hold('Ctrl+Alt+J', () => {}, api), 'Ctrl+Alt+Shift+K');
  assert.deepEqual(keys.taken, ['Ctrl+Alt+J', 'Ctrl+Alt+K']);
  assert.equal(keys.hold('F9', () => {}, api), 'F9');
  assert.deepEqual([...api.held], ['F9']);
  assert.equal(keys.hold('Nope', () => {}, api), 'Ctrl+Alt+Shift+K');
  assert.equal(keys.hold('', () => {}, api), '');
  assert.equal(api.held.size, 0);
});

test('a key held down counts once, and the next press after Escape counts however soon it comes', () => {
  const once = new Once(200);
  assert.deepEqual([1000, 1030, 1060, 1250].map((now) => once.first(now)), [true, false, false, false]);
  assert.equal(once.first(1451), true);
  assert.equal(once.first(1500), false);
  once.again();
  assert.equal(once.first(1510), true);
});
