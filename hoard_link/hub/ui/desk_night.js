// What the night left and what agents propose: keep or discard, whole or change by change. Plus one idea a day.
import {$, $$, api, appName, el, esc, hour, icon, L, mark, menu, notice, phone, reduced, tr, when} from '/ui/desk_text.js';
import {D, loadNight, loadThings, loadQueue, mode, say, takeIdea, tonight, V} from '/ui/desk_data.js';

let G = null, host = null, more = false;
export const setPainter = g => { G = g; };
export const mount = h => { host = h; };

// Night pieces and proposals from any app, as one list. A piece that carries a proposal is shown once.
const sent = new Set(); // decided without a connection: kept by the page's worker and sent on its return
export function waiting() {
  const m = mode()?.home, ok = type => !m?.types?.length || !type || m.types.includes(type) || type === 'app';
  const pieces = (D.night?.pieces || []).filter(p => p.state === 'ready'), linked = new Set(pieces.map(p => p.proposal && p.proposal.app + '/' + p.proposal.id).filter(Boolean));
  const kind = {document: 'document', reply: 'text', deck: 'deck', csv: 'table', html: 'design', python: 'code', javascript: 'code'};
  const typeOf = p => D.by.get(p.thing?.uri)?.type || kind[p.kind];
  return [
    ...pieces.filter(p => !sent.has('n:' + p.id) && ok(typeOf(p))).map(p => ({id: 'n:' + p.id, night: p, at: p.finished, title: p.title, app: p.proposal?.app || p.thing?.app || 'faustus', uri: p.thing?.uri, type: typeOf(p) || 'document', n: (p.changes || []).length, text: p.summary || L(p.changes_text), one: one(p.changes)})),
    ...D.proposals.filter(p => p.counts?.pending && p.status !== 'open' && !linked.has(p.app + '/' + p.id) && !sent.has('p:' + p.app + '/' + p.id) && ok(D.by.get(p.uri)?.type)).map(p => ({id: 'p:' + p.app + '/' + p.id, prop: p, at: p.ready_at || p.updated_at, title: p.title, app: p.app, uri: p.uri, type: D.by.get(p.uri)?.type || 'document', n: p.counts.pending, text: p.summary || p.request})),
  ];
}
const one = c => { const x = (c || []).find(y => typeof y.before === 'string' && typeof y.after === 'string' && y.after && y.before); return x && x.before.length + x.after.length < 220 ? x : null; };
// -- what changes, in few words ---------------------------------------------------
const known = new Map(); // proposal → its waiting changes
const said = v => v == null ? '' : typeof v === 'string' ? v : typeof v === 'object' ? v.title || v.name || v.text || '' : String(v);
/** Only the words that differ, with a little of what is around them. */
export function cut(before, after, room = 60) {
  const a = before.split(/(\s+)/), b = after.split(/(\s+)/); let i = 0, j = 0;
  while (i < Math.min(a.length, b.length) && a[i] === b[i]) i++;
  while (j < Math.min(a.length, b.length) - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  const lead = a.slice(Math.max(0, i - 6), i).join(''), tail = a.slice(a.length - j, a.length - j + 6).join(''), clip = x => x.length > room * 2 ? x.slice(0, room * 2).trimEnd() + '…' : x;
  return {lead: (i > 6 ? '…' : '') + lead, del: clip(a.slice(i, a.length - j).join('')), ins: clip(b.slice(i, b.length - j).join('')), tail: tail + (j > 6 ? '…' : '')};
}
const dif = c => { const d = c.before && c.after ? cut(c.before, c.after) : {lead: '', del: c.before, ins: c.after, tail: ''}; return `${esc(d.lead)}${d.del ? `<s>${esc(d.del)}</s>` : ''}${d.ins ? `<ins>${esc(d.ins)}</ins>` : ''}${esc(d.tail)}`; };
function changes(x, then) {
  const list = c => (c || []).filter(y => !y.status || y.status === 'pending').map(y => ({where: y.label || y.path || '', before: said(y.before), after: said(y.after)})).filter(y => y.before || y.after);
  if (x.night && !x.night.proposal) return list(x.night.changes);
  const p = x.prop || x.night.proposal, k = p.app + '/' + p.id + '|' + (x.prop?.updated_at || '') + x.n;
  if (known.has(k)) return known.get(k); if (!then) return [];
  api(`/api/proposals/${p.app}/${encodeURIComponent(p.id)}`).then(r => { if (r.ok) { known.set(k, list((r.proposal || r).changes)); then(known.get(k)); } }); return [];
}
const blocks = m => m && (!m.home?.blocks?.length || m.home.blocks.includes('night'));
const isIdea = m => !m || !m.home?.blocks?.length || m.home.blocks.includes('suggestion');

export function draw() {
  if (!host) return;
  const m = mode(), list = (!m || blocks(m)) && !D.day ? waiting() : [], idea = !D.day && isIdea(m) && D.night?.suggestion?.state === 'open' ? D.night.suggestion : null;
  const cap = phone.matches ? 99 : innerWidth >= 1700 ? 8 : 5, vis = more ? list : list.slice(0, cap), rest = list.length - vis.length;
  const done = (D.night?.pieces || []).filter(p => ['kept', 'discarded', 'continued'].includes(p.state)), asked = (D.night?.not_delivered || []).filter(x => x.asked), quiet = D.night?.questions || [];
  const key = JSON.stringify([list.map(x => [x.id, x.n, x.text]), idea?.id, done.length, more, phone.matches, asked.length, quiet.length, document.documentElement.lang, innerWidth >= 1700]);
  if (host._key === key) return; host._key = key;
  if (!list.length && !idea && !quiet.length && !asked.length) { host.replaceChildren(); host._none = true; return; }
  const old = new Map($$('.nf', host).map(n => [n.dataset.id, n]));
  host.replaceChildren();
  if (list.length) {
    host.append(el(`<header>${icon(D.night?.pieces?.some(p => p.state === 'ready') ? 'moon' : 'pencil')}<b>${D.night?.pieces?.some(p => p.state === 'ready') ? tr('Turno de noche', 'Night turn') : tr('Cambios propuestos', 'Proposed changes')}</b><span class="h-ins h-ins-on">${list.length} ${tr('por decidir', 'to decide')}</span><span class="crece"></span>${done.length ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-n="hechas" type="button">${tr('Decididas', 'Decided')} ${done.length}</button>` : ''}${list.length > 1 ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-n="no-todo" type="button">${tr('Descartar todo', 'Discard all')}</button><button class="h-btn h-btn-s" data-n="si-todo" type="button">${tr('Conservar todo', 'Keep all')}</button>` : ''}</header>`));
    const rows = el('<div class="nf-dos"></div>'); for (const x of vis) rows.append(row(x, old.get(x.id))); host.append(rows);
    if (phone.matches && list.length > 1) { const dots = el(`<div class="mz-puntos" aria-hidden="true">${vis.map((_, i) => `<i class="${i ? '' : 'on'}"></i>`).join('')}</div>`); host.append(dots); rows.addEventListener('scroll', () => { const i = Math.round(rows.scrollLeft / rows.clientWidth); [...dots.children].forEach((d, k) => d.classList.toggle('on', k === i)); }, {passive: true}); }
    if (rest > 0) host.append(el(`<button class="mz-mas" data-n="mas" type="button">${tr(`Ver ${rest} más`, `See ${rest} more`)}</button>`));
  }
  for (const q of quiet) host.append(el(`<div class="mz-idea">${icon('ask')}<p><b>${esc(q.title)}</b> ${esc(q.question)}</p><button class="h-btn h-btn-s" data-n="contesta" data-id="${esc(q.id)}" type="button">${tr('Contestar', 'Answer')}</button></div>`));
  for (const x of asked) host.append(el(`<div class="mz-idea">${icon('clock')}<p>${tr('No ha salido', 'Not delivered')}: <b>${esc(x.title)}</b>. ${esc(x.reason || '')}</p></div>`));
  if (idea) host.append(el(`<div class="mz-idea">${icon('idea')}<p>${withLinks(L(idea.text), idea.things)}</p><button class="h-btn h-btn-0 h-btn-s" data-n="idea-no" type="button">${tr('Ahora no', 'Not now')}</button><button class="h-btn h-btn-s" data-n="idea-noche" type="button">${tr('Esta noche', 'Tonight')}</button><button class="h-btn h-btn-s" data-n="idea-si" type="button">${esc(L(idea.action))}</button></div>`));
}
// Loose things that look like one project: one at a time, taken in a touch.
let junta = null;
export function ideas() {
  if (!host) return; junta ||= host.insertAdjacentElement('afterend', el('<div class="mz-junta"></div>'));
  const x = !D.day && !V.pile && !V.q && !V.type && !V.project ? (D.ideas || []).find(i => i.uris.filter(u => D.by.has(u)).length) : null, l = (x?.uris || []).map(u => D.by.get(u)).filter(Boolean);
  const key = x ? x.id + l.length + document.documentElement.lang : ''; if (junta._k === key) return; junta._k = key; junta._x = x; if (!x) return junta.replaceChildren();
  const some = l.slice(0, 3), rest = l.length - some.length, names = some.map(t => `<a class="uri" href="#mesa" data-uri-go="${esc(t.uri)}">${esc(t.title)}</a>`).join(', ') + (rest > 0 ? tr(` y ${rest} más`, ` and ${rest} more`) : '');
  junta.innerHTML = `<div class="mz-idea">${icon('folder')}<p>${x.project ? tr('Van con', 'They go with') : tr('Parecen un proyecto', 'They look like one project')} <b>«${esc(x.title)}»</b>: ${names}</p><button class="h-btn h-btn-0 h-btn-s" data-j="no" type="button">${tr('Ahora no', 'Not now')}</button>${l.length > 3 ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-j="ver" type="button">${tr('Ver', 'See')}</button>` : ''}<button class="h-btn h-btn-s" data-j="si" type="button">${x.project ? tr('Juntar', 'Add') : tr('Crear proyecto', 'Create project')}</button></div>`;
  junta.onclick = e => { const u = e.target.closest('[data-uri-go]'); if (u) e.preventDefault(); const j = e.target.closest('[data-j]')?.dataset.j; if (u) return say('go', u.dataset.uriGo); if (j === 'ver') say('pile', {uris: new Set(x.uris), key: x.id, label: x.title, where: ''}); else if (j) takeIdea(x, j === 'si'); };
}
function withLinks(text, things) { let h = esc(text); for (const t of things || []) if (t.uri && t.title) h = h.replace(esc(t.title), `<a class="uri" href="#mesa" data-uri-go="${esc(t.uri)}">${esc(t.title)}</a>`); return h; }
function row(x) {
  const n = el(`<div class="nf" tabindex="0" data-id="${esc(x.id)}"><span class="t3 hh">${esc(when(x.at))}</span><span class="mm">${icon(x.type)}</span><div class="qq"><div><b>${esc(x.title)}</b>${x.n > 1 ? ` <span class="t3">${x.n} ${tr('cambios', 'changes')}</span>` : ''}</div><div class="dos">${esc(x.text || '')}</div></div><span class="bb"><button class="h-btn h-btn-0 h-btn-s" data-n="ver" type="button">${x.n > 1 ? tr('Revisar', 'Review') : tr('Ver', 'See')}</button><button class="h-btn h-btn-s" data-n="no" type="button">${tr('Descartar', 'Discard')}</button><button class="h-btn h-btn-s" data-n="si" type="button">${tr('Conservar', 'Keep')}</button></span></div>`);
  n._x = x; const mm = $('.mm', n), img = x.night?.preview?.image, small = phone.matches;
  // What is decided is the change: it is what the row shows. On a phone it takes the place of the picture.
  const tell = list => {
    if (!list.length) return false; const c = list[0], more = Math.max(list.length, x.n) - 1;
    $('.dos', n).innerHTML = `${c.where ? `<span class="t3">${esc(c.where)}</span> ` : ''}${dif(c)}`;
    if (!small || img) return true;
    const show = list.slice(0, 3), over = Math.max(list.length, x.n) - show.length; mm.className = 'mm camb';
    mm.innerHTML = show.map(y => `<div>${y.where ? `<small>${esc(y.where)}</small>` : ''}<p>${dif(y)}</p></div>`).join('') + (over > 0 ? `<button type="button" data-n="ver" class="h-btn h-btn-0">${tr(`Ver ${over} más`, `See ${over} more`)}</button>` : '');
    $('.dos', n).textContent = x.text || ''; return true;
  };
  const told = tell(changes(x, tell));
  if (img) { const i = new Image(); i.alt = ''; i.onload = () => mm.replaceChildren(i); i.src = img; } else if (G && !(small && (told || x.prop))) {
    const text = x.night?.preview?.text, put = data => { if (mm.classList.contains('camb')) return; const o = el(`<span class="ob" data-t="${esc(x.type)}"><span class="p"></span></span>`); mm.replaceChildren(o); try { G.paint(o.firstElementChild, data, {small: true}); } catch (_) { /* keep the icon */ } };
    if (text) put({title: x.title, blocks: [asBlock(text)]}); else if (x.uri) api('/api/things/preview?uri=' + encodeURIComponent(x.uri)).then(d => { if (d.ok && d.blocks?.length) put(d); });
  }
  return n;
}
function asBlock(text) { // a small markdown table reads better as a table
  const l = text.trim().split('\n'); if (l.length > 2 && /^\|.*\|$/.test(l[0]) && /^\|[\s|:-]+\|$/.test(l[1])) { const c = s => s.replace(/^\||\|$/g, '').split('|').map(v => v.trim()); return {as: 'table', columns: c(l[0]), rows: l.slice(2).map(c), total: l.length - 2}; }
  return {as: 'text', format: 'markdown', text};
}

// -- deciding ------------------------------------------------------------------------
export async function decide(x, keep, changes, {silent = false} = {}) {
  const res = x.night ? await api(`/api/night/deliveries/${encodeURIComponent(x.night.id)}/decide`, {decision: keep ? 'keep' : 'discard', ...(changes ? {changes} : {})})
    : await api(`/api/proposals/${x.prop.app}/${encodeURIComponent(x.prop.id)}/decide`, {[keep ? 'keep' : 'discard']: changes || 'all'});
  const failed = res.failed?.length || res.stale?.length;
  if (!res.ok) { notice(res.error || res.detail || tr('No se ha podido aplicar', 'It could not be applied'), null, {bad: true}); await loadNight(); return null; }
  if (res.queued) { sent.add(x.id); if (!silent) notice(tr('Guardado. Sale al volver la conexión.', 'Saved. It is sent when the connection is back.')); return res; }
  if (!silent) notice(failed ? tr('Parte ya no encaja: ha cambiado desde entonces', 'Part of it no longer fits: it changed since') : keep ? tr('Conservado', 'Kept') : tr('Descartado', 'Discarded'), {label: tr('Deshacer', 'Undo'), run: () => undo(x)});
  if (keep) loadThings(true); return res;
}
export async function undo(x) {
  const r = x.night ? await api(`/api/night/deliveries/${encodeURIComponent(x.night.id)}/decide`, {decision: 'undo'}) : await api(`/api/proposals/${x.prop.app}/${encodeURIComponent(x.prop.id)}/undo`, {});
  if (!r.ok) notice(r.error || r.detail || tr('Ya no se puede deshacer: lo has cambiado después', 'It can no longer be undone: you changed it since'), null, {bad: true});
  host._key = ''; await loadNight(); loadThings(true);
}
async function leave(n, x, keep) { n.classList.add('fuera'); const [r] = await Promise.all([decide(x, keep), new Promise(ok => setTimeout(ok, reduced.matches ? 0 : 200))]); if (!r) n.classList.remove('fuera'); host._key = ''; if (r?.queued) draw(); else await loadNight(); $('.nf', host)?.focus({preventScroll: true}); }

export function click(e, go) {
  if (e.target.closest('a[data-uri-go]')) e.preventDefault();
  const b = e.target.closest('[data-n]'), n = e.target.closest('.nf');
  if (!b) { if (n && !e.target.closest('button')) review(n._x); return; }
  const a = b.dataset.n, idea = D.night?.suggestion;
  if (a === 'ver') review(n._x); else if (a === 'si' || a === 'no') leave(n, n._x, a === 'si');
  else if (a === 'mas') { more = true; draw(); } else if (a === 'si-todo' || a === 'no-todo') every(a === 'si-todo');
  else if (a === 'hechas') menu(b, (D.night?.pieces || []).filter(p => p.state !== 'ready').map(p => ({label: p.title, icon: p.state === 'discarded' ? 'x' : 'check', detail: tr('Deshacer', 'Undo'), run: () => undo({night: p})})));
  else if (a === 'contesta') answer(b.dataset.id);
  else if (a.startsWith('idea')) order(idea, a);
}
async function every(keep) {
  const l = waiting(); $$('.nf', host).forEach(n => n.classList.add('fuera'));
  const done = []; for (const x of l) if (await decide(x, keep, null, {silent: true})) done.push(x);
  host._key = ''; await loadNight(); loadThings(true);
  if (done.length) notice(keep ? tr(`${done.length} conservadas`, `${done.length} kept`) : tr(`${done.length} descartadas`, `${done.length} discarded`), {label: tr('Deshacer', 'Undo'), run: async () => { for (const x of done) await undo(x); }});
}
async function order(idea, a) {
  const yes = a !== 'idea-no', r = await api(`/api/night/suggestion/${encodeURIComponent(idea.id)}/decide`, yes ? {decision: 'order', when: a === 'idea-si' ? 'now' : 'tonight'} : {decision: 'dismiss'});
  if (!r.ok) return notice(r.error || r.detail || tr('No se ha podido encargar', 'It could not be ordered'), null, {bad: true});
  if (yes) notice(a === 'idea-si' ? tr('En marcha. Saldrá aquí al acabar.', 'Under way. It will show up here.') : tr('Encargado para esta noche', 'Ordered for tonight'));
  host._key = ''; loadNight(); loadQueue();
}
async function answer(id) {
  const {ask} = await import('/ui/desk_text.js'), q = D.night.questions.find(x => x.id === id), v = await ask(q.question, [{name: 'text', label: tr('Respuesta', 'Answer'), max: 600}], {ok: tr('Enviar', 'Send')});
  if (v) { const r = await api('/api/night/queue', {...(q.thing?.uri ? {uri: q.thing.uri} : {}), title: q.title, instruction: v.text, answers: id}); notice(r.ok ? tr('Anotado para esta noche', 'Noted for tonight') : r.error || tr('No se ha podido enviar', 'It could not be sent'), null, {bad: !r.ok}); loadNight(); }
}

// -- review: the piece on one side, its changes on the other -----------------------------------
export async function review(x) {
  let list = [], at = 0, page = '', summary = x.text;
  const w = el(`<div class="mz-rev h"><div class="h-velo"></div><div class="h-vistazo h-suelto" role="dialog" aria-modal="true" aria-label="${esc(x.title)}" tabindex="-1"><div class="rv-cab">${mark(x.app)}<b class="corta">${esc(x.title)}</b><span class="t3 corta crece no-m">${esc(x.text || '')}</span><button class="h-btn h-btn-0 h-btn-s no-m" data-r="abre" type="button" ${x.uri ? '' : 'hidden'}>${tr('Abrir en', 'Open in')} ${esc(appName(D.apps.get(x.app)?.name || x.night?.thing?.app_name || x.prop?.app_name || x.app))}</button><button class="h-btn h-btn-0 h-btn-i" data-r="x" type="button" aria-label="${tr('Cerrar', 'Close')}">${icon('x')}</button></div><div class="rv-cu"><div class="rv-ve"></div><div class="rv-li"></div></div><div class="rv-pie"><span class="t3 crece rv-n"></span><button class="h-btn h-btn-0" data-r="sigue" type="button" ${x.night?.actions?.includes('continue') ? '' : 'hidden'}>${tr('Seguir con ello', 'Carry on')}</button><button class="h-btn" data-r="no" type="button"></button><button class="h-btn h-btn-1" data-r="si" type="button"></button></div></div></div>`);
  document.body.append(w); const v = $('.h-vistazo', w), back = document.activeElement; v.focus();
  if (!reduced.matches) v.animate([{opacity: 0, transform: 'scale(.975)'}, {opacity: 1, transform: 'none'}], {duration: 150, easing: 'cubic-bezier(.2,.8,.2,1)'});
  const close = () => { removeEventListener('keydown', key, true); w.remove(); back?.focus?.({preventScroll: true}); host._key = ''; loadNight(); };
  const load = async () => {
    if (x.night) {
      const r = await api('/api/night/deliveries/' + encodeURIComponent(x.night.id)), p = r.piece || (r.ok ? r : x.night); x.night = {...x.night, ...p};
      if (p.proposal?.id) { const q = await api(`/api/proposals/${p.proposal.app}/${encodeURIComponent(p.proposal.id)}`); if (q.ok && (q.proposal || q).changes) { x.via = {app: p.proposal.app, id: p.proposal.id}; list = (q.proposal || q).changes.map(norm); } }
      if (!list.length) list = (p.changes || []).map(c => ({id: c.n, where: c.where, before: c.before, after: c.after ?? c.text ?? '', why: c.why, status: 'pending', kind: c.kind, words: c.words}));
      page = p.preview?.url || ''; summary = [p.summary, L(p.why) && tr('Por qué: ', 'Why: ') + L(p.why)].filter(Boolean).join('. ').replace('..', '.');
    } else { const r = await api(`/api/proposals/${x.prop.app}/${encodeURIComponent(x.prop.id)}`), p = r.proposal || r; x.via = {app: x.prop.app, id: x.prop.id}; list = (p.changes || []).map(norm); summary = p.summary || p.request; }
    side(); paintAll();
  };
  const norm = c => ({id: c.id, n: c.n, where: c.label || c.path, before: str(c.before), after: str(c.after), why: c.reason, status: c.status, stale: c.stale_reason, kind: c.op});
  const str = v => v == null ? '' : typeof v === 'string' ? v : typeof v === 'number' || typeof v === 'boolean' ? String(v) : v.$blob ? v.name || tr('fichero', 'file') : v.title || v.name || v.text || JSON.stringify(v);
  const side = async () => {
    const z = $('.rv-ve', w), img = x.night?.preview?.image;
    if (page && x.night.kind !== 'app') { z.replaceChildren(el(`<iframe sandbox="allow-same-origin" src="${esc(page)}" title="${esc(x.title)}"></iframe>`)); return; }
    if (img) { z.replaceChildren(el(`<div class="foto"><img src="${esc(img)}" alt=""></div>`)); return; }
    if (!x.uri || !G) { z.replaceChildren(); return; }
    const d = await api('/api/things/preview?uri=' + encodeURIComponent(x.uri)); if (d.ok && d.blocks?.length) { const o = el(`<div class="ob"><div class="p"></div></div>`); z.replaceChildren(o); G.paint(o.firstElementChild, d, {}); }
  };
  const lit = ['text', 'quote', 'document', 'character'].includes(x.type);
  function paintAll() {
    const z = $('.rv-li', w), keepTop = z.scrollTop, left = list.filter(c => c.status === 'pending').length;
    z.replaceChildren(...(summary ? [el(`<p>${esc(summary)}</p>`)] : []), ...list.map((c, i) => {
      const st = {kept: 'si', discarded: 'no', stale: 'no'}[c.status] || '', live = c.status === 'pending';
      const words = !c.before && !c.after && c.words ? `${c.kind === 'added' ? tr('Escribe', 'Writes') : tr('Cambia', 'Changes')} ${c.words} ${tr('palabras', 'words')}` : '';
      return el(`<div class="cb ${lit ? 'lit' : ''} ${st}" tabindex="-1" data-i="${i}" ${i === at ? 'aria-current="true"' : ''}><div class="de"><span class="corta crece">${esc(c.where || '')}</span>${c.status === 'kept' ? tr('Conservado', 'Kept') : c.status === 'discarded' ? tr('Descartado', 'Discarded') : c.status === 'stale' ? tr('Ya no encaja', 'No longer fits') : ''}</div><div class="txt">${c.before ? `<del>${esc(c.before)}</del> ` : ''}${c.after ? `<ins>${esc(c.after)}</ins>` : words ? `<span class="t2">${esc(words)}</span>` : c.before ? '' : ''}</div>${c.why ? `<div class="por">${esc(c.why)}</div>` : ''}${list.length > 1 ? `<div class="bb">${live ? `<button class="h-btn h-btn-s" data-c="si" type="button">${tr('Conservar', 'Keep')}</button><button class="h-btn h-btn-s" data-c="no" type="button">${tr('Descartar', 'Discard')}</button>` : c.status !== 'stale' ? `<button class="h-btn h-btn-0 h-btn-s" data-c="undo" type="button">${tr('Deshacer', 'Undo')}</button>` : ''}</div>` : ''}</div>`);
    }));
    z.scrollTop = keepTop; const many = list.length > 1;
    $('.rv-n', w).textContent = many ? tr(`${left} de ${list.length} por decidir`, `${left} of ${list.length} to decide`) : '';
    $('[data-r=si]', w).textContent = !left && many ? tr('Hecho', 'Done') : many ? left < list.length ? tr('Conservar el resto', 'Keep the rest') : tr('Conservar todo', 'Keep all') : tr('Conservar', 'Keep');
    $('[data-r=no]', w).textContent = many ? left < list.length ? tr('Descartar el resto', 'Discard the rest') : tr('Descartar todo', 'Discard all') : tr('Descartar', 'Discard'); $('[data-r=no]', w).hidden = !left && many;
  }
  const move = d => { at = Math.max(0, Math.min(list.length - 1, at + d)); paintAll(); $(`.cb[data-i="${at}"]`, w)?.scrollIntoView({block: 'nearest'}); };
  // Changes with a proposal behind them are applied one by one; a night piece on its own keeps the chosen ones at the end.
  async function pick(i, how) {
    const c = list[i]; if (!c) return; at = i;
    if (x.via) {
      const r = how === 'undo' ? await api(`/api/proposals/${x.via.app}/${x.via.id}/undo`, {changes: [c.id]}) : await api(`/api/proposals/${x.via.app}/${x.via.id}/decide`, {[how === 'si' ? 'keep' : 'discard']: [c.id]});
      if (!r.ok) return notice(r.error || tr('No se ha podido aplicar', 'It could not be applied'), null, {bad: true});
      let p = r.proposal; if (!p?.changes) { p = await api(`/api/proposals/${x.via.app}/${x.via.id}`); p = p.proposal || p; } if (p?.changes) list = p.changes.map(norm); if (how === 'si') x.touched = true;
    } else c.status = how === 'undo' ? 'pending' : how === 'si' ? 'kept' : 'discarded';
    const n = list.findIndex((y, k) => k > i && y.status === 'pending'); if (how !== 'undo' && n >= 0) at = n; paintAll(); $(`.cb[data-i="${at}"]`, w)?.scrollIntoView({block: 'nearest'});
  }
  async function finish(keep) {
    const left = list.filter(c => c.status === 'pending');
    if (list.length > 1 && !left.length) { if (!x.via) { const yes = list.filter(c => c.status === 'kept').map(c => c.id); await decide(x, !!yes.length, yes.length && yes.length < list.length ? yes : null); } return close(); }
    if (x.via && !x.night) await decide(x, keep, left.map(c => c.id)); else if (x.via && left.length < list.length) await api(`/api/proposals/${x.via.app}/${x.via.id}/decide`, {[keep ? 'keep' : 'discard']: left.map(c => c.id)});
    else { const yes = [...list.filter(c => c.status === 'kept'), ...(keep ? left : [])].map(c => c.id); await decide(x, !!yes.length || keep && !list.length, yes.length && yes.length < list.length ? yes : null); }
    if (keep || x.touched) loadThings(true); close();
  }
  w.addEventListener('click', async e => {
    const r = e.target.closest('[data-r]')?.dataset.r, c = e.target.closest('[data-c]'), box = e.target.closest('.cb');
    if (e.target.classList.contains('h-velo') || r === 'x') close(); else if (c) pick(+box.dataset.i, c.dataset.c); else if (box) { at = +box.dataset.i; paintAll(); }
    else if (r === 'si' || r === 'no') finish(r === 'si'); else if (r === 'abre') { say('open', x.uri); }
    else if (r === 'sigue') { const a = await api(`/api/night/deliveries/${encodeURIComponent(x.night.id)}/decide`, {decision: 'continue'}); if (a.ok) { const u = a.result?.uri; if (u) say('open', u); else if (a.result?.url || a.result?.open) say('faustus', a.result.open || a.result.url); close(); } else notice(a.error || a.detail || 'error', null, {bad: true}); }
  });
  const key = e => {
    if (e.target.closest('input,textarea')) return; const k = e.key.toLowerCase(); let hit = true;
    if (k === 'escape' || k === ' ') close(); else if (k === 'j' || k === 'arrowdown') move(1); else if (k === 'k' && !e.ctrlKey && !e.metaKey || k === 'arrowup') move(-1); else if (k === 'a') list.length > 1 ? pick(at, 'si') : finish(true); else if (k === 'x') list.length > 1 ? pick(at, 'no') : finish(false); else if (k === 'z') pick(at, 'undo'); else hit = k === 'k';
    if (hit) { e.preventDefault(); e.stopPropagation(); }
  };
  addEventListener('keydown', key, true); load();
}
