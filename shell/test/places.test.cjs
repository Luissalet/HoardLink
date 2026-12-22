'use strict';
// node --test shell/test   Where a window opens, with monitors that are not there.
const test = require('node:test');
const assert = require('node:assert');
const { fit, middle, recall, remember } = require('../lib/places.cjs');

const screen = (id, label, x, y, w = 1920, h = 1080, bar = 48) => ({ id, label, scaleFactor: 1, bounds: { x, y, width: w, height: h }, workArea: { x, y, width: w, height: h - bar } });
// A desk of six: two rows of two, and one standing at each side.
const SIX = [screen(3, 'LG', 0, 0), screen(5, 'ACR', -1080, -968, 1080, 1920), screen(2, 'XMI', 0, -1080), screen(4, 'XMI', 1920, -1080), screen(1, 'LG', 1924, 0), screen(6, 'CHD', 3844, -968, 1080, 1920)];
const at = (x, y, width = 1200, height = 800) => ({ x, y, width, height });

test('the same monitors give the same place, also outside the first one and maximised', () => {
  let state = remember({}, { bounds: at(-1000, -500, 900, 1200) }, SIX, 1);
  assert.deepEqual(recall(state, SIX), { bounds: at(-1000, -500, 900, 1200), maximized: false });
  state = remember(state, { bounds: at(2100, -900), maximized: true }, SIX, 2);
  assert.deepEqual(recall(state, SIX), { bounds: at(2100, -900), maximized: true });
});

test('each set of monitors keeps its own place', () => {
  const laptop = [screen(9, 'Built-in', 0, 0, 1536, 864)];
  let state = remember({}, { bounds: at(2100, -900) }, SIX, 1);
  state = remember(state, { bounds: at(60, 40, 1100, 700) }, laptop, 2);
  assert.deepEqual(recall(state, SIX).bounds, at(2100, -900));
  assert.deepEqual(recall(state, laptop).bounds, at(60, 40, 1100, 700));
});

test('a monitor that hangs somewhere else today is followed', () => {
  const state = remember({}, { bounds: at(3900, -900, 900, 1000) }, SIX, 1);
  const moved = SIX.map((d) => (d.id === 6 ? screen(6, 'CHD', -2160, 0, 1080, 1920) : d));
  assert.deepEqual(recall(state, moved).bounds, at(-2104, 68, 900, 1000));
  // Another number for the same model: Windows renumbers them after a driver update.
  const renumbered = moved.map((d) => (d.id === 6 ? { ...d, id: 77 } : d));
  assert.deepEqual(recall(state, renumbered).bounds, at(-2104, 68, 900, 1000));
});

test('without its monitor it comes whole onto the first one, and never outside', () => {
  const state = remember({}, { bounds: at(3900, -900, 1060, 1850) }, SIX, 1);
  const one = [screen(3, 'LG', 0, 0)];
  const { bounds } = recall(state, one);
  assert.ok(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= 1920 && bounds.y + bounds.height <= 1032, JSON.stringify(bounds));
});

test('what an earlier version of the window wrote is read, and it can read ours', () => {
  const old = { maximized: true, zoom: 1, bounds: at(-1880, 122, 1280, 860) };
  assert.deepEqual(recall(old, SIX), { bounds: at(-1080, 44, 1080, 860), maximized: true });      // half of it was on a monitor that is no longer there
  assert.deepEqual(recall(remember({}, { bounds: at(-1880, 122, 1080, 860), maximized: true }, SIX, 1), SIX).bounds, at(-1080, 44, 1080, 860));
  assert.deepEqual(recall({ bounds: at(-300, 100) }, SIX).bounds, at(-300, 100));                    // across two that are
  const ours = remember(old, { bounds: at(100, 100) }, SIX, 1);
  assert.deepEqual([ours.bounds, ours.maximized, ours.zoom], [at(100, 100), false, 1]);
});

test('sets of monitors that are not seen for long are forgotten', () => {
  let state = {};
  for (let n = 0; n < 30; n += 1) state = remember(state, { bounds: at(10, 10) }, [screen(n, 'X', 0, 0)], n);
  assert.equal(Object.keys(state.places).length, 12);
});

test('a window that was never open appears on the monitor where the mouse is', () => {
  const b = middle({ width: 1280, height: 860 }, { x: 2500, y: -400 }, SIX);
  assert.deepEqual(b, at(2240, -994, 1280, 860));
  assert.deepEqual(fit(at(-50, -50, 5000, 5000), SIX[0].workArea), at(0, 0, 1920, 1032));
});
