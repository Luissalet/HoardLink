// «Por decidir»: everything that waits for the person, from every app and every part of the Hub (GET /api/waiting), and its
// answer where it is. Below, the deliveries of the Agora with their pieces, and what is only news.
import {$, $$, api, appName, el, esc, icon, L, lang, mark, menu, notice, tr, when, write} from '/ui/desk_text.js';
import {D, on, say} from '/ui/desk_data.js';

const S = {rows: null, counts: {}, kind: '', bad: false, busy: new Set(), last: null};
let box = null, news = null, going = false, again = 0;
const quiet = new Set(['discard', 'dismiss', 'tomorrow', 'continue', 'tonight']);

export function mount(host) {
  host.replaceChildren(el('<section class="wt"></section>'), el('<div class="wt-agora"></div>'), el('<section class="hub-summary wt-news"></section>'));
  box = $('.wt', host); news = $('.wt-news', host);
  box.onclick = click; box.onkeydown = keys; box.onsubmit = e => { e.preventDefault(); const f = e.target; act(row(f), f.dataset.act, f.elements.value.value.trim()); };
  box.addEventListener('error', e => { if (e.target.tagName === 'IMG') e.target.replaceWith(el(icon('document'))); }, true);      // a picture its app no longer gives
  import('/ui/production_decisions.js').then(m => m.mount($('.wt-agora', host), '*', {hideEmpty: true}));
  window.HubSummaries?.mountHome(news, {news: true});
  draw(); load();
}
/** One reading at a time: what is asked meanwhile is read after it, and a fresh one is never lost to one that is not. */
export async function load(fresh = false) {
  if (!box?.isConnected || document.hidden) return;
  if (going) { again = Math.max(again, fresh ? 2 : 1); return; }
  going = true; const r = await api('/api/waiting?limit=300' + (fresh ? '&fresh=1' : '')); going = false;
  if (again) { const next = again === 2; again = 0; if (next) return load(true); load(); }
  S.bad = !r.ok; if (r.ok) { S.rows = r.waiting.filter(x => x.kind !== 'gate'); S.counts = r.counts; }      // the Agora's come below, with their pieces
  draw();
  if (r.ok && r.counts?.total !== undefined && D.waiting?.total !== r.counts.total) { D.waiting = {...D.waiting, ...r.counts}; say('waiting'); }      // the number beside the page's name says what the page shows
}
const row = node => S.rows?.find(x => x.id === node.closest('[data-id]')?.dataset.id);
const soon = x => x.expires && x.expires * 1000 < Date.now() + 36 * 36e5;
const kinds = () => { const m = new Map(); for (const x of S.rows || []) m.set(x.kind, {name: L(x.kind_name), n: (m.get(x.kind)?.n || 0) + 1}); return m; };

function draw() {
  if (!box) return;
  if (!S.rows) { write(box, `<p class="hint">${S.bad ? tr('No se ha podido leer lo que espera.', 'What waits could not be read.') : tr('Leyendo…', 'Reading…')}</p>`); return; }
  const k = kinds(); if (S.kind && !k.has(S.kind)) S.kind = '';
  const list = S.rows.filter(x => !S.kind || x.kind === S.kind), first = list.filter(soon), rest = list.filter(x => !soon(x));
  if (!S.rows.length) { write(box, `<p class="wt-nada">${tr('Nada espera tu decisión', 'Nothing waits for your decision')}</p>`); return; }
  const seg = k.size > 1 && S.rows.length > 5 ? `<div class="h-seg wt-seg" role="group" aria-label="${tr('Qué enseñar', 'What to show')}"><button type="button" data-kind="" aria-pressed="${!S.kind}">${tr('Todo', 'All')} ${S.rows.length}</button>${[...k].map(([id, x]) => `<button type="button" data-kind="${id}" aria-pressed="${S.kind === id}">${esc(x.name)} ${x.n}</button>`).join('')}</div>` : '';
  write(box, seg + (first.length ? `<h3>${tr('Caduca pronto', 'Expires soon')}</h3><ul>${first.map(line).join('')}</ul>` : '') + (rest.length ? `${first.length ? `<h3>${tr('Cuando quieras', 'Whenever you like')}</h3>` : ''}<ul>${rest.map(line).join('')}</ul>` : ''));
}
function line(x) {
  const main = x.actions.filter(a => !a.ask).slice(0, 1).map(a => a.id)[0], some = x.actions.slice(0, 3), more = x.actions.length > 3, ask = x.actions.find(a => a.id === S.ask?.act && x.id === S.ask.id);
  const what = L(x.text), sub = [x.kind === 'proposal' || x.kind === 'notice' ? '' : L(x.kind_name), appName(x.app_name)].filter(Boolean).join(' · ');
  return `<li class="wt-fila" data-id="${esc(x.id)}" tabindex="0" ${x.uri ? `data-hoard-thing="${esc(x.uri)}"` : ''} ${S.busy.has(x.id) ? 'aria-busy="true"' : ''}>
    <span class="wt-foto">${x.image ? `<img src="${esc(x.image)}" alt="" loading="lazy">` : icon(x.type?.split('/')[0] || {notice: 'bell', question: 'ask', capture: 'tray', night: 'moon', suggestion: 'moon', shortcut: 'bolt'}[x.kind] || 'document')}</span>
    <span class="wt-que"><b>${x.open ? `<a href="#" data-a="open">${esc(L(x.title))}</a>` : esc(L(x.title))}</b><span class="wt-dice">${esc(what === L(x.title) ? '' : what)}</span><small>${mark(x.app)}${esc(sub)}${x.expires ? `<time class="wt-fin">${tr('hasta', 'until')} ${esc(when(x.expires))}</time>` : x.at ? `<time>${esc(when(x.at))}</time>` : ''}</small></span>
    <span class="wt-actos">${ask ? '' : some.map(a => `<button type="button" class="h-btn h-btn-s ${quiet.has(a.id) ? 'h-btn-0' : a.id === main ? 'wt-si' : ''}" data-act="${esc(a.id)}">${esc(L(a.label))}</button>`).join('') + (more ? `<button type="button" class="h-btn h-btn-0 h-btn-s h-btn-i" data-a="more" aria-label="${tr('Más', 'More')}">${icon('more')}</button>` : '') + (x.actions.length || !x.open ? '' : `<button type="button" class="h-btn h-btn-s" data-a="open">${tr('Abrir', 'Open')}</button>`)}</span>
    ${ask ? form(x, ask) : ''}</li>`;
}
function form(x, a) {
  const options = a.ask.options || [], id = 'wt-' + x.id.replace(/\W/g, '');
  const field = options.length ? `<select class="h-sel" name="value" id="${id}">${options.map(o => { const v = o?.value ?? o?.id ?? o; return `<option value="${esc(v)}">${esc(L(o?.label ?? o))}</option>`; }).join('')}</select>` : `<input class="h-campo" name="value" id="${id}" required autocomplete="off">`;
  return `<form class="wt-pide" data-act="${esc(a.id)}"><label for="${id}">${esc(L(a.ask.label))}</label>${field}<button class="h-btn h-btn-s h-btn-1">${esc(L(a.label))}</button><button type="button" class="h-btn h-btn-0 h-btn-s" data-a="leave">${tr('Cancelar', 'Cancel')}</button></form>`;
}

