/* The Desk from afar: one of the last things touched, big, and what waits for a decision. The picture turns every ten minutes. */
const TURN_S = 600;
export default {
  name: {es: 'La Mesa', en: 'The Desk'}, open: '/', every: 120, turn: TURN_S, grows: false, events: ['materials.*', 'waiting.changed', 'hub.mode.changed', '*.saved', '*.created', '*.changed'],
  load: ctx => ctx.api('/api/screens/feed?view=mesa'),
  paint(root, data, ctx) {
    const {el, tr, when} = ctx, flat = document.documentElement.dataset.shape === 'flat';
    const seen = data.things.filter(t => t.aspect), n = Math.floor(Date.now() / 1000 / TURN_S);
    const main = seen.length ? seen[n % Math.min(4, seen.length)] : data.things[0];
    if (!main) { root.append(el('div', 'pila', el('p', 'cifra', ctx.clock(new Date())), el('p', 'gris', tr('La Mesa está vacía', 'The Desk is empty')))); root.querySelector('.cifra').dataset.ambClock = '1'; return; }
    const old = () => tr('ha cambiado el original', 'its source changed');
    const words = el('div', 'pila', el('p', 'dos', el('b', '', main.title)), el('p', main.stale ? 'menor aviso' : 'menor', main.stale ? old() : [main.app, main.at ? ', ' : '', main.at ? when(main.at, 'ago') : '']));
    // The picture takes the room its shape asks for, and it changes side each time: a white page is not hours in one place.
    const wide = Math.round(Math.min(ctx.w * .5, ctx.h * (main.aspect || 1.2))), high = Math.round(flat ? ctx.h : Math.min(ctx.h * .5, ctx.w / (main.aspect || 1.2)));
    const picture = el('div'); picture.style.cssText = `min-height:0;height:${high}px`;
    if (main.aspect) {
      const img = el('img', 'foto'); img.alt = ''; img.src = `/api/things/thumb?uri=${encodeURIComponent(main.uri)}&v=${encodeURIComponent(main.revision || '')}`;
      img.onerror = () => { picture.remove(); }; picture.append(ctx.tame(img));
    } else if (main.summary) picture.append(el('p', 'gris', main.summary));
    const waits = data.waits.map((w, i) => { const row = el('p', 'dos', w.title, w.expires ? el('span', 'menor aviso', ' ', when(w.expires, 'left')) : null); row.dataset.ambLeast = 2 + i; return row; });
    const asks = data.waiting ? el('div', 'grupo', el('p', 'aviso una', data.waiting === 1 ? tr('1 espera tu decisión', '1 waits for you') : tr(`${data.waiting} esperan tu decisión`, `${data.waiting} wait for you`)), waits) : null;
    const others = data.things.filter(t => t !== main).map((t, i) => {
      const row = el('div', 'fila', el('span', 'crece una gris', t.title), el('span', 'menor tenue', t.stale ? old() : t.at ? when(t.at, 'ago') : '')); row.dataset.ambLeast = 7 + i; return row;
    });
    const back = flat && n % 2 === 1, all = el('div', back ? 'ancho del-reves' : 'ancho', picture, el('div', 'pila', words, asks, others.length ? el('div', 'grupo', others) : null));
    if (flat) all.style.gridTemplateColumns = back ? `minmax(0, 1fr) ${wide}px` : `${wide}px minmax(0, 1fr)`;
    root.append(all);
  },
};
