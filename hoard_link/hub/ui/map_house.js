// The house of the living map: where each window goes, and the ways along the walls between any two. Pure: no DOM, no clock.
// Windows never move on their own. Opening one makes room for it (its floor grows, the rest stay in their place, smaller),
// so going from the whole family to one thing is always the same drawing.

export const GAP = 6;
const mix = (a, b, z) => a + (b - a) * z;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** How the stage divides: {rects, wings, floorY, roofY, left, right, cross}. `focus` is a place id, `z` how open it is (0..1). */
export function layout({ floors, shaft = ['faustus', 'hub', 'agora'], cellar = ['model', 'pc'], W, H, focus = null, z = 0, k = 1 }) {
  const n = floors.length, rects = {}, wings = [], where = {};
  floors.forEach((floor, f) => floor.forEach((wing, s) => wing.apps.forEach((app, k) => { where[app] = { f, s, k }; })));
  const at = where[focus], inShaft = shaft.includes(focus), inCellar = cellar.includes(focus); if (!at && !inShaft && !inCellar) z = 0;
  // Columns: left wing, shaft, right wing.
  const shaftBase = clamp(W * 0.19, 168, 330), wingBase = (W - shaftBase) / 2;
  const slim = clamp(W * 0.2, 150, 300), slimShaft = clamp(W * 0.085, 84, 150);
  let cols = [wingBase, shaftBase, wingBase];
  if (at) cols = (at.s === 0 ? [W - slim - slimShaft, slimShaft, slim] : [slim, slimShaft, W - slim - slimShaft]).map((v, i) => mix(cols[i], v, z));
  else if (inShaft) { const wide = W * 0.62; cols = [(W - wide) / 2, wide, (W - wide) / 2].map((v, i) => mix(cols[i], v, z)); }
  // Rows: the floors and the cellar.
  const label = 16 * k, cellarBase = clamp(H * 0.135, 76, 150 * k), rowBase = (H - cellarBase) / n, low = clamp(H * 0.045, 28, 44);
  let cellarH = cellarBase, rows = Array(n).fill(rowBase), labels = Array(n).fill(label);
  if (at) { cellarH = mix(cellarBase, low + 12, z); const open = H - (low + 12) - low * (n - 1); rows = rows.map((v, i) => mix(v, i === at.f ? open : low, z)); labels = labels.map((v, i) => mix(v, i === at.f ? label : 0, z)); }
  else if (inCellar) { const open = H * 0.7; cellarH = mix(cellarBase, open, z); rows = rows.map((v) => mix(v, (H - open) / n, z)); labels = labels.map((v) => mix(v, 0, z)); }
  const g = GAP / 2, left = cols[0], right = cols[0] + cols[1], floorY = []; let y = 0;
  floors.forEach((floor, f) => {
    floor.forEach((wing, s) => {
      const x0 = s ? right : 0, w = s ? W - right : left, count = wing.apps.length; if (!count) return;
      const mine = at && at.f === f && at.s === s, side = mine ? clamp(w * 0.075, 58, 96) : 0;
      wings.push({ id: wing.id, name: wing.name, x: x0 + g, y, w: w - GAP, h: labels[f] }); let x = x0;
      wing.apps.forEach((app, k) => {
        const width = mine ? mix(w / count, k === at.k ? w - side * (count - 1) : side, z) : w / count;
        rects[app] = { x: x + g, y: y + labels[f] + g, w: width - GAP, h: rows[f] - labels[f] - GAP }; x += width;
      });
    });
    y += rows[f]; floorY.push(y);
  });
  // The shaft: Faustus on top, the Hub at the door, the Agora below.
  const parts = { faustus: 0.52, hub: 0.15, agora: 0.33 }, total = shaft.reduce((sum, id) => sum + (parts[id] || 0.2), 0), cross = [0]; let sy = 0;
  for (const id of shaft) {
    const base = (parts[id] || 0.2) / total * y, h = inShaft ? mix(base, id === focus ? y - (shaft.length - 1) * Math.max(34, y * 0.07) : Math.max(34, y * 0.07), z) : base;
    rects[id] = { x: left + g, y: sy + g + mix(label, 0, at || inCellar ? z : 0) * (sy === 0 ? 1 : 0), w: cols[1] - GAP, h: h - GAP - mix(label, 0, at || inCellar ? z : 0) * (sy === 0 ? 1 : 0) }; sy += h; cross.push(sy);
  }
  // The cellar: the model and the machines.
  const share = Object.fromEntries(cellar.map((id) => [id, id === 'model' ? 2.3 : id === 'pc' ? 1.5 : 1])), sum = cellar.reduce((t, id) => t + share[id], 0); let cx = 0;
  for (const id of cellar) {
    const base = share[id] / sum * W, small = clamp(W * 0.06, 60, 110), w = inCellar ? mix(base, id === focus ? W - small * (cellar.length - 1) : small, z) : base;
    rects[id] = { x: cx + g, y: y + g, w: w - GAP, h: cellarH - GAP }; cx += w;
  }
  return { rects, wings, floorY, roofY: 0, left, right, cross, W, H, where, shaft, cellar };
}

