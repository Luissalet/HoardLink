// The page of prose: a text of the person on its sheet, what reads as written by a machine at its margin, and their voices.
import {$, api, el, esc, notice, num, tr, L} from '/ui/desk_text.js';
import {showVoices} from '/ui/prose_voices.js';

const GENRES = [['mail', 'Correo', 'Mail'], ['report', 'Informe', 'Report'], ['essay', 'Artículo', 'Article'], ['novel', 'Novela', 'Fiction'], ['diary', 'Diario', 'Diary'], ['docs', 'Documentación', 'Documentation'], ['ui', 'Interfaz', 'Interface'], ['general', 'Otro texto', 'Another text']];
if (!$('link[href="/ui/prose.css"]')) document.head.append(el('<link rel="stylesheet" href="/ui/prose.css">'));
const keep = {get: k => { try { return sessionStorage.getItem('prosa.' + k) || ''; } catch (_) { return ''; } }, set: (k, v) => { try { sessionStorage.setItem('prosa.' + k, v); } catch (_) { /* this page only */ } }};
const S = {view: 'text', text: keep.get('text'), genre: keep.get('genre') || 'mail', voice: keep.get('voice'), voices: [], marks: [], on: null, left: new Set(), far: null, seq: 0, changes: null};
export const genreName = g => { const row = GENRES.find(x => x[0] === g); return row ? tr(row[1], row[2]) : g; };
export const genreOptions = now => GENRES.map(([id, es, en]) => `<option value="${id}" ${id === now ? 'selected' : ''}>${tr(es, en)}</option>`).join('');
let host = null, body = null, seen = null, asked = null;
const say = (text, bad = false) => { const box = $('.pr-dice', host); if (!box) return; box.textContent = text; box.classList.toggle('mal', bad); };
const field = () => $('.pr-hoja textarea', host), under = () => $('.pr-bajo', host), part = name => $('.pr-' + name, host);
export const context = () => ({active_objects: asked ? [asked] : [], view: {section: 'prose', part: S.view, genre: S.genre, voice: S.voice || null, marks: S.marks.length}});

/** The place of the page in the Hub: #hub/prose, with ?uri= the text of a thing and ?voice= one of the voices. */
export async function show(box) {
  if (host !== box) {
    host = box;
    host.innerHTML = `<div class="pr h"><div class="pr-herr"><div class="h-seg pr-vista" role="group" aria-label="${tr('Qué ver', 'What to see')}"></div><div class="pr-util"></div><span class="pr-dice" role="status"></span></div><div class="pr-cuerpo"></div></div>`;
    body = part('cuerpo');
    await loadVoices();
    if (S.voice && !S.voices.some(v => v.id === S.voice)) S.voice = '';
  }
  if (location.hash === seen) return;
  const first = seen === null, q = new URLSearchParams((/\?(.*)$/.exec(location.hash) || [])[1] || ''); seen = location.hash;
  if (GENRES.some(g => g[0] === q.get('genre'))) S.genre = q.get('genre');
  if (q.get('uri')) { const got = await api('/api/prose/text', {uri: q.get('uri')}); if (got.ok) { S.text = got.text; S.left.clear(); asked = q.get('uri'); go('text'); } else { go('text'); say(got.error || '', true); } }
  else if (q.get('voice')) { S.pick = q.get('voice'); go('voices'); } else if (first) go(S.view);
}

// -- the view -----------------------------------------------------------------------------------------------------------------
function tabs() {
  part('vista').innerHTML = [['text', tr('Repasar', 'Go over')], ['voices', tr('Voces', 'Voices')]].map(([id, name]) => `<button type="button" data-v="${id}" aria-pressed="${S.view === id}">${name}</button>`).join('');
  part('vista').onclick = e => { const b = e.target.closest('[data-v]'); if (b) go(b.dataset.v); };
}
export function go(view, voice) {
  S.view = view; if (voice !== undefined) { S.voice = voice; keep.set('voice', voice); const own = S.voices.find(v => v.id === voice); if (own) S.genre = own.genre; }
  tabs(); say('');
  if (view === 'voices') { clear(); part('util').innerHTML = ''; showVoices(body, {pick: S.pick, said: say, changed: loadVoices}); S.pick = null; } else drawText();
}
async function loadVoices() { const got = await api('/api/prose/voices'); S.voices = got.voices || []; return S.voices; }

