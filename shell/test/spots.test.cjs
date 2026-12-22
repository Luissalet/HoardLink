'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { boundsOf, panelOf, stripOf, zonesOf } = require('../lib/spots.cjs');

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

test('the edge that calls the tray leaves the taskbar out, and waits longer where the pointer may be passing by', () => {
  const bars = zonesOf('bottom', SIX);
  assert.ok(bars.every((z, i) => z.rect.y + z.rect.height === SIX[i].workArea.y + SIX[i].workArea.height && z.dwell > 0.1));
  const bare = SIX.map((d) => ({ ...d, workArea: d.bounds }));
  const [first, above] = zonesOf('bottom', bare);
  assert.ok(first.dwell < 0.1, 'nothing under it');
  assert.ok(above.dwell > 0.2, 'another one is under it');
  assert.equal(zonesOf('off', SIX).length, 0);
});

test('what waits opens over its icon, whole, and never taller than the screen', () => {
  const [d] = SIX;
  const icon = { x: 1700, y: 1040, width: 24, height: 32 };
  for (const [at, height] of [[icon, 300], [icon, 5000], [{ x: 0, y: 0, width: 0, height: 0 }, 300], [{ ...icon, y: 4 }, 300]]) {
    const b = panelOf(at, d.workArea, height);
    assert.ok(inside(b, d.workArea));
    assert.equal(b.y < 100, at.width > 0 && at.y < 100);
  }
});