/** Where light comes in and out of a place: a point on the wall under it (over it, in the cellar). */
export function door(L, id, other) {
  const at = L.where[id], r = L.rects[id];
  if (at && r) return { x: r.x + r.w * 0.34, y: L.floorY[at.f], side: at.s ? 'R' : 'L' };
  const i = L.shaft.indexOf(id); if (i >= 0 && r) return { x: r.x + r.w * 0.5, y: L.cross[i + 1], side: 'S' };
  if (r) return { x: r.x + Math.min(r.w * 0.34, 160), y: L.floorY[L.floorY.length - 1], side: 'C' };
  const far = L.where[other], oy = far ? L.floorY[far.f] : 0;      // outside: the web leaves by the nearest edge, you are on the right
  if (id === 'you') return { x: L.W + 14, y: 0, side: 'R' };
  if (id === 'mail') return { x: L.right, y: -14, side: 'R' };
  if (far) return { x: far.s ? L.W + 14 : -14, y: oy, side: far.s ? 'R' : 'L' };
  return { x: L.left, y: -14, side: 'L' };
}

/** The way from one place to another along the walls: a list of points, always with square turns. */
export function way(L, a, b) {
  const A = door(L, a, b), B = door(L, b, a); if (!A || !B) return [];
  const pts = [[A.x, A.y]], edge = (d, o) => (d.side === 'L' ? L.left : d.side === 'R' ? L.right : o.side === 'R' ? L.right : L.left);
  if (!(Math.abs(A.y - B.y) < 1 && (A.side === B.side || A.side === 'C' || B.side === 'C'))) {
    const xa = edge(A, B), xb = edge(B, A); pts.push([xa, A.y]);
    if (xa !== xb) { const row = L.cross.reduce((best, y) => (Math.abs(A.y - y) + Math.abs(y - B.y) < Math.abs(A.y - best) + Math.abs(best - B.y) ? y : best)); pts.push([xa, row], [xb, row]); }
    pts.push([xb, B.y]);
  }
  pts.push([B.x, B.y]);
  return pts.filter((p, i) => !i || Math.abs(p[0] - pts[i - 1][0]) + Math.abs(p[1] - pts[i - 1][1]) > 0.5);
}

export const length = (pts) => pts.reduce((sum, p, i) => (i ? sum + Math.abs(p[0] - pts[i - 1][0]) + Math.abs(p[1] - pts[i - 1][1]) : 0), 0);

/** The stretch of a way between two distances, as segments {ax, ay, bx, by, ia, ib} with the brightness at each end. */
export function stretch(pts, from, to, ia, ib) {
  const out = []; let at = 0; const span = Math.max(1e-6, to - from), glow = (d) => ia + (ib - ia) * clamp((d - from) / span, 0, 1);
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], len = Math.abs(x1 - x0) + Math.abs(y1 - y0), lo = Math.max(from, at), hi = Math.min(to, at + len);
    if (hi > lo && len > 0) { const u = (lo - at) / len, v = (hi - at) / len; out.push({ ax: x0 + (x1 - x0) * u, ay: y0 + (y1 - y0) * u, bx: x0 + (x1 - x0) * v, by: y0 + (y1 - y0) * v, ia: glow(lo), ib: glow(hi) }); }
    at += len;
  }
  return out;
}

/** The window next to this one in a direction, for the arrow keys. */
export function next(L, id, key) {
  const r = L.rects[id]; if (!r) return null; const cx = r.x + r.w / 2, cy = r.y + r.h / 2; let best = null, score = Infinity;
  for (const [other, o] of Object.entries(L.rects)) {
    if (other === id) continue; const dx = o.x + o.w / 2 - cx, dy = o.y + o.h / 2 - cy;
    const along = { ArrowRight: dx, ArrowLeft: -dx, ArrowDown: dy, ArrowUp: -dy }[key], off = key === 'ArrowRight' || key === 'ArrowLeft' ? Math.max(0, Math.abs(dy) - (r.h + o.h) / 2 + 4) * 4 + Math.abs(dy) * 0.3 : Math.max(0, Math.abs(dx) - (r.w + o.w) / 2 + 4) * 2 + Math.abs(dx) * 0.3;
    if (along > 4 && along + off < score) { score = along + off; best = other; }
  }
  return best;
}
