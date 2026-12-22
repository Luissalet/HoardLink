'use strict';
// Where the small windows of the house go. Nothing here asks the system: the displays come in as Electron's `screen` gives
// them, so it can be tried with six monitors that are not there.

const SIZES = { palette: [680, 440], ask: [680, 620], look: [1040, 720] };
const EDGE = 18;               // a notice, from the taskbar
const STRIP = { width: 620, height: 104 };
const TOUCH = 26;              // how near the edge something dragged has to come
const OUTER_S = 0.06;          // where the screen ends
const INNER_S = 0.3;           // where another monitor goes on: it may only be passing by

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

/** The strip along the edge of each display that calls the tray: [{id, rect: {x, y, width, height}, dwell}]. */
function zonesOf(edge, displays) {
  if (!['bottom', 'top', 'left', 'right'].includes(edge)) return [];
  return displays.map((d) => {
    const a = d.workArea;
    const strip = stripOf(edge, a);
    const b = d.bounds;
    // From the work area to the very end of the display: the taskbar is part of the edge.
    const rect = edge === 'bottom' ? { x: strip.x, y: a.y + a.height - TOUCH, width: strip.width, height: b.y + b.height - (a.y + a.height) + TOUCH }
      : edge === 'top' ? { x: strip.x, y: b.y, width: strip.width, height: a.y - b.y + TOUCH }
        : edge === 'left' ? { x: b.x, y: strip.y, width: a.x - b.x + TOUCH, height: strip.height }
          : { x: a.x + a.width - TOUCH, y: strip.y, width: b.x + b.width - (a.x + a.width) + TOUCH, height: strip.height };
    const beyond = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2, ...(edge === 'bottom' ? { y: b.y + b.height + 2 } : edge === 'top' ? { y: b.y - 2 } : edge === 'left' ? { x: b.x - 2 } : { x: b.x + b.width + 2 }) };
    const goesOn = displays.some((o) => o !== d && beyond.x >= o.bounds.x && beyond.x < o.bounds.x + o.bounds.width && beyond.y >= o.bounds.y && beyond.y < o.bounds.y + o.bounds.height);
    return { id: String(d.id), rect, dwell: goesOn ? INNER_S : OUTER_S };
  });
}

module.exports = { SIZES, STRIP, boundsOf, stripOf, zonesOf };
