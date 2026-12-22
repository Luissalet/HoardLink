'use strict';
// What the window shows while nothing answers: what it is waiting for, for how long, and what can be done about it.
const params = new URLSearchParams(location.search);
const $ = (id) => document.getElementById(id);
const name = params.get('name') || 'Hoard';
document.title = name;
const light = /^#[c-f]/i.test(params.get('bg') || '');
document.documentElement.classList.toggle('light', light);
if (/^#[0-9a-f]{6}$/i.test(params.get('bg') || '')) document.documentElement.style.setProperty('--bg', params.get('bg'));

if (params.get('hub')) {
  document.body.classList.add('hub');
  const box = (l, t, w, h, cls = '') => { const i = document.createElement('i'); i.className = cls; i.style.cssText = `left:${l};top:${t};width:${w};height:${h}`; $('shape').append(i); };
  box('0', '0', '208px', '100%');
  box('208px', '0', '1px', '100%', 'edge');
  for (let n = 0; n < 9; n += 1) box('18px', `${28 + n * 30 + (n > 4 ? 26 : 0)}px`, `${[92, 118, 74, 104, 86, 126, 98, 70, 110][n]}px`, '9px');
  for (let row = 0; row < 3; row += 1) for (let n = 0; n < 6; n += 1) box(`${236 + n * 196}px`, `${128 + row * 214}px`, '176px', `${[132, 104, 148, 118, 132, 96][(n + row) % 6]}px`);
  box('0', 'calc(100% - 26px)', '100%', '1px', 'edge');
}

let since = 0;
let state = null;
function draw() {
  if (!state) return;
  const s = Math.max(0, Math.round((Date.now() - since) / 1000));
  $('what').textContent = state.what;
  $('how').textContent = state.how || (state.counts && s > 1 ? `${s} s` : '');
}
window.hoardWait.on((next) => {
  document.documentElement.lang = next.lang || 'es';
  since = next.since || Date.now();
  state = next;
  draw();
  $('log').textContent = next.log || '';
  $('do').replaceChildren(...(next.actions || []).map((a) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = a.label;
    if (a.main) b.className = 'main';
    b.onclick = () => window.hoardWait.do(a.id);
    return b;
  }));
  document.querySelector('button.main')?.focus();
});
setInterval(draw, 1000);
