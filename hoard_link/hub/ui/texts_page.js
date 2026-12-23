// «Textos y voces»: what makes a text read as if a machine had written it, with its fix, and the voices others write in
// (POST /api/prose/check, docs/facets/prose.md).
import {api, button, choice, dialog, difference, el, empty, field, heading, input, node, notice, said, sure, text, tr, when} from '/ui/page_parts.js';

const GENRES = [['general', 'Cualquier texto', 'Any text'], ['novel', 'Narrativa', 'Fiction'], ['mail', 'Correo', 'Mail'], ['report', 'Informe', 'Report'], ['essay', 'Ensayo', 'Essay'], ['diary', 'Diario', 'Diary'], ['docs', 'Documentación', 'Documentation'], ['ui', 'Texto de una pantalla', 'Text of a screen']];
let voices = [], area = null, result = null, voiceList = null, genre = 'general', voice = '', bar = null;
export function mount(root) {
  area = input('textarea', area?.value || '', {rows: 9, placeholder: tr('Pega aquí el texto', 'Paste the text here')}); area.setAttribute('aria-label', tr('Texto', 'Text'));
  result = el('div', 'pg-list'); voiceList = el('div', 'pg-list'); bar = el('div', 'pg-actions');
  root.replaceChildren(node('div', 'pg-list', node('label', 'pg-field', area), bar, result), node('div', 'pg-section', heading(tr('Voces', 'Voices')), voiceList));
  load(); fromAddress();
}
async function fromAddress() {
  const uri = new URLSearchParams((/^#hub\/prose\?(.*)$/.exec(location.hash) || [])[1] || '').get('uri');
  if (!uri) return;
  const answer = await api('/api/prose/text', {uri});
  if (answer.ok) { area.value = answer.text; check(); } else notice(said(answer), {bad: true});
}
export async function load() {
  const kept = await api('/api/prose/voices');
  voices = kept.voices || [];
  bar.replaceChildren(button(tr('Revisar', 'Check'), check, 'primary small'), choice(tr('Qué es', 'What it is'), GENRES.map(([id, es, en]) => [id, tr(es, en)]), genre, value => { genre = value; }),
    ...(voices.length ? [choice(tr('Voz', 'Voice'), [['', tr('Sin voz', 'No voice')], ...voices.map(one => [one.id, one.name])], voice, value => { voice = value; })] : []), button(tr('Escribirlo otra vez', 'Write it again'), rewrite));
  voiceList.replaceChildren(...voices.map(one => node('article', 'pg-card', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.name), el('small', '', [tr(...(GENRES.find(([id]) => id === one.genre) || GENRES[0]).slice(1)), one.texts ? tr(`${one.texts} textos`, `${one.texts} texts`) : '', when(one.updated || one.at)].filter(Boolean).join(' · '))),
    node('div', 'pg-actions', button(tr('Cómo escribe', 'How it writes'), () => brief(one), 'ghost small'), button(tr('Comparar con el texto', 'Compare with the text'), () => compare(one), 'ghost small'),
      button(tr('Borrar', 'Delete'), async () => { if (await sure(tr(`¿Borrar la voz «${one.name}»?`, `Delete the voice “${one.name}”?`), tr('Borrar', 'Delete'))) { const answer = await api(`/api/prose/voices/${encodeURIComponent(one.id)}/delete`, {}); if (!answer.ok) notice(said(answer), {bad: true}); load(); } }, 'ghost danger small'))))),
    node('div', 'pg-actions', button(tr('Nueva voz', 'New voice'), create)));
}
const needed = () => { if (area.value.trim()) return true; area.focus(); return false; };
async function check() {
  if (!needed()) return;
  const answer = await api('/api/prose/check', {text: area.value, genre, ...(voice ? {voice} : {})});
  if (!answer.ok) { result.replaceChildren(el('p', 'err', said(answer))); return; }
  const verdict = {clean: tr('Suena a persona.', 'It sounds like a person.'), short: tr('Es corto para asegurarlo.', 'It is short to be sure.')}[answer.verdict] || (answer.findings.length ? tr('Suena a escrito por una máquina.', 'It sounds written by a machine.') : tr('Suena a persona.', 'It sounds like a person.'));
  const marked = el('div', 'pg-diff'); let at = 0;
  for (const one of answer.findings) if (one.start >= at) { marked.append(area.value.slice(at, one.start), el('mark', '', area.value.slice(one.start, one.end))); at = one.end; }
  marked.append(area.value.slice(at));
  result.replaceChildren(node('article', 'pg-card', el('b', '', `${verdict} ${answer.findings.length ? tr(`${answer.findings.length} sitios que mirar.`, `${answer.findings.length} places to look at.`) : ''}`), answer.findings.length ? marked : null,
    node('ul', 'pg-lines', answer.findings.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', `«${one.quote}»`), el('span', '', text(one.why)), el('small', '', text(one.hint))), button(tr('Ir al sitio', 'Go to it'), () => { area.focus(); area.setSelectionRange(one.start, one.end); }, 'ghost small'))))),
    answer.findings.length ? node('div', 'pg-actions', button(tr('Arreglar lo mecánico', 'Fix what is mechanical'), async () => { const fixed = await api('/api/prose/fix', {text: area.value, genre}); if (!fixed.ok) { notice(said(fixed), {bad: true}); return; } if (!fixed.applied.length) { notice(tr('Lo que queda pide tu criterio.', 'What is left needs your judgement.')); return; } offer(fixed.text); }, 'small')) : null));
}
function offer(next) {
  result.replaceChildren(node('article', 'pg-card', difference(area.value, next), node('div', 'pg-actions', button(tr('Quedarme con este', 'Keep this one'), () => { area.value = next; check(); }, 'primary small'), button(tr('Dejarlo como estaba', 'Leave it as it was'), () => result.replaceChildren(), 'ghost small'))));
}
async function rewrite() {
  if (!needed()) return;
  result.replaceChildren(empty(tr('Escribiendo…', 'Writing…')));
  const answer = await api('/api/prose/rewrite', {text: area.value, genre, ...(voice ? {voice} : {})});
  if (!answer.ok) { result.replaceChildren(el('p', 'err', said(answer))); return; }
  if (answer.text === area.value) result.replaceChildren(empty(text(answer.note) || tr('No hay una versión mejor.', 'There is no better version.'))); else offer(answer.text);
}
async function brief(one) {
  const answer = await api(`/api/prose/voices/${encodeURIComponent(one.id)}/brief`);
  dialog(one.name, body => body.append(el('div', 'pg-diff', answer.ok ? text(answer.brief || answer.text) : said(answer))));
}
async function compare(one) {
  if (!needed()) return;
  const answer = await api(`/api/prose/voices/${encodeURIComponent(one.id)}/compare`, {text: area.value});
  dialog(one.name, body => body.append(answer.ok ? node('div', 'pg-list', el('b', '', text(answer.says) || (answer.match !== undefined ? tr(`Se parece en un ${Math.round(answer.match * 100)} %`, `${Math.round(answer.match * 100)}% alike`) : '')), node('ul', 'pg-steps', (answer.differences || answer.notes || []).map(row => el('li', '', text(row.text || row.why || row))))) : el('p', 'err', said(answer))));
}
function create() {
  dialog(tr('Nueva voz', 'New voice'), (body, close) => {
    const name = input('text', '', {required: true, maxLength: 80}), texts = input('textarea', '', {required: true, rows: 10, placeholder: tr('Uno o varios textos suyos. Separa cada uno con una línea de ---', 'One or more of their texts. Put a line of --- between them')});
    const form = el('form', 'pg-list'), save = el('button', 'primary small', tr('Crear la voz', 'Create the voice'));
    form.append(field(tr('Nombre', 'Name'), name), field(tr('Textos', 'Texts'), texts), node('div', 'pg-actions', save));
    form.onsubmit = async event => { event.preventDefault(); save.disabled = true; const answer = await api('/api/prose/voices', {name: name.value.trim(), genre, texts: texts.value.split(/^---+$/m).map(one => one.trim()).filter(Boolean)}); save.disabled = false; if (!answer.ok) { notice(said(answer), {bad: true}); return; } close(); load(); };
    body.append(form);
  });
}
