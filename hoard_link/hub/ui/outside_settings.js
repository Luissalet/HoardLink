// «Fuera del Hub», in Help and settings: the key of the palette, the tray at the edge of the screen and what waits next to the clock. The
// window of the Hub says what it could do with them (GET /api/outside, docs/facets/outside.md).
import {api, choice, el, field, input, node, notice, said, tr} from '/ui/page_parts.js';

const CODES = { Space: 'Space', Insert: 'Insert', Delete: 'Delete', Home: 'Home', End: 'End', PageUp: 'PageUp', PageDown: 'PageDown', ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right', NumpadAdd: 'numadd' };

/** What was pressed as a shortcut (Ctrl+Alt+J); '' while only the keys that go with another are down. */
export function pressed(e) {
  const key = /^Key[A-Z]$/.test(e.code) ? e.code.slice(3) : /^Digit\d$/.test(e.code) ? e.code.slice(5) : /^Numpad\d$/.test(e.code) ? 'num' + e.code.slice(6) : /^F\d+$/.test(e.code) ? e.code : CODES[e.code] || '';
  return key && [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Super', key].filter(Boolean).join('+');
}
const shown = keys => String(keys || '').replace('Super', 'Win').replace('Space', tr('Espacio', 'Space')).replace('Shift', tr('Mayús', 'Shift'));

export async function mount(root) {
  let view = await api('/api/outside').catch(() => null);
  if (!view?.ok || !root.isConnected) return;
  const save = async change => { const next = await api('/api/outside', change).catch(() => null); if (next?.ok) view = next; else notice(said(next), {bad: true}); return Boolean(next?.ok); };
  const key = el('button', 'small'), told = el('small', 'hint'); key.type = 'button';
  const say = () => {
    const now = view.window, {keys} = view.settings, taken = now?.taken?.includes(keys);
    key.textContent = shown(keys) || tr('Ninguna', 'None');
    told.textContent = taken ? tr('La tiene otro programa', 'Another program has it') + (now.keys ? tr(`. Ahora funciona ${shown(now.keys)}`, `. ${shown(now.keys)} works now`) : '') : '';
  };
  key.onclick = () => {
    key.textContent = tr('Pulsa las teclas', 'Press the keys');
    const stop = () => { removeEventListener('keydown', take, true); removeEventListener('pointerdown', leave, true); say(); };
    const leave = event => { if (event.target !== key) stop(); };
    const take = async event => {
      event.preventDefault(); event.stopImmediatePropagation();
      if (event.key === 'Escape') { stop(); return; }
      const keys = event.key === 'Backspace' ? '' : pressed(event); if (!keys && event.key !== 'Backspace') return;
      await save({keys}); stop();
      setTimeout(async () => { const next = await api('/api/outside').catch(() => null); if (next?.ok) { view = next; say(); } }, 1200);       // the window says whether it was free
    };
    addEventListener('keydown', take, true); addEventListener('pointerdown', leave, true);
  };
  say();
  const edge = choice(tr('Bandeja al arrastrar', 'Tray while dragging'), [['bottom', tr('Abajo', 'Bottom')], ['top', tr('Arriba', 'Top')], ['left', tr('Izquierda', 'Left')], ['right', tr('Derecha', 'Right')], ['off', tr('No sale', 'Never')]], view.settings.edge, value => save({edge: value}));
  const waits = input('checkbox', view.settings.notices !== false); waits.onchange = () => save({notices: waits.checked});
  root.append(node('article', 'pg-card pg-outside', node('div', 'pg-title', el('h3', '', tr('Fuera del Hub', 'Outside the Hub')), el('small', '', tr('En el ordenador, con la ventana del Hub abierta o junto al reloj.', 'On the computer, with the window of the Hub open or next to the clock.'))),
    node('div', 'pg-fields', node('div', 'pg-field', el('span', '', tr('Buscar o hacer desde cualquier programa', 'Search or do from any program')), node('div', 'pg-actions', key, told)), field(tr('Bandeja al arrastrar al borde', 'Tray when dragging to the edge'), edge),
      node('label', 'pg-check', waits, tr('Lo que espera, junto al reloj', 'What waits, next to the clock')))));
}
