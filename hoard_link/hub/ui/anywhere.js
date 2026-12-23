/* Hoard Hub: what can be done from any page without leaving it. Capture (Ctrl K, Ctrl+Alt+G or dropping something on the page,
   docs/commons/capture.md) and change the mode (Ctrl K, docs/facets/modes.md). */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {api, lang} = H.ctx, tr = (es, en) => lang() === 'es' ? es : en;
  const capture = () => import('/ui/capture_page.js');
  const FIELD = 'input,textarea,select,[contenteditable=""],[contenteditable=true]';

  // -- the palette ------------------------------------------------------------------------------------------------------
  let modes = null, asked = 0;
  function read() {
    if (Date.now() - asked < 5000) return;
    asked = Date.now();
    api('/api/modes').then(answer => { if (!answer?.ok) return; const news = JSON.stringify(answer) !== JSON.stringify(modes); modes = answer; if (news) window.HubPalette?.refresh(); }).catch(() => { asked = 0; });
  }
  const said = value => typeof value === 'object' ? value[lang()] || value.es || value.en : String(value || '');
  window.HubPalette?.provide(typed => {
    read();
    const mode = typed ? 'both' : 'actions', group = tr('Modo', 'Mode'), rows = [{id: 'capture', mode, title: tr('Capturar…', 'Capture…'), detail: 'Ctrl+Alt+G', run: () => capture().then(page => page.ask()), keywords: 'capturar apuntar guardar capture note'}];
    if (typed.length > 2) rows.push({id: 'capture:typed', mode: 'both', group: tr('Capturar', 'Capture'), title: tr(`Capturar «${typed.slice(0, 60)}»`, `Capture “${typed.slice(0, 60)}”`), detail: tr('Se guarda y se propone su sitio', 'Kept, and its place is proposed'), run: () => capture().then(page => page.take(typed)), keywords: typed, last: true});
    for (const one of modes?.modes || []) {
      const on = one.id === modes.active, plain = one.id === 'todo';
      if (on && plain) continue;
      rows.push({id: 'mode:' + one.id, mode, group, title: on ? tr(`Salir del modo ${said(one.name)}`, `Leave the mode ${said(one.name)}`) : plain ? tr('Salir del modo', 'Leave the mode') : tr(`Poner el modo ${said(one.name)}`, `Switch to the mode ${said(one.name)}`),
        detail: on ? tr('Puesto ahora', 'On now') : '', keywords: 'modo mode ' + said(one.name), run: () => import('/ui/modes_page.js').then(page => page.pick(on ? 'todo' : one.id)).then(() => { asked = 0; read(); })});
      if (on) modes.modes.find(other => other.id === 'todo') && (rows.leaving = true);
    }
    return rows.leaving ? rows.filter(row => row.id !== 'mode:todo') : rows;
  });
  read();
  import('/ui/away_notice.js').catch(() => { /* the page works without it */ });

  // -- a shortcut -------------------------------------------------------------------------------------------------------
  addEventListener('keydown', event => {
    if (!event.ctrlKey || !event.altKey || event.shiftKey || event.code !== 'KeyG' || document.querySelector('dialog[open]')) return;
    event.preventDefault(); capture().then(page => page.ask());
  });

  // -- dropping something anywhere on the page ----------------------------------------------------------------------------
  let inside = false, sign = null, gone = 0;                      // `inside`: what is dragged is of the page itself
  const hint = on => {
    document.body.classList.toggle('pg-dropping', on);
    if (!on) { sign?.remove(); sign = null; return; }
    if (sign) return;
    sign = document.createElement('div'); sign.className = 'toast info'; sign.setAttribute('role', 'status'); sign.textContent = tr('Suelta aquí para capturarlo', 'Drop it here to capture it');
    (document.getElementById('toasts') || document.body).append(sign);
  };
  const ours = event => !inside && !event.defaultPrevented && [...event.dataTransfer?.types || []].some(type => /^(Files|text\/uri-list|text\/plain)$/.test(type)) && !(event.target.closest?.(FIELD) && !event.dataTransfer.types.includes('Files'));
  document.addEventListener('dragstart', () => { inside = true; });
  document.addEventListener('dragend', () => { inside = false; hint(false); });
  document.addEventListener('dragover', event => { if (!ours(event)) { hint(false); return; } event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; hint(true); clearTimeout(gone); gone = setTimeout(() => hint(false), 1200); });
  document.addEventListener('dragleave', event => { if (!event.relatedTarget) hint(false); });
  document.addEventListener('drop', event => {
    hint(false); if (!ours(event)) return;
    event.preventDefault();
    const data = event.dataTransfer, files = [...data.files], words = files.length ? '' : data.getData('text/uri-list').split(/[\r\n]+/).find(line => line && line[0] !== '#') || data.getData('text/plain').trim();
    if (files.length || words) capture().then(page => page.take(words, files));
  });
})();
