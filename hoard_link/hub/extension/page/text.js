// The words of a page as one line of text, with the way back to the page. Highlights are kept as the words themselves and a
// little of what surrounds them, so they are found again when the page has changed. Runs in the extension's own world; it
// changes nothing on the page.
(() => {
  if (globalThis.hoardText) return;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TEXTAREA', 'SELECT', 'OPTION', 'IFRAME', 'OBJECT', 'SVG', 'MATH', 'CANVAS', 'AUDIO', 'VIDEO']);
  const INLINE = new Set(['A', 'ABBR', 'ACRONYM', 'B', 'BDI', 'BDO', 'BIG', 'CITE', 'CODE', 'DATA', 'DEL', 'DFN', 'EM', 'FONT', 'I', 'INS', 'KBD', 'LABEL', 'MARK', 'Q', 'RUBY', 'S', 'SAMP',
    'SMALL', 'SPAN', 'STRIKE', 'STRONG', 'SUB', 'SUP', 'TIME', 'TT', 'U', 'VAR', 'WBR']);
  const CONTEXT = 64;
  const fold = (s) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const tidy = (s) => String(s || '').replace(/[\s\u00a0]+/g, ' ').trim();

  /** {text, parts: [{node, at, raw}]}: `at` is where the node begins in `text`; white space is one space. */
  function index(root = document.body) {
    const parts = []; let text = ''; let gap = false;
    const walk = (node) => {
      if (node.nodeType === 3) {
        const raw = node.data; if (!raw) return;
        if (gap && text && !text.endsWith(' ')) text += ' ';
        gap = false;
        const at = text.length; let out = '';
        for (let i = 0; i < raw.length; i += 1) {
          const c = raw[i];
          if (/[\s\u00a0]/.test(c)) { if (!(out ? out.endsWith(' ') : !text || text.endsWith(' '))) out += ' '; } else out += c;
        }
        text += out; parts.push({ node, at, end: text.length });
        return;
      }
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      if (node.nodeType === 1) {
        if (SKIP.has(node.tagName.toUpperCase()) || node.hidden || node.getAttribute('aria-hidden') === 'true' && !node.textContent.trim()) return;
        if (node.tagName === 'BR' || node.tagName === 'HR') { gap = true; return; }
      }
      const block = node.nodeType === 1 && !INLINE.has(node.tagName);
      if (block) gap = true;
      for (let child = (node.shadowRoot || node).firstChild; child; child = child.nextSibling) walk(child);
      if (block) gap = true;
    };
    if (root) walk(root);
    return { text, parts };
  }

  /** The offset in the page's node of the character that is `at` in the text of `part`. */
  function rawOffset(part, text, at) {
    const raw = part.node.data; let here = part.at; let last = part.at > 0 ? text[part.at - 1] === ' ' : true;
    for (let i = 0; i < raw.length; i += 1) {
      const space = /[\s\u00a0]/.test(raw[i]);
      if (space && last) continue;
      if (here === at) return i;
      here += 1; last = space;
    }
    return raw.length;
  }
  const partAt = (parts, at) => { let a = 0, b = parts.length - 1; while (a < b) { const m = (a + b + 1) >> 1; if (parts[m].at <= at) a = m; else b = m - 1; } while (a > 0 && parts[a].at === parts[a].end) a -= 1; return parts[a]; };

  function rangeOf(ix, start, end) {
    while (start < end && ix.text[start] === ' ') start += 1;
    while (end > start && ix.text[end - 1] === ' ') end -= 1;
    if (end <= start) return null;
    let first = partAt(ix.parts, start); let last = partAt(ix.parts, end - 1);
    if (!first || !last) return null;
    const next = ix.parts[ix.parts.indexOf(first) + 1];
    if (start >= first.end && next) first = next;                     // the space between two blocks belongs to neither
    const range = document.createRange();
    try {
      range.setStart(first.node, rawOffset(first, ix.text, Math.max(start, first.at)));
      range.setEnd(last.node, Math.min(last.node.data.length, rawOffset(last, ix.text, end - 1) + 1));
    } catch { return null; }
    return range;
  }

  /** Where a point of the page is in the text. */
  function positionOf(ix, node, offset) {
    if (node.nodeType !== 3) {
      const child = node.childNodes[offset];
      const after = child || null;
      for (const part of ix.parts) {
        if (after ? (after === part.node || after.contains(part.node) || after.compareDocumentPosition(part.node) & 4) : !(node.contains(part.node)) && node.compareDocumentPosition(part.node) & 4) return part.at;
      }
      return ix.text.length;
    }
    const part = ix.parts.find((p) => p.node === node);
    if (!part) return -1;
    const before = node.data.slice(0, offset);
    let n = 0; let last = part.at > 0 ? ix.text[part.at - 1] === ' ' : true;
    for (const c of before) { const space = /[\s\u00a0]/.test(c); if (space && last) continue; n += 1; last = space; }
    return Math.min(part.end, part.at + n);
  }

  /** What is kept of a stretch of the page: {exact, prefix, suffix, start, heading}. */
  function anchorOf(range, ix = index()) {
    let start = positionOf(ix, range.startContainer, range.startOffset); let end = positionOf(ix, range.endContainer, range.endOffset);
    if (start < 0 || end <= start) {
      const words = tidy(range.toString()); start = words ? ix.text.indexOf(words) : -1; if (start < 0) return null; end = start + words.length;
    }
    while (start < end && ix.text[start] === ' ') start += 1;
    while (end > start && ix.text[end - 1] === ' ') end -= 1;
    if (end <= start) return null;
    let heading = '';
    for (const h of document.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
      if (h.compareDocumentPosition(range.startContainer) & 4 || h.contains(range.startContainer)) heading = tidy(h.textContent) || heading; else break;
    }
    return { exact: ix.text.slice(start, end), prefix: ix.text.slice(Math.max(0, start - CONTEXT), start), suffix: ix.text.slice(end, end + CONTEXT), start, heading: heading.slice(0, 160) };
  }

  /** How much two pieces of context agree, from the side that touches the highlight. */
  function agree(a, b, fromEnd) {
    if (!a || !b) return 0;
    const x = fold(a), y = fold(b); const n = Math.min(x.length, y.length); let i = 0;
    while (i < n && (fromEnd ? x[x.length - 1 - i] === y[y.length - 1 - i] : x[i] === y[i])) i += 1;
    return i / Math.min(CONTEXT, a.length);
  }
  const wordsOf = (text) => [...text.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => ({ w: fold(m[0]), at: m.index, end: m.index + m[0].length }));

  /** Find it again: {range, how: 'same' | 'changed', score} or null. */
  function find(anchor, ix = index()) {
    const exact = tidy(anchor.exact); if (!exact || !ix.text) return null;
    const near = (at) => Math.max(0, 1 - Math.abs(at - (anchor.start || 0)) / Math.max(4000, ix.text.length));
    let best = null; let n = 0;
    for (let at = ix.text.indexOf(exact); at >= 0 && n < 400; at = ix.text.indexOf(exact, at + 1), n += 1) {
      const context = agree(anchor.prefix, ix.text.slice(Math.max(0, at - CONTEXT), at), true) + agree(anchor.suffix, ix.text.slice(at + exact.length, at + exact.length + CONTEXT), false);
      const score = context * 2 + near(at); if (!best || score > best.score) best = { at, end: at + exact.length, score, context };
    }
    // a word or two can be anywhere: they need something of what was around them
    if (best && (exact.length >= 16 || n === 1 && exact.length >= 8 || best.context >= 0.2)) { const range = rangeOf(ix, best.at, best.end); if (range) return { range, how: 'same', score: 1, at: best.at }; }
    return nearly(anchor, exact, ix, near);
  }

  /** The same words with some of them changed, taken away or added. */
  function nearly(anchor, exact, ix, near) {
    const wanted = wordsOf(exact); if (wanted.length < 4 || wanted.length > 1500) return null;
    const all = ix.words || (ix.words = wordsOf(ix.text)); const where = ix.where || (ix.where = all.reduce((m, x, i) => { const l = m.get(x.w); if (l) l.push(i); else m.set(x.w, [i]); return m; }, new Map()));
    const votes = new Map(); const wide = Math.max(3, Math.round(wanted.length / 6));
    wanted.forEach((x, i) => { const list = where.get(x.w); if (!list || list.length > 60) return; for (const p of list) { const d = Math.round((p - i) / wide); votes.set(d, (votes.get(d) || 0) + 1 / list.length); } });
    const starts = [...votes].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([d]) => d * wide);
    let best = null;
    for (const s of starts) {
      const from = Math.max(0, s - wide * 2 - 4); const list = all.slice(from, Math.min(all.length, s + Math.round(wanted.length * 1.4) + wide * 2 + 8));
      const got = align(wanted, list); if (!got) continue;
      const a = list[got.first], b = list[got.last];
      const context = agree(anchor.prefix, ix.text.slice(Math.max(0, a.at - CONTEXT), a.at), true) + agree(anchor.suffix, ix.text.slice(b.end, b.end + CONTEXT), false);
      const share = got.same / wanted.length; const tight = got.same / (got.last - got.first + 1); const score = share * 0.7 + tight * 0.3 + Math.min(1, context) * 0.15 + near(a.at) * 0.03;
      if (!best || score > best.score) best = { a, b, share, tight, score, context, first: got.starts, last: got.ends };
    }
    if (!best) return null;
    const need = wanted.length >= 12 ? 0.55 : wanted.length >= 7 ? 0.65 : 0.75;
    if (best.share + Math.min(0.15, best.context * 0.15) < need || best.tight < 0.45) return null;
    const tail = /[.!?…»”")\]]+$/.exec(exact); let end = best.b.end;
    if (best.last && tail) { const more = /^[.!?…»”")\]]+/.exec(ix.text.slice(end, end + 6)); if (more) end += more[0].length; }
    const range = rangeOf(ix, best.a.at, end);
    return range && { range, how: 'changed', score: Math.round(best.share * 100) / 100, at: best.a.at };
  }

  /** The longest common run of words, in order: how many are the same, and from which to which. */
  function align(a, b) {
    const w = b.length + 1; const table = new Uint16Array((a.length + 1) * w);
    for (let i = a.length - 1; i >= 0; i -= 1) for (let j = b.length - 1; j >= 0; j -= 1) table[i * w + j] = a[i].w === b[j].w ? table[(i + 1) * w + j + 1] + 1 : Math.max(table[(i + 1) * w + j], table[i * w + j + 1]);
    const same = table[0]; if (!same) return null;
    let i = 0, j = 0; const hits = [];
    while (i < a.length && j < b.length) { if (a[i].w === b[j].w) { hits.push([i, j]); i += 1; j += 1; } else if (table[(i + 1) * w + j] >= table[i * w + j + 1]) i += 1; else j += 1; }
    // a common word may also be a little before: each one is taken as near as it can be to the next
    for (let k = hits.length - 2; k >= 0; k -= 1) for (let p = hits[k + 1][1] - 1; p > hits[k][1]; p -= 1) if (b[p].w === a[hits[k][0]].w) { hits[k][1] = p; break; }
    // a stray word far from the rest is not part of it
    while (hits.length > 3 && hits[1][1] - hits[0][1] > 6 + (hits[1][0] - hits[0][0]) * 2) hits.shift();
    while (hits.length > 3 && hits[hits.length - 1][1] - hits[hits.length - 2][1] > 6 + (hits[hits.length - 1][0] - hits[hits.length - 2][0]) * 2) hits.pop();
    return { same: hits.length, first: hits[0][1], last: hits[hits.length - 1][1], starts: hits[0][0] === 0, ends: hits[hits.length - 1][0] === a.length - 1 };
  }

  globalThis.hoardText = { index, anchorOf, find, rangeOf, tidy };
})();
