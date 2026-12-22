// The one door for what arrives: drop, paste, write, photograph or say it; the Hub proposes where it goes and one tap takes it there.
// hub() hooks it into the Hub's page (a side panel), page(root) is /capture (the phone, the PC's shortcut window).
import {$, $$, api, ask, el, esc, icon, L, lang, lasts, menu, notice, phone, tr, when} from '/ui/desk_text.js';

const BASE = '/api/capture';
const S = {entries: [], placed: null, habits: null, after: 3, counts: {waiting: 0, reading: 0, placed_today: 0}, tab: 'waiting', sel: null, loaded: false, error: '', queue: [], set: {}, off: {}, title: {}};
let root = null, inHub = false, summoned = false, timer = 0, recorder = null;
const one = id => S.entries.find(e => e.id === id);
const busy = e => !e.later && (e.state === 'reading' || e.state === 'placing');
const small = () => phone.matches && !document.body.classList.contains('cap-chica');      // the PC's little window is narrow, but it has a keyboard
const lower = s => s ? s[0].toLowerCase() + s.slice(1) : '';
const names = list => list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} ${tr('y', 'and')} ${list.at(-1)}`;

// -- the Hub -------------------------------------------------------------------------------------------------
async function load() {
  const r = await api(`${BASE}?limit=100`);
  if (r.ok === false) { S.error = r.error || tr('El Hub no responde', 'The Hub is not answering'); return draw(); }
  const now = r.entries || [], going = S.entries.filter(e => e.state === 'placing' && !e.later && !now.some(x => x.id === e.id));      // it has just been taken: who asked for it is told
  S.error = ''; S.loaded = true; S.entries = [...now, ...going]; counts(r.counts); await waitingToSend();
  if (!one(S.sel)) S.sel = S.entries[0]?.id || null;
  draw(); follow();
}
function counts(c) {
  if (!c) return; S.counts = c;
  for (const n of $$('[data-hub-capture] .cuenta')) n.textContent = c.waiting || '';
  // Its word is hidden on a phone: the name says it, and how many wait.
  for (const b of $$('[data-hub-capture]')) b.setAttribute('aria-label', tr('Capturar', 'Capture') + (c.waiting ? `, ${c.waiting} ${tr('sin sitio', 'unplaced')}` : ''));
  dispatchEvent(new CustomEvent('hub-capture', {detail: c}));
}
// What is being read or taken is asked for again until it ends; the rest comes with the Hub's events.
function follow() { clearTimeout(timer); if (S.entries.some(busy)) timer = setTimeout(refreshBusy, 450); }
async function refreshBusy() {
  await Promise.all(S.entries.filter(busy).map(async e => {
    const r = await api(`${BASE}/one?id=${e.id}`); if (r.http === 404) S.entries = S.entries.filter(x => x.id !== e.id); if (r.entry) arrived(r.entry);
  }));
  draw(); follow();
}
function arrived(e) {
  const old = one(e.id);
  if (e.state === 'placed') { S.entries = S.entries.filter(x => x.id !== e.id); if (old && !old.told) { old.told = true; S.counts.waiting = Math.max(0, S.counts.waiting - 1); told(e); } S.placed = null; api(BASE + '/count').then(r => r.ok && counts(r)); next(e.id); }
  else if (e.state === 'discarded') S.entries = S.entries.filter(x => x.id !== e.id);
  else if (old) S.entries[S.entries.indexOf(old)] = e; else S.entries.unshift(e);
}
function next(gone) { if (S.sel !== gone) return; S.sel = S.entries.find(e => e.state === 'waiting')?.id || S.entries[0]?.id || null; if (!S.sel && summoned && inHub) setTimeout(() => { if (!S.entries.length && !$('.cap-escribe', root)?.value) close(); }, 500); }
function told(e) {
  const done = (e.placed || []).filter(p => p.state === 'done'), first = done[0]; if (!first) return;
  const text = `${e.title}: ${tr('en', 'in')} ${names([...new Set(done.map(p => p.app_name))])}`, back = {title: tr('Deshacer', 'Undo'), run: () => undo(e.id)};
  const g = window.hoardGestures;
  if (g?.toast) g.toast(text, {ms: 8000, iconName: 'ok', actions: [...(first.uri ? [{title: tr('Abrir', 'Open'), run: () => openIt(first)}] : []), back]}); else notice(text, {label: back.title, run: back.run});
}
const openIt = async p => (await import('/api/family/gestures.js')).openThing({uri: p.uri, title: p.title}, {outside: true});

/** Send something in: files, a DataTransfer, {text}, {url}. */
export async function capture(what, source = 'drop') {
  const files = what instanceof FileList || Array.isArray(what) ? [...what] : what?.files ? [...what.files] : [], form = new FormData();
  let text = what?.text || '', url = what?.url || '', title = what?.title || '';
  if (typeof what?.getData === 'function' && !files.length) {
    url = (what.getData('text/uri-list') || '').split('\n').find(x => /^https?:/i.test(x))?.trim() || ''; text = what.getData('text/plain') || '';
    if (url && text.trim() === url) text = '';
  }
  if (!files.length && !url && !text.trim()) return [];
  form.set('source', source); form.set('key', crypto.randomUUID?.() || String(Math.random()).slice(2)); if (title) form.set('title', title); if (what?.note) form.set('note', what.note);
  if (url) form.set('url', url); if (text.trim() && !files.length) form.set('text', text);
  for (const f of files) { const g = source === 'camera' ? await lighter(f) : f; form.append('files', g, g.name || nameFor(g)); }
  S.tab = 'waiting'; if (inHub && !root) { summoned = true; open(true); }
  const r = await post(form, title || files[0]?.name || url || text.slice(0, 60));
  if (r.queued) { await waitingToSend(); draw(); if (!window.hoardOffline?.online) notice(tr('Guardado aquí. Sube al volver la conexión.', 'Kept here. It goes up when the connection is back.')); return []; }
  if (r.ok === false) { notice(r.error === 'space' ? tr('No queda sitio en este aparato para guardarlo', 'There is no room left on this device to keep it') : r.error || tr('No ha llegado al Hub', 'It did not reach the Hub'), {label: tr('Reintentar', 'Try again'), run: () => capture(what, source)}, {bad: true}); return []; }
  for (const e of (r.entries || []).reverse()) if (e.state !== 'placed') { arrived(e); S.counts.waiting += 1; } else told(e);
  S.sel = r.ids?.[0] || S.sel; counts({...S.counts}); draw(); follow(); return r.ids || [];
}
// The camera of a phone makes files of several megabytes; what has to be read in them fits in one, and it goes up in seconds.
async function lighter(f) {
  if (!/^image\/(jpeg|png|webp)$/.test(f.type) || f.size < 1.2e6) return f;
  try {
    const b = await createImageBitmap(f), k = Math.min(1, 2600 / Math.max(b.width, b.height)), c = document.createElement('canvas'); c.width = Math.round(b.width * k); c.height = Math.round(b.height * k);
    c.getContext('2d').drawImage(b, 0, 0, c.width, c.height); b.close(); const out = await new Promise(ok => c.toBlob(ok, 'image/jpeg', .85));
    return out && out.size < f.size ? new File([out], (f.name || nameFor(f)).replace(/\.\w+$/, '') + '.jpg', {type: 'image/jpeg', lastModified: f.lastModified}) : f;
  } catch (_) { return f; }
}
function nameFor(f) { const t = new Date(), p = n => String(n).padStart(2, '0'); return `${(f.type || '').startsWith('image/') ? 'Captura' : 'Archivo'} ${t.getFullYear()}-${p(t.getMonth() + 1)}-${p(t.getDate())} ${p(t.getHours())}${p(t.getMinutes())}${p(t.getSeconds())}.${(f.type || '').split('/')[1]?.split(/[;+]/)[0] || 'bin'}`; }
// The queue for when there is no cover is the family's (offline.js); without it a failed send says so.
async function post(form, title) {
  const off = window.hoardOffline;
  if (off?.send) { try { const r = await off.send(BASE + '/add', {body: form, title, first: form.has('files')}); return r.queued || r.error === 'space' ? r : {...(r.data || {}), ok: r.ok !== false && r.data?.ok !== false, http: r.status}; } catch (_) { /* straight to the Hub */ } }
  try { const res = await fetch(BASE + '/add', {method: 'POST', body: form}); const d = await res.json().catch(() => ({})); return {...d, ok: d.ok ?? res.ok}; } catch (_) { return {ok: false, error: tr('El Hub no responde', 'The Hub is not answering')}; }
}
async function waitingToSend() { try { S.queue = ((await window.hoardOffline?.waiting?.()) || []).filter(x => String(x.url).startsWith(BASE + '/add')).reverse(); } catch (_) { S.queue = []; } }

async function take(id, more = {}) {
  const e = one(id); if (!e || busy(e)) return; const off = S.off[id] || {}, set = S.set[id];
  const main = more.choice === undefined || more.choice === e.places?.[0]?.id, also = main && !more.to ? (e.also || []).filter(a => off[a.id] === undefined ? a.picked : !off[a.id]).map(a => a.id) : undefined;
  e.state = 'placing'; draw();
  const r = await api(BASE + '/place', {id, ...more, ...(also ? {also} : {}), ...(set ? {set} : {}), ...(S.title[id] ? {title: S.title[id]} : {})});
  if (r.entry) arrived(r.entry); else if (r.queued) { e.later = true; next(id); } else { e.state = 'waiting'; e.error = r.error || tr('No se ha podido guardar', 'It could not be kept'); }
  draw(); follow();
}
async function takeAll(list) { for (const e of list) e.state = 'placing'; draw(); const r = await api(BASE + '/place_many', {ids: list.map(e => e.id)}); for (const e of r.entries || []) if (e.id) arrived(e); draw(); follow(); }
async function drop(id) {
  const e = one(id); if (!e) return; S.entries = S.entries.filter(x => x.id !== id); next(id); draw(); const r = await api(BASE + '/discard', {id}); counts(r.counts); if (r.entry) return told(r.entry);
  notice(tr('Descartado', 'Discarded'), {label: tr('Deshacer', 'Undo'), run: async () => { const b = await api(BASE + '/restore', {id}); if (b.entry) { arrived(b.entry); S.sel = id; counts(b.counts); draw(); } }});
}
// Several photos are the pages of one paper: they become one entry, and can be taken apart again.
async function join(ids) {
  for (const id of ids) { const e = one(id); if (e) e.state = 'placing'; } draw();
  const r = await api(BASE + '/join', {ids, wait: 10}); if (!r.entry) { notice(r.error || tr('No se han podido juntar', 'They could not be joined'), null, {bad: true}); return load(); }
  S.entries = S.entries.filter(e => !ids.includes(e.id)); arrived(r.entry); S.sel = r.id; counts(r.counts); draw(); follow();
  notice(tr(`Un papel de ${r.pages} páginas`, `One paper of ${r.pages} pages`), {label: tr('Deshacer', 'Undo'), run: () => apart(r.id)});
}
async function apart(id) { const r = await api(BASE + '/join', {id, apart: true}); if (r.ok === false) return notice(r.error, null, {bad: true}); S.sel = r.entries[0]?.id; await load(); }
async function undo(id) {
  const r = await api(BASE + '/undo', {id}); if (r.queued) return notice(tr('Se deshace al volver la conexión', 'It is undone when the connection is back')); if (!r.entry) return notice(r.error || 'error', null, {bad: true});
  arrived(r.entry); S.sel = id; S.tab = 'waiting'; S.placed = null; api(BASE + '/count').then(c => c.ok && counts(c)); if (!root) open(true); draw();
  if (r.left?.length) notice(tr(`Sigue en ${names(r.left.map(p => p.app_name))}: bórralo allí si no lo quieres`, `Still in ${names(r.left.map(p => p.app_name))}: delete it there if you do not want it`), r.left[0].uri ? {label: tr('Abrir', 'Open'), run: () => openIt(r.left[0])} : null);
}
async function elsewhere(id, at) {
  const e = one(id), r = await api(`/api/materials/routes?from=${encodeURIComponent(e.type)}`), known = new Set((e.places || []).map(p => p.id));
  const extra = (e.places || []).slice(3).map(p => ({label: L(p.label), icon: 'move', run: () => take(id, {choice: p.id})}));
  const all = (r.routes || []).filter(x => x.steps?.length === 1 && !known.has(x.id)).slice(0, 24).map(x => ({label: L(x.does), icon: x.to, detail: x.app_name.replace(/['’]s Hoard$| Hoard$/, ''), run: () => take(id, {to: x.id})}));
  menu(at, [...extra, ...(extra.length && all.length ? ['-'] : []), ...(all.length ? all : extra.length ? [] : [{label: tr('Ninguna app instalada lo recibe', 'No installed app takes it'), disabled: true}])], {width: 330});
}

// -- drawing ----------------------------------------------------------------------------------------------------
const TYPE_ICON = {ticket: 'expense', paper: 'document', reminder: 'deadline', shipment: 'product', trip: 'place', idea: 'idea', note: 'text', watch: 'eye', photo: 'image', screenshot: 'image', recording: 'audio', model3d: 'mesh', book: 'document', statement: 'table', cards: 'card', shopping: 'list', file: 'data'};
function thumb(e) {
  const b = e.preview?.blocks?.[0] || {}, kind = (e.type || '').split('/')[0];
  if (b.as === 'image') return `<span class="cap-mini"><img src="${esc(b.src)}?w=160" alt="" loading="lazy"></span>`;
  if (b.as === 'text' && b.text) return `<span class="cap-mini cap-papel" data-look="content" aria-hidden="true">${esc(b.text.slice(0, 90))}</span>`;
  return `<span class="cap-mini cap-ic">${icon(TYPE_ICON[e.what] || kind || 'data')}</span>`;
}
const factLine = e => (e.facts || []).slice(0, 2).map(f => L(f.value)).join(', ');
function line(e) {
  if (e.later) return tr('Va a su sitio al volver la conexión', 'It goes to its place when the connection is back');
  if (e.state === 'reading') return `<span class="h-carga">${tr('Leyendo', 'Reading')}</span>`;
  if (e.state === 'placing') return `<span class="h-carga">${tr('Guardando', 'Keeping')}</span>`;
  if (e.ask) return esc(L(e.ask.text));
  if (e.error) return `<span class="h-error">${esc(e.error)}</span>`;
  const more = (e.also || []).filter(a => a.picked).map(a => a.app_name);
  return [L(e.label), factLine(e)].filter(Boolean).map(esc).join(', ') + (more.length ? `, ${tr('y a', 'and to')} ${esc(names([...new Set(more)]))}` : '');
}
function rowOf(e, i) {
  const on = e.id === S.sel, p = e.places?.[0];
  const short = busy(e) || e.later ? '' : e.ask ? '' : p ? `<button type="button" class="h-btn h-btn-s" data-a="take" title="${esc(L(p.label))}">${esc(p.app_name)}</button>` : '';
  return `<li class="cap-f" data-id="${e.id}" ${on ? 'aria-current="true"' : ''} tabindex="${on || !S.sel && !i ? 0 : -1}">
    <div class="cap-l">${thumb(e)}<span class="cap-t"><b title="${esc(S.title[e.id] || e.title)}">${esc(S.title[e.id] || e.title)}</b><small>${line(e)}</small></span>${on ? `<button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s" data-a="more" aria-label="${tr('Más', 'More')}" title="${tr('Más', 'More')}">${icon('more')}</button>` : short}</div>${on && !busy(e) && !e.later ? detail(e) : ''}</li>`;
}
// What this device keeps until there is a connection: it is not in the Hub yet.
function queuedRow(r) {
  return `<li class="cap-f" data-q="${esc(r.id)}"><div class="cap-l"><span class="cap-mini cap-ic">${icon('moon')}</span><span class="cap-t"><b>${esc(String(r.title || '').replace(/\.(weba|m4a|ogg|heic|heif|jpe?g|png|webp|pdf)$/i, '') || tr('Algo compartido', 'Something shared'))}</b><small>${r.error ? `<span class="h-error">${esc(r.error)}</span>` : window.hoardOffline?.online ? `<span class="h-carga">${tr('Enviando', 'Sending')}</span>` : tr('Sube al volver la conexión', 'It goes up when the connection is back')}</small></span><small class="cap-h">${esc(when(r.at / 1000))}</small>${r.error ? `<button type="button" class="h-btn h-btn-s" data-a="resend">${tr('Reintentar', 'Try again')}</button>` : ''}<button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s" data-a="unsend" aria-label="${tr('Quitar', 'Remove')}" title="${tr('Quitar', 'Remove')}">${icon('x')}</button></div></li>`;
}
function detail(e) {
  const edit = (e.facts || []).filter(f => ['amount', 'price', 'due', 'date'].includes(f.key)), rest = (e.facts || []).filter(f => !edit.includes(f)), p = e.places || [], off = S.off[e.id] || {}, set = S.set[e.id] || {};
  const kept = e.ask?.rest ? `<p class="cap-ya">${tr('Ya está en', 'Already in')} ${esc(names([...new Set(e.placed.filter(x => x.state === 'done').map(x => x.app_name))]))}. ${tr('Falta esto', 'This is missing')}: ${esc(lower(L(e.also?.find(a => a.id === e.ask.options[0]?.id)?.label) || L(e.label)))}</p>` : '';
  const same = e.same?.placed?.length && !kept ? `<p class="cap-ya">${tr('Ya está en', 'Already in')} ${esc(names(e.same.placed.map(x => x.app_name)))}. <button type="button" class="h-btn h-btn-0 h-btn-s" data-a="same">${tr('Abrir', 'Open')}</button></p>` : '';
  const facts = !e.ask && (edit.length || rest.length) ? `<div class="cap-datos">${edit.map(f => `<label><span>${esc(L(f.label))}</span><input class="h-campo" data-k="${f.key}" ${['due', 'date'].includes(f.key) ? `type="date" value="${esc(set[f.key] || f.raw)}"` : `inputmode="decimal" value="${esc(set[f.key] || L(f.value))}"`}></label>`).join('')}${rest.map(f => `<span class="cap-dato"><span>${esc(L(f.label))}</span>${esc(L(f.value))}</span>`).join('')}</div>` : '';
  const also = !e.ask && e.also?.length ? `<div class="cap-tambien">${e.also.map(a => `<label><input type="checkbox" class="h-cas" data-x="${esc(a.id)}" ${(off[a.id] === undefined ? a.picked : !off[a.id]) ? 'checked' : ''}><span>${esc(L(a.label))}${a.title && a.title !== e.title ? `: ${esc(a.title)}` : ''}</span><small>${esc((a.facts || []).filter(f => ['price', 'amount', 'warranty_months', 'due'].includes(f.key)).map(f => L(f.value)).join(', '))}</small></label>`).join('')}</div>` : '';
  const key = n => small() ? '' : ` <kbd class="h-tecl">${n}</kbd>`;
  const buttons = e.ask ? e.ask.options.map((o, i) => `<button type="button" class="h-btn" data-a="answer" data-i="${i}">${esc(L(o.label))}${key(i + 1)}</button>`).join('')
    : p.slice(0, 3).map((x, i) => `<button type="button" class="h-btn ${i ? '' : 'h-btn-1'}" data-a="place" data-c="${esc(x.id)}">${esc(L(x.label))}${key(i ? i + 1 : tr('Intro', 'Enter'))}</button>`).join('');
  const n = e.pages?.ids.length, paper = n ? `<button type="button" class="h-btn ${e.pages.sure ? 'h-btn-1' : ''}" data-a="join">${tr(`Juntar las ${n} fotos en un papel`, `Make one paper of the ${n} photos`)}</button>` : '';
  return `<div class="cap-d">${kept}${same}${facts}${also}<div class="cap-b">${e.pages?.sure ? paper + buttons.replace('h-btn-1', '') : buttons + paper}<button type="button" class="h-btn h-btn-0" data-a="other" ${e.ask?.rest ? 'hidden' : ''}>${tr('Otro sitio', 'Somewhere else')}</button><button type="button" class="h-btn h-btn-0" data-a="drop">${e.ask?.rest ? tr('Dejarlo sin eso', 'Leave it without that') : tr('Descartar', 'Discard')}</button></div>${e.missing?.includes('ocr') ? `<p class="cap-ya">${tr('No se ha podido leer la foto: Kafka no contesta.', 'The photo could not be read: Kafka is not answering.')} <button type="button" class="h-btn h-btn-0 h-btn-s" data-a="again">${tr('Leer otra vez', 'Read again')}</button></p>` : ''}${e.missing?.includes('hear') ? `<p class="cap-ya">${tr('No se ha podido escuchar: Boltagon no contesta.', 'It could not be heard: Boltagon is not answering.')} <button type="button" class="h-btn h-btn-0 h-btn-s" data-a="again">${tr('Escuchar otra vez', 'Listen again')}</button></p>` : ''}</div>`;
}
function placedRow(e) {
  const done = (e.placed || []).filter(p => p.state === 'done');
  return `<li class="cap-f" data-id="${e.id}" tabindex="0"><div class="cap-l">${thumb(e)}<span class="cap-t"><b title="${esc(e.title)}">${esc(e.title)}</b><small>${tr('En', 'In')} ${esc(names([...new Set(done.map(p => p.app_name))]))}${done.some(p => p.auto) ? tr(', fue solo', ', by itself') : ''}</small></span><small class="cap-h">${esc(when(done[0]?.at || e.at))}</small>${done[0]?.uri ? `<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="open">${tr('Abrir', 'Open')}</button>` : ''}<button type="button" class="h-btn h-btn-0 h-btn-s" data-a="undo">${tr('Deshacer', 'Undo')}</button></div></li>`;
}
function habitRow(h, i) {
  const left = h.left === 1 ? tr('Una vez más y va solo', 'Once more and it goes by itself') : tr(`${h.left} veces más y va solo`, `${h.left} more times and it goes by itself`);
  return `<li class="cap-f cap-hab" data-h="${i}"><label class="cap-l"><span class="cap-t"><b>${esc(L(h.kind))}${h.who || h.how ? ` <span class="cap-q">${esc(h.who || L(h.how))}</span>` : ''}</b><small>${esc(L(h.does))}${h.alone ? '' : `. ${left}`}</small></span><small class="cap-h">${h.yes === 1 ? tr('1 vez', 'once') : tr(`${h.yes} veces`, `${h.yes} times`)}</small><input type="checkbox" class="h-int" data-a="alone" ${h.alone ? 'checked' : ''} aria-label="${tr('Va solo', 'Goes by itself')}"></label><button type="button" class="h-btn h-btn-0 h-btn-i h-btn-s" data-a="forget" aria-label="${tr('Olvidar', 'Forget')}" title="${tr('Olvidar', 'Forget')}">${icon('x')}</button></li>`;
}
function shell() {
  root.innerHTML = `<header class="cap-cab"><div class="h-tabs" role="tablist">${[['waiting', tr('Sin sitio', 'Unplaced')], ['placed', tr('Guardado', 'Kept')], ['habits', tr('Va solo', 'By itself')]].map(([id, t]) => `<button type="button" role="tab" data-tab="${id}">${t}<span class="cuenta"></span></button>`).join('')}</div>${inHub ? `<button type="button" class="h-btn h-btn-0 h-btn-i" data-a="close" aria-label="${tr('Cerrar', 'Close')}" title="${tr('Cerrar', 'Close')}">${icon('x')}</button>` : ''}</header>
  <form class="cap-entra"><textarea class="h-campo cap-escribe" rows="1" placeholder="${tr('Escribe, pega o suelta algo', 'Write, paste or drop something')}" aria-label="${tr('Capturar', 'Capture')}"></textarea>
    <button type="button" class="h-btn h-btn-0 h-btn-i" data-a="file" aria-label="${tr('Elegir archivos', 'Choose files')}" title="${tr('Elegir archivos', 'Choose files')}">${icon('folder')}</button>${small() ? `<button type="button" class="h-btn h-btn-0 h-btn-i" data-a="photo" aria-label="${tr('Hacer una foto', 'Take a photo')}">${icon('image')}</button>` : ''}
    <button type="button" class="h-btn h-btn-0 h-btn-i" data-a="voice" aria-label="${tr('Grabar una nota de voz', 'Record a voice note')}" title="${tr('Grabar una nota de voz', 'Record a voice note')}">${icon('voice')}</button>
    <button class="h-btn cap-manda" hidden>${tr('Capturar', 'Capture')}</button><input type="file" multiple hidden data-f="file"><input type="file" accept="image/*" capture="environment" hidden data-f="photo"></form>
  <div class="cap-clip" hidden></div><div class="cap-rueda"></div><footer class="cap-pie" hidden></footer>`;
}
// The PC's shortcut window shows what is on the clipboard; it is read whole, and sent, only when the person asks for it.
async function offerClip() {
  const got = await window.hoardCapture?.peek?.().catch(() => null), box = root && $('.cap-clip', root); if (!box) return;
  S.clip = got || null; box.hidden = !got; if (!got) return;
  box.innerHTML = `<span class="cap-mini ${got.thumb ? '' : 'cap-ic'}">${got.thumb ? `<img src="${esc(got.thumb)}" alt="">` : icon(got.kind === 'file' ? 'document' : 'text')}</span><span class="cap-t"><b>${tr('Del portapapeles', 'From the clipboard')}</b><small>${esc(got.text || got.name)}</small></span><button type="button" class="h-btn h-btn-s" data-a="clip">${tr('Capturar', 'Capture')} <kbd class="h-tecl">${tr('Intro', 'Enter')}</kbd></button>`;
}
async function takeClip() {
  const c = await window.hoardCapture.take().catch(() => null); S.clip = null; $('.cap-clip', root).hidden = true;
  if (c) capture(c.data ? [new File([Uint8Array.from(atob(c.data), x => x.charCodeAt(0))], c.name, {type: c.type})] : c, 'shortcut');
}
let drawn = '';
function draw() {
  if (!root) return; const editing = root.contains(document.activeElement) && document.activeElement.matches('.cap-datos input');
  for (const b of $$('[data-tab]', root)) { b.setAttribute('aria-selected', b.dataset.tab === S.tab); b.tabIndex = b.dataset.tab === S.tab ? 0 : -1; } $('[data-tab=waiting] .cuenta', root).textContent = S.counts.waiting || '';
  const waiting = S.entries.filter(e => e.state === 'waiting'), clear = waiting.filter(e => e.settled && !e.ask && e.places?.length && !e.same), foot = $('.cap-pie', root);
  const show = S.tab === 'waiting' && clear.length > 1; foot.hidden = !show; if (show) foot.innerHTML = `<button type="button" class="h-btn" data-a="all">${tr(`Llevar las ${clear.length} claras a su sitio`, `Take the ${clear.length} clear ones to their place`)}</button>`;
  if (editing) return;
  const nothing = (b, more = '') => `<div class="h-vacio"><b>${b}</b>${more}</div>`; let h = '';
  if (S.error) h = nothing(esc(S.error), `<button type="button" class="h-btn" data-a="reload">${tr('Reintentar', 'Try again')}</button>`);
  else if (S.tab === 'waiting') h = (S.entries.length || S.queue.length ? `<ul class="cap-lista">${S.queue.map(queuedRow).join('')}${S.entries.map(rowOf).join('')}</ul>` : S.loaded ? nothing(tr('Todo está en su sitio', 'Everything is in its place')) : '');
  else if (S.tab === 'placed') { if (!S.placed) { api(`${BASE}?state=placed&limit=60`).then(r => { S.placed = r.entries || []; draw(); }); return; } h = S.placed.length ? `<ul class="cap-lista">${S.placed.map(placedRow).join('')}</ul>` : nothing(tr('Aún no has guardado nada por aquí', 'Nothing kept through here yet')); }
  else { if (!S.habits) { api(BASE + '/habits').then(r => { S.habits = r.habits || []; S.after = r.after || 3; draw(); }); return; } h = S.habits.length ? `<ul class="cap-lista">${S.habits.map(habitRow).join('')}</ul>` : nothing(tr(`Lo que mandes ${S.after} veces seguidas al mismo sitio irá solo`, `What you send ${S.after} times in a row to the same place will go by itself`)); }
  if (h === drawn) return; const box = $('.cap-rueda', root), top = box.scrollTop, had = root.contains(document.activeElement) && document.activeElement.closest?.('.cap-f')?.dataset.id;
  box.innerHTML = drawn = h; box.scrollTop = top; if (had) ($(`.cap-f[data-id="${had}"]`, root) || $('.cap-f[aria-current]', root))?.focus({preventScroll: true});
}
function select(id, focus = true) { if (S.sel === id) return; S.sel = id; draw(); const n = $(`.cap-f[data-id="${id}"]`, root); if (focus) n?.focus({preventScroll: true}); n?.scrollIntoView({block: 'nearest'}); }

