/* Hoard Hub: what waits for the person, next to the clock (/outside/waiting). The rows and their answers are those of
   /api/waiting; each is answered here with a key or a button, and taken back when its owner can.
   Up and down (or J, K) choose; A says yes to the first answer; X puts aside; Enter opens; Space looks; Z takes back. */
import { G, shell, say, get, post, tr, es, layer, dress } from '/ui/outside.js';

const { el, icon, both } = G;
const main = document.getElementById('outside');
let rows = []; let at = 0; let asking = null; let busy = false; let last = null; let error = '';

const head = el('header.ow-cab', null, el('b', null, tr('Lo que espera', 'What waits')), el('span.t3', { id: 'n' }), el('span.crece'));
const list = el('div.ow-l', { role: 'listbox', tabindex: '-1', 'aria-label': tr('Lo que espera', 'What waits') });
const button = (label, run, cls = '', keys = '') => el('button.h-btn' + cls, { type: 'button', title: keys || null, onclick: (e) => { e.stopPropagation(); run(e); } }, label);
const foot = el('footer.ow-pie', null, button(tr('Abrir la Mesa', 'Open the Desk'), () => (shell ? say('desk') : location.assign('/')), '.h-btn-0'), button(tr('Buscar o hacer', 'Search or do'), () => (shell ? say('palette') : location.assign('/outside/palette')), '.h-btn-0'));
main.append(head, list, foot);

/** How each kind is taken back, by whoever has it. */
const BACK = {
  proposal: (r) => [`/api/proposals/${r.ref.app}/${encodeURIComponent(r.ref.id)}/undo`, {}],
  night: (r) => r.ref?.id && [`/api/night/deliveries/${encodeURIComponent(r.ref.id)}/decide`, { decision: 'undo' }],
  notice: (r) => ['/api/summary/act', { ids: r.ref.ids, action: 'undo' }],
  capture: (r, a) => r.ref?.id && [a.id === 'discard' ? '/api/capture/restore' : '/api/capture/undo', { id: r.ref.id }],
};
const AWAY = ['discard', 'dismiss', 'no', 'later'];
const first = (r) => r.actions.find((a) => !AWAY.includes(a.id)) || null;
const aside = (r) => r.actions.find((a) => AWAY.includes(a.id)) || null;
const mark = (app) => el('i.h-canal', { style: `--hoard-tono:${G.toneOf(app)}` });

function line(r, i) {
  const on = i === at; const text = both(r.text);
  const node = el('div.ow-f', { role: 'option', 'aria-selected': String(on), 'data-i': i, onclick: () => { if (at !== i) { at = i; asking = null; draw(); } }, ondblclick: () => open(r) },
    el('div.ow-t', null, el('b', null, both(r.title)), el('small', null, r.expires ? tr(`hasta ${G.when(r.expires)}`, `until ${G.when(r.expires)}`) : r.at ? G.when(r.at) : '')),
    el('div.ow-s', null, r.app ? mark(r.app) : null, el('span', null, [r.app && r.app !== 'hub' ? G.appName(r.app) : '', text].filter(Boolean).join(': '))));
  if (!on) return node;
  if (asking) {
    const a = asking; const field = a.ask.options ? el('select.h-sel', null, a.ask.options.map((o) => el('option', { value: String(o.value ?? o) }, both(o.label ?? o)))) : el('input.h-campo', { type: 'text' });
    node.append(el('form.ow-a', { onsubmit: (e) => { e.preventDefault(); e.stopPropagation(); if (field.value.trim()) answer(r, a, field.value.trim()); } }, el('label.h-dato', null, el('span', null, both(a.ask.label)), field), el('div.ow-b', null, button(tr('Cancelar', 'Cancel'), () => { asking = null; draw(); }), el('button.h-btn.h-btn-1', { type: 'submit' }, both(a.label)))));
    queueMicrotask(() => field.focus());
    return node;
  }
  const yes = first(r); const no = aside(r);
  node.append(el('div.ow-b', null, ...r.actions.map((a) => button(both(a.label), () => answer(r, a), a === yes ? '.h-btn-1' : '', a === yes ? 'A' : a === no ? 'X' : '')), el('span.crece'), r.open ? button(tr('Abrir', 'Open'), () => open(r), '.h-btn-0', tr('Intro', 'Enter')) : null));
  return node;
}
function draw() {
  at = Math.max(0, Math.min(at, rows.length - 1));
  document.getElementById('n').textContent = rows.length ? String(rows.length) : '';
  list.replaceChildren(...(rows.length ? rows.map(line) : [el('p.ow-nada', null, error || tr('Nada espera', 'Nothing waits'))]));
  list.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
  requestAnimationFrame(() => say('size', { height: Math.ceil(head.offsetHeight + foot.offsetHeight + [...list.children].reduce((n, x) => n + x.offsetHeight, 0) + 14) }));
}
async function load() {
  try { const got = await get('/api/waiting?limit=60'); if (!got.ok) throw new Error(); const mine = rows[at]?.id; rows = got.waiting; error = ''; const i = rows.findIndex((r) => r.id === mine); if (i >= 0) at = i; }
  catch { rows = []; error = tr('El Hub no responde', 'The Hub is not answering'); }
  if (!asking) draw();
}

