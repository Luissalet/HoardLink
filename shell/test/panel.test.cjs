'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Module = require('node:module');

// The class is Electron's; its picture is not.
const load = Module._load;
Module._load = function (id, ...rest) { return id === 'electron' ? {} : load.call(this, id, ...rest); };
const { marked } = require('../lib/panel.cjs');

test('the mark is amber in the corner, with a gap around it, and leaves the rest of the icon as it was', () => {
  const size = 32;
  const icon = Buffer.alloc(size * size * 4, 200);
  const out = marked(icon, size);
  const at = (x, y) => [...out.subarray((y * size + x) * 4, (y * size + x) * 4 + 4)];
  assert.deepEqual(at(24, 24), [0x4f, 0xb8, 0xec, 255]);
  assert.equal(at(17, 24)[3], 0);
  assert.deepEqual(at(4, 4), [200, 200, 200, 200]);
  assert.equal(icon[0], 200);
});
