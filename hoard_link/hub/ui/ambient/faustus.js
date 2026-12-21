/* What Faustus and the apps are doing, and whether somebody is waiting for an answer. */
const PHASES = {thinking: ['pensando', 'thinking'], reasoning: ['pensando', 'thinking'], tool: ['usando una herramienta', 'using a tool'], tools: ['usando una herramienta', 'using a tool'],
  writing: ['escribiendo', 'writing'], generating: ['escribiendo', 'writing'], loading: ['cargando el modelo', 'loading the model'], waiting: ['esperando', 'waiting']};
export default {
  name: {es: 'Faustus', en: 'Faustus'}, every: 30, events: ['*.job.*', 'faustus.*', 'hub.lease.*', 'work.*'],
  load: ctx => ctx.api('/api/screens/feed?view=faustus'),
  paint(root, data, ctx) {
    const {el, tr, when} = ctx, n = data.turns.length + data.more, jobs = data.jobs.length;
    const head = !data.up && !jobs ? tr('Faustus no contesta', 'Faustus does not answer')
      : n ? (n === 1 ? tr('1 conversación en marcha', '1 conversation running') : tr(`${n} conversaciones en marcha`, `${n} conversations running`))
        : jobs ? (jobs === 1 ? tr('1 trabajo en marcha', '1 job running') : tr(`${jobs} trabajos en marcha`, `${jobs} jobs running`)) : tr('Todo en calma', 'All quiet');
    const title = el('p', '', head); title.style.cssText = 'font-size:calc(30 * var(--u));line-height:1.15;font-weight:500';
    const asks = data.asks ? el('p', 'aviso', data.asks === 1 ? tr('1 pregunta te espera', '1 question waits for you') : tr(`${data.asks} preguntas te esperan`, `${data.asks} questions wait for you`)) : null;
    const turns = data.turns.map((t, i) => {
      const doing = t.queued ? tr(`en cola, ${t.queued}.º`, `queued, no. ${t.queued}`) : PHASES[t.phase] ? tr(...PHASES[t.phase]) : '';
      const row = el('div', '', el('p', 'dos', el('b', '', t.title || tr('Sin título', 'Untitled'))),
        el('p', 'menor', [doing, doing && t.since ? ', ' : '', t.since ? when(t.since, 'ago') : '', t.helpers ? tr(`, con ${t.helpers} ayudantes`, `, with ${t.helpers} helpers`) : '']));
      row.dataset.ambLeast = 1 + i; return row;
    });
    const work = data.jobs.map((j, i) => {
      const bar = el('div', 'barra en-marcha', el('i')); if (j.progress !== null) bar.style.setProperty('--v', j.progress); else bar.hidden = true;
      const row = el('div', 'pila', el('div', 'fila', el('span', 'crece una', j.title || j.app), el('span', 'gris', j.progress === null ? '' : `${Math.round(j.progress * 100)} %`)), bar,
        el('p', 'menor tenue', [j.app, j.since ? ', ' : '', j.since ? when(j.since, 'ago') : '']));
      row.style.gap = 'calc(5 * var(--u))'; row.dataset.ambLeast = 6 + i; return row;
    });
    const group = rows => (rows.length ? el('div', 'grupo', rows) : null);
    const two = turns.length && work.length && document.documentElement.dataset.shape === 'flat';
    root.append(two ? el('div', 'ancho', el('div', 'pila', title, asks, group(turns)), el('div', 'pila', group(work))) : el('div', 'pila', title, asks, group(turns), group(work)));
  },
};
