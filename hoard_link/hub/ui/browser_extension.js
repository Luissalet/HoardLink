/* Hoard Hub UI — the browser extension: put it in the browser in two steps, and what it is doing there. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const { el, api, toast, L, fmtWhen } = H.ctx;
  const tr = (es, en) => L({ es, en });
  const EXTENSIONS = 'chrome://extensions';
  let box, state, steps, keys;

  function button(text, cls, run) {
    const b = el('button', cls, text); b.type = 'button';
    b.onclick = async () => { b.disabled = true; try { await run(b); } finally { b.disabled = false; } };
    return b;
  }
  async function copy(text, field) {
    try { await navigator.clipboard.writeText(text); toast(tr('Copiado', 'Copied'), 'ok'); } catch {
      const range = document.createRange(); range.selectNodeContents(field); const s = getSelection(); s.removeAllRanges(); s.addRange(range);
    }
  }
  /** An address or a path that is taken elsewhere by hand. */
  function piece(text, label) {
    const line = el('div', 'bx-pieza'), code = el('code', '', text);
    line.append(code, button(tr('Copiar', 'Copy'), 'ghost small', () => copy(text, code)));
    line.lastChild.setAttribute('aria-label', tr('Copiar ', 'Copy ') + label);
    return line;
  }
  function step(text, ...rest) { const li = el('li'); li.append(el('p', '', text), ...rest); return li; }

  function paint(r) {
    state.replaceChildren(); steps.replaceChildren(); keys.replaceChildren();
    if (!r?.ok) { state.append(el('p', 'hint', r?.error || tr('El Hub no contesta.', 'The Hub does not answer.'))); return; }
    const on = r.installed;
    const facts = el('dl', 'bx-datos');
    const fact = (name, value, cls) => { const dd = el('dd', cls || '', value); facts.append(el('dt', '', name), dd); };
    if (on) {
      fact(tr('En el navegador', 'In the browser'), [on.browser, on.version].filter(Boolean).join(' '));
      fact(tr('Última conexión', 'Last seen'), fmtWhen(on.at));
      if (!r.current) fact(tr('En la carpeta', 'In the folder'), r.version + tr(', se pone sola al abrir el navegador', ', it updates itself when the browser opens'), 'warn');
      fact(tr('Subrayados', 'Highlights'), String(r.highlights));
    } else fact(tr('En el navegador', 'In the browser'), tr('Sin instalar', 'Not installed'));
    state.append(facts);

    const list = el('ol', 'bx-pasos');
    list.append(
      step(tr('Abre esta dirección en Chrome o Brave y activa «Modo de desarrollador».', 'Open this address in Chrome or Brave and turn on “Developer mode”.'), piece(EXTENSIONS, tr('la dirección', 'the address'))),
      step(tr('Pulsa «Cargar descomprimida» y elige esta carpeta.', 'Press “Load unpacked” and choose this folder.'), piece(r.folder, tr('la carpeta', 'the folder'))));
    list.lastChild.querySelector('.bx-pieza').append(button(tr('Abrir la carpeta', 'Open the folder'), on ? 'small' : 'primary small', async () => {
      const got = await api('/api/browser/folder', {});
      if (!got.ok) toast(got.error || tr('No se pudo abrir', 'Could not open it'), 'err');
    }));
    if (on) {
      const again = el('details', 'bx-otra'); again.append(el('summary', '', tr('Instalarla en otro navegador', 'Install it in another browser')), list); steps.append(again);
    } else steps.append(el('h3', '', tr('Instalar', 'Install')), list);

    const table = el('dl', 'bx-datos');
    for (const [name, key] of [[tr('Acciones con lo elegido', 'Actions on what you chose'), 'Alt K'], [tr('Subrayar', 'Highlight'), tr('Alt Mayús H', 'Alt Shift H')],
      [tr('Guardar y abrir plegada', 'Save and open folded'), tr('Alt Mayús L', 'Alt Shift L')], [tr('Panel lateral', 'Side panel'), tr('Alt Mayús F', 'Alt Shift F')]]) {
      const dd = el('dd'); dd.append(el('kbd', '', key)); table.append(el('dt', '', name), dd);
    }
    keys.append(el('h3', '', tr('Atajos', 'Shortcuts')), table, el('p', 'hint', tr('Se cambian aquí; Ctrl K también vale.', 'Change them here; Ctrl K works too.')), piece(EXTENSIONS + '/shortcuts', tr('la dirección', 'the address')));
  }
  async function load() {
    if (!state) return;
    try { paint(await api('/api/browser')); } catch { paint(null); }
  }
  function css() {
    if (document.getElementById('css-browser-extension')) return;
    const style = el('style'); style.id = 'css-browser-extension';
    style.textContent = `.bx{max-width:640px;display:grid;gap:24px}.bx h3{margin:0 0 8px}
.bx-datos{display:grid;grid-template-columns:minmax(140px,auto) 1fr;gap:0 20px;margin:0}.bx-datos>*{margin:0;padding:6px 0;border-bottom:1px solid var(--line)}
.bx-datos dt{color:var(--muted)}.bx-datos .warn{color:var(--amber)}
.bx-pasos{margin:0;padding:0 0 0 20px;display:grid;gap:16px}.bx-pasos p{margin:0 0 6px}.bx-pasos li::marker{color:var(--muted)}
.bx-pieza{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.bx-pieza code{flex:1 1 200px;min-width:0;overflow-wrap:anywhere;background:none;font:400 var(--hub-fs-1)/18px var(--mono);color:var(--muted)}
.bx-otra summary{cursor:pointer;margin-bottom:12px}.bx kbd{padding:1px 6px;border:1px solid var(--line);border-radius:4px;font:12px/18px var(--mono);color:var(--text)}
@media (max-width:480px){.bx-datos{grid-template-columns:1fr}.bx-datos dt{padding-bottom:0;border:0}}`;
    document.head.append(style);
  }
  H.register('browser', {
    placement: 'tab', label: { es: 'Navegador', en: 'Browser' }, order: 46,
    mount(container) {
      css(); container.replaceChildren(); box = el('div', 'bx');
      state = el('section'); steps = el('section'); keys = el('section'); box.append(state, steps, keys); container.append(box);
    }, load, tick: () => { if (!state?.querySelector('dl')) load(); },
  });
  H.ctx.bus.addEventListener('lang', load);
})();
