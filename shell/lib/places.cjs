'use strict';
// Where a window was, for each set of monitors. Nothing here asks the system: the displays come in as Electron's
// `screen` gives them, so it can be tried with six monitors that are not there.

const MAX_SETS = 12;
const BAR = 36;

const near = (v, a, b) => Math.min(Math.max(v, a), Math.max(a, b));
const setOf = (displays) => displays.map((d) => `${d.id}:${d.bounds.x},${d.bounds.y},${d.bounds.width}x${d.bounds.height}@${d.scaleFactor || 1}`).sort().join(';');

function overlap(a, b) {
  const w = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
  return w > 0 && h > 0 ? w * h : 0;
}

/** The display a window is on: the one that shows most of it. */
function displayOf(bounds, displays) {
  let best = null;
  let most = 0;
  for (const d of displays) {
    const n = overlap(bounds, d.bounds);
    if (n > most) { best = d; most = n; }
  }
  return best;
}

/** Its title can be reached with the mouse on some monitor. */
function reachable(b, displays) {
  const strip = { x: b.x, y: b.y, width: b.width, height: BAR };
  return displays.some((d) => overlap(strip, d.workArea) >= 120 * 20);
}

function fit(b, area) {
  const width = Math.min(b.width, area.width);
  const height = Math.min(b.height, area.height);
  return { x: Math.round(near(b.x, area.x, area.x + area.width - width)), y: Math.round(near(b.y, area.y, area.y + area.height - height)), width: Math.round(width), height: Math.round(height) };
}

const who = (d) => ({ id: d.id, label: d.label || '', width: d.bounds.width, height: d.bounds.height, x: d.workArea.x, y: d.workArea.y });

/** `state` with this place noted for the monitors there are now. */
function remember(state, { bounds, maximized = false, fullScreen = false }, displays, now = Date.now()) {
  if (!displays.length || !bounds || !(bounds.width > 0)) return state;
  const on = displayOf(bounds, displays) || displays[0];
  const place = { bounds: { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height }, maximized: Boolean(maximized || fullScreen), on: who(on), at: now };
  const places = { ...(state.places || {}), [setOf(displays)]: place };
  const old = Object.keys(places).sort((a, b) => (places[b].at || 0) - (places[a].at || 0)).slice(MAX_SETS);
  for (const key of old) delete places[key];
  // `bounds` and `maximized` stay at the top as earlier versions of the window wrote them, so going back to one works.
  return { ...state, places, last: place, bounds: place.bounds, maximized: place.maximized };
}

/** Where to open: the same place with these same monitors; else on the same monitor wherever it is now; else, as it was, on the first one. */
function recall(state, displays) {
  if (!displays.length) return null;
  const same = (state.places || {})[setOf(displays)];
  if (same && reachable(same.bounds, displays)) {
    // Maximised, what is kept is where it goes when it stops being so, perhaps from before these monitors: whole, on its own.
    const own = same.maximized && (displays.find((d) => d.id === same.on?.id) || displayOf(same.bounds, displays));
    return { bounds: own ? fit(same.bounds, own.workArea) : same.bounds, maximized: Boolean(same.maximized) };
  }
  const last = state.last || (state.bounds ? { bounds: state.bounds, maximized: state.maximized } : null);
  if (!last || !(last.bounds?.width > 0)) return null;
  const on = last.on;
  const there = on && (displays.find((d) => d.id === on.id)
    || displays.filter((d) => d.label && d.label === on.label && d.bounds.width === on.width && d.bounds.height === on.height)
      .sort((a, b) => Math.hypot(a.workArea.x - on.x, a.workArea.y - on.y) - Math.hypot(b.workArea.x - on.x, b.workArea.y - on.y))[0]);
  if (there) {
    const moved = { ...last.bounds, x: last.bounds.x + there.workArea.x - on.x, y: last.bounds.y + there.workArea.y - on.y };
    return { bounds: fit(moved, there.workArea), maximized: Boolean(last.maximized) };
  }
  // Nobody knows on which monitor it was: it stays if most of it is still in sight, else it comes whole onto the one that shows some of it.
  const inSight = displays.reduce((sum, d) => sum + overlap(last.bounds, d.bounds), 0) / (last.bounds.width * last.bounds.height);
  if (inSight > 0.6 && reachable(last.bounds, displays)) return { bounds: last.bounds, maximized: Boolean(last.maximized) };
  const first = displayOf(last.bounds, displays) || displays[0];
  return { bounds: fit(last.bounds, first.workArea), maximized: Boolean(last.maximized) };
}

/** The middle of the monitor a point is on: where a window that has never been open appears. */
function middle({ width, height }, point, displays) {
  const at = displays.find((d) => point.x >= d.bounds.x && point.x < d.bounds.x + d.bounds.width && point.y >= d.bounds.y && point.y < d.bounds.y + d.bounds.height) || displays[0];
  const a = at.workArea;
  return fit({ width, height, x: a.x + (a.width - width) / 2, y: a.y + (a.height - height) / 2 }, a);
}

module.exports = { displayOf, fit, middle, recall, remember, setOf };