// -- the text -----------------------------------------------------------------------------------------------------------------
function drawText() {
  part('util').innerHTML = `<select class="h-sel pr-clase" aria-label="${tr('Qué es', 'What it is')}">${genreOptions(S.genre)}</select>
    <select class="h-sel pr-cual" aria-label="${tr('Con qué voz', 'In which voice')}"><option value="">${tr('Sin comparar con una voz', 'Not held against a voice')}</option>${S.voices.map(v => `<option value="${esc(v.id)}" ${v.id === S.voice ? 'selected' : ''}>${esc(v.name || v.id)}</option>`).join('')}</select>
    <b class="pr-cuenta"></b><span class="h-crece"></span><button type="button" class="h-btn pr-arreglos" hidden></button><button type="button" class="h-btn pr-otra" disabled>${tr('Reescribir', 'Rewrite')}</button><button type="button" class="h-btn pr-copiar" disabled>${tr('Copiar', 'Copy')}</button>`;
  body.innerHTML = `<div class="pr-mesa"><div class="pr-hoja"><div class="pr-bajo" aria-hidden="true"></div><textarea spellcheck="true" aria-label="${tr('El texto', 'The text')}" placeholder="${tr('Pega aquí un texto', 'Paste a text here')}"></textarea></div><aside class="pr-margen" aria-label="${tr('Marcas', 'Marks')}"></aside></div><div class="pr-pie h-suelto" hidden></div>`;
  field().value = S.text;
  field().addEventListener('input', () => { const was = S.text; S.text = field().value; keep.set('text', S.text); S.on = null; S.marks = moved(S.marks, was, S.text); paint(); later(); });
  field().addEventListener('click', () => { const at = field().selectionStart, mark = field().selectionEnd === at && S.marks.find(m => at >= m.start && at <= m.end); if (mark) choose(mark.key, false); });
  part('clase').onchange = e => { S.genre = e.target.value; keep.set('genre', S.genre); check(); };
  part('cual').onchange = e => { S.voice = e.target.value; keep.set('voice', S.voice); check(); };
  part('arreglos').onclick = () => { fix(S.marks.filter(m => m.fix)); };
  part('copiar').onclick = async () => { try { await navigator.clipboard.writeText(S.text); notice(tr('Copiado', 'Copied')); } catch (_) { say(tr('El navegador no deja copiar. Selecciona el texto y pulsa Ctrl C', 'The browser does not allow copying. Select the text and press Ctrl C'), true); } };
  part('otra').onclick = rewrite;
  check();
}
const later = () => { clearTimeout(later.t); later.t = setTimeout(check, 500); };
/** Positions come in characters; the page counts in UTF-16. */
const units = text => { if (!/[\ud800-\udbff]/.test(text)) return n => n; const at = []; let u = 0; for (const c of text) { at.push(u); u += c.length; } at.push(u); return n => at[Math.min(n, at.length - 1)]; };
async function check() {
  const text = S.text, mine = ++S.seq;
  for (const id of ['otra', 'copiar']) part(id).disabled = !text.trim();
  if (!text.trim()) { S.marks = []; S.far = null; return paint(); }
  const [seen, far] = await Promise.all([api('/api/prose/check', {text, genre: S.genre, voice: S.voice || undefined, min: 'check'}), S.voice ? api(`/api/prose/voices/${encodeURIComponent(S.voice)}/compare`, {text}) : null]);
  if (mine !== S.seq || !field()) return;
  if (!seen.ok) return say(seen.error || tr('No se ha podido leer', 'It could not be read'), true);
  say('');
  const u = units(text), tail = n => { while (n > 0 && /\s/.test(text[n - 1])) n--; return n; }, taken = [], counts = new Map();
  S.marks = [];
  for (const f of [...seen.findings].sort((x, y) => (y.grade === 'fault') - (x.grade === 'fault') || y.weight - x.weight || x.start - y.start)) {
    const start = u(f.start), end = tail(u(f.end));
    if (end <= start || taken.some(([a, b]) => a < end && start < b)) continue;
    taken.push([start, end]);
    const same = `${f.id}|${f.quote}|${text.slice(Math.max(0, start - 20), start)}`, times = (counts.get(same) || 0) + 1, key = `${same}|${times}`; counts.set(same, times);
    if (!S.left.has(key)) S.marks.push({key, start, end, why: f.why, hint: f.hint, strong: f.grade === 'fault', fix: f.fix && {start: u(f.fix.start), end: u(f.fix.end), text: f.fix.text}, line: text.lastIndexOf('\n', start - 1)});
  }
  S.marks.sort((x, y) => x.start - y.start);
  S.far = far && far.ok && far.verdict !== 'short' ? far : null;
  if (!S.marks.some(m => m.key === S.on)) S.on = null;
  paint();
}

