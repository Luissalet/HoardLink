'use strict';
// Where the small windows of the house go. Nothing here asks the system: the displays come in as Electron's `screen` gives
// them, so it can be tried with six monitors that are not there.

const SIZES = { palette: [768, 470], ask: [768, 640], look: [1040, 720] };      // wider than a phone: the theme has other sizes for those
const EDGE = 18;               // a notice, from the taskbar
const STRIP = { width: 620, height: 104 };
const TOUCH = 36;              // how near the edge something dragged has to come
// How long it has to stay there: where the screen ends, the pointer stops by itself; over a taskbar or where another monitor
// goes on, it may only be passing by.
const DWELL = { end: 0.06, bar: 0.16, on: 0.3 };

const within = (v, low, high) => Math.min(Math.max(v, low), Math.max(low, high));

/** Where each thing the palette's window shows goes in a display's work area. */
function boundsOf(mode, area, { width = 0, height = 0 } = {}) {
  if (mode === 'notice') {
    const w = Math.min(width, area.width - 2 * EDGE);
    return { x: Math.round(area.x + (area.width - w) / 2), y: Math.round(area.y + area.height - height - EDGE), width: w, height };
  }
  const [wide, tall] = SIZES[mode] || SIZES.palette;
  const w = Math.min(wide, area.width - 16);
  const h = Math.min(tall, area.height - 16);
  const top = mode === 'look' ? (area.height - h) / 2 : Math.min(area.height * 0.2, area.height - h - 8);
  return { x: Math.round(area.x + (area.width - w) / 2), y: Math.round(area.y + within(top, 8, area.height - h)), width: w, height: h };
}

/** Where what waits is shown: over the icon next to the clock, as tall as it needs. `at` is the icon's place. */
function panelOf(at, area, height) {
  const w = Math.min(440, area.width - 16);
  const h = Math.round(within(height, 150, Math.min(620, area.height - 24)));
  const middle = at.width ? at.x + at.width / 2 : area.x + area.width;
  const above = !at.width || at.y + at.height / 2 > area.y + area.height / 2;
  return { x: Math.round(within(middle - w / 2, area.x + 12, area.x + area.width - w - 12)), y: Math.round(above ? area.y + area.height - h - 12 : area.y + 12), width: w, height: h };
}

/** Where the tray stands on that edge of a display's work area. */
function stripOf(edge, area) {
  const tall = edge === 'left' || edge === 'right';
  const width = tall ? 132 : Math.min(STRIP.width, area.width - 32);
  const height = tall ? Math.min(STRIP.width, area.height - 32) : STRIP.height;
  return {
    x: Math.round(edge === 'left' ? area.x : edge === 'right' ? area.x + area.width - width : area.x + (area.width - width) / 2),
    y: Math.round(edge === 'top' ? area.y : edge === 'bottom' ? area.y + area.height - height : area.y + (area.height - height) / 2),
    width, height,
  };
}

/** The strip along the edge of each display that calls the tray: [{id, rect: {x, y, width, height}, dwell}]. The taskbar is left
 *  out: something may be dragged to one of its buttons. */
function zonesOf(edge, displays) {
  if (!['bottom', 'top', 'left', 'right'].includes(edge)) return [];
  return displays.map((d) => {
    const { bounds: b, workArea: a } = d;
    const s = stripOf(edge, a);
    const rect = edge === 'bottom' ? { ...s, y: a.y + a.height - TOUCH, height: TOUCH } : edge === 'top' ? { ...s, height: TOUCH }
      : edge === 'left' ? { ...s, width: TOUCH } : { ...s, x: a.x + a.width - TOUCH, width: TOUCH };
    const bar = edge === 'bottom' ? b.y + b.height > a.y + a.height : edge === 'top' ? a.y > b.y : edge === 'left' ? a.x > b.x : b.x + b.width > a.x + a.width;
    const mid = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
    const beyond = edge === 'bottom' ? { ...mid, y: b.y + b.height + 2 } : edge === 'top' ? { ...mid, y: b.y - 2 } : edge === 'left' ? { ...mid, x: b.x - 2 } : { ...mid, x: b.x + b.width + 2 };
    const on = displays.some((o) => o !== d && beyond.x >= o.bounds.x && beyond.x < o.bounds.x + o.bounds.width && beyond.y >= o.bounds.y && beyond.y < o.bounds.y + o.bounds.height);
    return { id: String(d.id), rect, dwell: bar ? DWELL.bar : on ? DWELL.on : DWELL.end };
  });
}

module.exports = { SIZES, STRIP, boundsOf, panelOf, stripOf, zonesOf };
