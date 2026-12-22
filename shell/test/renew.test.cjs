'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { again, make } = require('../lib/renew.cjs');

test('the shell is another one when any of its files changes, and only then', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'shell-'));
  fs.mkdirSync(path.join(root, 'win'));
  fs.writeFileSync(path.join(root, 'main.cjs'), 'a');
  fs.writeFileSync(path.join(root, 'win', 'helper.py'), 'b');
  const before = make(root);
  assert.equal(make(root), before);
  fs.writeFileSync(path.join(root, 'notes.txt'), 'not part of it');
  assert.equal(make(root), before);
  fs.writeFileSync(path.join(root, 'win', 'helper.py'), 'bb');
  assert.notEqual(make(root), before);
  fs.rmSync(root, { recursive: true });
});

test('it starts again next to the clock, with what it had', () => {
  assert.deepEqual(again(['shell', '--hoard-id=_hub', '--hoard-starting']), ['shell', '--hoard-id=_hub', '--hoard-hidden']);
});
