/* The Sparks: what each one has loaded, how full its memory is and whether it is hot. */
export default {
  name: {es: 'Sparks', en: 'Sparks'}, every: 60, events: ['prometheus.*'],
  load: ctx => ctx.api('/api/screens/feed?view=sparks'),
  paint(root, data, ctx) {
    const {el, tr} = ctx, low = ctx.h < 300 * ctx.u;
    if (!data.up) { root.append(el('div', 'pila', el('p', 'gris', tr('Prometheus está apagado', 'Prometheus is off')))); return; }
    const head = el('div', 'fila');
    if (data.running || data.tps) head.append(el('span', 'cifra', String(data.tps)), el('span', 'gris', tr('tokens por segundo', 'tokens per second')));
    else head.append(el('span', 'gris', tr('Nadie usa el modelo', 'Nobody is using the model')));
    const bad = data.alerts.map((a, i) => { const row = el('p', 'mal una', a.kind === 'node' ? tr(`${a.name} no contesta`, `${a.name} does not answer`) : a.name); row.dataset.ambLeast = 1 + i; return row; });
    const nodes = data.nodes.map(n => {
      const hot = n.level === 'pause' || n.level === 'slow', bar = el('div', 'barra', el('i')); bar.style.setProperty('--v', n.memory ?? 0);
      const says = !n.online ? (n.power === 'off' || n.power === 'sleep' ? tr('apagada', 'off') : tr('no contesta', 'no answer')) : n.loaded.join(', ') || (n.starting ? tr('cargando un modelo', 'loading a model') : tr('libre', 'free'));
      const figures = el('span', 'menor', n.online ? [n.memory === null ? '' : low ? `${Math.round(n.memory * 100)} %` : tr(`memoria ${Math.round(n.memory * 100)} %`, `memory ${Math.round(n.memory * 100)} %`), n.temp ? el('span', hot ? 'mal' : '', `   ${n.temp} °C`) : ''] : '');
      figures.style.whiteSpace = 'pre';
      const row = el('div', 'pila', el('div', 'fila', el('b', '', n.name), el('span', 'crece una menor', says), figures), n.online ? bar : null);
      row.style.gap = 'calc(7 * var(--u))'; return row;
    });
    const jobs = data.jobs.map((j, i) => { const row = el('p', 'menor una', j); row.dataset.ambLeast = 5 + i; return row; });
    const list = el('div', 'grupo', nodes); list.style.gap = 'calc(19 * var(--u)) calc(30 * var(--u))';
    if (low) list.style.gridTemplateColumns = 'repeat(2, minmax(0, 1fr))';
    root.append(el('div', 'pila', head, bad, list, jobs.length ? el('div', 'grupo', jobs) : null));
  },
};
