/* Hoard Hub: the things of any app that answer a search (facet find, GET /api/find), on top of the Search page. Each row is a thing:
   Space looks at it, Ctrl K does something with it, it can be dragged, and Enter opens it in its app. Under them, how the index is. */
(() => {
  'use strict';
  const es = () => (localStorage.getItem('hub.lang') || navigator.language || 'en').startsWith('es');
  const tr = (spanish, english) => es() ? spanish : english;
  const node = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids.filter(k => k !== null && k !== undefined)); return e; };
  const CSS_TEXT = `.fi{margin:0 0 14px}.fi:empty{display:none}.fi h3{margin:0 0 4px;font-size:var(--hoard-f3,15px);font-weight:600}
.fi .fi-f{display:grid;grid-template-columns:18px minmax(0,1fr) auto;column-gap:8px;align-items:baseline;width:100%;padding:5px 8px;border-radius:var(--hoard-r2,5px);text-align:left;cursor:default;border-bottom:1px solid var(--hoard-linea-suave)}
.fi .fi-f:hover{background:var(--hoard-pasar)}.fi .fi-f[aria-selected=true]{background:var(--hoard-elegido)}.fi .fi-f:focus-visible{outline:2px solid var(--hoard-acento);outline-offset:-2px}
.fi img{width:16px;height:16px;align-self:center}.fi b{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.fi .fi-t{display:flex;gap:10px;min-width:0;align-items:baseline}
.fi .fi-d{color:var(--hoard-tinta-3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1 1 0;min-width:0}.fi small{color:var(--hoard-tinta-3);font-size:var(--hoard-f1,12.5px);white-space:nowrap}
.fi p{grid-column:2/4;margin:0;color:var(--hoard-tinta-2);font-size:var(--hoard-f1,12.5px);line-height:18px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.fi mark{background:none;color:var(--hoard-tinta);font-weight:600}
.fi .fi-e{display:flex;gap:10px;align-items:center;min-height:28px;padding:4px 8px;color:var(--hoard-tinta-3);font-size:var(--hoard-f1,12.5px)}
.fi:has(.fi-f)~* .sr-empty{display:none}
@media (max-width:640px){.fi .fi-f{padding:9px 8px}.fi .fi-d{display:none}}`;
  let styled = false, mine = 0, timer = 0;
  const api = (path, body, signal) => fetch(path, {signal, ...(body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {})}).then(r => r.json());
  const day = value => { const d = new Date(value); return isNaN(d) ? '' : d.toLocaleDateString(es() ? 'es-ES' : 'en-GB', {day: 'numeric', month: 'short', ...(d.getFullYear() === new Date().getFullYear() ? {} : {year: 'numeric'})}); };

  function passage(found) {
    if (!found?.text) return null;
    const out = node('p', '', found.before ? '…' : ''); let at = 0;
    for (const [a, b] of found.marks || []) if (a >= at) { out.append(found.text.slice(at, a), node('mark', '', found.text.slice(a, b))); at = b; }
    out.append(found.text.slice(at) + (found.after ? '…' : ''));
    return out;
  }

  function row(thing) {
    const icon = node('img'); icon.alt = ''; icon.src = `/api/apps/${encodeURIComponent(thing.app)}/icon?size=128`; icon.onerror = () => { icon.style.visibility = 'hidden'; };
    const line = node('div', 'fi-f', icon, node('span', 'fi-t', node('b', '', thing.title), node('span', 'fi-d', [thing.type_label?.[es() ? 'es' : 'en'], thing.summary].filter(Boolean).join(', '))),
      node('small', '', thing.updated ? day(thing.updated) : ''), passage(thing.found));
    line.hoardFound = thing.found;                                       // the look lights these words
    line.tabIndex = 0; line.setAttribute('role', 'option'); line.setAttribute('aria-selected', 'false'); line.title = thing.app_name || thing.app;
    Object.assign(line.dataset, {hoardThing: thing.uri, hoardType: thing.type, hoardTitle: thing.title});
    const choose = () => { for (const other of line.parentNode.children) other.setAttribute('aria-selected', String(other === line)); };
    const open = () => { api('/api/find/picked', {q: box.dataset.q, uri: thing.uri}).catch(() => {}); window.hoardGestures?.openThing?.({uri: thing.uri, title: thing.title}); };
    line.onfocus = choose; line.onclick = () => line.focus(); line.ondblclick = open;
    line.onkeydown = e => {
      const next = e.key === 'ArrowDown' ? line.nextElementSibling : e.key === 'ArrowUp' ? line.previousElementSibling : null;
      if (next?.matches('.fi-f')) { e.preventDefault(); next.focus(); } else if (e.key === 'Enter') { e.preventDefault(); open(); }
    };
    return line;
  }

  let box = null;
  /** What the index still lacks, only when there is something to say or to do. */
  async function state(foot) {
    const s = await api('/api/find/status').catch(() => null); if (!s?.ok || !foot.isConnected) return;
    const model = s.meaning || {}, installing = model.installing;
    const parts = [];
    const waiting = s.unread_stopped || 0, left = s.unread - waiting;
    if (left > 20) parts.push(tr(`Quedan ${left.toLocaleString('es-ES')} cosas por leer`, `${left.toLocaleString('en-GB')} things still to read`));
    if (waiting > 20) parts.push(tr(`Falta leer por dentro ${waiting.toLocaleString('es-ES')} cosas de apps paradas`, `The content of ${waiting.toLocaleString('en-GB')} things of stopped apps is still to read`));
    if (installing?.on) parts.push(tr('Instalando la búsqueda por el sentido', 'Installing the search by meaning'));
    else if (installing?.error) parts.push(tr('No se ha podido instalar: ', 'It could not be installed: ') + installing.error);
    if (!model.installed && !installing?.on) {
      parts.push(tr('Solo busca por palabras', 'It only searches by words'));
      const button = node('button', 'h-btn h-btn-s', tr('Buscar también por el sentido (160 MB)', 'Search by meaning too (160 MB)')); button.type = 'button';
      button.onclick = async () => { button.disabled = true; await api('/api/find/index', {action: 'install'}).catch(() => {}); state(foot); };
      foot.replaceChildren(node('span', '', parts.join('. ')), button);
    } else foot.replaceChildren(...(parts.length ? [node('span', '', parts.join('. '))] : []));
    foot.hidden = !foot.childNodes.length;
    clearTimeout(timer); if (installing?.on) timer = setTimeout(() => state(foot), 2500);
  }

  async function show(place, q, {signal, again = false} = {}) {
    if (!styled) { document.head.append(node('style', '', CSS_TEXT)); styled = true; }
    box = place; box.classList.add('fi'); const turn = ++mine; q = q.trim();
    if (q.length < 2) { box.replaceChildren(); return; }
    const answer = await api('/api/find', {q, limit: 8}, signal).catch(() => null);
    if (turn !== mine || !answer) return;
    box.dataset.q = q;
    const rows = node('div', '', ...(answer.things || []).map(row)); rows.setAttribute('role', 'listbox'); rows.setAttribute('aria-label', tr('Cosas', 'Things'));
    const foot = node('div', 'fi-e'); foot.hidden = true;
    box.replaceChildren(...(answer.things?.length ? [node('h3', '', tr('Cosas', 'Things')), rows] : []), foot);
    state(foot);
    if (answer.meaning === 'loading' && !again) setTimeout(() => { if (turn === mine && !signal?.aborted) show(place, q, {signal, again: true}); }, 1000);
  }
  window.HubFind = {show};
})();
