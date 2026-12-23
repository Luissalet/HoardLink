/* Hoard Hub: the things of the apps that answer a search (facet find, GET /api/find), on the Search page. They come from the
   Hub's own index, so those of a stopped app are found too. */
(() => {
  'use strict';
  let turn = 0;
  async function show(place, q, {signal, again = false} = {}) {
    const mine = ++turn, {api, appIcon, appName, button, el, node, openThing, text, tr, when} = await import('/ui/page_parts.js');
    q = q.trim();
    if (mine !== turn) return;
    if (q.length < 2) { place.replaceChildren(); return; }
    let answer;
    try { const response = await fetch('/api/find', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({q, limit: 8}), signal}); answer = await response.json(); } catch (_) { return; }
    if (mine !== turn) return;
    const passage = found => {
      if (!found?.text) return null;
      const box = el('small', '', found.before ? '…' : ''); let at = 0;
      for (const [from, to] of found.marks || []) if (from >= at) { box.append(found.text.slice(at, from), el('mark', '', found.text.slice(from, to))); at = to; }
      box.append(found.text.slice(at, at + 240) + (found.after ? '…' : ''));
      return box;
    };
    const rows = (answer.things || []).map(thing => {
      const open = el('a', '', thing.title); open.href = '#';
      open.onclick = event => { event.preventDefault(); api('/api/find/picked', {q, uri: thing.uri}).catch(() => {}); openThing(thing.uri, thing.title); };
      return node('li', '', node('div', 'pg-head', appIcon(thing.app), node('div', 'pg-title', open, el('small', '', [text(thing.type_label), appName(thing.app_name), thing.summary, when(thing.updated)].filter(Boolean).join(' · ')), passage(thing.found))));
    });
    place.replaceChildren(...rows.length ? [el('h2', '', tr('Cosas de tus aplicaciones', 'Things of your applications')), node('ul', 'pg-lines', rows)] : []);
    status(place, {api, button, el, node, tr});
    if (answer.meaning === 'loading' && !again) setTimeout(() => { if (mine === turn && !signal?.aborted) show(place, q, {signal, again: true}); }, 1000);
  }
  /** Searching by meaning takes a small model that the person installs when they want it. */
  async function status(place, {api, button, el, node, tr}) {
    const known = await api('/api/find/status').catch(() => null), model = known?.meaning;
    if (!known?.ok || !model || model.installed || !place.childNodes.length) return;
    place.querySelector('.pg-find-more')?.remove();
    const foot = node('div', 'pg-actions pg-find-more');
    if (model.installing?.on) { foot.append(el('span', 'hint', tr('Instalando la búsqueda por el sentido…', 'Installing the search by meaning…'))); setTimeout(() => status(place, {api, button, el, node, tr}), 3000); }
    else foot.append(button(tr('Buscar también por el sentido (160 MB)', 'Search by meaning too (160 MB)'), async () => { await api('/api/find/index', {action: 'install'}); status(place, {api, button, el, node, tr}); }, 'ghost small'), model.installing?.error ? el('span', 'err', String(model.installing.error)) : '');
    place.append(foot);
  }
  window.HubFind = {show};
})();
