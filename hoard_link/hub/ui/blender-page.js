// The page of Blender: where the Mesa is put, what is open and what has come back.
(() => {
  const es = (localStorage.getItem('hub.lang') || navigator.language).startsWith('es');
  const tr = (spanish, english) => (es ? spanish : english);
  const $ = (s) => document.querySelector(s);
  document.documentElement.lang = es ? 'es' : 'en';
  if (localStorage.getItem('hub.theme') === 'light') document.documentElement.dataset.theme = 'light';

  const el = (tag, props = {}, ...inside) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) if (v !== undefined && v !== null && v !== false) k in node && k !== 'list' ? (node[k] = v) : node.setAttribute(k, v === true ? '' : v);
    node.append(...inside.filter((x) => x !== null && x !== undefined && x !== false));
    return node;
  };
  const button = (text, run, kind = '') => el('button', { type: 'button', className: `h-btn ${kind}`.trim(), textContent: text, onclick: run });
  const short = (name) => String(name || '').replace(/'s Hoard$| Hoard$/, '');
  const file = (path) => (path ? path.split(/[\\/]/).pop() : tr('Sin guardar', 'Not saved'));
  const when = (ts) => new Intl.DateTimeFormat(es ? 'es' : 'en', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(ts * 1000));
  const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  $('#t-now').textContent = tr('Abierto ahora', 'Open now');
  $('#t-versions').textContent = tr('Versiones de este ordenador', 'Versions on this computer');
  $('#t-back').textContent = tr('Lo que ha vuelto a sus apps', 'What went back to its apps');

  let busy = false;
  let shown = '';
  const say = (text, bad = false) => { $('#said').textContent = text; $('#said').className = bad ? 'bad' : ''; };

  async function ask(path, body) {
    const options = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {};
    const answer = await fetch(path, options);
    const data = await answer.json().catch(() => ({}));
    if (!answer.ok || data.ok === false) throw new Error((data.results || []).filter((r) => !r.ok).map((r) => `Blender ${r.version}: ${r.error}`).join('. ') || data.error || `HTTP ${answer.status}`);
    return data;
  }

  async function act(text, path, body, done) {
    if (busy) return;
    busy = true;
    say(text);
    for (const b of document.querySelectorAll('button')) b.disabled = true;
    try {
      const data = await ask(path, body);
      say(done ? done(data) : '');
    } catch (error) {
      say(error.message, true);
    } finally {
      busy = false;
      shown = '';
      for (const b of document.querySelectorAll('button')) b.disabled = false;
      load();
    }
  }

  const install = (versions) => act(tr('Instalando. Tarda unos segundos por versión', 'Installing. A few seconds per version'), '/api/blender/install', versions ? { versions } : {}, (data) => {
    const open = data.results.filter((r) => r.ok && r.open && !data.blenders.find((b) => b.version === r.version)?.windows).map((r) => r.version);
    return open.length ? tr(`Puesta. Cierra y abre Blender ${open.join(' y ')} para verla`, `Done. Close and open Blender ${open.join(' and ')} to see it`)
      : tr('Puesta. Está en el lateral de la vista 3D, tecla N, pestaña Mesa', 'Done. It is in the sidebar of the 3D view, N key, Mesa tab');
  });

  const STATES = {
    ready: [tr('Puesta', 'In place'), 'h-ins-ok'], missing: [tr('Sin poner', 'Not there'), ''], outdated: [tr('Hay otra más nueva', 'There is a newer one'), 'h-ins-on'],
    too_old: [tr('Hace falta la 3.6 o posterior', '3.6 or later is needed'), ''], installing: [tr('Instalando', 'Installing'), 'h-ins-on'], removing: [tr('Quitando', 'Removing'), 'h-ins-on'],
  };

  function versions(rows) {
    if (!rows.length) return el('div', { className: 'h-vacio' }, el('b', { textContent: tr('No hay ningún Blender instalado', 'No Blender is installed') }));
    const body = el('tbody');
    for (const row of rows) {
      const [text, kind] = STATES[row.state] || [row.state, ''];
      const does = el('td', { className: 'act' });
      if (row.state === 'missing') does.append(button(tr('Poner', 'Put'), () => install([row.version])));
      if (row.state === 'outdated') does.append(button(tr('Actualizar', 'Update'), () => install([row.version])));
      if (row.addon) {
        does.append(' ', button(tr('Quitar', 'Remove'), () => act(tr('Quitando', 'Removing'), '/api/blender/uninstall', { versions: [row.version] }, () => tr('Quitada', 'Removed')), 'h-btn-0'));
      }
      body.append(el('tr', {}, el('td', { textContent: row.version }), el('td', {}, el('span', { className: `h-ins ${kind}`, textContent: text })),
        el('td', { className: 'path', textContent: row.path }), does));
    }
    return el('table', { className: 'h-tabla' }, el('thead', {}, el('tr', {}, el('th', { textContent: 'Blender' }), el('th', { textContent: 'Mesa' }), el('th', { className: 'path', textContent: tr('Dónde', 'Where') }), el('th'))), body);
  }

  const does = (w, what, more) => act('', '/api/blender/do', { do: what, session: w.session, ...more });

  function pieces(w) {
    return w.pieces.map((p) => el('div', { className: 'line' }, el('span', { className: 'grow', textContent: p.title, 'data-hoard-thing': p.uri, tabIndex: 0 }),
      p.edited && el('span', { className: 'h-ins h-ins-on', textContent: tr('Tocada en Blender', 'Edited in Blender') }),
      p.edited && button(tr('Devolver', 'Return'), () => does(w, 'back', { uri: p.uri }), 'h-btn-s')));
  }

  const WORDS = { mesh: tr('forma', 'shape'), place: tr('sitio', 'place'), modifiers: tr('modificadores', 'modifiers'), materials: 'material' };
  const change = (c) => (c.kind === 'new' ? tr(`Nuevo: ${c.name}`, `New: ${c.name}`) : c.kind === 'removed' ? tr(`Quita ${c.name}`, `Removes ${c.name}`) : `${c.of}: ${c.fields.map((f) => WORDS[f]).join(', ')}`);

  function branches(w) {
    return w.branches.map((b) => {
      const waiting = b.changes.filter((c) => c.status === 'pending');
      const box = el('div', {}, el('div', { className: 'line' }, el('span', { className: 'grow', textContent: b.request }),
        b.state === 'working' ? el('span', { className: 'h-ins h-ins-on', textContent: tr('Trabajando', 'Working') })
          : b.state === 'ready' && button(tr('Conservar todo', 'Keep all'), () => does(w, 'branch_keep', { branch: b.id }), 'h-btn-s'),
        button(b.state === 'working' ? tr('Parar', 'Stop') : tr('Descartar todo', 'Discard all'), () => does(w, 'branch_discard', { branch: b.id }), 'h-btn-0 h-btn-s')));
      if (b.state === 'ready') {
        for (const c of waiting) {
          box.append(el('div', { className: 'line sub' }, el('span', { className: 'grow', textContent: change(c) }),
            button(tr('Conservar', 'Keep'), () => does(w, 'branch_keep', { branch: b.id, changes: [c.n] }), 'h-btn-s'),
            button(tr('Descartar', 'Discard'), () => does(w, 'branch_discard', { branch: b.id, changes: [c.n] }), 'h-btn-0 h-btn-s')));
        }
      }
      return box;
    });
  }

  function windows(rows, any) {
    if (!rows.length) {
      return el('div', { className: 'h-vacio' }, el('b', { textContent: any ? tr('Ningún Blender abierto con la Mesa puesta', 'No Blender with the Mesa is open') : tr('La Mesa aún no está en ningún Blender', 'The Mesa is in no Blender yet') }));
    }
    return el('div', {}, ...rows.map((w) => {
      const data = el('dl');
      const add = (name, nodes) => nodes.length && data.append(el('dt', { textContent: name }), el('dd', {}, ...nodes));
      add(tr('De tus apps', 'From your apps'), pieces(w));
      add('Faustus', branches(w));
      return el('div', { className: 'window' }, el('header', {}, el('b', { textContent: file(w.file) }), el('small', { textContent: `Blender ${w.blender}` }),
        el('small', { textContent: count(w.objects || 0, tr('objeto', 'object'), tr('objetos', 'objects')) }), w.active && el('small', { textContent: tr(`activo: ${w.active}`, `active: ${w.active}`) })), data);
    }));
  }

  const HOW = { revision: tr('Versión nueva en', 'New version in'), proposal: tr('Propuesta en', 'Proposal in'), new: tr('Pieza nueva en', 'New part in'), tray: tr('En la bandeja; no recibe mallas', 'In the tray; takes no meshes:') };

  function returns(rows) {
    return rows.map((r) => {
      const picture = (src, text) => el('figure', {}, src ? el('img', { src, alt: text, loading: 'lazy' }) : el('i'), el('figcaption', { textContent: text }));
      const size = r.after?.size_mm ? r.after.size_mm.map((v) => new Intl.NumberFormat(es ? 'es' : 'en', { maximumFractionDigits: 1 }).format(v)).join(' × ') + ' mm' : '';
      return el('div', { className: 'back' }, picture(r.before_picture, tr('Antes', 'Before')), picture(r.after_picture, tr('Después', 'After')),
        el('div', { 'data-hoard-thing': r.uri, tabIndex: 0 }, el('b', { textContent: r.title }), el('small', { textContent: `${HOW[r.how]} ${short(r.app_name)}` }),
          el('small', { textContent: [size, when(r.ts)].filter(Boolean).join(', ') }), r.changed_there && el('small', { textContent: tr('Allí también había cambiado', 'It had changed there too') })),
        r.result?.open ? el('a', { className: 'h-btn', href: r.result.open, target: '_blank', rel: 'noopener', textContent: tr('Abrir', 'Open') }) : el('span'));
    });
  }

  async function load() {
    if (busy) return;
    try {
      const data = await ask('/api/blender');
      const now = JSON.stringify([data.blenders, data.windows, data.returns]);
      if (now === shown || busy) return;
      shown = now;
      const missing = data.blenders.filter((b) => b.state === 'missing' || b.state === 'outdated');
      $('#all').hidden = missing.length < 2;
      $('#all').textContent = missing.some((b) => b.state === 'missing') ? tr('Poner la Mesa en todas', 'Put the Mesa in all') : tr('Actualizar todas', 'Update all');
      $('#versions').replaceChildren(versions(data.blenders));
      $('#now').replaceChildren(windows(data.windows, data.blenders.some((b) => b.addon)));
      $('#s-back').hidden = !data.returns.length;
      $('#back').replaceChildren(...returns(data.returns));
      if ($('#said').className === 'bad' && $('#said').dataset.away) { say(''); delete $('#said').dataset.away; }
    } catch (error) {
      say(tr('El Hub no responde', 'The Hub does not answer'), true);
      $('#said').dataset.away = '1';
    }
  }
  $('#all').onclick = () => install(null);
  load();
  setInterval(() => { if (!document.hidden) load(); }, 4000);
})();