// -- what the hands do ----------------------------------------------------------------------------------------------
async function click(ev) {
  const b = ev.target.closest('[data-a],[data-tab]'), f = ev.target.closest('.cap-f'), id = f?.dataset.id;
  if (!b) { if (id && S.tab === 'waiting' && !ev.target.closest('input,label')) select(id); return; }
  if (b.dataset.tab) { S.tab = b.dataset.tab; if (S.tab === 'habits') S.habits = null; if (S.tab === 'placed') S.placed = null; $('.cap-rueda', root).replaceChildren(); drawn = ''; return draw(); }
  const a = b.dataset.a, e = one(id) || S.placed?.find(x => x.id === id), h = S.habits?.[f?.dataset.h];
  const q = f?.dataset.q; if (a === 'unsend' || a === 'resend') { await window.hoardOffline[a === 'unsend' ? 'drop' : 'retry'](q); return load(); }
  if (a === 'close') close(); else if (a === 'clip') takeClip(); else if (a === 'reload') load(); else if (a === 'file' || a === 'photo') $(`[data-f=${a}]`, root).click(); else if (a === 'voice') voice(b);
  else if (a === 'take') { S.sel = id; take(id); } else if (a === 'place') take(id, {choice: b.dataset.c}); else if (a === 'answer') answer(e, +b.dataset.i); else if (a === 'join') join(e.pages.ids); else if (a === 'other') elsewhere(id, b); else if (a === 'drop') drop(id);
  else if (a === 'more') menu(b, [{label: tr('Cambiar el nombre', 'Rename'), icon: 'pencil', run: () => rename(id)}, ...withNext(e), ...(e.preview ? [{label: tr('Vistazo', 'Quick look'), icon: 'eye', run: () => look(e, f)}] : []), {label: tr('Otro sitio', 'Somewhere else'), icon: 'move', run: () => elsewhere(id, $(`.cap-f[data-id="${id}"]`, root))}, '-', {label: tr('Descartar', 'Discard'), icon: 'trash', run: () => drop(id)}]);
  else if (a === 'all') takeAll(S.entries.filter(x => x.state === 'waiting' && x.settled && !x.ask && x.places?.length && !x.same)); else if (a === 'undo') undo(id); else if (a === 'open') openIt(e.placed.find(p => p.uri)); else if (a === 'same') openIt(e.same.placed[0]);
  else if (a === 'again') { const r = await api(BASE + '/restore', {id, again: true}); if (r.entry) { arrived(r.entry); draw(); follow(); } }
  else if (a === 'forget') { S.habits = (await api(BASE + '/habits', {forget: h.sig, to: h.to})).habits; draw(); }
}
// The photo under this one in the list, when only those two go together.
function withNext(e) {
  const photo = x => x?.state === 'waiting' && (x.joined || String(x.type).startsWith('image/')), next = S.entries[S.entries.indexOf(e) + 1];
  return [...(photo(e) && photo(next) ? [{label: tr(`Juntar con «${next.title}»`, `Join with “${next.title}”`), icon: 'document', run: () => join([next.id, e.id])}] : []), ...(e.joined ? [{label: tr('Separar las fotos', 'Take the photos apart'), icon: 'image', run: () => apart(e.id)}] : [])];
}
async function answer(e, i) {
  const o = e.ask?.options?.[i]; if (!o) return;
  if (o.name && !S.title[e.id]) { const v = await ask(tr('¿Qué es?', 'What is it?'), [{name: 'title', label: tr('Nombre', 'Name')}], {ok: L({es: `Añadir a ${o.app_name}`, en: `Add to ${o.app_name}`})}); if (!v?.title) return; S.title[e.id] = v.title; }
  if (!o.arg) take(e.id, {choice: o.id}); else take(e.id, o.arg === 'into' ? {choice: o.id, into: o.value} : {choice: o.id, args: {[o.arg]: o.value}});
}
async function rename(id) { const e = one(id), v = await ask(tr('Nombre', 'Name'), [{name: 'title', label: tr('Nombre', 'Name'), value: S.title[id] || e.title}], {ok: tr('Cambiar', 'Change')}); if (v?.title) { S.title[id] = v.title; draw(); } }
function look(e, from) { const g = window.hoardGestures; if (g?.preview && e.preview) g.preview({title: e.title, type: e.type, preview: e.preview}, {from}); }
const leave = () => (inHub ? close() : window.hoardCapture?.close?.());
function keys(ev) {
  if (ev.target.matches('textarea')) { if (ev.key === 'Enter' && !ev.shiftKey && !small()) { ev.preventDefault(); $('.cap-entra', root).requestSubmit(); } else if (ev.key === 'Escape') leave(); return; }
  if (ev.key === 'Escape' && !ev.target.matches('input') && (inHub || window.hoardCapture)) { ev.preventDefault(); return leave(); }
  if (ev.target.matches('[role=tab]') && /^Arrow(Left|Right)$/.test(ev.key)) { const l = $$('[role=tab]', root), t = l[(l.indexOf(ev.target) + (ev.key === 'ArrowRight' ? 1 : -1) + l.length) % l.length]; t.click(); t.focus(); return; }
  if (ev.target.matches('input[data-k]')) { if (ev.key === 'Enter') { ev.preventDefault(); ev.target.blur(); take(S.sel); } return; }
  const f = ev.target.closest('.cap-f'); if (S.tab !== 'waiting' || ev.ctrlKey || ev.metaKey || ev.altKey || !f) return;
  const list = S.entries.map(x => x.id), i = list.indexOf(S.sel), e = one(S.sel), k = ev.key; let took = true;
  if (k === 'ArrowDown' || k === 'ArrowUp') select(list[Math.max(0, Math.min(list.length - 1, i + (k === 'ArrowDown' ? 1 : -1)))]);
  else if (ev.target !== f) took = false;
  else if (k === 'Enter') { if (e?.ask) answer(e, 0); else if (e?.places?.length) take(e.id); }
  else if (/^[1-4]$/.test(k)) { if (e?.ask) answer(e, +k - 1); else if (e?.places?.[+k - 1]) take(e.id, {choice: e.places[+k - 1].id}); }
  else if (k === ' ') look(e, f); else if (k === 'x' || k === 'X' || k === 'Delete') drop(S.sel); else if (k === 'F2') rename(S.sel); else took = false;
  if (took) { ev.preventDefault(); ev.stopPropagation(); }
}
function changed(ev) {
  const t = ev.target, id = t.closest('.cap-f')?.dataset.id;
  if (t.dataset.f) { if (t.files.length) capture(t.files, t.dataset.f === 'photo' ? 'camera' : 'drop'); t.value = ''; }
  else if (t.dataset.x) (S.off[id] ||= {})[t.dataset.x] = !t.checked; else if (t.dataset.k) (S.set[id] ||= {})[t.dataset.k] = t.value;
  else if (t.dataset.a === 'alone') { const h = S.habits[t.closest('.cap-f').dataset.h]; api(BASE + '/habits', {sig: h.sig, to: h.to, direct: t.checked}).then(r => { S.habits = r.habits || S.habits; draw(); }); }
}
async function voice(b) {
  if (recorder) { recorder.stop(); return; }
  let stream; try { stream = await navigator.mediaDevices.getUserMedia({audio: true}); } catch (_) { return notice(tr('El navegador no deja usar el micrófono', 'The browser does not allow the microphone'), null, {bad: true}); }
  const parts = [], kind = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg'].find(t => MediaRecorder.isTypeSupported(t)) || '', t0 = Date.now();
  recorder = new MediaRecorder(stream, kind ? {mimeType: kind} : {}); recorder.ondataavailable = e => { if (e.data.size) parts.push(e.data); };
  const text = $('.cap-escribe', root), hint = text.placeholder, tick = setInterval(() => { text.placeholder = `${tr('Grabando', 'Recording')} ${lasts((Date.now() - t0) / 1000)}`; }, 250);
  b.setAttribute('aria-pressed', 'true'); b.setAttribute('aria-label', tr('Parar y guardar', 'Stop and keep'));
  recorder.onstop = () => {
    clearInterval(tick); stream.getTracks().forEach(t => t.stop()); text.placeholder = hint; b.removeAttribute('aria-pressed'); b.setAttribute('aria-label', tr('Grabar una nota de voz', 'Record a voice note')); const type = recorder.mimeType.split(';')[0]; recorder = null;
    if (Date.now() - t0 > 700) capture([new File(parts, `${tr('Nota de voz', 'Voice note')} ${new Date().toTimeString().slice(0, 5).replace(':', '.')}.${{'audio/webm': 'weba', 'audio/mp4': 'm4a', 'audio/ogg': 'ogg'}[type] || 'weba'}`, {type})], 'voice');
  };
  recorder.start(1000);
}
function onLine({detail: d}) {
  if (d.what === 'queued' || d.what === 'offline') return void waitingToSend().then(() => root && draw());      // what this device keeps is said without asking the Hub
  if (['sent', 'failed', 'dropped', 'online'].includes(d.what)) { clearTimeout(onLine.t); onLine.t = setTimeout(() => root && load(), 300); }
}
addEventListener('hoard-offline', onLine);
// The button pressed may be gone once this is drawn again, and the keyboard with it: Escape closes the panel from the page as well.
addEventListener('keydown', ev => { if (ev.key === 'Escape' && inHub && root && !ev.defaultPrevented && document.activeElement === document.body) { ev.preventDefault(); close(); } });
function mount(node) {
  root = node; drawn = ''; shell(); root.addEventListener('click', click); root.addEventListener('keydown', keys); root.addEventListener('change', changed);
  const text = $('.cap-escribe', root), send = $('.cap-manda', root), grow = () => { send.hidden = !text.value.trim(); text.style.height = 'auto'; text.style.height = Math.min(180, text.scrollHeight + 2) + 'px'; };
  text.addEventListener('input', grow); $('.cap-entra', root).onsubmit = ev => { ev.preventDefault(); const v = text.value.trim(); if (!v) return S.clip ? takeClip() : undefined; text.value = ''; grow(); capture({text: v}, 'paste'); };
  text.addEventListener('paste', ev => { if (ev.clipboardData?.files?.length) { ev.preventDefault(); capture(ev.clipboardData, 'paste'); } });
  draw(); return load();
}

