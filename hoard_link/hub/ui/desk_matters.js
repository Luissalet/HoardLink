// «En qué andas» on the Desk: the matters the Hub works out from what is used together (/api/matters, docs/commons/coming-back.md),
// to look at one alone and to correct it: its name, its things, joined with another, pinned, closed or opened again.
import {api, button, choice, dialog, el, empty, field, input, many, node, notice, said, text, tr} from '/ui/page_parts.js';

export async function edit(body, message, reload) {
  const answer = await api('/api/matters/edit', body).catch(() => null);
  if (!answer?.ok) { notice(said(answer), {bad: true}); return null; }
  notice(message, answer.undo ? {label: tr('Deshacer', 'Undo'), run: async () => { const back = await api('/api/matters/undo', {undo: answer.undo}).catch(() => null); if (!back?.ok) notice(said(back), {bad: true}); await reload(); }} : {});
  await reload(); return answer;
}
/** `state`: {matters, closed}; `act`: {filter(id), on, reload, project(title, uris)}. */
export function strip(state, act) {
  if (!state.matters.length && !state.closed.length) return '';
  return node('article', 'pg-card', node('div', 'pg-head', node('div', 'pg-title', el('h3', '', tr('En qué andas', 'What you are busy with'))), button(tr('Corregir', 'Correct'), () => correct(state, act), 'ghost small')),
    state.matters.length ? node('div', 'pg-actions', state.matters.map(one => {
      const made = button(one.name, () => act.filter(act.on === one.id ? '' : one.id), 'chip btn' + (act.on === one.id ? ' on' : ''));
      made.setAttribute('aria-pressed', String(act.on === one.id)); made.append(' ', el('span', 'hint', one.due ? text(one.due.when) : one.waiting ? tr(`${one.waiting} por decidir`, `${one.waiting} to decide`) : String(one.things)));
      made.title = many(one.things, 'cosa', 'cosas', 'thing', 'things') + (one.due ? ` · ${text(one.due.title)}` : ''); return made;
    })) : el('p', 'hint', tr('Ahora ninguno abierto.', 'None is open now.')));
}
function correct(state, act) {
  dialog(tr('Asuntos', 'Matters'), (body, close) => {
    const go = run => async () => { close(); await run(); };
    body.append(state.matters.length ? node('ul', 'pg-lines', state.matters.map(one => {
      const name = input('text', one.name, {maxLength: 80}); name.setAttribute('aria-label', tr('Nombre', 'Name'));
      name.onchange = () => name.value.trim() && edit({id: one.id, name: name.value.trim()}, tr('Nombre cambiado', 'Renamed'), act.reload);
      const others = state.matters.filter(row => row.id !== one.id);
      return node('li', '', node('div', 'pg-title', name, el('small', '', many(one.things, 'cosa', 'cosas', 'thing', 'things'))), node('div', 'pg-actions',
        others.length ? choice(tr('Juntar con', 'Join with'), [['', tr('Juntar con…', 'Join with…')], ...others.map(row => [row.id, row.name])], '', id => { const other = others.find(row => row.id === id); if (other) go(() => edit({id: one.id, merge: id}, tr(`«${other.name}» está ahora en «${one.name}»`, `“${other.name}” is now in “${one.name}”`), act.reload))(); }) : null,
        button(one.pinned ? tr('Dejar de fijar', 'Unpin') : tr('Fijar arriba', 'Pin on top'), go(() => edit({id: one.id, pin: !one.pinned}, one.pinned ? tr('Ya no está fijo', 'Not pinned any more') : tr('Fijado', 'Pinned'), act.reload)), 'ghost small'),
        one.project || !one.uris?.length ? null : button(tr('Hacerlo proyecto', 'Make it a project'), go(() => act.project(one.name, one.uris)), 'ghost small'),
        button(tr('Cerrar el asunto', 'Close the matter'), go(async () => { if (act.on === one.id) act.filter(''); await edit({id: one.id, close: true}, tr(`«${one.name}» cerrado. Sus cosas se quedan.`, `“${one.name}” closed. Its things stay.`), act.reload); }), 'ghost small')));
    })) : empty(tr('Ninguno abierto.', 'None is open.')),
    ...state.closed.length ? [el('b', '', tr('Cerrados', 'Closed')), node('ul', 'pg-lines', state.closed.slice(0, 12).map(one => node('li', '', node('div', 'pg-line', el('span', '', one.name), button(tr('Reabrir', 'Open again'), go(() => edit({id: one.id, close: false}, tr(`«${one.name}» vuelve a estar abierto`, `“${one.name}” is open again`), act.reload)), 'small')))))] : []);
  });
}
/** Which matter some things are of: another, none or a new one. */
export function chooser(state, uris, act, close, suggested = '') {
  const now = state.matters.find(one => uris.every(uri => one.uris?.includes(uri)));
  return field(tr('Asunto', 'Matter'), choice(tr('Asunto', 'Matter'), [['', tr('Ninguno', 'None')], ...state.matters.map(one => [one.id, one.name]), ['+', tr('Nuevo…', 'New…')]], now?.id || '', async id => {
    close(); const one = state.matters.find(row => row.id === id);
    if (id === '+') { ask(suggested, name => edit({name, add: uris}, tr(`Asunto «${name}» creado`, `Matter “${name}” created`), act.reload)); return; }
    if (one) await edit({id, add: uris}, tr(`Ahora en «${one.name}»`, `Now in “${one.name}”`), act.reload); else if (now) await edit({id: now.id, remove: uris}, tr(`Fuera de «${now.name}»`, `Out of “${now.name}”`), act.reload);
  }));
}
function ask(value, then) {
  dialog(tr('Asunto nuevo', 'New matter'), (body, close) => {
    const words = input('text', value, {maxLength: 80, required: true}), form = el('form', 'pg-dialog-body'); form.append(field(tr('Nombre', 'Name'), words), node('div', 'pg-actions', el('button', 'primary small', tr('Crear', 'Create'))));
    form.onsubmit = async event => { event.preventDefault(); if (await then(words.value.trim())) close(); }; body.append(form); setTimeout(() => words.select(), 0);
  });
}
