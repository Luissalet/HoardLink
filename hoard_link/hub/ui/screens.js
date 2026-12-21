/* Hoard Hub: screens (facet screens). The desk drawn to scale with what each monitor shows, for each mode. A thing is
   put on a monitor by dragging it there (the edge gives half of it) or by choosing the monitor and the thing; what is
   changed in the mode of now moves at once, and «Deshacer» puts everything back. Over /api/screens.
   Plain DOM, every text es + en, nothing from the data is injected as HTML. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, toast, bus} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS_FILE = '/ui/screens.css';
  if (!document.querySelector(`link[href="${CSS_FILE}"]`)) { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = CSS_FILE; document.head.append(link); }
  const DRAG = 'application/x-hoard-screen', THING = 'application/x-hoard-thing';
  const ICONS = {mesa: 'M2 6h12M3 6v7M13 6v7M4.5 3h3v3h-3zM9 4h3v2H9z', mapa: 'M3 4.5 6.5 3l3 1.5L13 3v8.5L9.5 13l-3-1.5L3 13zM6.5 3v8.5M9.5 4.5V13', faustus: 'M3 3h10v7H8l-3 3v-3H3z',
    dia: 'M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM8 5v3.2l2.2 1.3', sparks: 'M2.5 4h11v3.2h-11zM2.5 8.8h11V12h-11zM5 5.6h.01M5 10.4h.01', camara: 'M2.5 4.5H10v7H2.5zM10 7l3.5-2v6L10 9',
    negro: 'M3.5 3h9v8h-9zM2.5 13.5l11-11', programa: 'M2.5 3.5h11v9h-11zM2.5 6h11', cosa: 'M4 2.5h5.5L12 5v8.5H4zM9.5 2.5V5H12'};
  const STATUS = {hand: ['Movida a mano', 'Moved by hand'], minimized: ['Minimizada', 'Minimised'], closed: ['Cerrada', 'Closed'], waiting: ['Espera al monitor', 'Waits for the monitor']};
  const WHY = {hand: ['movida a mano', 'moved by hand'], not_open: ['no está abierto', 'it is not open'], by_hand: ['ábrela tú, enciende un aparato', 'open it yourself, it turns a device on'],
    no_window: ['no ha abierto su ventana', 'its window did not open'], refused: ['no se deja mover', 'it does not let itself be moved'], remote: ['la sesión se ve desde otro ordenador', 'the session is seen from another computer'], no_app: ['no está instalada', 'it is not installed']};
  let box = null, view = null, mode = '', chosen = '', menu = null, wish = '', filter = '', settings = false, busy = 0;

  const node = (tag, cls, ...inside) => { const e = el(tag, cls); for (const one of inside.flat()) if (one !== null && one !== undefined && one !== false) e.append(one); return e; };
  function button(label, cls, onclick, title) { const b = el('button', cls, label); b.type = 'button'; b.onclick = onclick; if (title) { b.title = title; b.setAttribute('aria-label', title); } return b; }
  function icon(what) {
    const kind = what.split(':')[0];
    if (kind === 'app') { const i = el('img'); i.alt = ''; i.loading = 'lazy'; i.src = `/api/apps/${encodeURIComponent(what.slice(4))}/icon?size=64`; return i; }
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    svg.setAttribute('viewBox', '0 0 16 16'); svg.setAttribute('aria-hidden', 'true');
    for (const [k, v] of Object.entries({d: ICONS[kind] || ICONS.cosa, fill: 'none', stroke: 'currentColor', 'stroke-width': '1.2', 'stroke-linejoin': 'round', 'stroke-linecap': 'round'})) path.setAttribute(k, v);
    svg.append(path); return svg;
  }
  const here = () => view.monitors.filter(m => m.here);
  const called = m => m.name || L(m.place);
  const active = () => mode === view.mode;
  /** What a monitor holds in the mode being looked at, and where that comes from. */
  function holds(m) {
    if (active()) return {items: m.items.map(i => ({...i, name: view.views.some(v => v.what === i.what) ? nameOf(i.what) : i.name})), from: m.from};
    const own = view.scenes[mode]?.[m.id];
    return {items: (own || view.scenes.todo?.[m.id] || []).map(i => ({...i, name: nameOf(i.what)})), from: own && mode !== 'todo' ? 'mode' : 'base'};
  }
  function nameOf(what) {
    const known = [...view.views, ...view.apps, ...view.programs].find(x => x.what === what);
    return known ? L(known.name) : view.monitors.flatMap(m => m.items).find(i => i.what === what)?.name || decodeURIComponent(what.split(/[:/]/).pop());
  }
  const EXTRA = {'top-left': [0, 0, .5, .5], 'top-right': [.5, 0, .5, .5], 'bottom-left': [0, .5, .5, .5], 'bottom-right': [.5, .5, .5, .5], 'left-two-thirds': [0, 0, .667, 1], 'right-two-thirds': [.333, 0, .667, 1]};
  const area = a => (Array.isArray(a) ? a : view.areas.find(x => x.id === a)?.area || EXTRA[a] || [0, 0, 1, 1]);
  const upright = m => m.rect[3] > m.rect[2];
  const plain = i => ({what: i.what, as: i.as, area: i.area, ...(i.params ? {params: i.params} : {})});
  const number = n => String(n).replace('.', tr(',', '.'));

  // -- talking with the Hub --------------------------------------------------------------------------------------------------
  async function ask(path, body, done) {
    busy += 1;
    try {
      const res = await api('/api/screens' + path, body);
      if (!res?.ok) { toast(res?.error || tr('No se pudo', 'It could not be done'), 'err'); return null; }
      if (Array.isArray(res.monitors) && res.views) { view = res; draw(true); }
      if (done) toast(done, 'ok');
      return res;
    } catch (error) { toast(tr('El Hub no responde', 'The Hub does not answer'), 'err', String(error)); return null; } finally { busy -= 1; }
  }
  async function refresh() {
    if (busy) return;
    const res = await api('/api/screens').catch(() => null);
    if (!res?.ok) { if (!view && box) box.replaceChildren(el('p', 'pt-tenue', tr('El Hub no responde', 'The Hub does not answer'))); return; }
    view = res; if (!mode) mode = view.mode;
    if (!view.monitors.some(m => m.id === chosen)) chosen = (view.monitors.find(m => m.here && !m.primary) || view.monitors[0])?.id || '';
    draw();
  }
  async function settle() {                       // windows take a while to open: look until everything is in its place
    for (let n = 0; n < 25; n += 1) { await new Promise(done => setTimeout(done, 900)); await refresh(); if (!view?.applying) break; }
    const last = view?.last, bad = [...(last?.errors || []), ...(last?.stay || []).filter(s => WHY[s.why])];
    if (bad.length) toast(tr('No todo está en su sitio', 'Not everything is in place'), 'info', bad.map(b => [b.what && nameOf(b.what), WHY[b.why] ? tr(...WHY[b.why]) : b.why].filter(Boolean).join(', ')).join('. '));
  }
  async function put(m, items) {
    const res = await ask('/save', {mode, monitors: {[m.id]: items && items.map(plain)}});
    if (res && active()) settle();
  }
  function add(m, what, where = 'full') {
    const known = view.views.find(v => v.what === what), now = holds(m).items;
    const item = {what, as: known ? known.as[0] : what.startsWith('cosa:') ? 'ambient' : 'window', area: where};
    const a = area(where), clash = i => { const b = area(i.area); return Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]) > .02 && Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]) > .02; };
    chosen = m.id;
    // Half of a monitor that something fills: what was there keeps the other half.
    const other = {left: 'right', right: 'left', top: 'bottom', bottom: 'top'}[where];
    const rest = now.filter(i => i.what !== what).flatMap(i => (!clash(i) ? [i] : i.area === 'full' && other ? [{...i, area: other}] : []));
    return put(m, [...rest, item]);
  }
  /** Where in a monitor something is dropped: near an edge, that half. */
  function half(m, event, target) {
    const r = target.getBoundingClientRect(), x = (event.clientX - r.left) / r.width, y = (event.clientY - r.top) / r.height;
    if (upright(m)) return y < .25 ? 'top' : y > .75 ? 'bottom' : 'full';
    return x < .22 ? 'left' : x > .78 ? 'right' : 'full';
  }

  // -- drawing --------------------------------------------------------------------------------------------------------------------
  /** Each part is drawn again only when what it shows has changed: a miniature that reloads for nothing is a blink. */
  let parts = null;
  function part(name, key, build) {
    const text = JSON.stringify([key, L({es: 'es', en: 'en'})]), slot = parts[name];
    if (slot.key === text) return;
    const at = slot.node.contains(document.activeElement) ? document.activeElement.dataset.pt : '';
    slot.key = text;
    slot.node.replaceChildren(...[build()].flat().filter(Boolean));
    slot.node.hidden = !slot.node.children.length;
    if (at) slot.node.querySelector(`[data-pt="${CSS.escape(at)}"]`)?.focus({preventScroll: true});
  }
  function skeleton() {
    parts = Object.fromEntries(['tools', 'desk', 'away', 'choices', 'sheet', 'options', 'nothing'].map(name => [name, {node: el('div'), key: ''}]));
    parts.body = node('div', 'pt-cuerpo', node('div', 'pt-izq', parts.desk.node, parts.away.node, parts.choices.node), parts.sheet.node);
    box.replaceChildren(node('div', 'pt', parts.tools.node, parts.nothing.node, parts.body, parts.options.node));
  }
  function draw(force) {
    if (!box || !view) return;
    const typing = document.activeElement?.closest?.('.pt-ficha, .pt-ajustes') && box.contains(document.activeElement) && /^(INPUT|SELECT)$/.test(document.activeElement.tagName);
    if (!parts || !box.contains(parts.body)) skeleton();
    const m = view.monitors.find(x => x.id === chosen), inside = getComputedStyle(box), width = (box.clientWidth || 900) - parseFloat(inside.paddingLeft) - parseFloat(inside.paddingRight);
    const some = view.monitors.length > 0;
    parts.body.hidden = !some;
    part('nothing', some ? '' : view.available, () => (some ? null : el('p', 'pt-tenue', view.available ? tr('No se ve ningún monitor', 'No monitor can be seen') : tr('El Hub no puede ver los monitores de este ordenador', 'The Hub cannot see the monitors of this computer'))));
    if (force || !menu) part('tools', [view.modes, view.mode, mode, view.applying, view.can_undo, view.dark, view.available, view.panels_error, settings], tools);
    if (some) {
      desk(Math.max(280, width - (innerWidth > 1100 ? 336 : 0)));
      part('away', view.monitors.filter(x => !x.here).map(x => [x, holds(x)]), away);
      part('choices', [view.views, view.apps, view.programs], choices);
      if (force || !typing) part('sheet', [m, m && holds(m), mode, view.mode, view.settings.distance_cm, view.scenes[mode]?.[chosen]], () => (m ? sheet(m) : null));
    }
    if (force || !typing) part('options', settings && [view.settings, view.taken], () => (settings ? options() : null));
  }
  function tools() {
    const seg = el('div', 'h-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', tr('Modo', 'Mode'));
    for (const one of view.modes.length ? view.modes : [{id: 'todo', name: {es: 'Todo', en: 'Everything'}}]) {
      const b = button(L(one.name), '', () => { mode = one.id; draw(true); }); b.setAttribute('aria-pressed', String(one.id === mode)); b.dataset.pt = 'mode-' + one.id; seg.append(b);
    }
    const go = button(active() ? tr('Colocar', 'Place') : tr('Entrar y colocar', 'Enter and place'), 'h-btn h-btn-1', async () => {
      if (!active()) { await window.HubModes?.set(mode); await settle(); } else if (await ask('/place', {force: true}, tr('Colocado', 'Placed'))) settle();
    });
    go.disabled = !view.available;
    const back = button(tr('Deshacer', 'Undo'), 'h-btn', () => ask('/undo', {}, tr('Todo como estaba', 'Everything as it was'))); back.disabled = !view.can_undo;
    const keep = button(tr('Guardar como está', 'Save as it is now'), 'h-btn', () => ask('/save', {mode, now: true}, tr('Guardado', 'Saved'))); keep.disabled = !view.available;
    const wrap = el('div', 'pt-mas'), more = button(tr('Más', 'More'), 'h-btn h-btn-0', () => (menu ? shut() : open())); more.setAttribute('aria-haspopup', 'menu'); more.setAttribute('aria-expanded', 'false'); more.dataset.pt = 'more';
    function shut() { menu?.remove(); menu = null; more.setAttribute('aria-expanded', 'false'); }
    function open() {
      menu = el('div', 'pt-menu h-suelto'); menu.setAttribute('role', 'menu'); more.setAttribute('aria-expanded', 'true');
      const row = (label, run, off) => { const b = button(label, 'h-fila', () => { shut(); run(); }); b.setAttribute('role', 'menuitem'); b.disabled = !!off; menu.append(b); };
      row(tr('Ver el nombre en cada monitor', 'Show the name on each monitor'), () => ask('/identify', {}), !view.available);
      row(view.dark ? tr('Encender las vistas', 'Turn the views on') : tr('Apagar las vistas', 'Turn the views off'), async () => { await ask('/dark', {}); refresh(); });
      row(tr('Repartir por mí', 'Arrange them for me'), async () => {
        const res = await ask('/suggest'); if (!res) return;
        if (!Object.keys(res.monitors).length) { toast(tr('Con un solo monitor no hay nada que repartir', 'With one monitor there is nothing to arrange'), 'info'); return; }
        if (await ask('/save', {mode, monitors: res.monitors}, tr('Repartido', 'Arranged')) && active()) settle();
      });
      row(settings ? tr('Cerrar ajustes', 'Close settings') : tr('Ajustes', 'Settings'), () => { settings = !settings; draw(true); });
      menu.onkeydown = event => {
        const all = [...menu.children].filter(b => !b.disabled), i = all.indexOf(document.activeElement);
        if (event.key === 'Escape') { shut(); more.focus(); } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); all[(i + (event.key === 'ArrowDown' ? 1 : all.length - 1)) % all.length].focus(); }
      };
      menu.onfocusout = event => { if (menu && !wrap.contains(event.relatedTarget)) shut(); };
      wrap.append(menu); [...menu.children].find(b => !b.disabled)?.focus();
    }
    wrap.append(more);
    const undrawn = view.panels_error && view.available && view.monitors.some(m => m.here && m.items.some(i => i.as === 'ambient'));
    const says = view.applying ? el('span', 'h-carga', tr('Colocando', 'Placing')) : undrawn ? el('span', 'pt-dice', tr('Falta la ventana de escritorio del Hub (carpeta shell)', 'The Hub desktop window is missing (shell folder)')) : null;
    return node('div', 'pt-herr', seg, says, el('span', 'pt-crece'), go, back, keep, wrap);
  }

  const shown = new Map();
  let table = null;
  function desk(room) {
    const all = here().length ? here() : view.monitors, x0 = Math.min(...all.map(m => m.rect[0])), y0 = Math.min(...all.map(m => m.rect[1]));
    const w = Math.max(...all.map(m => m.rect[0] + m.rect[2])) - x0, h = Math.max(...all.map(m => m.rect[1] + m.rect[3])) - y0, pad = 14;
    const k = Math.min((room - 2 * pad) / w, Math.max(300, innerHeight * .52) / h), left = Math.max(pad, (room - w * k) / 2);
    if (!table) {
      table = el('div', 'pt-mesa'); table.setAttribute('role', 'listbox');
      table.onkeydown = event => {
        const dir = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key]; if (!dir || !event.target.classList.contains('pt-mon')) return;
        event.preventDefault();
        const list = here().length ? here() : view.monitors, c = m => [m.rect[0] + m.rect[2] / 2, m.rect[1] + m.rect[3] / 2], from = c(list.find(m => m.id === chosen) || list[0]);
        const next = list.map(m => { const [x, y] = c(m), along = (x - from[0]) * dir[0] + (y - from[1]) * dir[1], off = Math.abs((x - from[0]) * dir[1]) + Math.abs((y - from[1]) * dir[0]); return {m, along, cost: along + 2 * off}; })
          .filter(o => o.along > 1).sort((a, b) => a.cost - b.cost)[0];
        if (next) { chosen = next.m.id; draw(true); shown.get(chosen)?.node.focus(); }
      };
    }
    if (table.parentNode !== parts.desk.node) { shown.clear(); table.replaceChildren(); parts.desk.node.replaceChildren(table); }
    table.style.height = `${h * k + 2 * pad}px`; table.setAttribute('aria-label', tr('Monitores', 'Monitors'));
    for (const [id, one] of shown) if (!all.some(m => m.id === id)) { one.node.remove(); shown.delete(id); }
    for (const m of all) {
      const x = left + (m.rect[0] - x0) * k, y = pad + (m.rect[1] - y0) * k, was = shown.get(m.id);
      const key = JSON.stringify([m, holds(m), k, x, y, active(), view.settings.distance_cm, L({es: 'es', en: 'en'})]);
      if (was?.key !== key) { const now = monitor(m, k, x, y); if (was) { const focused = document.activeElement === was.node; was.node.replaceWith(now); if (focused) now.focus(); } else table.append(now); shown.set(m.id, {node: now, key}); }
      const b = shown.get(m.id).node; b.setAttribute('aria-selected', String(m.id === chosen)); b.tabIndex = m.id === chosen ? 0 : -1;
    }
  }
  /** The ambient view itself, drawn at its real size and shrunk. */
  function miniature(m, i, w, h) {
    const [, , aw, ah] = area(i.area), scale = m.scale || 1, rw = Math.round(m.rect[2] * aw / scale), rh = Math.round((m.rect[3] - 48) * ah / scale), frame = el('iframe'), named = i.what.startsWith('cosa:');
    const mm = m.mm[0] > 100 ? m.mm[0] : 531, cm = m.distance_cm || view.settings.distance_cm;
    frame.src = `/ambient/${named ? 'cosa' : i.what}?` + new URLSearchParams({preview: 1, arc: (cm * 10 * Math.tan(Math.PI / 10800) * m.rect[2] / scale / mm).toFixed(3), key: m.id + '.0', ...(named ? {uri: i.what.slice(5)} : {}), ...(i.params || {})});
    frame.tabIndex = -1; frame.setAttribute('aria-hidden', 'true'); frame.loading = 'lazy';
    Object.assign(frame.style, {width: `${rw}px`, height: `${rh}px`, transform: `scale(${w / rw}, ${h / rh})`});
    return frame;
  }
  function monitor(m, k, x, y) {
    const b = button('', 'pt-mon', () => { chosen = m.id; draw(true); }); b.dataset.pt = 'mon-' + m.id; b.setAttribute('role', 'option');
    const W = Math.round(m.rect[2] * k) - 3, tall = Math.round(m.rect[3] * k) - 3; Object.assign(b.style, {left: `${Math.round(x)}px`, top: `${Math.round(y)}px`, width: `${W}px`, height: `${tall}px`});
    const {items} = holds(m), high = tall - 20;
    b.setAttribute('aria-label', `${called(m)}: ${items.map(i => i.name).join(', ') || tr('libre', 'free')}`);
    for (const i of items) {
      const [ax, ay, aw, ah] = area(i.area), one = el('div', 'pt-parte'); Object.assign(one.style, {left: `${ax * W}px`, top: `${ay * high}px`, width: `${aw * W}px`, height: `${ah * high}px`});
      if (i.as === 'ambient') one.append(miniature(m, i, aw * W, ah * high));
      else { one.classList.add('pt-ventana'); one.append(icon(i.what), el('span', '', i.name)); if (STATUS[i.status] && active()) one.append(el('small', '', tr(...STATUS[i.status]))); }
      b.append(one);
    }
    if (!items.length) b.append(el('span', 'pt-libre', tr('Libre', 'Free')));
    b.append(node('span', 'pt-nombre', el('b', '', called(m)), m.primary ? el('span', '', tr('principal', 'main')) : null));
    if (items.length) { b.draggable = true; b.ondragstart = event => { event.dataTransfer.setData(DRAG, JSON.stringify({from: m.id})); event.dataTransfer.effectAllowed = 'move'; }; }
    const ghost = el('span', 'pt-hueco'), clear = () => { ghost.remove(); b.classList.remove('recibe'); };
    b.ondragover = event => {
      if (![DRAG, THING].some(t => event.dataTransfer.types.includes(t))) return;
      event.preventDefault(); event.stopPropagation();
      const [ax, ay, aw, ah] = area(half(m, event, b)); Object.assign(ghost.style, {left: `${ax * W}px`, top: `${ay * high}px`, width: `${aw * W}px`, height: `${ah * high}px`}); b.append(ghost); b.classList.add('recibe');
    };
    b.ondragleave = event => { if (!b.contains(event.relatedTarget)) clear(); };
    b.ondrop = event => {
      event.preventDefault(); event.stopPropagation(); clear();
      const where = half(m, event, b), read = type => { try { return JSON.parse(event.dataTransfer.getData(type) || 'null'); } catch { return null; } };
      const ours = read(DRAG), thing = read(THING), uri = (Array.isArray(thing) ? thing[0] : thing?.things?.[0] || thing)?.uri;
      if (ours?.from) { if (ours.from !== m.id) swap(ours.from, m.id); } else if (ours?.what || uri) add(m, ours?.what || 'cosa:' + uri, where);
    };
    b.dataset.hoardOwnDrop = '';
    return b;
  }
  /** One monitor on another: they change what they hold. */
  async function swap(a, b) {
    const [ma, mb] = [a, b].map(id => view.monitors.find(m => m.id === id)); chosen = b;
    const turn = (items, to) => items.map(plain).map(i => ({...i, area: (upright(to) ? {left: 'top', right: 'bottom'} : {top: 'left', bottom: 'right'})[i.area] || i.area}));
    if (await ask('/save', {mode, monitors: {[a]: turn(holds(mb).items, ma), [b]: turn(holds(ma).items, mb)}}) && active()) settle();
  }
  function away() {
    const off = view.monitors.filter(m => !m.here); if (!off.length || !view.available) return null;
    const list = node('div', 'pt-fuera', el('b', '', tr('No están conectados', 'Not connected')));
    for (const m of off) {
      const waits = [...new Set([...holds(m).items.map(i => i.name), ...m.waiting.map(w => w.title)])];
      const forget = button(tr('Olvidar', 'Forget'), 'h-btn h-btn-0 h-btn-s', async () => {
        if (waits.length && forget.dataset.sure !== '1') { forget.dataset.sure = '1'; forget.textContent = tr('¿Olvidarlo?', 'Forget it?'); return; }
        if (await ask('/monitor', {id: m.id, forget: true})) refresh();
      });
      list.append(node('div', '', el('span', '', m.name || m.label), el('span', 'pt-tenue', waits.length ? tr('Le esperan ', 'Waiting for it: ') + waits.join(', ') : tr('Nada le espera', 'Nothing waits for it')), forget));
    }
    return list;
  }

  function choices() {
    const find = el('input', 'h-campo'); find.type = 'search'; find.value = filter; find.placeholder = tr('Buscar app o cosa', 'Search an app or a thing'); find.setAttribute('aria-label', find.placeholder); find.dataset.pt = 'find';
    const list = el('div', 'pt-cosas'), to = () => view.monitors.find(x => x.id === chosen);
    const one = (what, name, title) => {
      const b = button('', 'h-fila pt-cosa', () => { if (to()) add(to(), what); }); b.append(icon(what), el('span', '', name)); b.title = title || name;
      b.draggable = true; b.ondragstart = event => { event.dataTransfer.setData(DRAG, JSON.stringify({what})); event.dataTransfer.effectAllowed = 'copyMove'; }; return b;
    };
    const fold = s => String(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    let turn = 0;
    async function fill() {
      const q = fold(filter), has = x => !q || fold(L(x.name) + ' ' + (x.title || '')).includes(q), mine = ++turn;
      const groups = [['', view.views.filter(has).map(v => one(v.what, L(v.name)))], [tr('Programas abiertos', 'Open programs'), view.programs.filter(has).map(p => one(p.what, p.name, p.title))]];
      if (q.length > 1) {
        const found = await api('/api/things?limit=12&q=' + encodeURIComponent(filter)).catch(() => null);
        if (mine !== turn) return;
        groups.push([tr('Cosas', 'Things'), (found?.things || []).map(t => one('cosa:' + t.uri, t.title, t.app_name))]);
      }
      groups.push([tr('Aplicaciones', 'Applications'), view.apps.filter(has).map(a => one(a.what, a.name))]);
      list.replaceChildren(...groups.flatMap(([label, rows]) => (rows.length ? [...(label ? [el('div', 'pt-grupo', label)] : []), ...rows] : [])));
      if (!list.children.length) list.append(el('p', 'pt-grupo', tr(`Nada con «${filter}»`, `Nothing with “${filter}”`)));
    }
    find.oninput = () => { filter = find.value; clearTimeout(find.wait); find.wait = setTimeout(fill, 160); };
    fill();
    return node('section', 'pt-poner', node('header', '', el('b', '', tr('Poner', 'Put')), find), list);
  }

  function sheet(m) {
    const {items, from} = holds(m), aside = el('aside', 'pt-ficha'), again = async promise => { if (await promise) refresh(); };
    const name = el('input', 'h-campo'); name.value = m.name; name.placeholder = L(m.place); name.dataset.pt = 'name'; name.onchange = () => again(ask('/monitor', {id: m.id, name: name.value}));
    const far = el('select', 'h-sel'), cm = m.distance_cm || view.settings.distance_cm; far.dataset.pt = 'far';
    for (const d of [...new Set([60, 100, 150, 200, 300, 400, cm])].sort((a, b) => a - b)) { const o = el('option', '', d < 100 ? `${d} cm` : `${number(d / 100)} m`); o.value = d; far.append(o); }
    far.value = cm; far.onchange = () => again(ask('/monitor', {id: m.id, distance_cm: Number(far.value)}));
    const dim = el('input', 'h-int'); dim.type = 'checkbox'; dim.checked = m.dim !== false; dim.dataset.pt = 'dim'; dim.onchange = () => ask('/monitor', {id: m.id, dim: dim.checked});
    const row = (label, input) => { const l = el(input.tagName === 'SPAN' ? 'div' : 'label', 'h-dato'); l.append(el('span', '', label), input); return l; };
    aside.append(el('h2', '', called(m)), node('div', '', row(tr('Nombre', 'Name'), name), row(tr('Modelo', 'Model'), el('span', '', `${m.label}, ${m.inches ? `${number(m.inches)}", ` : ''}${m.rect[2]} × ${m.rect[3]}`)),
      row(tr('Se lee a', 'Read from'), far), row(tr('Atenuar', 'Dim'), dim)));
    const list = el('div', 'pt-tiene');
    items.forEach((i, n) => {
      const change = next => put(m, items.map((o, k) => (k === n ? {...o, ...next} : o)));
      const ways = view.views.find(v => v.what === i.what)?.as || (i.what.startsWith('cosa:') ? ['ambient', 'window'] : ['window']);
      const one = node('div', '', node('div', 'pt-linea', icon(i.what), el('b', '', i.name), button(tr('Quitar', 'Remove'), 'h-btn h-btn-0 h-btn-s', () => put(m, items.filter((_, k) => k !== n)))));
      if (ways.length > 1) {
        const seg = el('div', 'h-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', tr('Cómo se ve', 'How it is shown')); seg.style.justifySelf = 'start';
        for (const way of ways) { const b = button(way === 'ambient' ? tr('De lejos', 'From afar') : tr('Su ventana', 'Its window'), '', () => change({as: way})); b.setAttribute('aria-pressed', String(way === i.as)); seg.append(b); } one.append(seg);
      }
      const pieces = el('div', 'pt-partes' + (upright(m) ? ' de-pie' : '')); pieces.setAttribute('role', 'group'); pieces.setAttribute('aria-label', tr('Parte del monitor', 'Part of the monitor'));
      for (const a of view.areas.filter(a => a.id === 'full' || (upright(m) ? /top|bottom|middle/ : /left|right|center/).test(a.id))) {
        const b = button('', 'is-plain', () => change({area: a.id}), L(a.name)), mark = el('i');
        Object.assign(mark.style, {left: `calc(2px + ${a.area[0]} * (100% - 4px))`, top: `calc(2px + ${a.area[1]} * (100% - 4px))`, width: `calc(${a.area[2]} * (100% - 4px) - 1px)`, height: `calc(${a.area[3]} * (100% - 4px) - 1px)`});
        b.setAttribute('aria-pressed', String(i.area === a.id)); b.append(mark); pieces.append(b);
      }
      one.append(pieces);
      if (active() && STATUS[i.status]) one.append(node('div', 'pt-linea', el('span', 'pt-dice', tr(...STATUS[i.status])), m.here && !i.what.startsWith('programa:') ? button(i.status === 'closed' ? tr('Abrir', 'Open') : tr('Devolver a su sitio', 'Put it back'), 'h-btn h-btn-s', async () => { if (await ask('/place', {force: true})) settle(); }) : null));
      list.append(one);
    });
    if (items.length) aside.append(list);
    const foot = el('div', 'pt-pie');
    if (mode !== 'todo' && from === 'mode') foot.append(button(tr('Como sin modo', 'As without a mode'), 'h-btn', () => put(m, null)));
    if (from === 'now' && active()) foot.append(button(tr('Guardar en este modo', 'Save in this mode'), 'h-btn', () => put(m, items)), button(tr('Volver a lo guardado', 'Back to what is saved'), 'h-btn h-btn-0', () => put(m, view.scenes[mode]?.[m.id] || (mode === 'todo' ? [] : null))));
    if (foot.children.length) aside.append(foot);
    if (mode !== 'todo' && from === 'base' && items.length) aside.append(el('p', 'pt-tenue', tr('Lo mismo que sin modo', 'The same as without a mode')));
    return aside;
  }

  function options() {
    const s = view.settings, save = patch => ask('/settings', patch), wrap = el('section', 'pt-ajustes');
    const row = (label, ...inputs) => { const d = el('div', 'h-dato'); d.append(el('span', '', label), node('span', 'pt-dos', inputs)); wrap.append(d); };
    const field = (type, value, label, change, cls = '') => { const i = el('input', cls || 'h-campo'); i.type = type; if (type === 'checkbox') i.checked = value; else i.value = value; i.setAttribute('aria-label', label); i.dataset.pt = 'set-' + label; i.onchange = () => change(type === 'checkbox' ? i.checked : type === 'number' ? Number(i.value) : i.value); return i; };
    const flag = (label, value, change) => row(label, field('checkbox', value, label, change, 'h-int'));
    flag(tr('Colocar al encender', 'Place when the computer starts'), s.auto.start, v => save({auto: {start: v}}));
    flag(tr('Colocar al cambiar de modo', 'Place when the mode changes'), s.auto.mode, v => save({auto: {mode: v}}));
    flag(tr('Devolver las ventanas cuando vuelve un monitor', 'Bring the windows back with their monitor'), s.auto.plug, v => save({auto: {plug: v}}));
    flag(tr('Atenuar de noche', 'Dim at night'), s.night.on, v => save({night: {on: v}}));
    row(tr('Noche', 'Night'), field('time', s.night.start, tr('Desde', 'From'), v => save({night: {start: v}})), field('time', s.night.end, tr('Hasta', 'To'), v => save({night: {end: v}})));
    const light = field('range', Math.round(s.night.level * 100), tr('Luz de noche', 'Light at night'), v => save({night: {level: v / 100}}), 'h-des'); light.min = 10; light.max = 100; light.step = 5; light.value = Math.round(s.night.level * 100); row(tr('Luz de noche', 'Light at night'), light);
    row(tr('De noche y sin nadie, apagar a los (min)', 'At night with nobody, off after (min)'), field('number', s.night.off_after_min, tr('Minutos para apagar', 'Minutes to off'), v => save({night: {off_after_min: v}})));
    row(tr('De día y sin nadie, atenuar a los (min)', 'By day with nobody, dim after (min)'), field('number', s.away.after_min, tr('Minutos para atenuar', 'Minutes to dim'), v => save({away: {after_min: v}})));
    for (const [key, es, en] of [['place', 'Teclas para colocar', 'Keys to place'], ['undo', 'Teclas para deshacer', 'Keys to undo'], ['dark', 'Teclas para apagar las vistas', 'Keys to turn the views off']]) {
      const i = field('text', s.shortcuts[key], tr(es, en), () => {}, 'h-campo pt-tecla'); i.onchange = null; i.placeholder = tr('Ninguna', 'None');
      i.onkeydown = event => {                      // it is taken by pressing it
        if (event.key === 'Tab') return; event.preventDefault();
        if (event.key === 'Backspace' || event.key === 'Delete') { i.value = ''; save({shortcuts: {[key]: ''}}); return; }
        if (['Control', 'Alt', 'Shift', 'Meta', 'AltGraph', 'Dead'].includes(event.key)) return;
        const base = /^(Key|Digit)/.test(event.code) ? event.code.replace(/^(Key|Digit)/, '') : event.code.replace('Arrow', ''), combo = [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift', event.metaKey && 'Win', base].filter(Boolean).join('+');
        i.value = combo; save({shortcuts: {[key]: combo}});
      };
      row(tr(es, en) + (view.taken.includes(key) ? tr(', las usa otro programa', ', another program has them') : ''), i);
    }
    return wrap;
  }

  // -- the palette and «Cambiar» on a view -------------------------------------------------------------------------------------------
  (window.HubPaletteSources ||= []).push(() => {
    const group = tr('Pantallas', 'Screens'), kw = 'pantallas monitores screens monitors colocar ventanas place';
    return [{id: 'screens:open', mode: 'both', group, title: tr('Pantallas', 'Screens'), detail: tr('Qué se ve en cada monitor', 'What each monitor shows'), keywords: kw, run: () => { location.hash = 'hub/screens'; }},
      {id: 'screens:place', mode: 'actions', group, title: tr('Colocar las pantallas', 'Place the screens'), detail: '', keywords: kw, run: () => ask('/place', {force: true}, tr('Colocado', 'Placed'))},
      {id: 'screens:undo', mode: 'actions', group, title: tr('Deshacer la colocación', 'Undo the placing'), detail: '', keywords: kw + ' undo', run: () => ask('/undo', {}, tr('Todo como estaba', 'Everything as it was'))},
      {id: 'screens:dark', mode: 'actions', group, title: tr('Apagar o encender las vistas', 'Turn the views off or on'), detail: '', keywords: kw + ' negro dark apagar', run: () => ask('/dark', {})}];
  });
  async function asked() {
    const res = await api('/api/screens/edit').catch(() => null);
    if (!res?.monitor) return;
    chosen = wish = res.monitor;
    if (view) mode = view.mode;
    if (location.hash !== '#hub/screens') location.hash = 'hub/screens'; else draw(true);
  }
  addEventListener('focus', asked);

  H.register('screens', {
    placement: 'tab', label: {es: 'Pantallas', en: 'Screens'}, order: 62,
    mount(container) { box = container; asked(); bus.addEventListener('lang', () => draw(true)); new ResizeObserver(() => { if (container.clientWidth) draw(); }).observe(container); },
    load: async () => { if (wish) { chosen = wish; wish = ''; } await refresh(); }, tick: refresh,
    copilot: {context: () => ({active_objects: view ? view.monitors.filter(m => m.id === chosen).map(m => ({kind: 'monitor', object_id: m.id, title: called(m)})) : [], view: {section: 'screens', mode}}), refresh},
  });
})();
