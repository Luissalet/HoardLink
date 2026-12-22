// The voices of the person: how each one writes, where it came from, and a new one from the texts they choose.
import {$, api, dayName, dayOf, esc, notice, num, tr} from '/ui/desk_text.js';
import {genreName, genreOptions, go} from '/ui/prose_page.js';

const TEXTS = 'document,text,page';
let host = null, more = {}, rows = [], on = null;
export async function showVoices(box, options) {
  host = box; more = options; on = options.pick || on;
  host.innerHTML = '<div class="pr-voces"><nav class="pr-lista"></nav><section class="pr-voz" aria-live="polite"></section></div>';
  await load();
}
async function load(pick) {
  rows = await more.changed();
  if (pick) on = pick;
  if (on !== 'new' && !rows.some(v => v.id === on)) on = rows[0]?.id || 'new';
  $('.pr-lista', host).innerHTML = rows.map(v => `<button type="button" class="h-fila" data-id="${esc(v.id)}" aria-pressed="${v.id === on}"><span class="h-crece">${esc(v.name || v.id)}</span><small>${genreName(v.genre)}</small></button>`).join('') + `<button type="button" class="h-fila" data-id="new" aria-pressed="${on === 'new'}"><span class="h-crece">${tr('Nueva voz', 'New voice')}</span></button>`;
  $('.pr-lista', host).onclick = e => { const b = e.target.closest('[data-id]'); if (b) { on = b.dataset.id; load(); } };
  if (on === 'new') form(); else detail(rows.find(v => v.id === on));
}
async function detail(v) {
  const box = $('.pr-voz', host), told = await api(`/api/prose/voices/${encodeURIComponent(v.id)}/brief?examples=3`);
  if (on !== v.id) return;
  const lines = String(told.text || '').split('\n').filter(l => l.startsWith('- ')).map(l => l.slice(2)), passages = [...String(told.text || '').matchAll(/<<<\n([\s\S]*?)\n>>>/g)].map(m => m[1]);
  box.innerHTML = `<h2>${esc(v.name || v.id)}</h2><p class="pr-dato">${genreName(v.genre)}, ${num(v.words)} ${tr('palabras de', 'words from')} ${num(v.texts)} ${v.texts === 1 ? tr('texto', 'text') : tr('textos', 'texts')}${v.made ? ', ' + dayName(dayOf(v.made)).toLowerCase() : ''}</p>
    ${v.words < 20000 ? `<p class="pr-dato">${tr('Con menos de 20.000 palabras los ejemplos sirven y las medidas orientan.', 'With under 20,000 words the examples are useful and the measures only a hint.')}</p>` : ''}
    <ul>${lines.map(l => `<li>${esc(l)}</li>`).join('')}</ul>${passages.length ? `<h3>${tr('Así escribe', 'This is how it reads')}</h3>${passages.map(p => `<blockquote>${esc(p)}</blockquote>`).join('')}` : ''}
    <div class="pr-hace" style="margin:0"><button type="button" class="h-btn" data-usa>${tr('Repasar un texto con esta voz', 'Go over a text with this voice')}</button><button type="button" class="h-btn h-btn-0" data-fuera>${tr('Olvidar', 'Forget it')}</button></div>`;
  $('[data-usa]', box).onclick = () => go('text', v.id);
  $('[data-fuera]', box).onclick = async () => {
    const whole = await api(`/api/prose/voices/${encodeURIComponent(v.id)}`), got = await api(`/api/prose/voices/${encodeURIComponent(v.id)}/delete`, {});
    if (!got.ok) return more.said(got.error, true);
    on = null; await load();
    notice(tr('Olvidada', 'Forgotten'), {label: tr('Deshacer', 'Undo'), run: async () => { await api('/api/prose/voices', {id: v.id, profile: whole.voice, source: v.source}); load(v.id); }});
  };
}
function form() {
  const box = $('.pr-voz', host), chosen = new Map();
  box.innerHTML = `<form class="pr-form"><h2>${tr('Nueva voz', 'New voice')}</h2>
    <label class="h-dato"><span>${tr('Nombre', 'Name')}</span><input class="h-campo" name="name" required maxlength="60" placeholder="${tr('Informes', 'Reports')}"></label>
    <label class="h-dato"><span>${tr('Qué escribe', 'What it writes')}</span><select class="h-sel" name="genre">${genreOptions('report')}</select></label>
    <input class="h-campo" type="search" name="q" placeholder="${tr('Buscar textos tuyos en las apps', 'Search the apps for texts of yours')}" aria-label="${tr('Buscar textos', 'Search texts')}">
    <div class="pr-cosas" role="group" aria-label="${tr('Textos', 'Texts')}"></div>
    <textarea class="h-campo" name="text" placeholder="${tr('O pega aquí textos tuyos', 'Or paste texts of yours here')}" aria-label="${tr('Textos pegados', 'Pasted texts')}"></textarea>
    <p class="pr-dato">${tr('Solo lo que hayas escrito tú. Se calcula en este equipo.', 'Only what you wrote yourself. It is worked out on this machine.')}</p>
    <div><button class="h-btn">${tr('Calcular la voz', 'Work out the voice')}</button></div></form>`;
  const f = $('form', box), list = $('.pr-cosas', box);
  const search = async () => {
    const got = await api(`/api/things?type=${encodeURIComponent(TEXTS)}&limit=60&q=${encodeURIComponent(f.q.value.trim())}`), found = (got.things || []).filter(t => !chosen.has(t.uri));
    const row = (t, yes) => `<label><input type="checkbox" class="h-cas" value="${esc(t.uri)}" ${yes ? 'checked' : ''}><span>${esc(t.title || t.uri)}</span><small>${esc(t.app_name || t.app || '')}</small></label>`;
    list.innerHTML = [...chosen.values()].map(t => row(t, true)).join('') + found.map(t => row(t, false)).join('');
    list.hidden = !list.innerHTML;
    list.onchange = e => { const t = found.find(x => x.uri === e.target.value) || chosen.get(e.target.value); if (e.target.checked) chosen.set(t.uri, t); else chosen.delete(t.uri); };
  };
  f.q.oninput = () => { clearTimeout(search.t); search.t = setTimeout(search, 250); };
  f.onsubmit = async e => {
    e.preventDefault();
    const b = $('button', f); b.disabled = true; more.said(tr('Calculando', 'Working it out'));
    const got = await api('/api/prose/voices', {name: f.name.value.trim(), genre: f.genre.value, uris: [...chosen.keys()], texts: f.text.value.trim() ? [f.text.value] : []});
    b.disabled = false; more.said('');
    if (!got.ok) return more.said(/enough text/.test(got.error || '') ? tr('Hay muy poco texto para sacar una voz', 'There is too little text to work out a voice') : got.error || '', true);
    if (got.failed?.length) notice(tr(`${got.failed.length} no se han podido leer`, `${got.failed.length} could not be read`), null, {bad: true});
    load(got.id);
  };
  search();
}
