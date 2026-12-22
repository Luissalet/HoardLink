'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { boundsOf, stripOf, zonesOf } = require('../lib/spots.cjs');

const display = (id, x, y, width, height) => ({ id, bounds: { x, y, width, height }, workArea: { x, y, width, height: height - 48 } });
const SIX = [display(1, 0, 0, 1920, 1080), display(2, 0, -1080, 1920, 1080), display(3, 1920, -1080, 1920, 1080), display(4, 1924, 0, 1920, 1080), display(5, -1080, -968, 1080, 1920), display(6, 3844, -968, 1080, 1920)];
const inside = (b, a) => b.x >= a.x && b.y >= a.y && b.x + b.width <= a.x + a.width && b.y + b.height <= a.y + a.height;

test('everything the house shows is whole inside the work area of its monitor', () => {
  for (const d of [...SIX, display(9, 0, 0, 800, 600)]) {
    for (const mode of ['palette', 'ask', 'look']) assert.ok(inside(boundsOf(mode, d.workArea), d.workArea), `${mode} in ${d.id}`);
    assert.ok(inside(boundsOf('notice', d.workArea, { width: 560, height: 46 }), d.workArea));
    for (const edge of ['bottom', 'top', 'left', 'right']) assert.ok(inside(stripOf(edge, d.workArea), d.workArea), `${edge} in ${d.id}`);
  }
});

test('the edge takes the taskbar in, and waits longer where another monitor goes on', () => {
  const low = Object.fromEntries(zonesOf('bottom', SIX).map((z) => [z.id, z]));
  assert.equal(low[1].rect.y + low[1].rect.height, 1080);
  assert.ok(low[1].dwell < 0.1 && low[4].dwell < 0.1, 'nothing under the lower ones');
  assert.ok(low[2].dwell > 0.2, 'another one is under it');
  assert.equal(zonesOf('off', SIX).length, 0);
});
