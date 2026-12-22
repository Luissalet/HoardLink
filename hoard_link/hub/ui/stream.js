// The one connection of events a browser keeps with the Hub, for all its pages.
//
//   hubEvents.on(types, fn)   fn(event) with each event of the log; types: 'a.b c.d', a RegExp, or null for all of them
//   hubEvents.state(fn)       fn(live, missed): whether they arrive; missed: too many went by, what is shown has to be read again
//   hubEvents.map(fn)         fn(what, data) of the living map: all, state, moves
//
// Each returns how to stop. A browser opens six connections to one address and no more, so a page keeps none of its own: one
// page holds the lock, listens and tells the rest. It passes to another when that one closes, hides or stops answering, and
// the next asks from the last event it knew, so none is lost. Where there are no locks (neither https nor this computer) each
// page has its own, while somebody looks at it.
(function () {
  'use strict';
  if (window.hubEvents) return;
  const NAME = 'hub-events', BEAT = 2500, LOST = 8000, REST = 5000, QUIET = 50000;
  const me = Math.random().toString(36).slice(2), subs = new Set(), hears = new Set(), maps = new Set(), viewers = new Map();
  const shared = !!(navigator.locks?.request && window.BroadcastChannel), air = shared ? new BroadcastChannel(NAME) : null;
  let last = -1, target = 0, live = false, leading = false, awake = false, filling = false;
  let asking = null, letGo = null, source = null, withMap = false, resting = 0, retry = 0, again = 0;
  let heard = Date.now(), spoke = 0, looked = Date.now(), touched = Date.now(), pages = '', old = false;

  const wanted = () => subs.size + maps.size + hears.size > 0, mapWanted = () => maps.size + viewers.size > 0;
  const say = (k, more) => { try { air?.postMessage({k, id: me, ...more}); } catch (_) { /* the page is going */ } };
  const run = (fn, ...a) => { try { fn(...a); } catch (error) { console.error(error); } };
  const now = (lost = false) => say('live', {live, last, lost, ui: pages});
  function up(on, missed = false) { if (on === live && !missed) return; live = on; for (const fn of [...hears]) run(fn, live, missed); }
  function take(event) { if (event.id <= last) return; last = event.id; for (const s of [...subs]) if (s.fits(event.type)) run(s.fn, event); }
  function draw(what, data) { for (const fn of [...maps]) run(fn, what, data); }
  const mics = new Set(), md = navigator.mediaDevices;                       // somebody may be dictating with their hands off the page
  if (md?.getUserMedia) { const ask = md.getUserMedia.bind(md); md.getUserMedia = async (...a) => { const got = await ask(...a); for (const t of got.getTracks()) mics.add(t); return got; }; }
  // The Hub has started with newer pages than this one: again with them, when nobody is using it and nothing would be lost.
  function newer(mark) { if (!mark || mark === pages) return; if (pages) old = true; pages = mark; renew(); }
  function renew() {
    if (!old || !document.hidden && Date.now() - touched < 60000 || document.querySelector('dialog[open],[aria-modal=true]') || navigator.mediaSession?.playbackState === 'playing') return;
    if ([...document.querySelectorAll('audio,video')].some(m => !m.paused) || [...mics].some(t => t.readyState === 'live')) return;
    if ([...document.querySelectorAll('textarea,[contenteditable=true],input:not([type=checkbox],[type=radio],[type=search],[type=range],[type=hidden])')].some(n => n.isContentEditable ? n.textContent.trim() : n.value !== n.defaultValue)) return;
    old = false; location.reload();
  }

  // -- the page that listens ---------------------------------------------------------------------------------------------
  function shut() { clearTimeout(retry); source?.close(); source = null; }
  function open() {
    shut(); withMap = mapWanted(); spoke = Date.now();
    const mine = source = new EventSource('/api/events/stream?page=1' + (last < 0 ? '' : '&since_id=' + last) + (withMap ? '&map=1' : ''));
    const on = (name, fn) => mine.addEventListener(name, m => { if (source !== mine) return; spoke = Date.now(); let d; try { d = JSON.parse(m.data); } catch (_) { return; } fn(d); });
    on('hub.stream', d => { const lost = last >= 0 && (d.gap || d.last < last); again = 0; if (last < 0 || lost) last = d.from; up(true, lost); now(lost); newer(d.ui); });
    on('hub.beat', () => {});
    on('message', event => { const prev = last; if (event.id <= prev) return; say('event', {prev, event}); take(event); });
    for (const what of ['all', 'state', 'moves']) on('map.' + what, data => { if (viewers.size) say('map', {what, data}); draw(what, data); });
    mine.onerror = () => { if (source !== mine) return; shut(); up(false); now(); again = Math.min(3000, again * 2 || 400); retry = setTimeout(open, again); };
  }
  function lead() { leading = true; viewers.clear(); say('who'); open(); }
  function follow() { leading = false; shut(); viewers.clear(); heard = Date.now(); }

  // -- whose turn it is ----------------------------------------------------------------------------------------------------
  function ask(steal = false) {
    if (asking && !steal) return;
    asking?.abort(); const mine = asking = new AbortController();
    navigator.locks.request(NAME, steal ? {steal: true} : {signal: mine.signal}, () => asking !== mine ? null : new Promise(done => { letGo = done; lead(); }))
      .catch(() => {}).then(() => { if (asking !== mine) return; asking = null; if (leading) follow(); if (awake) ask(); });      // taken by another while this one did not answer
  }
  function wake() {
    clearTimeout(resting); if (awake || !wanted()) return; awake = true;
    if (!shared) return open();
    heard = Date.now(); say('hello', {map: maps.size > 0}); ask();
  }
  function sleep() {
    clearTimeout(resting); if (!awake) return; awake = false;
    if (!shared) { shut(); up(false); return; }
    const mine = asking; asking = null; if (maps.size) say('gone');
    if (leading) { follow(); up(false); letGo?.(); } else mine?.abort();
  }
  function look() { if (!document.hidden) wake(); else if (awake) { clearTimeout(resting); if (leading || !shared) resting = setTimeout(sleep, REST); else sleep(); } }
  function tick() {
    const t = Date.now(); if (t - looked > BEAT * 3) heard = t; looked = t;      // this page or the computer slept: what was not heard means nothing
    if (old) renew();
    if (!awake) return;
    if (leading || !shared) {
      for (const [id, at] of viewers) if (t - at > 2 * LOST) viewers.delete(id);
      if (source && (t - spoke > QUIET || withMap && !mapWanted())) open(); now();
    } else { if (maps.size) say('hello', {map: true}); if (t - heard > LOST) { heard = t; ask(true); } }
  }

  // -- the rest --------------------------------------------------------------------------------------------------------------
  async function need(id) {                                                    // what went by while this page did not listen
    target = Math.max(target, id); if (filling) return; filling = true;
    try {
      for (let n = 0; last < target && n < 5; n++) {
        const r = await (await fetch('/api/events?limit=500&order=asc&since_id=' + last)).json(), list = (r.events || []).sort((a, b) => a.id - b.id);
        if (!list.length) last = target; else list.forEach(take);
      }
      if (last < target) { last = target; up(live, true); }
    } catch (_) { /* the next beat asks again */ } filling = false;
  }
  if (air) air.onmessage = ({data: m}) => {
    if (m.k === 'hello' || m.k === 'gone') {
      if (!leading) return; const known = viewers.has(m.id);
      if (m.k === 'gone') viewers.delete(m.id); else if (m.map) { viewers.set(m.id, Date.now()); if (!known) return open(); }      // it is told the whole picture, and so is everyone
      if (!known) now(); return;
    }
    if (leading) return; heard = Date.now();
    if (m.k === 'who') { if (awake && maps.size) say('hello', {map: true}); } else if (m.k === 'map') draw(m.what, m.data);
    else if (m.k === 'event') { if (last >= 0 && m.prev > last) need(m.event.id); else take(m.event); }
    else if (m.k === 'live') { if (last < 0 || m.lost) last = m.last; else if (m.last > last) need(m.last); up(m.live, !!m.lost); newer(m.ui); }
  };
  const sub = (set, item) => { set.add(item); if (!document.hidden) wake(); return () => { set.delete(item); }; };
  window.hubEvents = {
    on(types, fn) {
      const some = typeof types === 'string' ? new Set(types.split(/[\s|]+/)) : null;
      return sub(subs, {fn, fits: some ? t => some.has(t) : types ? t => types.test(t) : () => true});
    },
    state(fn) { run(fn, live, false); return sub(hears, fn); },
    map(fn) {
      const was = source, stop = sub(maps, fn);                               // who starts to look is told the whole picture
      if (leading || !shared) { if (awake && source === was) open(); } else say('hello', {map: true});
      return () => { stop(); if (!maps.size) say('gone'); };
    },
    get live() { return live; }, get leading() { return leading; }, get last() { return last; },
  };
  document.addEventListener('visibilitychange', look); document.addEventListener('freeze', sleep); document.addEventListener('resume', look);
  addEventListener('pagehide', sleep); addEventListener('pageshow', look);
  for (const kind of ['pointerdown', 'keydown', 'wheel']) addEventListener(kind, () => { touched = Date.now(); }, {capture: true, passive: true});
  setTimeout(() => setInterval(tick, BEAT), Math.random() * BEAT);      // not all of them at the same moment
})();
