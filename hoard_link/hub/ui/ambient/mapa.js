// The living map for a screen that stays on: the house with its lit windows, and beside it what is being done, who has the model
// and what waits. Data without clocks (/api/map/now): while nothing changes, nothing is drawn.
const CSS = `
.am{position:absolute;inset:0;display:grid;grid-template-columns:minmax(0,1.32fr) minmax(0,1fr);gap:calc(44*var(--u));padding:calc(40*var(--u));color:var(--amb-tinta);font-variant-numeric:tabular-nums}
.am.alta{grid-template-columns:none;grid-template-rows:minmax(0,1fr) auto}
.am-casa{display:grid;gap:calc(5*var(--u));min-height:0;grid-template-columns:1fr .42fr 1fr}
.am-ala{display:grid;grid-auto-flow:column;grid-auto-columns:1fr;gap:inherit;min-width:0;min-height:0}
.am-v{position:relative;min-width:0;min-height:0;overflow:hidden;border-radius:calc(1.5*var(--u));background:var(--amb-pozo);box-shadow:inset 0 0 0 max(1px,calc(.6*var(--u))) var(--amb-linea);font-size:calc(14*var(--u));line-height:1.2;padding:calc(6*var(--u)) calc(7*var(--u));color:var(--amb-tinta)}
.am-v.no{background:none}
.am-v.luz{background:color-mix(in srgb,var(--amb-acento) 34%,var(--amb-pozo));box-shadow:none}
.am-v.mal{background:color-mix(in srgb,#c8402e 30%,var(--amb-pozo));box-shadow:none}
.am-v span{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.am-eje{grid-column:2;display:grid;grid-template-rows:2.4fr .8fr 1.4fr;gap:inherit;min-height:0}
.am-suelo{grid-column:1/-1;display:grid;grid-template-columns:2.2fr 3fr;gap:inherit}
.am-dice{display:flex;flex-direction:column;justify-content:center;gap:calc(26*var(--u));min-width:0;min-height:0;overflow:hidden}
.am-dice h1{margin:0;font-weight:500;font-size:calc(44*var(--u));line-height:1.12;text-wrap:balance;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.am-dice ul{list-style:none;margin:0;padding:0;display:grid;gap:calc(12*var(--u))}
.am-dice li{display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 calc(12*var(--u));font-size:calc(20*var(--u));line-height:1.28;color:var(--amb-tinta-2)}
.am-dice li b{font-weight:500;color:var(--amb-tinta)}.am-dice li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.am-dice li i{grid-column:1/-1;height:calc(4*var(--u));background:var(--amb-pozo);margin-top:calc(5*var(--u))}.am-dice li i::before{content:"";display:block;height:100%;width:calc(100%*var(--v));background:var(--amb-acento)}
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
    if (!d?.floors) return; const say = v => esc(typeof v === 'string' ? v : ctx.L(v)), lit = new Set(d.lit), down = new Set(d.down), wrong = new Set(d.wrong.map(w => w.app)), busy = new Map(d.working.map(w => [w.app, w])), wide = ctx.w >= ctx.h;
    const pane = (id, name, on, bad, off) => `<div class="am-v ${on ? 'luz' : bad ? 'mal' : off ? 'no' : ''}">${on || bad ? `<span>${esc(name)}</span>` : ''}</div>`;
    const wing = (apps, row, col) => `<div class="am-ala" style="grid-row:${row};grid-column:${col}">${apps.map(a => pane(a, d.names[a], lit.has(a), wrong.has(a), down.has(a))).join('')}</div>`, n = d.floors.length;
    const talking = d.model.now.length > 0, house = d.floors.map((f, i) => wing(f[0] || [], i + 1, 1) + wing(f[1] || [], i + 1, 3)).join('') +
      `<div class="am-eje" style="grid-row:1/${n + 1}">${pane('faustus', 'Faustus', talking)}${pane('hub', 'Hub', false)}${pane('agora', ctx.L({es: 'Ágora', en: 'Agora'}), d.agents > 0)}</div><div class="am-suelo" style="grid-row:${n + 1}">${pane('model', d.model.name || ctx.L({es: 'Modelo', en: 'Model'}), talking, false, d.model.state === 'off')}${pane('pc', 'PC', false)}</div>`;
    const lines = [];
    if (d.waits) lines.push(`<li class="toca"><b>${d.waits}</b><span>${say(d.waits === 1 ? {es: 'te espera', en: 'waits for you'} : {es: 'te esperan', en: 'wait for you'})}${d.waiting[0]?.x ? `: ${say(d.waiting[0].x)}` : ''}</span></li>`);
    for (const w of d.working.slice(0, 4)) lines.push(`<li><b>${esc(w.name)}</b><span>${say(w.text)}</span>${w.p != null ? `<i style="--v:${w.p}"></i>` : ''}</li>`);
    if (d.model.who.length > 1 || d.model.who.length && d.model.who[0].who !== 'faustus') lines.push(`<li><b>${esc(d.model.name || 'Modelo')}</b><span>${d.model.who.slice(0, 3).map(w => `${say(w.name)} ${Math.round(w.share * 100)} %`).join(', ')}</span></li>`);
    for (const w of d.wrong.slice(0, 2)) if (!busy.has(w.app)) lines.push(`<li><b>${esc(d.names[w.app] || w.app)}</b><span>${say(w.text)}</span></li>`);
    root.innerHTML = `<style>${CSS}</style><div class="am ${wide ? '' : 'alta'}"><div class="am-casa" style="grid-template-rows:repeat(${n},1fr) 1.1fr" aria-hidden="true">${house}</div><div class="am-dice"><h1>${say(d.say)}</h1>${lines.length ? `<ul>${lines.slice(0, 7).join('')}</ul>` : d.last ? `<ul><li><b>${say(d.last.x ? {es: 'Lo último', en: 'Last'} : {es: 'Última actividad', en: 'Last activity'})}</b><span>${esc(d.last.x || '')} <time data-amb-at="${d.last.t}"></time></span></li></ul>` : ''}</div></div>`;
  },
};
