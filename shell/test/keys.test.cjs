'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Module = require('node:module');

const load = Module._load;
Module._load = function (id, ...rest) { return id === 'electron' ? {} : load.call(this, id, ...rest); };
const { Keys } = require('../lib/keys.cjs');

const system = (taken) => ({ held: new Set(), register(k) { if (k === 'Nope') throw new TypeError('accelerator'); if (taken.includes(k)) return false; this.held.add(k); return true; }, unregister(k) { this.held.delete(k); } });

test('a key that another program has gives way to the next free one, and it is said', () => {
  const api = system(['Ctrl+Alt+K', 'Ctrl+Alt+Shift+K']);
  const keys = new Keys({ log: () => {} });
  assert.equal(keys.hold('Ctrl+Alt+K', () => {}, api), 'Ctrl+Alt+J');
  assert.deepEqual(keys.taken, ['Ctrl+Alt+K', 'Ctrl+Alt+Shift+K']);
  assert.equal(keys.hold('F9', () => {}, api), 'F9');
  assert.deepEqual([...api.held], ['F9']);
  assert.equal(keys.hold('Nope', () => {}, api), 'Ctrl+Alt+J');
  assert.equal(keys.hold('', () => {}, api), '');
  assert.equal(api.held.size, 0);
});
