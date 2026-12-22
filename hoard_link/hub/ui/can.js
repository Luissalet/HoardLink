/* What can I do: a sentence and it starts, what is new and can be tried where it is told, and everything there is. The Hub
   works it out from what the apps declare (/api/can, docs/commons/can.md); this page only asks and shows. */
(() => {
  'use strict';
  const H = window.HubFacets; if (!H) return;
  let T = null, G = null, box = null, found = null, news = null, all = null, field = null, goal = '', seq = 0, timer = 0, whole = false;
  const jobs = new Map();                                             // what is being tried, by the row it was started from
  const ready = Promise.all([import('/ui/desk_text.js'), import('/api/family/gestures.js').catch(() => null)]).then(([t, g]) => { T = t; G = g ? {...window.hoardGestures, ...g} : window.hoardGestures; });
  const h = html => T.el(html), esc = s => T.esc(s), L = o => T.L(o), tr = (a, b) => T.tr(a, b), short = n => T.appName(n);
  const apps = p => [...new Set((p.apps || []).map(a => short(a.name)))].join(', ');
  const mark = app => { const i = h(`<img class="cn-app" src="/api/apps/${encodeURIComponent(app)}/icon?size=128" alt="">`); if (app === 'hub') i.src = '/ui/hub-icon.svg'; i.onerror = () => i.replaceWith(h(`<span>${T.icon('bolt')}</span>`)); return i; };
  const cell = html => h(`<table><tbody>${html}</tbody></table>`).querySelector('tr');

  // -- one thing to do: with what, and the button -------------------------------------------------------------------
  function chooser(p, set) {
    const list = p.targets || [p.with, ...(p.others || [])].filter(Boolean);
    if (!list.length) return null;
    if (list.length === 1) return h(`<span class="cn-con corta">${esc(list[0].title)}</span>`);
    const s = h(`<select class="h-sel cn-con" aria-label="${tr('Con cuál', 'With which')}">${list.map((t, i) => `<option value="${i}">${esc(t.title)}</option>`).join('')}</select>`);
    s.onchange = () => set(list[+s.value]); return s;
  }
  const verb = (p, trying) => ({ask: tr('Preguntar a Faustus', 'Ask Faustus'), open: tr('Abrir', 'Open'), mode: tr('Entrar', 'Go in')})[p.act] || (trying && p.trial ? tr('Probar', 'Try it') : tr('Hacer', 'Do it'));
  /** A row that does something: sentence, thing, time, button; below it, how it goes and what comes out. */
  function row(p, {says = null, trying = false, note = '', key = '', first = false} = {}) {
    let now = p.with, into = p.into;
    const who = [apps(p), p.act === 'convert' ? T.takes(p.time) : ''].filter(Boolean).join(', ');
    const n = h(`<div class="cn-f"><span class="cn-mm">${T.icon(p.with?.type || (p.act === 'ask' ? 'ask' : p.gives || 'bolt'))}</span><div class="cn-qq"><b data-look="content">${esc(L(says || p.does))}</b><div class="cn-dos"><span class="cn-t3">${esc(note || who)}</span></div></div><span class="cn-bb"></span><div class="cn-sale" hidden></div></div>`);
    const mm = T.$('.cn-mm', n), out = T.$('.cn-sale', n);
    const face = () => {
      if (!now?.uri) return;
      Object.assign(mm.dataset, {hoardThing: now.uri, hoardType: now.type, hoardTitle: now.title}); mm.tabIndex = 0; mm.title = tr('Vistazo', 'Quick look');
      const v = document.createElement('hoard-preview'); v.setAttribute('uri', now.uri); v.setAttribute('small', ''); v.setAttribute('fill', ''); mm.replaceChildren(v);
    };
    face();
    const pick = chooser(p, x => { if (p.targets) into = x; else { now = x; face(); } }); if (pick) T.$('.cn-dos', n).prepend(pick);
    const go = h(`<button type="button" class="h-btn ${first ? 'h-btn-1' : ''}">${esc(verb(p, trying))}</button>`);
    go.onclick = () => run(p, {now, into, out, go, trying: trying && p.trial, key});
    mm.onclick = () => now?.uri && G?.preview?.(now.uri, {from: mm});
    T.$('.cn-bb', n).append(go); n._go = go;
    if (key && jobs.has(key)) setTimeout(() => follow(jobs.get(key), out, go, key));
    return n;
  }
  async function run(p, c) {
    if (String(c.key).startsWith('q:') && !c.args) T.api('/api/can/chose', {q: field.value.trim(), key: p.key});      // the next time it is said, this goes first
    const {now, into, out, go, trying, key} = c, given = c.args || p.args || {}, missing = (p.asks || []).filter(a => a.required && !given[a.arg]);
    if (p.act === 'open') {
      const spot = p.places?.[now?.uri] || p.path || p.uri || now?.uri || '';      // the one of his that is chosen now
      if (spot.startsWith('#')) { location.hash = spot; return; }
      go.disabled = true; const r = await T.api('/api/can/start', {id: 'open', app: p.app, mode: G?.openMode?.(), ...(spot.startsWith('hoard:') ? {uri: spot} : {path: spot})}); go.disabled = false;
      if (!r.ok) fail(out, L(r.error)); else G?.arrive?.(r);
      return;
    }
    if (missing.length) { form(out, p.asks, more => run(p, {...c, args: {...given, ...more}})); return; }
    if (p.act !== 'convert') { await G?.begin?.({...p, with: now, into}, {args: given}); return; }
    go.disabled = true;
    const job = await T.api('/api/can/start', {id: p.id, ...(now?.uri ? {uri: now.uri} : p.loose || {}), ...(into ? {into: into.uri} : {}), args: given, lang: T.lang(), ...(trying ? {trial: true} : {})});
    if (!job.ok || !job.id) { go.disabled = false; if (job.asks) form(out, job.asks, more => run(p, {...c, args: {...given, ...more}})); else fail(out, L(job.error)); return; }
    if (key) jobs.set(key, job.id); follow(job.id, out, go, key);
  }
  function form(out, asks, submit) {
    const f = h(`<form class="cn-pide">${asks.map(a => `<label class="h-dato"><span>${esc(L(a.label))}</span>${a.options ? `<select class="h-sel" name="${esc(a.arg)}">${a.options.map(o => `<option>${esc(o)}</option>`).join('')}</select>` : `<input class="h-campo" name="${esc(a.arg)}" ${a.required ? 'required' : ''}>`}</label>`).join('')}<button class="h-btn h-btn-1">${tr('Continuar', 'Continue')}</button></form>`);
    f.onsubmit = e => { e.preventDefault(); const v = Object.fromEntries([...new FormData(f)].filter(([, x]) => x !== '')); out.hidden = true; out.replaceChildren(); submit(v); };
    out.hidden = false; out.replaceChildren(f); T.$('.h-campo,.h-sel', f)?.focus();
  }
  const fail = (out, text) => { out.hidden = false; out.replaceChildren(h(`<p class="h-error">${esc(text || tr('No se ha podido', 'It could not be done'))}</p>`)); };

  /** How a conversion goes, and what came out, where it was started. */
  async function follow(id, out, go, key) {
    go.disabled = true; out.hidden = false; let wait = 500;
    const bar = h('<div class="cn-va"><span class="h-prog" style="--v:.06"></span><span class="cn-t3"></span></div>'); out.replaceChildren(bar);
    for (;;) {
      const job = await T.api('/api/materials/convert?id=' + encodeURIComponent(id)); if (!out.isConnected) return;
      if (job.http === 404) { jobs.delete(key); go.disabled = false; out.hidden = true; return; }
      if (job.state === 'running' || job.state === 'waiting' || job.http === 0) {
        const step = (job.steps || []).find(s => s.state === 'running');
        T.$('.h-prog', bar).style.setProperty('--v', Math.max(.06, Math.min(.96, ((job.done || 0) + .4) / Math.max(1, job.total || 1)))); T.$('.cn-t3', bar).textContent = step && (job.total || 1) > 1 ? L(step.does) : tr('En marcha', 'Running');
        await new Promise(ok => setTimeout(ok, wait)); wait = Math.min(4000, wait * 1.2); continue;
      }
      if (job.state === 'needs_input') { form(out, job.asks || [], async v => { await T.api('/api/materials/convert/resume', {id, args: v}); follow(id, out, go, key); }); return; }
      if (job.state === 'needs_confirm') {                             // it was sent and the answer was lost: not twice on a guess
        const again = h(`<button type="button" class="h-btn h-btn-s">${tr('Repetir', 'Repeat')}</button>`), p = h(`<p class="h-error cn-mal"><span class="crece">${tr('Se perdió la respuesta y no se sabe si llegó a hacerse', 'The answer was lost: it may or may not have been done')}</span></p>`);
        again.onclick = async () => { await T.api('/api/materials/convert/resume', {id, confirm: true}); follow(id, out, go, key); };
        p.append(again); go.disabled = false; out.replaceChildren(p); return;
      }
      if (job.state !== 'done') { jobs.delete(key); go.disabled = false; fail(out, L(job.error)); return; }
      result(job, out, go, key); return;
    }
  }
  function look(r) {
    const n = h('<div class="cn-ve"></div>'), kind = String(r.type || '').split('/')[0], src = esc(r.open || ''), view = data => { const v = document.createElement('hoard-preview'); if (data) v.data = data; else v.setAttribute('uri', r.uri); return v; };
    n.append(r.uri ? view() : kind === 'image' ? h(`<img src="${src}" alt="${esc(r.title || '')}">`) : kind === 'audio' ? h(`<audio controls src="${src}"></audio>`) : kind === 'video' ? h(`<video controls src="${src}"></video>`)
      : r.text ? view({type: r.type, title: r.title, blocks: [{as: 'text', text: r.text, format: 'markdown'}]}) : /pdf|html/.test(r.type || '') ? h(`<iframe sandbox src="${src}" title="${esc(r.title || '')}"></iframe>`) : h(`<p class="cn-t3">${esc(r.name || r.title || '')}</p>`));
    return n;
  }
  function result(job, out, go, key) {
    const r = job.result || {}, foot = (...extra) => { const p = h(`<div class="cn-pie"><b class="corta crece">${esc(r.title || job.title || '')}</b></div>`); if (r.uri || r.open) p.append(button(tr('Abrir', 'Open'), 'h-btn-0', () => r.uri ? G?.openThing?.(r.uri) : window.open(r.open, '_blank', 'noopener'))); p.append(...extra); return p; };
    const button = (text, cls, does) => { const b = h(`<button type="button" class="h-btn ${cls}">${esc(text)}</button>`); b.onclick = does; return b; };
    out.hidden = false;
    if (!job.trial) { jobs.delete(key); go.disabled = false; out.replaceChildren(look(r), foot()); return; }
    const settle = async keep => {
      const lock = on => T.$$('.cn-pie .h-btn', out).forEach(x => { x.disabled = on; }); lock(true);
      const a = await T.api('/api/can/settle', {id: job.id, keep});
      if (a.http === 409 || a.http === 0) { lock(false); T.notice(a.error, null, {bad: true}); return; }
      jobs.delete(key); go.disabled = false;
      if (a.state === 'left') { fail(out, tr('Sigue ahí: ', 'Still there: ') + (a.left || []).map(x => x.title).join(', ')); out.append(foot()); return; }
      if (!a.ok) { fail(out, L(a.error)); return; }
      T.notice(keep ? tr('Conservado', 'Kept') : tr('Descartado', 'Discarded'));
      if (!key) { loadNews(); return; }                               // it was waiting from another day: it no longer does
      if (keep) out.replaceChildren(foot()); else { out.hidden = true; out.replaceChildren(); }
    };
    out.replaceChildren(look(r), foot(button(tr('Descartar', 'Discard'), '', () => settle(false)), button(tr('Conservar', 'Keep'), 'h-btn-1', () => settle(true))));
  }

  // -- the three parts ---------------------------------------------------------------------------------------------------
  async function search() {
    const text = field.value.trim(), mine = ++seq;
    try { history.replaceState(null, '', '#hub/can'); } catch (_) { /* a frame without history */ }
    if (!text) { found.hidden = true; found.replaceChildren(); news.hidden = all.hidden = false; return; }
    const q = encodeURIComponent(text), [d, fresh, list] = await Promise.all([T.api('/api/can', {q: text, limit: 6}), T.api(`/api/can/news?limit=4&q=${q}`), T.api('/api/can/all?q=' + q)]);
    if (mine !== seq) return;
    news.hidden = all.hidden = true; found.hidden = false;
    if (!d.ok) {
      const again = h(`<button type="button" class="h-btn h-btn-s">${tr('Reintentar', 'Try again')}</button>`), p = h(`<p class="h-error cn-mal"><span class="crece">${esc(L(d.error) || tr('El Hub no contesta', 'The Hub does not answer'))}</span></p>`);
      again.onclick = search; p.append(again); found.replaceChildren(p); return;
    }
    const plans = d.plans || [], told = new Set(plans.map(p => p.key)), more = (fresh.news || []).filter(x => x.told && x.example && !told.has(x.example.key)), rest = (list.rows || []).filter(r => !told.has(r.id)).slice(0, 12);
    const said = more.filter(x => x.match >= .9), news_ = more.filter(x => !said.includes(x)), told_ = x => row(x.example, {says: x.says, trying: true, key: x.id});
    found.replaceChildren(...said.map(told_), ...(plans.length ? plans.map((p, i) => row(p, {first: !i && p.sure, key: 'q:' + p.id})) : [row({act: 'ask', key: 'faustus', id: 'faustus', text, does: {es: text, en: text}, apps: [{id: 'faustus', name: 'Faustus'}]}, {first: true})]));      // no app says it does that: he can still be asked
    if (news_.length) found.append(h(`<h2>${tr('Nuevo', 'New')}</h2>`), ...news_.map(told_));
    if (rest.length) found.append(h(`<h2>${tr('También', 'Also')}</h2>`), table(rest));
  }
  async function loadNews() {
    const [d, open] = await Promise.all([T.api('/api/can/news?' + (whole ? 'all=1' : 'stay=1')), T.api('/api/can/trials')]);
    const items = d.news || [], waiting = (open.trials || []).filter(t => t.state === 'done'), parts = [];
    if (waiting.length) {
      parts.push(h(`<h2>${tr('Por decidir', 'To decide')}</h2>`));
      for (const t of waiting) { const n = h('<div class="cn-f cn-solo"><div class="cn-sale"></div></div>'); result({id: t.id, title: t.title, result: t.result, trial: true}, T.$('.cn-sale', n), {}, ''); parts.push(n); }
    }
    const head = h(`<h2>${tr('Nuevo', 'New')}<small>${!items.length ? '' : whole ? T.num(d.total) : tr(`${items.length} de ${d.total}`, `${items.length} of ${d.total}`)}</small><span class="crece"></span></h2>`);
    if (d.total > items.length || whole) { const b = h(`<button type="button" class="h-btn h-btn-0 h-btn-s">${whole ? tr('Ver menos', 'See less') : tr('Ver todo lo nuevo', 'See everything new')}</button>`); b.onclick = () => { whole = !whole; loadNews(); }; head.append(b); }
    parts.push(head);
    if (!items.length) parts.push(h(`<p class="cn-t3 cn-nada">${d.total ? tr('Ya lo has visto todo', 'You have seen it all') : tr('Nada nuevo estos días', 'Nothing new these days')}</p>`));
    for (const x of items) {
      const n = row(x.example || {act: 'none', does: x.says}, {says: x.says, trying: true, key: x.id, note: x.example?.act === 'convert' ? '' : short(x.app_name)}); if (!x.example) n._go.remove();
      if (x.image) T.$('.cn-mm', n).replaceChildren(h(`<img src="${esc(x.image)}" alt="">`)); else if (!x.example?.with) T.$('.cn-mm', n).replaceChildren(mark(x.app)); parts.push(n);
    }
    news.replaceChildren(...parts); clearTimeout(timer);                // looked at: next time it makes way for the rest
    if (!whole && items.length) timer = setTimeout(() => { if (!document.hidden && news.offsetParent) { T.api('/api/can/news/seen', {ids: items.map(x => x.id)}); dispatchEvent(new Event('hub:news-seen')); } }, 2500);
  }
  function table(rows) {
    const t = h(`<table class="h-tabla cn-tabla"><thead><tr><th>${tr('Qué hace', 'What it does')}</th><th class="no-m">${tr('Con', 'With')}</th><th>App</th><th class="h-num no-m">${tr('Veces', 'Times')}</th></tr></thead><tbody></tbody></table>`), body = T.$('tbody', t);
    for (const r of rows) {
      const line = cell(`<tr tabindex="0" aria-expanded="false"><td>${esc(L(r.does))}</td><td class="no-m"><span class="corta" title="${esc(r.takes.map(L).join(', '))}">${esc(r.takes.map(L).join(', '))}</span></td><td>${esc(short(r.app_name))}</td><td class="h-num no-m">${r.used || ''}</td></tr>`);
      const open = async () => {
        if (line.nextSibling?.classList?.contains('cn-abre')) { line.nextSibling.remove(); line.setAttribute('aria-expanded', 'false'); return; }
        line.setAttribute('aria-expanded', 'true'); const d = await T.api('/api/can/one?id=' + encodeURIComponent(r.id)), under = cell('<tr class="cn-abre"><td colspan="4"></td></tr>');
        under.firstElementChild.append(d.ok ? row(d.plan, {trying: true, key: 'a:' + r.id}) : h(`<p class="h-error">${esc(L(d.error))}</p>`)); line.after(under);
      };
      line.onclick = open;
      line.onkeydown = e => { const step = {ArrowDown: 1, ArrowUp: -1}[e.key]; if (e.key === 'Enter') { e.preventDefault(); open(); } else if (step) { const l = T.$$('tr[tabindex]', body), to = l[l.indexOf(line) + step]; if (to) { e.preventDefault(); to.focus(); } } };
      body.append(line);
    }
    return t;
  }
  async function loadAll() {
    const d = await T.api('/api/can/all?goal=' + encodeURIComponent(goal)); if (!d.ok) { all.replaceChildren(h(`<p class="h-error">${esc(L(d.error))}</p>`)); return; }
    const goals = [{id: '', name: {es: 'Todo', en: 'Everything'}, count: d.goals.reduce((s, g) => s + g.count, 0)}, ...d.goals], cols = h('<div class="cn-cols"></div>');
    const nav = h(`<nav class="cn-fines" aria-label="${tr('Para qué', 'What for')}">${goals.map(g => `<button type="button" class="h-fila" data-g="${esc(g.id)}" aria-pressed="${g.id === goal}"><span class="h-crece">${esc(L(g.name))}</span><small>${g.count}</small></button>`).join('')}</nav>`);
    nav.onclick = e => { const b = e.target.closest('[data-g]'); if (b) { goal = b.dataset.g; loadAll().then(() => T.$(`[data-g="${goal}"]`, all)?.focus({preventScroll: true})); } };
    cols.append(nav, table(d.rows)); all.replaceChildren(h(`<h2>${tr('Todo', 'Everything')}</h2>`), cols);
  }
  H.register('can', {
    placement: 'tab', label: {es: 'Qué puedo hacer', en: 'What I can do'}, order: 6,
    async mount(container) {
      box = container; box.classList.add('cn'); await ready;
      if (!document.querySelector('link[href="/ui/can.css"]')) document.head.append(h('<link rel="stylesheet" href="/ui/can.css">'));
      field = h(`<input class="h-campo cn-q" type="search" autocomplete="off" spellcheck="false" placeholder="${tr('Quiero imprimir el mapa de mi novela', 'I want to print the map of my novel')}" aria-label="${tr('Qué quieres hacer', 'What do you want to do')}">`);
      found = h('<section class="cn-res" hidden aria-live="polite"></section>'); news = h('<section class="cn-new"></section>'); all = h('<section class="cn-all"></section>'); let wait = 0;
      field.oninput = () => { clearTimeout(wait); wait = setTimeout(search, 160); };
      field.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(wait); search().then(() => T.$('.cn-f .cn-bb .h-btn', found)?.focus()); } else if (e.key === 'Escape' && field.value) { field.value = ''; search(); } };
      box.replaceChildren(field, found, news, all); await this.load();
    },
    async load() {
      await ready; if (!field) return;
      const q = /^#hub\/can\?(.*)$/.exec(location.hash), asked = q ? new URLSearchParams(q[1]).get('q') || '' : ''; if (asked) field.value = asked;
      await Promise.all([loadNews(), loadAll()]); if (field.value) search();
    },
  });
})();
