// What the night left and what agents propose: keep or discard, whole or change by change. Plus one idea a day.
import {$, $$, api, appName, el, esc, hour, icon, L, mark, menu, notice, phone, tr, when} from '/ui/desk_text.js';
import {cellOf, slide} from '/ui/desk_board.js';
import motion from '/api/family/motion.js';
import {D, loadNight, loadThings, loadQueue, mode, say, takeIdea, tonight, V} from '/ui/desk_data.js';

let G = null, host = null, more = false;
export const setPainter = g => { G = g; };
export const mount = h => { host = h; };

// Night pieces and proposals from any app, as one list. A piece that carries a proposal is shown once.
const sent = new Set(); // decided without a connection: kept by the page's worker and sent on its return
const gone = new Set(); // decided on the page while the Hub is told
const names = x => [x.id, x.night?.proposal && 'p:' + x.night.proposal.app + '/' + x.night.proposal.id].filter(Boolean); // a night piece and the proposal it carries go together
let back = ''; // the row that has just come back
export function waiting() {
  const m = mode()?.home, ok = type => !m?.types?.length || !type || m.types.includes(type) || type === 'app';
  const pieces = (D.night?.pieces || []).filter(p => p.state === 'ready'), linked = new Set(pieces.map(p => p.proposal && p.proposal.app + '/' + p.proposal.id).filter(Boolean));
  const kind = {document: 'document', reply: 'text', deck: 'deck', csv: 'table', html: 'design', python: 'code', javascript: 'code'};
  const typeOf = p => D.by.get(p.thing?.uri)?.type || kind[p.kind];
  return [
    ...pieces.filter(p => !sent.has('n:' + p.id) && !gone.has('n:' + p.id) && ok(typeOf(p))).map(p => ({id: 'n:' + p.id, night: p, at: p.finished, title: p.title, app: p.proposal?.app || p.thing?.app || 'faustus', uri: p.thing?.uri, type: typeOf(p) || 'document', n: (p.changes || []).length, text: made(p) || p.summary || L(p.changes_text), one: one(p.changes)})),
    ...D.proposals.filter(p => p.counts?.pending && p.status !== 'open' && !linked.has(p.app + '/' + p.id) && !sent.has('p:' + p.app + '/' + p.id) && !gone.has('p:' + p.app + '/' + p.id) && ok(D.by.get(p.uri)?.type)).map(p => ({id: 'p:' + p.app + '/' + p.id, prop: p, at: p.ready_at || p.updated_at, title: p.title, app: p.app, uri: p.uri, type: D.by.get(p.uri)?.type || 'document', n: p.counts.pending, text: p.summary || p.request})),
  ];
}
// What a conversion left for the night made, and out of what.
const made = p => p.kind === 'conversion' && p.from?.title ? `${L(p.kind_label)}${tr(' a partir de «', ' made from “')}${p.from.title}${tr('»', '”')}` : '';
const one = c => { const x = (c || []).find(y => typeof y.before === 'string' && typeof y.after === 'string' && y.after && y.before); return x && x.before.length + x.after.length < 220 ? x : null; };
// -- what changes, in few words ---------------------------------------------------
const known = new Map(); // proposal → its waiting changes
// A yes or no is said with the label alone: «The page of the day: yes», and nothing before it.
const said = v => v == null ? '' : typeof v === 'string' ? v : typeof v === 'boolean' ? (v ? tr('sí', 'yes') : '') : typeof v === 'object' ? v.title || v.name || v.text || '' : String(v);
/** The text a stored call would write, without the ids and settings around it nor what its label says already. */
const given = c => { const a = c.arguments || {}, text = [a.content, a.text, a.body, a.markdown, a.description, a.summary, a.notes, a.synopsis].find(v => typeof v === 'string' && v.trim()) || ''; const plain = text.replace(/<[^>]+>/g, ' ').replace(/\n{3,}/g, '\n\n').trim(); return (c.label || '').includes(plain) ? '' : plain; };
// With nothing but its label to tell («Relación nueva: Tina pasa por la cocina»), what comes after the colon is what it writes.
export const called = c => { const text = given(c), [, head, tail] = text ? [] : /^([^:«“]{3,40}): (.+)$/s.exec(c.label || '') || []; return tail ? {where: head, after: tail} : {where: c.label || c.path || '', after: text}; };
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
  const list = c => (c || []).filter(y => !y.status || y.status === 'pending').map(y => y.op === 'call' ? {before: '', ...called(y)} : {where: y.label || y.path || '', before: said(y.before), after: said(y.after)}).filter(y => y.before || y.after);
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
  const key = JSON.stringify([list.map(x => [x.id, x.n, x.text]), idea?.id, done.length, more, phone.matches, asked.length, quiet.length, document.documentElement.lang, innerWidth >= 1700, !!G]);
  if (host._key === key) return; host._key = key; const come = back; back = '';
  // What is under it makes room at the same pace as it comes back. While the page loads, things are put in their place without a show.
  const paint = () => paintRows(m, list, vis, rest, done, asked, quiet, idea), was = $('.mz-turno', host); if (!come && performance.now() < 5000) return paint();
  motion.flip(() => [...$$('.mz-idea', host), ...under(host)], paint); if (!come) return; const now = $('.mz-turno', host), n = $(`.nf[data-id="${CSS.escape(come)}"]`, host);
  if (now && !was) motion.enter(now, {below: () => []}); else if (n) { if (phone.matches) n.parentNode.scrollLeft = n.offsetLeft; else motion.enter(n, {below: () => $$('.nf', n.parentNode).slice([...n.parentNode.children].indexOf(n) + 1)}); }
}
// On a phone the next one comes to the place of the one that goes: the track does not follow it while it moves.
let moved = -1e4;
function loose(rows) { const left = 280 - (performance.now() - moved); if (!phone.matches || left <= 0) return; rows.style.scrollSnapType = 'none'; setTimeout(() => rows.style.removeProperty('scroll-snap-type'), left); }
function paintRows(m, list, vis, rest, done, asked, quiet, idea) {
  if (!list.length && !idea && !quiet.length && !asked.length) { host.replaceChildren(); host._none = true; return; }
  const old = new Map($$('.nf', host).map(n => [n.dataset.id, n])), said = new Map($$('.mz-idea', host).map(n => [n._k, n])), line = html => { const n = said.get(html) || el(html); n._k = html; host.append(n); };      // the same line is the same node
  const on = document.activeElement?.closest?.('.nf'), key = on && document.activeElement.dataset.n, along = $('.nf-dos', host)?.scrollLeft || 0;      // where the person was
  host.replaceChildren();
  if (list.length) {
    const box = el('<div class="mz-turno"></div>'); host.append(box);
    box.append(el(`<header>${icon(D.night?.pieces?.some(p => p.state === 'ready') ? 'moon' : 'pencil')}<b>${D.night?.pieces?.some(p => p.state === 'ready') ? tr('Turno de noche', 'Night turn') : tr('Cambios propuestos', 'Proposed changes')}</b><span class="h-ins h-ins-on">${list.length} ${tr('por decidir', 'to decide')}</span><span class="crece"></span>${done.length ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-n="hechas" type="button">${tr('Decididas', 'Decided')} ${done.length}</button>` : ''}${list.length > 1 ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-n="no-todo" type="button">${tr('Descartar todo', 'Discard all')}</button><button class="h-btn h-btn-s" data-n="si-todo" type="button">${tr('Conservar todo', 'Keep all')}</button>` : ''}</header>`));
    const rows = el('<div class="nf-dos"></div>'); for (const x of vis) rows.append(row(x, old.get(x.id))); box.append(rows);
    if (phone.matches && list.length > 1) { const dots = el(`<div class="mz-puntos" aria-hidden="true">${vis.map(() => '<i></i>').join('')}</div>`), mark = () => { const i = Math.round(rows.scrollLeft / rows.clientWidth); [...dots.children].forEach((d, k) => d.classList.toggle('on', k === i)); }; box.append(dots); loose(rows); rows.scrollLeft = along; mark(); rows.addEventListener('scroll', mark, {passive: true}); }
    const n = on && $(`.nf[data-id="${CSS.escape(on.dataset.id)}"]`, rows); if (n) (key && $(`[data-n="${key}"]`, n) || n).focus({preventScroll: true});
    if (rest > 0) box.append(el(`<button class="mz-mas" data-n="mas" type="button">${tr(`Ver ${rest} más`, `See ${rest} more`)}</button>`));
  }
  for (const q of quiet) line(`<div class="mz-idea">${icon('ask')}<p><b>${esc(q.title)}</b> ${esc(q.question)}</p><button class="h-btn h-btn-s" data-n="contesta" data-id="${esc(q.id)}" type="button">${tr('Contestar', 'Answer')}</button></div>`);
  for (const x of asked) line(`<div class="mz-idea">${icon('clock')}<p>${tr('No ha salido', 'Not delivered')}: <b>${esc(x.title)}</b>. ${esc(x.reason || '')}</p></div>`);
  if (idea) line(`<div class="mz-idea sug">${icon('idea')}<p>${withLinks(L(idea.text), idea.things)}</p><button class="h-btn h-btn-0 h-btn-s" data-n="idea-no" type="button">${tr('Ahora no', 'Not now')}</button><button class="h-btn h-btn-s" data-n="idea-noche" type="button">${tr('Esta noche', 'Tonight')}</button><button class="h-btn h-btn-s" data-n="idea-si" type="button">${esc(L(idea.action))}</button></div>`);
}
// Loose things that look like one project: one at a time, taken in a touch.
let junta = null;
export function ideas() {
  if (!host) return; junta ||= host.insertAdjacentElement('afterend', el('<div class="mz-junta"></div>'));
  const x = !D.day && !V.pile && !V.q && !V.type && !V.project && !V.matter ? (D.ideas || []).find(i => i.uris.filter(u => D.by.has(u)).length) : null, l = (x?.uris || []).map(u => D.by.get(u)).filter(Boolean);
  const key = x ? x.id + l.length + document.documentElement.lang : ''; if (junta._k === key) return; junta._k = key; junta._x = x; if (!x) return junta.replaceChildren();
  const some = l.slice(0, 3), rest = l.length - some.length, names = some.map(t => `<a class="uri" href="#mesa" data-uri-go="${esc(t.uri)}">${esc(t.title)}</a>`).join(', ') + (rest > 0 ? tr(` y ${rest} más`, ` and ${rest} more`) : '');
  junta.innerHTML = `<div class="mz-idea">${icon('folder')}<p>${x.project ? tr('Van con', 'They go with') : tr('Parecen un proyecto', 'They look like one project')} <b>«${esc(x.title)}»</b>: ${names}</p><button class="h-btn h-btn-0 h-btn-s" data-j="no" type="button">${tr('Ahora no', 'Not now')}</button>${l.length > 3 ? `<button class="h-btn h-btn-0 h-btn-s no-m" data-j="ver" type="button">${tr('Ver', 'See')}</button>` : ''}<button class="h-btn h-btn-s" data-j="si" type="button">${x.project ? tr('Juntar', 'Add') : tr('Crear proyecto', 'Create project')}</button></div>`;
  junta.onclick = e => { const u = e.target.closest('[data-uri-go]'); if (u) e.preventDefault(); const j = e.target.closest('[data-j]')?.dataset.j; if (u) return say('go', u.dataset.uriGo); if (j === 'ver') say('pile', {uris: new Set(x.uris), key: x.id, label: x.title, where: ''}); else if (j) takeIdea(x, j === 'si'); };
}
function withLinks(text, things) { let h = esc(text); for (const t of things || []) if (t.uri && t.title) h = h.replace(esc(t.title), `<a class="uri" href="#mesa" data-uri-go="${esc(t.uri)}">${esc(t.title)}</a>`); return h; }
function row(x, had) {
  const sig = JSON.stringify([x.title, x.n, x.text, x.at, phone.matches, document.documentElement.lang, !!(G || x.night?.preview?.image)]);     // drawn from what was kept before there was who paints it: once more if (had?._sig === sig) { had._x = x; return had; }      // the same row: its picture is already there
  const n = el(`<div class="nf" tabindex="0" data-id="${esc(x.id)}"><span class="t3 hh">${esc(when(x.at))}</span><span class="mm">${icon(x.type)}</span><div class="qq"><div><b>${esc(x.title)}</b>${x.n > 1 ? ` <span class="t3">${x.n} ${tr('cambios', 'changes')}</span>` : ''}</div><div class="dos" data-look="content">${esc(x.text || '')}</div></div><span class="bb"><button class="h-btn h-btn-0 h-btn-s" data-n="ver" type="button">${x.n > 1 ? tr('Revisar', 'Review') : tr('Ver', 'See')}</button><button class="h-btn h-btn-s" data-n="no" type="button">${tr('Descartar', 'Discard')}</button><button class="h-btn h-btn-s" data-n="si" type="button">${tr('Conservar', 'Keep')}</button></span></div>`);
  n._x = x; n._sig = sig; const mm = $('.mm', n), img = x.night?.preview?.image, small = phone.matches;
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
  if (img) { const i = new Image(); i.alt = ''; i.onload = () => mm.replaceChildren(i); i.src = img; mm.classList.toggle('hoja', !small && ['document', 'text'].includes(x.type)); } else if (G && !(small && (told || x.prop))) {
    const text = x.night?.preview?.text, put = data => { if (mm.classList.contains('camb')) return; const o = el(`<span class="ob" data-t="${esc(x.type)}"><span class="p"></span></span>`); mm.replaceChildren(o); try { slide(o.firstElementChild, x, data) || G.paint(o.firstElementChild, data, {small: true}); } catch (_) { /* keep the icon */ } };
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
  // Something made at night and discarded is taken out of its app: there is nothing to put back.
  const out = !keep && res.result?.kind === 'removed', note = res.result?.kind === 'left' && L(res.result.note);
  // What was made from a thing of another app and is a document of its own says where it is: nobody would look for it there.
  const kept = x.night && res.result?.kind === 'document' && res.result.new && x.night.thing?.app && x.night.thing.app !== 'faustus' ? tr('Conservado como documento nuevo en Faustus', 'Kept as a new document in Faustus') : tr('Conservado', 'Kept');
  if (!silent) notice(failed ? tr('Parte ya no encaja: ha cambiado desde entonces', 'Part of it no longer fits: it changed since') : note || (keep ? kept : out ? tr('Descartado y quitado de su app', 'Discarded and taken out of its app') : tr('Descartado', 'Discarded')), out ? null : {label: tr('Deshacer', 'Undo'), run: () => undo(x)});
  if (keep || out) loadThings(true); return res;
}
export async function undo(...list) {
  let bad = null;
  for (const x of list) {
    const id = x.id || (x.night ? 'n:' + x.night.id : 'p:' + x.prop.app + '/' + x.prop.id); names({...x, id}).forEach(i => gone.delete(i)); back = id;
    const r = x.night ? await api(`/api/night/deliveries/${encodeURIComponent(x.night.id)}/decide`, {decision: 'undo'}) : await api(`/api/proposals/${x.prop.app}/${encodeURIComponent(x.prop.id)}/undo`, {}); if (!r.ok) bad = r;
  }
  if (bad) notice(bad.error || bad.detail || tr('Ya no se puede deshacer: lo has cambiado después', 'It can no longer be undone: you changed it since'), null, {bad: true});
  host._key = ''; await loadNight(); loadThings(true);
}
/** Everything under a row, down to the shelves: what comes up when it goes and makes room when it is back. */
function under(n) { const out = []; for (let e = n; e && e !== host.parentNode; e = e.parentNode) for (let x = e.nextElementSibling; x; x = x.nextElementSibling) out.push(x); return out; }
/** Decided on the page at once, and the next row is ready for the next key. The Hub is told meanwhile; if it says no, the row is back. */
async function leave(n, x, keep) {
  const next = n.nextElementSibling || n.previousElementSibling, focus = n.contains(document.activeElement), list = under(n);
  const rows = n.parentNode, along = rows.scrollLeft; moved = performance.now(); loose(rows);
  names(x).forEach(i => gone.add(i)); const cancel = motion.leave(n, keep ? 'keep' : 'discard', {to: () => x.uri && cellOf(x.uri)?.querySelector('.ob'), below: () => list, z: 8}); rows.scrollLeft = along; if (focus) next?.focus({preventScroll: true});
  const count = $('header .h-ins', host), left = waiting().length; if (count && left) count.textContent = `${left} ${tr('por decidir', 'to decide')}`;
  const r = await decide(x, keep); if (!r) { cancel?.(); names(x).forEach(i => gone.delete(i)); back = x.id; }
  host._key = ''; if (r?.queued) draw(); else await loadNight();
}

export function click(e, go) {
  if (e.target.closest('a[data-uri-go]')) e.preventDefault();
  const b = e.target.closest('[data-n]'), n = e.target.closest('.nf');
  if (!b) { if (n && !e.target.closest('button')) review(n._x); return; }
  const a = b.dataset.n, idea = D.night?.suggestion;
  if ((a === 'si' || a === 'no') && e.detail > 1 && performance.now() - moved < 250) return;      // the second half of a double click falls on the row that has just come up: nobody has read it
  if (a === 'ver') review(n._x); else if (a === 'si' || a === 'no') leave(n, n._x, a === 'si');
  else if (a === 'mas') { more = true; draw(); } else if (a === 'si-todo' || a === 'no-todo') every(a === 'si-todo');
  else if (a === 'hechas') menu(b, (D.night?.pieces || []).filter(p => p.state !== 'ready').map(p => ({label: p.title, icon: p.state === 'discarded' ? 'x' : 'check', detail: tr('Deshacer', 'Undo'), run: () => undo({night: p})})));
  else if (a === 'contesta') answer(b.dataset.id);
  else if (a.startsWith('idea')) order(idea, a);
}
async function every(keep) {
  const l = waiting(), turn = $('.mz-turno', host), list = under(turn); for (const x of l) names(x).forEach(i => gone.add(i));
  motion.leave(turn, keep ? 'keep' : 'discard', {below: () => list, z: 8});
  const done = []; for (const x of l) if (await decide(x, keep, null, {silent: true})) done.push(x); else names(x).forEach(i => gone.delete(i));
  host._key = ''; await loadNight(); loadThings(true);
  if (done.length) notice(keep ? tr(`${done.length} conservadas`, `${done.length} kept`) : tr(`${done.length} descartadas`, `${done.length} discarded`), {label: tr('Deshacer', 'Undo'), run: () => undo(...done)});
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
  const from = $(`.nf[data-id="${CSS.escape(x.id || '')}"]`, host)?.getBoundingClientRect(), b0 = v.getBoundingClientRect(); if (from) v.style.transformOrigin = `${from.left + from.width / 2 - b0.left}px ${from.top + from.height / 2 - b0.top}px`;
  if (!motion.still()) v.animate([{opacity: 0, scale: '.965'}, {opacity: 1, scale: '1'}], {duration: 150, easing: motion.CURVE});
  const away = () => { if (motion.still()) return w.remove(); w.inert = true; w.style.pointerEvents = 'none'; const o = {duration: 120, easing: 'linear', fill: 'forwards'}; $('.h-velo', w).animate({opacity: 0}, o); v.animate({opacity: 0, scale: '.98'}, o).onfinish = () => w.remove(); };
  const close = () => { removeEventListener('keydown', key, true); away(); back?.focus?.({preventScroll: true}); host._key = ''; loadNight(); };
  const load = async () => {
    if (x.night) {
      const r = await api('/api/night/deliveries/' + encodeURIComponent(x.night.id)), p = r.piece || (r.ok ? r : x.night); x.night = {...x.night, ...p};
      if (p.proposal?.id) { const q = await api(`/api/proposals/${p.proposal.app}/${encodeURIComponent(p.proposal.id)}`); if (q.ok && (q.proposal || q).changes) { x.via = {app: p.proposal.app, id: p.proposal.id}; list = (q.proposal || q).changes.map(norm); } }
      if (!list.length) list = (p.changes || []).map(c => ({id: c.n, where: c.where, before: c.before, after: c.after ?? c.text ?? '', why: c.why, status: 'pending', kind: c.kind, words: c.words}));
      page = p.preview?.url || ''; summary = [made(p) || p.summary, L(p.why) && tr('Por qué: ', 'Why: ') + L(p.why)].filter(Boolean).join('. ').replace('..', '.');
    } else { const r = await api(`/api/proposals/${x.prop.app}/${encodeURIComponent(x.prop.id)}`), p = r.proposal || r; x.via = {app: x.prop.app, id: x.prop.id}; list = (p.changes || []).map(norm); summary = p.summary || p.request; }
    side(); paintAll();
  };
  const norm = c => ({id: c.id, n: c.n, ...(c.op === 'call' ? {before: '', ...called(c)} : {where: c.label || c.path, before: str(c.before), after: str(c.after)}), why: c.reason, status: c.status, stale: c.stale_reason, kind: c.op, raw: c});
  // What changed inside a change, told by the comparer: words lit in a sentence, and cells and fields one by one.
  const told = new Map(), both = c => { const p = c.raw || c, a = p.before, b = p.after; return a == null || b == null || a === '' || b === '' || c.kind === 'call' || a.$blob || b.$blob || typeof a !== typeof b || !['string', 'object'].includes(typeof a) ? null : [a, b]; };
  const file = c => { const [a, b] = [c.raw?.before, c.raw?.after]; return a?.$blob && b?.$blob && [a, b].every(v => /^image\//.test(v.mime || '')) ? [a, b].map(v => ({as: 'image', src: `/api/proposals/${x.via.app}/blob/${v.$blob}?mime=${encodeURIComponent(v.mime)}`, alt: v.name || ''})) : null; };
  const inside = c => {
    const p = both(c), key = c.id; if (!p || !G?.compare?.glance) return '';
    if (!told.has(key)) { told.set(key, null); G.compare.glance(p[0], p[1], {most: 6}).then(r => { told.set(key, r); paintAll(); }, () => told.set(key, null)); }
    const r = told.get(key); if (!r?.lines.length) return '';
    const put = ([k, v]) => k === '-' ? `<del>${esc(L(v))}</del>` : k === '+' ? `<ins>${esc(L(v))}</ins>` : k === '>' ? `<span class="mv" title="${tr('Estaba en otro sitio', 'It was somewhere else')}">${esc(L(v))}</span>` : esc(L(v));
    return r.lines.map(l => l.label ? `<div><span class="t2">${esc(L(l.label))}:</span> ${l.parts.map(put).join(' ')}</div>` : `<div class="tal">${l.parts.map(put).join('')}</div>`).join('') + (r.more ? `<div class="t3">${tr(`y ${r.more} más`, `and ${r.more} more`)}</div>` : '');
  };
  const large = c => { const p = both(c); return !!p && (typeof p[0] === 'object' || p[0].length + p[1].length > 700 || (/[.!?…\n]["»”)]*\s+\S/.test(p[0].trim()) && p[0].length + p[1].length > 90)); };         // two sentences are already something to choose from
  async function open(i) {
    const c = list[i], p = file(c) || both(c), mix = x.via && c.status === 'pending' && !file(c); if (!p) return;
    G.compare(p[0], p[1], {title: c.where, labels: [tr('Ahora', 'Now'), tr('Propuesto', 'Proposed')], ...(mix ? {apply: (merged, chosen) => chosen.discarded.length ? some(c, merged) : pick(i, 'si')} : {})});
  }
  // Only some of a change: the mix takes its place in the proposal and is kept.
  async function some(c, merged) {
    const r = c.raw, to = `/api/proposals/${x.via.app}/${encodeURIComponent(x.via.id)}`, made = await api(to + '/changes', {changes: [{uri: r.uri, path: r.path, label: r.label, after: merged, reason: r.reason, split: false, ...(r.anchor ? {anchor: r.anchor} : {})}]});
    const ids = (made.changes || []).map(y => y.id), done = !made.ok ? made : await api(to + '/decide', ids.length ? {keep: ids} : {discard: [c.id]});
    if (!done.ok) return notice(done.error || tr('No se ha podido aplicar', 'It could not be applied'), null, {bad: true});
    const now = await api(to), p = now.proposal || now; if (p.changes) list = p.changes.map(norm); x.touched = true; paintAll();
  }
  const str = v => v == null ? '' : typeof v === 'string' ? v : typeof v === 'number' ? String(v) : typeof v === 'boolean' ? (v ? tr('sí', 'yes') : '') : v.$blob ? v.name || tr('fichero', 'file') : v.title || v.name || v.text || JSON.stringify(v);
  const side = async () => {
    const z = $('.rv-ve', w), img = x.night?.preview?.image;
    if (page && x.night.kind !== 'app') { z.replaceChildren(el(`<iframe sandbox="allow-same-origin" src="${esc(page)}" title="${esc(x.title)}"></iframe>`)); return; }
    if (img) { z.replaceChildren(el(`<div class="foto"><img src="${esc(img)}" alt=""></div>`)); return; }
    if (!x.uri || !G) { z.replaceChildren(); return; }
    const d = await api('/api/things/preview?uri=' + encodeURIComponent(x.uri)); if (d.ok && d.blocks?.length) { const o = el(`<div class="ob"><div class="p"></div></div>`); z.replaceChildren(o); if (slide(o.firstElementChild, x, d)) o.classList.add('entera'); else G.paint(o.firstElementChild, d, {}); }
  };
  const lit = ['text', 'quote', 'document', 'character'].includes(x.type);
  function paintAll() {
    const z = $('.rv-li', w), keepTop = z.scrollTop, left = list.filter(c => c.status === 'pending').length;
    $('.rv-cu', w).classList.toggle('sola', !list.length && !phone.matches && !x.night?.why?.es);
    z.replaceChildren(...(summary ? [el(`<p>${esc(summary)}</p>`)] : []), ...list.map((c, i) => {
      const st = {kept: 'si', discarded: 'no', stale: 'no'}[c.status] || '', live = c.status === 'pending';
      const words = !c.before && !c.after && c.words ? `${c.kind === 'added' ? tr('Escribe', 'Writes') : tr('Cambia', 'Changes')} ${c.words} ${tr('palabras', 'words')}` : '';
      return el(`<div class="cb ${lit ? 'lit' : ''} ${st}" tabindex="-1" data-i="${i}" ${i === at ? 'aria-current="true"' : ''}><div class="de"><span class="corta crece">${esc(c.where || '')}</span>${c.status === 'kept' ? tr('Conservado', 'Kept') : c.status === 'discarded' ? tr('Descartado', 'Discarded') : c.status === 'stale' ? tr('Ya no encaja', 'No longer fits') : ''}${G?.compare && (large(c) || file(c)) ? `<button class="h-btn h-btn-0 h-btn-s" data-c="ver" type="button">${tr('Comparar', 'Compare')}</button>` : ''}</div><div class="txt">${inside(c) || `${c.before ? `<del>${esc(c.before)}</del> ` : ''}${c.after ? `<ins>${esc(c.after)}</ins>` : words ? `<span class="t2">${esc(words)}</span>` : ''}`}</div>${c.why ? `<div class="por">${esc(c.why)}</div>` : ''}${list.length > 1 ? `<div class="bb">${live ? `<button class="h-btn h-btn-s" data-c="si" type="button">${tr('Conservar', 'Keep')}</button><button class="h-btn h-btn-s" data-c="no" type="button">${tr('Descartar', 'Discard')}</button>` : c.status !== 'stale' ? `<button class="h-btn h-btn-0 h-btn-s" data-c="undo" type="button">${tr('Deshacer', 'Undo')}</button>` : ''}</div>` : ''}</div>`);
    }));
    z.scrollTop = keepTop; const many = list.length > 1;
    $('.rv-n', w).textContent = many ? tr(`${left} de ${list.length} por decidir`, `${left} of ${list.length} to decide`) : '';
    $('[data-r=si]', w).textContent = !left && many ? tr('Hecho', 'Done') : many ? left < list.length ? tr('Conservar el resto', 'Keep the rest') : tr('Conservar todo', 'Keep all') : tr('Conservar', 'Keep');
    $('[data-r=no]', w).textContent = many ? left < list.length ? tr('Descartar el resto', 'Discard the rest') : tr('Descartar todo', 'Discard all') : tr('Descartar', 'Discard'); $('[data-r=no]', w).hidden = !left && many;
  }
  const move = d => { at = Math.max(0, Math.min(list.length - 1, at + d)); paintAll(); $(`.cb[data-i="${at}"]`, w)?.scrollIntoView({block: 'nearest'}); };
  // Changes with a proposal behind them are applied one by one; a night piece on its own keeps the chosen ones at the end.
  let line = Promise.resolve(), late = 0;
  function pick(i, how) {
    const c = list[i]; if (!c) return; const was = c.status, card = $(`.cb[data-i="${i}"]`, w); at = i;
    c.status = how === 'undo' ? 'pending' : how === 'si' ? 'kept' : 'discarded'; if (how === 'si' && x.via) x.touched = true;
    const n = list.findIndex((y, k) => k > i && y.status === 'pending'); if (how !== 'undo' && n >= 0) at = n;
    const done = () => { clearTimeout(late); paintAll(); $(`.cb[data-i="${at}"]`, w)?.scrollIntoView({block: 'nearest'}); };
    if (how === 'undo') { done(); const k = $(`.cb[data-i="${i}"]`, w); motion.fuse({out: [$(was === 'kept' ? 'del' : 'ins', k)].filter(Boolean)}, 'undo'); }
    else {                                                     // it melts into the text, or closes, and the next one is chosen already
      $$('.cb', w).forEach(k => k.toggleAttribute('aria-current', false)); $(`.cb[data-i="${at}"]`, w)?.setAttribute('aria-current', 'true');
      const [del, ins] = [$('del', card), $('ins', card)], t0 = performance.now(), end = () => { done(); if (how === 'si') motion.cool($(`.cb[data-i="${i}"] ins`, w), performance.now() - t0); };
      motion.fuse(how === 'si' ? {out: [del].filter(Boolean), stay: [ins].filter(Boolean)} : {out: [ins].filter(Boolean), stay: [del].filter(Boolean)}, how === 'si' ? 'keep' : 'discard'); clearTimeout(late); late = setTimeout(end, motion.still() ? 0 : 150);
    }
    if (x.via) line = line.then(async () => {
      const r = await api(`/api/proposals/${x.via.app}/${x.via.id}/${how === 'undo' ? 'undo' : 'decide'}`, how === 'undo' ? {changes: [c.id]} : {[how === 'si' ? 'keep' : 'discard']: [c.id]});
      if (!r.ok) { c.status = was; done(); notice(r.error || tr('No se ha podido aplicar', 'It could not be applied'), null, {bad: true}); }
    });
    return line;
  }
  async function finish(keep) {
    await line;
    const left = list.filter(c => c.status === 'pending');
    if (list.length > 1 && !left.length) { if (!x.via) { const yes = list.filter(c => c.status === 'kept').map(c => c.id); await decide(x, !!yes.length, yes.length && yes.length < list.length ? yes : null); } return close(); }
    if (x.via && !x.night) await decide(x, keep, left.map(c => c.id)); else if (x.via && left.length < list.length) await api(`/api/proposals/${x.via.app}/${x.via.id}/decide`, {[keep ? 'keep' : 'discard']: left.map(c => c.id)});
    else { const yes = [...list.filter(c => c.status === 'kept'), ...(keep ? left : [])].map(c => c.id); await decide(x, !!yes.length || keep && !list.length, yes.length && yes.length < list.length ? yes : null); }
    if (keep || x.touched) loadThings(true); close();
  }
  w.addEventListener('click', async e => {
    const r = e.target.closest('[data-r]')?.dataset.r, c = e.target.closest('[data-c]'), box = e.target.closest('.cb');
    if (e.target.classList.contains('h-velo') || r === 'x') close(); else if (c?.dataset.c === 'ver') open(+box.dataset.i); else if (c) pick(+box.dataset.i, c.dataset.c); else if (box) { at = +box.dataset.i; paintAll(); }
    else if (r === 'si' || r === 'no') finish(r === 'si'); else if (r === 'abre') { say('open', x.uri); }
    else if (r === 'sigue') { const a = await api(`/api/night/deliveries/${encodeURIComponent(x.night.id)}/decide`, {decision: 'continue'}); if (a.ok) { const u = a.result?.uri; if (u) say('open', u); else if (a.result?.url || a.result?.open) say('faustus', a.result.open || a.result.url); close(); } else notice(a.error || a.detail || 'error', null, {bad: true}); }
  });
  const key = e => {
    if (e.target.closest?.('input,textarea,hoard-gestures')) return; const k = e.key.toLowerCase(); let hit = true;
    if (k === 'escape' || k === ' ') close(); else if (k === 'j' || k === 'arrowdown') move(1); else if (k === 'k' && !e.ctrlKey && !e.metaKey || k === 'arrowup') move(-1); else if (k === 'a') list.length > 1 ? pick(at, 'si') : finish(true); else if (k === 'x') list.length > 1 ? pick(at, 'no') : finish(false); else if (k === 'z') pick(at, 'undo'); else hit = k === 'k';
    if (hit) { e.preventDefault(); e.stopPropagation(); }
  };
  addEventListener('keydown', key, true); load();
}
