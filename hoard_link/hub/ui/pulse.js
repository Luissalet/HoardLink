// Repeated work of the Hub's screens. The stream of events (stream.js) tells all of them that something changed, and nothing runs
// while nobody looks: neither with the window hidden nor with these screens behind the Desk.
//
//   const stop = hubPulse(5000, load, {on: /^agora\./});
//
// With `on`, `load` runs when an event of those types arrives, and every `slow` ms just in case. Without it, or when the
// stream is down, every `ms`. It runs at once when the screen comes back and something was missed.
(function () {
  if (window.hubPulse) return;
  const jobs = new Set(); let timer = 0, listening = false, live = false;
  const back = document.getElementById('sys');
  const watched = () => !document.hidden && !back?.hidden;
  const due = (job) => job.dirty ? job.dirty : job.last + (job.on && live ? job.slow : job.ms);
  function plan() {
    clearTimeout(timer); if (!watched() || !jobs.size) return;
    let next = Infinity; for (const job of jobs) if (!job.busy) next = Math.min(next, due(job));
    if (next < Infinity) timer = setTimeout(turn, Math.max(0, Math.min(next - Date.now(), 2 ** 30)));
  }
  function turn() { const now = Date.now(); for (const job of jobs) if (!job.busy && due(job) <= now + 20) go(job); plan(); }
  async function go(job) { job.busy = true; job.dirty = 0; job.last = Date.now(); try { await job.run(); } catch (_) { /* the next turn tries again */ } job.busy = false; job.last = Math.max(job.last, Date.now() - job.ms / 2); plan(); }
  async function connect() {
    if (listening) return; listening = true; if (!window.hubEvents) await import('/ui/stream.js');
    window.hubEvents.on(null, (event) => {
      for (const job of jobs) if (job.on?.test(event.type)) job.dirty ||= Math.max(Date.now() + 250, job.last + Math.min(1000, job.ms));
      window.dispatchEvent(new CustomEvent('hub:event', { detail: event })); plan();
    });
    window.hubEvents.state((on, missed) => { if (on && (!live || missed)) for (const job of jobs) if (job.on && job.last) job.dirty ||= Date.now(); live = on; plan(); });
  }
  window.hubPulse = function (ms, run, { on = null, slow = Math.max(60000, ms) } = {}) {
    const job = { ms, run, on, slow, last: Date.now(), dirty: 0, busy: false }; jobs.add(job); if (on) connect(); plan();
    return () => { jobs.delete(job); plan(); };
  };
  document.addEventListener('visibilitychange', plan);
  if (back) new MutationObserver(plan).observe(back, { attributes: true, attributeFilter: ['hidden'] });
})();
