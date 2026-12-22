// The living map for a screen that stays on: the house with its lit windows and, beside it, in large letters, what waits, what is
// wrong, what is being done and who has the model: as many lines as fit. Data without clocks (/api/map/now): while nothing changes, nothing is drawn.
const CSS = `
.am{position:absolute;inset:0;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:calc(30*var(--u));color:var(--amb-tinta);font-variant-numeric:tabular-nums}
.am.baja{grid-template-columns:minmax(0,.86fr) minmax(0,1fr)}
.am.alta{grid-template-columns:none;grid-template-rows:minmax(0,.62fr) minmax(0,1fr)}
.am-casa{display:grid;gap:calc(2.6*var(--u));min-height:0;grid-template-columns:1fr .42fr 1fr}
.am-ala{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:inherit;min-width:0;min-height:0}
.am-v{min-width:0;min-height:0;border-radius:calc(.8*var(--u));background:var(--amb-pozo)}
.am-v.no{background:none;box-shadow:inset 0 0 0 max(1px,calc(.4*var(--u))) var(--amb-linea)}
.am-v.luz{background:radial-gradient(130% 120% at 34% 104%,color-mix(in srgb,var(--amb-acento) 54%,var(--amb-pozo)),color-mix(in srgb,var(--amb-acento) 20%,var(--amb-pozo)))}
.am-v.mal{background:radial-gradient(130% 120% at 34% 104%,color-mix(in srgb,#c8402e 74%,var(--amb-pozo)),color-mix(in srgb,#c8402e 26%,var(--amb-pozo)))}
.am-eje{grid-column:2;display:grid;grid-template-rows:2.4fr .8fr 1.4fr;gap:inherit;min-height:0}
.am-suelo{grid-column:1/-1;display:grid;grid-template-columns:2.2fr 1.4fr;grid-auto-columns:1fr;grid-auto-flow:column;gap:inherit}
.am-dice{display:flex;flex-flow:column wrap;align-content:flex-start;justify-content:center;gap:calc(13*var(--u));min-width:0;min-height:0;overflow:hidden}
.am-dice h1{margin:0;font-weight:500;font-size:calc(40*var(--u));line-height:1.12;text-wrap:balance}
.am-dice>*{width:100%;flex:none}      /* what does not fit goes to a second column, out of sight */
.am-dice b{display:block;font-weight:500;font-size:calc(22*var(--u));line-height:1.2}
.am-dice b,.am-dice p{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.am-dice p{margin:0;font-size:calc(15*var(--u));line-height:1.3;color:var(--amb-tinta-2)}
.am-dice i{display:block;height:calc(2.4*var(--u));background:var(--amb-pozo);margin-top:calc(3*var(--u))}.am-dice i::before{content:"";display:block;height:100%;width:calc(100%*var(--v));background:var(--amb-acento)}
.am-dice .toca b{color:var(--amb-acento)}
`;
const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

export default {
  name: {es: 'Mapa', en: 'Map'},
  open: '/map',
  every: 30,
  events: ['faustus.turn.*', 'materials.*', '*.job.*', 'hub.calls.*', 'hub.app.*', 'hub.lease.*', 'proposal.*', 'night.*', 'waiting.*', 'agora.task.*'],
  load: ctx => ctx.api('/api/map/now'),
  paint(root, d, ctx) {
    if (!d?.floors) return; const say = v => esc(typeof v === 'string' ? v : ctx.L(v)), lit = new Set(d.lit), down = new Set(d.down), wrong = new Set(d.wrong.map(w => w.app)), wide = ctx.w >= ctx.h;
    const pane = (id, on, bad, off) => `<div class="am-v ${on ? 'luz' : bad ? 'mal' : off ? 'no' : ''}"></div>`;
    const wing = (apps, row, col) => `<div class="am-ala" style="grid-row:${row};grid-column:${col}">${apps.map(a => pane(a, lit.has(a) && !wrong.has(a), wrong.has(a), down.has(a))).join('')}</div>`, n = d.floors.length, talking = d.model.now.length > 0;
    const house = d.floors.map((f, i) => wing(f[0] || [], i + 1, 1) + wing(f[1] || [], i + 1, 3)).join('') + `<div class="am-eje" style="grid-row:1/${n + 1}">${pane('faustus', talking, wrong.has('faustus'))}${pane('hub')}${pane('agora', d.agents > 0)}</div>
      <div class="am-suelo" style="grid-row:${n + 1}">${pane('model', talking, false, d.model.state === 'off')}${(d.machines || [{id: 'pc'}]).map(m => pane(m.id, m.busy, m.lost, !m.on && !m.lost)).join('')}</div>`;
    const lines = [], say2 = (name, text, more = '', cls = '') => lines.push(`<div class="${cls}"><b class="una">${name}</b><p>${text}</p>${more}</div>`), one = {es: '1 cosa te espera', en: '1 thing waits for you'}, many = {es: `${d.waits} cosas te esperan`, en: `${d.waits} things wait for you`};
    if (d.waits) say2(say(d.waits === 1 ? one : many), say(d.waiting[0]?.x || ''), '', 'toca');
    for (const w of d.wrong.slice(0, 2)) say2(esc(w.name || d.names[w.app] || w.app), say(w.text));
    if (talking) say2('Faustus', say(d.model.for).replace(/^./, c => c.toUpperCase()));
    for (const w of d.working.slice(0, 5)) say2(esc(w.name), say(w.text), w.p != null ? `<i style="--v:${w.p}"></i>` : '');
    if (d.model.who.length > 1) say2(esc(d.model.name || ctx.L({es: 'Modelo', en: 'Model'})), d.model.who.slice(0, 3).map(w => `${say(w.title || w.name)} ${Math.round(w.share * 100)} %`).join(', '));
    root.innerHTML = `<style>${CSS}</style><div class="am ${!wide ? 'alta' : ctx.h < 300 * ctx.u ? 'baja' : ''}"><div class="am-casa" style="grid-template-rows:repeat(${n},minmax(0,1fr)) minmax(0,1.1fr)" aria-hidden="true">${house}</div><div class="am-dice">${lines.length ? lines.join('') : `<h1>${say(d.say)}</h1>${d.last ? `<p>${esc(d.last.x || '')} <time data-amb-at="${d.last.t}"></time></p>` : ''}`}</div></div>`;
  },
};
