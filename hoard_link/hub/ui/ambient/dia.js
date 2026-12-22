/* The day: the hour, what expires, what has an hour today, what waits. */
export default {
  name: {es: 'El día', en: 'The day'}, every: 120, events: ['hub.summary.changed', 'hub.notify.*', '*.deadline.*', 'kafka.*', 'hub.agenda.*'],
  load: async ctx => ({...await ctx.api('/api/screens/feed?view=dia'), today: new Date().toDateString()}),
  paint(root, data, ctx) {
    const {el, tr, when} = ctx, low = html() === 'flat' && ctx.h < 300 * ctx.u, side = html() === 'flat' && !low;      // in a quarter of a monitor the hour goes in a narrow column
    const now = el('p', 'cifra', ctx.clock(new Date())); now.dataset.ambClock = '1'; now.style.fontSize = `calc(${low ? 56 : 84} * var(--u))`; now.style.fontWeight = '400';
    const today = el('p', 'gris', new Date().toLocaleDateString(ctx.lang === 'es' ? 'es-ES' : 'en-GB', {weekday: 'long', day: 'numeric', month: 'long'}));
    const due = data.due.map((line, n) => {
      const row = el('div', '', el('p', 'dos', el('b', '', line.title)), el('p', 'menor aviso', line.until ? [when(line.until, 'left'), tr(', hasta ', ', until '), when(line.until)] : line.app));
      row.dataset.ambLeast = 1 + n; return row;
    });
    const events = data.events.map((e, n) => {
      const row = el('div', '', el('span', e.at && !e.tomorrow ? '' : 'tenue', e.tomorrow ? tr('mañana', 'tomorrow') : e.at ? ctx.clock(new Date(e.at * 1000)) : tr('hoy', 'today')), el('span', 'dos', e.title + (e.tomorrow && e.at ? `, ${ctx.clock(new Date(e.at * 1000))}` : e.until ? `, ${tr('hasta', 'until')} ${ctx.clock(new Date(e.until * 1000))}` : '')));
      row.dataset.ambLeast = 4 + n; return row;
    });
    const rest = data.rest.map((line, n) => { const row = el('p', 'gris una', line.title); row.dataset.ambLeast = 11 + n; return row; });
    const more = data.more ? el('p', 'menor tenue', tr(`y ${data.more} más en el resumen`, `and ${data.more} more in the summary`)) : null;
    if (more) more.dataset.ambLeast = 30;
    const quiet = !due.length && !events.length && !rest.length ? el('p', 'gris', tr('Nada vence ni espera hoy', 'Nothing expires or waits today')) : null;
    const head = el('div', 'pila', now, today);
    const all = el('div', 'ancho', side ? el('div', 'pila', head, group(el, due)) : head,
      el('div', 'pila', side ? null : group(el, due), group(el, events, ' tabla'), group(el, rest), more, quiet));
    if (low) all.style.gridTemplateColumns = 'calc(146 * var(--u)) minmax(0, 1fr)';
    root.append(all);
  },
};
const html = () => document.documentElement.dataset.shape;
const group = (el, rows, cls = '') => (rows.length ? el('div', 'grupo' + cls, rows) : null);
