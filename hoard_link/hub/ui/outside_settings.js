/* Hoard Hub: the settings of the house outside its windows, among the others of «Ajustes»: the key of the palette, the tray at
   the edge, what waits next to the clock and the glass. The window says what it could do with them (GET /api/outside). */
const CODES = { Space: 'Space', Insert: 'Insert', Delete: 'Delete', Home: 'Home', End: 'End', PageUp: 'PageUp', PageDown: 'PageDown', ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right', NumpadAdd: 'numadd' };

/** What was pressed as a shortcut (Ctrl+Alt+K); '' while only the keys that go with another are down. */
export function pressed(e) {
  const key = /^Key[A-Z]$/.test(e.code) ? e.code.slice(3) : /^Digit\d$/.test(e.code) ? e.code.slice(5) : /^Numpad\d$/.test(e.code) ? 'num' + e.code.slice(6) : /^F\d+$/.test(e.code) ? e.code : CODES[e.code] || '';
  return key && [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Super', key].filter(Boolean).join('+');
}
const shown = (keys, tr) => String(keys || '').replace('Super', 'Win').replace('Space', tr('Espacio', 'Space')).replace('Shift', tr('Mayús', 'Shift'));

export async function settings(box, { node, choose, tr }) {
  const api = window.HubFacets.ctx.api;
  const got = await api('/api/outside');
  if (!got?.ok) return;
  let view = got;
  const save = async (change) => { const next = await api('/api/outside', change); if (next?.ok) view = next; else window.hubToast?.(next?.error || tr('No se pudo', 'It could not be done'), 'err'); return Boolean(next?.ok); };
  const line = (title, ...what) => { const n = node('div', 'hub-fila'); const one = node('div', 'hub-varios'); one.append(...what); n.append(node('b', '', title), one); box.append(n); return n; };
  const press = (id, seg, b) => { for (const x of seg.children) x.setAttribute('aria-pressed', String(x === b)); };

  // -- the key: press it and it is the new one
  const key = node('button', 'small'); key.type = 'button'; const note = node('span', '');
  const say = () => {
    const now = view.window; const { keys } = view.settings; key.textContent = shown(keys, tr) || tr('Ninguna', 'None');
    note.textContent = now?.taken?.includes(keys) ? (now.keys ? tr(`La tiene otro programa. Ahora funciona ${shown(now.keys, tr)}`, `Another program has it. ${shown(now.keys, tr)} works now`) : tr('La tiene otro programa', 'Another program has it')) : '';
  };
  key.onclick = () => {
    key.textContent = tr('Pulsa las teclas', 'Press the keys');
    const stop = () => { removeEventListener('keydown', take, true); removeEventListener('pointerdown', leave, true); say(); };
    const leave = (e) => { if (e.target !== key) stop(); };
    const take = async (e) => {
      e.preventDefault(); e.stopPropagation();
      if (e.key === 'Escape') { stop(); return; }
      const keys = e.key === 'Backspace' ? '' : pressed(e); if (!keys && e.key !== 'Backspace') return;
      await save({ keys }); stop();
      setTimeout(async () => { const next = await api('/api/outside'); if (next?.ok) { view = next; say(); } }, 1200);        // the window says whether it was free
    };
    addEventListener('keydown', take, true); addEventListener('pointerdown', leave, true);
  };
  line(tr('Buscar o hacer desde cualquier programa', 'Search or do from any program'), key, note); say();

  line(tr('Bandeja al arrastrar', 'Tray while dragging'), choose([['bottom', tr('Abajo', 'Bottom')], ['top', tr('Arriba', 'Top')], ['left', tr('Izquierda', 'Left')], ['right', tr('Derecha', 'Right')], ['off', tr('No sale', 'Never')]], view.settings.edge, async (id, seg, b) => { if (await save({ edge: id })) press(id, seg, b); }));
  line(tr('Lo que espera, junto al reloj', 'What waits, next to the clock'), choose([['yes', tr('Sí', 'Yes')], ['no', 'No']], view.settings.notices === false ? 'no' : 'yes', async (id, seg, b) => { if (await save({ notices: id === 'yes' })) press(id, seg, b); }));
  const WHY = { system: tr('Este Windows no lo da', 'This Windows does not have it'), battery: tr('Apagado con batería', 'Off on battery'), transparency: tr('La transparencia está quitada en Windows', 'Transparency is off in Windows'), contrast: tr('Apagado con alto contraste', 'Off with high contrast'), remote: tr('Apagado en una sesión remota', 'Off in a remote session') };
  const why = node('span', '', view.settings.glass !== 'off' && view.window?.glass?.material === 'none' ? WHY[view.window.glass.why] || '' : '');
  line(tr('Cristal en las ventanas', 'Glass in the windows'), choose([['auto', tr('Sí', 'Yes')], ['off', 'No']], view.settings.glass, async (id, seg, b) => { if (await save({ glass: id })) { press(id, seg, b); why.textContent = ''; } }), why);
}