function open(r) {
  if (!r.open) return;
  if (/^hoard:/.test(r.open)) G.openThing(r.open.split('#')[0]); else if (shell) say('go', { url: new URL(r.open, location.href).href }); else location.assign(r.open);
  say('done');
}
async function answer(r, a, value) {
  if (busy) return;
  if (a.ask && value === undefined) { asking = a; draw(); return; }
  busy = true; asking = null; const i = rows.indexOf(r); rows = rows.filter((x) => x !== r); at = Math.min(i, Math.max(0, rows.length - 1)); draw();
  try {
    await post('/api/waiting/act', { id: r.id, action: a.id, ...(value !== undefined ? { value } : {}) });
    const back = BACK[r.kind]?.(r, a) || null; last = back;
    G.toast(`${both(a.label)}: ${both(r.title)}`, { ms: 5000, actions: back ? [{ title: tr('Deshacer', 'Undo'), run: undo }] : [] });
  } catch (problem) { G.toast(problem.message, { bad: true, ms: 9000 }); }
  busy = false; load();
}
async function undo() {
  if (!last) return;
  const [path, body] = last; last = null;
  try { await post(path, body); } catch (problem) { G.toast(problem.message, { bad: true, ms: 9000 }); }
  load();
}

addEventListener('keydown', (e) => {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
  const typing = e.target.closest?.('input,select,textarea'); const key = e.key.toLowerCase(); const r = rows[at];
  if (key === 'escape') { e.preventDefault(); if (asking) { asking = null; draw(); } else say('done'); return; }
  if (typing) return;
  const move = (n) => { at = Math.max(0, Math.min(rows.length - 1, at + n)); asking = null; draw(); };
  const does = { arrowdown: () => move(1), j: () => move(1), arrowup: () => move(-1), k: () => move(-1), z: undo, enter: () => !e.target.closest?.('button') && r && (open(r), true), a: () => r && first(r) && answer(r, first(r)), x: () => r && aside(r) && answer(r, aside(r)), ' ': () => !e.target.closest?.('button') && r?.uri && (G.preview(r.uri), true) }[key];
  if (does && (does() !== false || !['enter', ' '].includes(key))) e.preventDefault();
});

const place = await layer();
dress(place, `.avisos{bottom:46px}.h-vistazo,.h-vistazo[data-bajo]{inset:0;width:100%;height:100%;border-radius:0;box-shadow:none}.velo{display:none}`);
/** A look needs more room than the list. */
new MutationObserver(() => { const wide = [...place.raiz.querySelectorAll('dialog.capa[open]')].some((d) => d.querySelector('.h-vistazo')); if (wide !== looking) { looking = wide; say('look', { on: wide }); } }).observe(place.raiz, { childList: true, subtree: true, attributes: true, attributeFilter: ['open'] });
let looking = false;
G.loadNames().then(draw);
shell?.on((m) => {
  if (m.do === 'open') { at = 0; asking = null; last = null; load(); list.focus(); } else if (m.do === 'changed') load(); else if (m.do === 'gone') { G.default.close(); asking = null; }
});
await load();
if (!shell) setInterval(load, 15000);
say('ready');