function click(e) {
  const b = e.target.closest('button,a'); if (!b) return;
  if (b.dataset.kind !== undefined) { S.kind = b.dataset.kind; return draw(); }
  const x = row(b); if (!x) return;
  if (b.dataset.a === 'open') { e.preventDefault(); return open(x); }
  if (b.dataset.a === 'leave') { S.ask = null; return draw(); }
  if (b.dataset.a === 'more') return menu(b, x.actions.slice(3).map(a => ({label: L(a.label), run: () => act(x, a.id)})));
  if (b.type !== 'submit' && b.dataset.act) act(x, b.dataset.act);
}
function keys(e) {
  const li = e.target.closest('.wt-fila'); if (!li || e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input,select')) return;
  const all = $$('.wt-fila', box), at = all.indexOf(li), x = row(li), k = e.key.toLowerCase();
  if (k === 'arrowdown' || k === 'arrowup') { e.preventDefault(); all[at + (k === 'arrowdown' ? 1 : -1)]?.focus(); return; }
  if (e.target !== li) return;
  const pick = {a: x.actions[0]?.id, x: x.actions.find(a => a.id === 'discard' || a.id === 'dismiss')?.id}[k];
  if (pick) { e.preventDefault(); act(x, pick, undefined, all[at + 1]?.dataset.id || all[at - 1]?.dataset.id); } else if (k === 'z' && S.last) { e.preventDefault(); back(); } else if (k === 'enter') { e.preventDefault(); open(x); }
}
function open(x) {
  if (!x.open) return;
  if (x.open.startsWith('#') || x.open.startsWith('/')) { location.href = x.open; return; }
  if (window.hoardGestures?.openThing) window.hoardGestures.openThing({uri: x.open, app: x.app, title: L(x.title)}); else window.HubOpenUri?.open(x.open);
}
async function act(x, id, value, then) {
  const a = x?.actions.find(y => y.id === id); if (!a || S.busy.has(x.id)) return;
  if (a.ask && (value === undefined || value === '')) { S.ask = {id: x.id, act: id}; draw(); $('.wt-pide [name=value]', box)?.focus(); return; }
  S.busy.add(x.id); draw();
  const r = await api('/api/waiting/act', {id: x.id, action: id, ...(value !== undefined ? {value} : {})});
  S.busy.delete(x.id); S.ask = null;
  if (!r.ok) { notice(L(r.error) || tr('No se ha podido. Sigue esperando aquí.', 'It could not be done. It still waits here.'), null, {bad: true}); return load(true); }
  S.rows = S.rows.filter(y => y !== x); draw(); say('answered');
  S.last = a.undo ? {x, undo: a.undo} : null;
  notice(`${L(a.label)}: ${L(x.title)}`, a.undo ? {label: tr('Deshacer', 'Undo'), run: back} : null);
  ($$('.wt-fila', box).find(n => n.dataset.id === then) || (then !== undefined && $('.wt-fila', box)))?.focus?.();
  load(true);
}
async function back() {
  const l = S.last; if (!l) return; S.last = null;
  const r = await api(l.undo.path, l.undo.body);
  notice(r.ok ? `${tr('Vuelve a esperar', 'It waits again')}: ${L(l.x.title)}` : L(r.error) || tr('No se ha podido deshacer', 'It could not be undone'), null, {bad: !r.ok}); load(true);
}
on('waiting', () => load());