// -- the Hub's page: a side panel, and whatever is dropped or pasted on it ----------------------------------------------------
export function open(quiet = false) {
  if (root) { if (!quiet) $('.cap-escribe', root).focus(); return; }
  if (!quiet) summoned = false;      // on a phone nothing is written until the field is pressed: the keyboard would cover what came in
  const n = el(`<aside class="cap-panel h h-suelto" role="region" aria-label="${tr('Capturar', 'Capture')}"></aside>`); document.body.append(n);
  if (!matchMedia('(prefers-reduced-motion:reduce)').matches) n.animate([{opacity: 0, transform: 'translateX(12px)'}, {opacity: 1, transform: 'none'}], {duration: 180, easing: 'cubic-bezier(.2,.8,.2,1)'});
  mount(n).then(() => { if (!quiet && !small()) (S.entries.length ? $('.cap-f[aria-current]', root) : $('.cap-escribe', root))?.focus({preventScroll: true}); }); $$('[data-hub-capture]').forEach(b => b.setAttribute('aria-expanded', 'true'));
}
export function close() { if (recorder) recorder.stop(); root?.remove(); root = null; summoned = false; $$('[data-hub-capture]').forEach(b => b.setAttribute('aria-expanded', 'false')); $('[data-hub-capture]')?.focus({preventScroll: true}); }
export const count = () => S.counts.waiting;
const FIELD = 'input,textarea,select,[contenteditable=""],[contenteditable=true],[role=textbox]';
function catchAll() {
  let frame = null, over = 0; const ours = e => { const t = [...(e.dataTransfer?.types || [])]; return !t.includes('application/x-hoard-thing') && (t.includes('Files') || t.includes('text/uri-list') || t.includes('text/plain')) && !e.target.closest?.(FIELD + ',[data-hoard-own-drop]'); };
  const hint = on => { if (on && !frame) { frame = el(`<div class="cap-marco h"><span class="h-suelto">${tr('Suelta para capturar', 'Drop to capture')}</span></div>`); document.body.append(frame); } else if (!on) { frame?.remove(); frame = null; } };
  document.addEventListener('dragover', e => { if (e.defaultPrevented || !ours(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; hint(true); clearTimeout(over); over = setTimeout(() => hint(false), 260); });
  document.addEventListener('drop', e => { hint(false); if (e.defaultPrevented || !ours(e)) return; e.preventDefault(); capture(e.dataTransfer, 'drop'); });
  document.addEventListener('paste', e => { if (e.defaultPrevented || e.target.closest?.(FIELD)) return; const d = e.clipboardData; if (!d || !(d.files.length || d.getData('text/plain').trim())) return; e.preventDefault(); capture(d, 'paste'); });
}
function palette(g) {
  g.provide?.('capture', text => [...(text.trim().length > 2 && !text.trim().startsWith('>') ? [{id: 'capture', group: {es: 'Capturar', en: 'Capture'}, title: tr(`Capturar «${text.trim().slice(0, 60)}»`, `Capture “${text.trim().slice(0, 60)}”`), icon: 'plus', always: true, weight: -2, run: () => capture({text}, 'paste')}] : []),
    {id: 'unplaced', group: {es: 'Capturar', en: 'Capture'}, title: tr('Lo que está sin sitio', 'What has no place yet'), icon: 'tray', after: S.counts.waiting ? String(S.counts.waiting) : '', keywords: 'capturar sin sitio inbox unplaced guardar', run: () => open()}]);
}
export async function hub() {
  inHub = true; window.HubCapture = {capture, open, close, count};
  if (!$('link[href="/ui/capture.css"]')) document.head.append(el('<link rel="stylesheet" href="/ui/capture.css">'));
  const spot = $('#hub-faustus'); if (spot && !$('[data-hub-capture]')) spot.before(el(`<button type="button" class="h-btn h-btn-0" data-hub-capture aria-expanded="false" aria-label="${tr('Capturar', 'Capture')}" title="${tr('Capturar', 'Capture')}">${icon('plus')}<span class="no-m">${tr('Capturar', 'Capture')}</span><span class="cuenta on"></span></button>`));
  document.addEventListener('click', e => { if (e.target.closest('[data-hub-capture]')) root ? close() : open(); });
  catchAll(); const go = () => { if (location.hash === '#capture') { history.replaceState(null, '', '#mesa'); open(); } }; addEventListener('hashchange', go); go();
  const r = await api(BASE + '/count'); if (r.ok) counts(r);
  import('/ui/desk_data.js').then(d => d.on('capture', () => { if (root) load(); else api(BASE + '/count').then(c => c.ok && counts(c)); }));
  import('/api/family/gestures.js').then(palette, () => {});
}
/** /capture: the same, alone. */
export async function page(node) {
  document.title = tr('Capturar', 'Capture'); const q = new URLSearchParams(location.search), mini = q.has('mini'); document.body.classList.toggle('cap-chica', mini); window.HubCapture = {capture, open: () => {}, count};
  await import('/api/family/offline.js').catch(() => {}); let forced = false; try { forced = !!localStorage.getItem('hub.offline'); } catch (_) { /* no storage */ }
  if (forced || !/^(localhost|127\.|\[::1\])/.test(location.hostname)) void window.hoardOffline?.register();
  if (q.get('id')) S.sel = q.get('id'); await mount(node); if (q.get('saved')) notice(tr('Guardado aquí. Sube al volver la conexión.', 'Kept here. It goes up when the connection is back.'));
  document.addEventListener('dragover', e => { if (!e.target.closest?.(FIELD)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
  document.addEventListener('drop', e => { if (e.target.closest?.(FIELD) && !e.dataTransfer.files.length) return; e.preventDefault(); capture(e.dataTransfer, 'drop'); });
  document.addEventListener('paste', e => { if (e.defaultPrevented || e.target.closest?.(FIELD)) return; e.preventDefault(); capture(e.clipboardData, 'paste'); });
  if (!q.get('id') && !small()) $('.cap-escribe', root).focus();
  import('/api/family/gestures.js').catch(() => {});
  import('/ui/stream.js').then(() => hubEvents.on('capture.waiting capture.placed', () => { clearTimeout(page.t); page.t = setTimeout(load, 250); })).catch(() => { /* it is asked for by hand */ });
  if (window.hoardCapture) { offerClip(); window.hoardCapture.onShown?.(() => { offerClip(); $('.cap-escribe', root).focus(); load(); }); }
}