// -- marks: painted on a copy of the text that lies under the one being written ------------------------------------------------
function range(start, end) {
  const node = under().firstChild, r = new Range();
  if (!node || end > node.data.length) return null;
  r.setStart(node, start); r.setEnd(node, end); return r;
}
/** The marks while one types: those before the change stay, those after go with their words, those touched go away. */
function moved(marks, was, now) {
  let a = 0, z = 0; const most = Math.min(was.length, now.length), by = now.length - was.length;
  while (a < most && was[a] === now[a]) a++;
  while (z < most - a && was[was.length - 1 - z] === now[now.length - 1 - z]) z++;
  const shift = m => ({...m, start: m.start + by, end: m.end + by, fix: m.fix && {...m.fix, start: m.fix.start + by, end: m.fix.end + by}});
  return marks.flatMap(m => m.end <= a ? [m] : m.start >= was.length - z ? [shift(m)] : []);
}
const clear = () => { for (const name of ['prosa', 'prosa-falta', 'prosa-esta']) CSS.highlights?.delete(name); };
function paint() {
  under().textContent = S.text + '\n';
  const sets = {prosa: [], 'prosa-falta': [], 'prosa-esta': []}, live = S.marks.filter(m => S.text.slice(m.start, m.end) && range(m.start, m.end));
  for (const m of live) { const r = range(m.start, m.end); sets[m.strong ? 'prosa-falta' : 'prosa'].push(r); if (m.key === S.on) sets['prosa-esta'].push(r.cloneRange()); }
  if (CSS.highlights) for (const [name, list] of Object.entries(sets)) CSS.highlights.set(name, new Highlight(...list));
  const fixes = S.marks.filter(m => m.fix).length, says = S.far && {near: tr('suena a esa voz', 'sounds like that voice'), off: tr('se aparta de esa voz', 'leaves that voice'), far: tr('no suena a esa voz', 'does not sound like that voice')}[S.far.verdict];
  part('cuenta').textContent = !S.text.trim() ? '' : [S.marks.length ? num(S.marks.length) + ' ' + (S.marks.length === 1 ? tr('marca', 'mark') : tr('marcas', 'marks')) : tr('Nada que señalar', 'Nothing to point at'), says].filter(Boolean).join(', ');
  part('cuenta').title = S.far ? S.far.traits.map(t => t.why).join('\n') : '';
  part('arreglos').hidden = fixes < 2; part('arreglos').textContent = tr(`Conservar los ${fixes} arreglos`, `Keep the ${fixes} fixes`);
  margin();
}
const buttons = m => `<div class="pr-hace">${m.fix ? `<button type="button" class="h-btn h-btn-s" data-do="keep">${tr('Conservar', 'Keep')} <kbd class="h-tecl">A</kbd></button>` : ''}<button type="button" class="h-btn h-btn-s h-btn-0" data-do="leave">${tr('Descartar', 'Discard')} <kbd class="h-tecl">X</kbd></button></div>`;
const change = m => !m.fix ? '' : m.fix.text ? `<small>${tr('Quedaría', 'It would read')}: <q>${esc(m.fix.text.trim())}</q></small>` : `<small>${tr('Se quita', 'It goes')}</small>`;
function margin() {
  const side = part('margen'), foot = part('pie'), lines = new Map();
  for (const m of S.marks) lines.set(m.line, [...lines.get(m.line) || [], m]);
  const rows = [...lines.values()].map(list => { const own = list.find(m => m.key === S.on); return {m: own || list[0], more: list.length - 1, on: !!own}; });
  side.innerHTML = rows.map(({m, more, on}, i) => `<div class="pr-nota" data-i="${i}" ${on ? 'data-esta' : ''}><button type="button" ${on ? 'aria-current="true"' : ''}>${esc(m.why)}${on && m.hint ? ' ' + esc(m.hint) : ''}${more ? `<small>${more === 1 ? tr('y otra en este párrafo', 'and one more in this paragraph') : tr(`y otras ${more} en este párrafo`, `and ${more} more in this paragraph`)}</small>` : ''}</button>${on ? change(m) + buttons(m) : ''}</div>`).join('');
  const top = side.getBoundingClientRect().top, notes = [...side.children], want = rows.map(({m}) => { const r = range(m.start, Math.min(m.end, m.start + 1)); return r ? r.getBoundingClientRect().top - top : 0; }), pos = [], here = Math.max(0, rows.findIndex(r => r.on));
  if (rows.length) {
    pos[here] = want[here];
    for (let i = here + 1; i < rows.length; i++) pos[i] = Math.max(want[i], pos[i - 1] + notes[i - 1].offsetHeight + 10);
    for (let i = here - 1; i >= 0; i--) pos[i] = Math.min(want[i], pos[i + 1] - notes[i].offsetHeight - 10);
    let floor = 0; for (let i = 0; i < rows.length; i++) { pos[i] = Math.max(pos[i], floor); floor = pos[i] + notes[i].offsetHeight + 10; notes[i].style.top = pos[i] + 'px'; }
    side.style.height = floor + 'px';
  }
  side.onclick = e => { const n = e.target.closest('.pr-nota'); if (!n) return; const m = rows[n.dataset.i].m, does = e.target.closest('[data-do]')?.dataset.do; if (does) act(m, does); else choose(m.key, true); };
  const own = S.marks.find(m => m.key === S.on);
  foot.hidden = !own; if (own) { foot.innerHTML = `${esc(own.why)} ${esc(own.hint || '')}${change(own)}${buttons(own)}`; foot.onclick = e => { const does = e.target.closest('[data-do]')?.dataset.do; if (does) act(own, does); }; }
}
function choose(key, scroll = true) {
  S.on = key; paint();
  const m = S.marks.find(x => x.key === key), r = m && scroll && range(m.start, m.end)?.getBoundingClientRect();
  if (r && (r.top < 150 || r.bottom > innerHeight - 90)) (body.scrollHeight > body.clientHeight + 1 ? body : window).scrollBy({top: r.top - innerHeight / 2, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
}
const step = by => { if (!S.marks.length) return; const at = S.marks.findIndex(m => m.key === S.on); choose(S.marks[at < 0 ? (by > 0 ? 0 : S.marks.length - 1) : (at + by + S.marks.length) % S.marks.length].key); };
/** Written as typing is, so that Ctrl Z takes it back. */
function fix(list) {
  field().focus({preventScroll: true});
  for (const m of [...list].sort((x, y) => y.fix.start - x.fix.start)) {
    field().setSelectionRange(m.fix.start, m.fix.end);
    if (m.fix.text) document.execCommand('insertText', false, m.fix.text); else document.execCommand('delete');
  }
  field().blur(); S.text = field().value; keep.set('text', S.text); clearTimeout(later.t); check();
}
function act(m, does) {
  const at = S.marks.indexOf(m), next = S.marks[at + 1] || S.marks[at - 1];
  if (does === 'keep') { if (!m.fix) return; S.on = null; fix([m]); } else { S.left.add(m.key); S.marks.splice(at, 1); S.on = next?.key || null; paint(); notice(tr('Descartada', 'Discarded'), {label: tr('Deshacer', 'Undo'), run: () => { S.left.delete(m.key); check(); }}); }
}
addEventListener('keydown', e => {
  if (S.view !== 'text' || !field() && !S.changes || !host?.offsetParent || e.ctrlKey || e.metaKey || e.isComposing || document.querySelector('[aria-modal=true]')) return;
  const typing = !!e.target.closest?.('input,textarea,select,[contenteditable]:not([contenteditable=false])'); if (typing !== e.altKey) return;
  const now = S.changes, own = S.marks.find(m => m.key === S.on), run = now ? {KeyJ: () => now.step(1), KeyK: () => now.step(-1), KeyA: () => now.choose(false), KeyX: () => now.choose(true)}[e.code] : {KeyJ: () => step(1), KeyK: () => step(-1), KeyA: () => own && act(own, 'keep'), KeyX: () => own && act(own, 'leave')}[e.code];
  if (run) { e.preventDefault(); run(); }
});
addEventListener('resize', () => { if (S.view === 'text' && host?.offsetParent && field()) paint(); });

// -- written again by the family's model --------------------------------------------------------------------------------------
async function rewrite() {
  const button = part('otra'), text = S.text; button.disabled = true; say(tr('Escribiendo', 'Writing'));
  const got = await api('/api/prose/rewrite', {text, genre: S.genre, voice: S.voice || undefined});
  if (!field()) return; button.disabled = false;
  if (!got.ok) { part('dice').title = got.error || ''; return say(!got.error || got.code ? tr('El modelo no contesta ahora', 'The model is not answering now') : got.error, true); }
  say('');
  if (!got.changed) return notice(tr('El modelo lo deja como está', 'The model leaves it as it is'));
  const {compare, merge} = await import('/api/family/compare.js'), result = compare(text, got.text);
  S.changes = {before: text, after: got.text, result, no: new Set(), at: 0};
  clear();
  const list = el('<div class="pr-cambios"></div>'), done = keepIt => { S.changes = null; if (keepIt !== null) { S.text = keepIt; keep.set('text', keepIt); } drawText(); };
  const draw = () => { list.innerHTML = result.changes.map((c, i) => `<div class="pr-cambio" data-id="${esc(c.id)}" ${S.changes.no.has(c.id) ? 'data-no' : ''} ${i === S.changes.at ? 'data-esta' : ''}><small>${esc(L(c.label))}</small><p>${typeof c.before === 'string' && c.before ? `<del>${esc(c.before)}</del> ` : ''}${typeof c.after === 'string' && c.after ? `<ins>${esc(c.after)}</ins>` : ''}</p><div class="h-seg" role="group"><button type="button" data-si aria-pressed="${!S.changes.no.has(c.id)}">${tr('Conservar', 'Keep')}</button><button type="button" data-no aria-pressed="${S.changes.no.has(c.id)}">${tr('Descartar', 'Discard')}</button></div></div>`).join(''); };
  list.onclick = e => { const row = e.target.closest('.pr-cambio'), b = e.target.closest('button'); if (!row || !b) return; S.changes.at = [...list.children].indexOf(row); S.changes.choose(b.hasAttribute('data-no')); };
  S.changes.choose = no => { S.changes.no[no ? 'add' : 'delete'](result.changes[S.changes.at].id); draw(); };
  S.changes.step = by => { S.changes.at = (S.changes.at + by + result.changes.length) % result.changes.length; draw(); list.children[S.changes.at].scrollIntoView({block: 'nearest'}); };
  draw();
  part('mesa').replaceChildren(list);
  part('util').innerHTML = `<b>${esc(L(result.summary)) || tr('Otra redacción', 'Another wording')}</b><span class="h-crece"></span><button type="button" class="h-btn h-btn-0 pr-no">${tr('Descartar todo', 'Discard all')}</button><button type="button" class="h-btn pr-si">${tr('Dejarlo así', 'Leave it like this')}</button>`;
  part('no').onclick = () => done(null);
  part('si').onclick = () => done(S.changes.no.size ? merge(S.changes.before, S.changes.after, result.changes.map(c => c.id).filter(id => !S.changes.no.has(id))) : S.changes.after);
}

