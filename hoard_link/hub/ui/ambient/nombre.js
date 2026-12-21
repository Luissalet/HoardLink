/* Which monitor this is, for the few seconds somebody asks. */
export default {
  name: {es: 'Nombre', en: 'Name'}, every: 60, events: [],
  load: ctx => ctx.api('/api/screens').then(v => { const m = v.monitors.find(x => ctx.params.key.startsWith(x.id + '.')); return {name: m.name, place: m.place, label: m.label, inches: m.inches}; }),
  paint(root, data, ctx) {
    const name = ctx.el('p', 'cifra', data.name || ctx.L(data.place)); name.style.overflowWrap = 'anywhere';
    root.append(ctx.el('div', 'pila', name, ctx.el('p', 'gris', data.label + (data.inches ? `, ${Math.round(data.inches)}"` : ''))));
  },
};
