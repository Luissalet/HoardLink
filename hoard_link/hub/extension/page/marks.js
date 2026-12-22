// Highlights on the page. They are painted with the browser's own highlight registry, so the page is not touched: no
// element is added or wrapped. Put on a page only when there is something to paint or the person highlights.
(() => {
  if (globalThis.hoardMarks) return;
  const NAMES = ['amber', 'green', 'blue', 'pink'];
  const kept = new Map();                    // id -> {mark, range, state}
  const layers = Object.fromEntries([...NAMES, 'note', 'flash'].map((n) => { const h = new Highlight(); h.priority = n === 'flash' ? 3 : n === 'note' ? 2 : 1; CSS.highlights.set('hoard-' + n, h); return [n, h]; }));
  const T = globalThis.hoardText;
  const layerOf = (mark) => layers[NAMES.includes(mark.color) ? mark.color : 'amber'];
  const drop = (entry) => { if (!entry.range) return; for (const layer of Object.values(layers)) layer.delete(entry.range); entry.range = null; };
  function put(entry, ix) {
    drop(entry); const found = entry.mark.anchor ? T.find(entry.mark.anchor, ix) : null;
    entry.state = found ? found.how : 'lost'; if (!found) return;
    entry.range = found.range; layerOf(entry.mark).add(found.range); if (entry.mark.note) layers.note.add(found.range);
  }
  const alive = (entry) => entry.range && entry.range.startContainer.isConnected && !entry.range.collapsed;
  const report = () => [...kept.values()].map((e) => ({ id: e.mark.id, state: e.state, top: alive(e) ? Math.round(e.range.getBoundingClientRect().top + scrollY) : null }));
  function repaint(only) { const ix = T.index(); for (const entry of kept.values()) if (!only || only(entry)) put(entry, ix); }

  // A page that writes itself again takes its text with it: look for what was lost once it is quiet.
  let timer = 0; let until = Date.now() + 20000;
  const watch = new MutationObserver(() => {
    if (timer) return;
    timer = setTimeout(() => { timer = 0; const gone = (e) => (e.range ? !alive(e) : Date.now() < until || document.visibilityState === 'visible'); if ([...kept.values()].some(gone)) { const before = JSON.stringify(report().map((r) => [r.id, r.state])); repaint(gone); if (JSON.stringify(report().map((r) => [r.id, r.state])) !== before) tell({ what: 'marks:state', marks: report() }); } }, 700);
  });
  const tell = (message) => { try { chrome.runtime.sendMessage(message)?.catch?.(() => {}); } catch { watch.disconnect(); } };       // the extension was updated under this page
  let listening = false;
  function listen() {
    if (listening) return; listening = true;
    watch.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    document.addEventListener('click', (e) => {
      if (!e.isTrusted || e.button || !getSelection().isCollapsed || e.target.closest?.('a,button,input,textarea,select,[contenteditable],[role=button]')) return;
      const at = document.caretPositionFromPoint ? document.caretPositionFromPoint(e.clientX, e.clientY) : null; const spot = at ? [at.offsetNode, at.offset] : (() => { const r = document.caretRangeFromPoint(e.clientX, e.clientY); return r && [r.startContainer, r.startOffset]; })(); if (!spot) return;
      for (const entry of kept.values()) {
        if (!alive(entry) || !entry.range.isPointInRange(...spot)) continue;
        if (![...entry.range.getClientRects()].some((r) => e.clientX >= r.left - 2 && e.clientX <= r.right + 2 && e.clientY >= r.top - 2 && e.clientY <= r.bottom + 2)) continue;
        tell({ what: 'mark:open', id: entry.mark.id, place: placeOf(entry.range, e.clientX) }); return;
      }
    }, true);
  }
  const placeOf = (range, x) => { const rects = [...range.getClientRects()]; const last = rects[rects.length - 1] || range.getBoundingClientRect(); return { x: x ?? (last.left + last.right) / 2, y: last.bottom, line: last.height }; };

  globalThis.hoardMarks = {
    paint(marks) {
      const ids = new Set(marks.map((m) => m.id)); for (const [id, entry] of kept) if (!ids.has(id)) { drop(entry); kept.delete(id); }
      until = Date.now() + 20000; const ix = T.index();
      for (const mark of marks) { const entry = kept.get(mark.id) || { mark, range: null, state: 'lost' }; const same = entry.mark.color === mark.color && Boolean(entry.mark.note) === Boolean(mark.note) && alive(entry); entry.mark = mark; kept.set(mark.id, entry); if (!same) put(entry, ix); }
      if (kept.size) listen(); return report();
    },
    /** What is selected now, as a highlight to keep; null when nothing is. */
    chosen() {
      const s = getSelection(); if (!s || !s.rangeCount || s.isCollapsed) return null; const range = s.getRangeAt(0); const anchor = T.anchorOf(range); if (!anchor) return null;
      const place = placeOf(range); s.removeAllRanges(); return { text: anchor.exact, anchor, place };
    },
    go(id) {
      const entry = kept.get(id); if (!entry) return false; if (!alive(entry)) put(entry); if (!alive(entry)) return false;
      const r = entry.range.getBoundingClientRect(); const calm = matchMedia('(prefers-reduced-motion: reduce)').matches; let box = entry.range.startContainer.parentElement;
      while (box && box !== document.body && !(/(auto|scroll)/.test(getComputedStyle(box).overflowY) && box.scrollHeight > box.clientHeight + 4)) box = box.parentElement;
      if (box && box !== document.body && box !== document.documentElement) { const b = box.getBoundingClientRect(); box.scrollBy({ top: r.top - b.top - b.height / 3, behavior: calm ? 'auto' : 'smooth' }); } else scrollTo({ top: scrollY + r.top - innerHeight / 3, behavior: calm ? 'auto' : 'smooth' });
      layers.flash.clear(); layers.flash.add(entry.range); setTimeout(() => layers.flash.clear(), 1200); return true;
    },
    report,
  };
})();
