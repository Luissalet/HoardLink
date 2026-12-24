// «Versión anterior»: the photo taken of every app before a big update, and any of them back to it, code and data
// (GET /api/yesterday, docs/facets/yesterday.md).
import {api, appIcon, button, choice, dialog, el, empty, input, keep, node, notice, said, sure, text, tr, when} from '/ui/page_parts.js';

let list = null, was = '';
const WHY = {no_room: ['No cabía', 'It did not fit'], failed: ['No se pudo hacer', 'It could not be made'], missing: ['Su Spark estaba apagada', 'Its Spark was off'], planned: ['Sin acabar', 'Unfinished']};
const RESULT = {ok: ['Arranca', 'It starts'], back: ['No arrancaba: ha vuelto a la anterior', 'It did not start: it went back to the earlier one'], down: ['No arranca', 'It does not start'], skipped: ['No se ha abierto', 'Not opened'], older: ['Abierta desde antes', 'Open since before']};
const size = bytes => bytes >= 1e9 ? `${(bytes / 1e9).toLocaleString(tr('es-ES', 'en-GB'), {maximumFractionDigits: 1})} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
const PHASE = {stopping: ['Parando la app', 'Stopping the app'], preparing: ['Preparando', 'Preparing'], moving: ['Cambiando los archivos', 'Changing the files'], starting: ['Arrancando', 'Starting'], returning: ['No ha arrancado: vuelve a como estaba', 'It did not start: back as it was'], done: ['Hecho', 'Done'], failed: ['No se pudo', 'It could not be done'], cut: ['Se cortó', 'It was cut']};
export function mount(root) { list = el('div', 'pg-list'); was = ''; root.replaceChildren(list); load(); keep(root, load, 10); }
export async function load() {
  const answer = await api('/api/yesterday').catch(() => null);
  if (!answer?.ok) { list.replaceChildren(empty(said(answer))); return; }
  const signature = JSON.stringify([answer, tr('es', 'en')]); if (signature === was) return; was = signature;
  if (!answer.photo) { list.replaceChildren(empty(tr('No hay ninguna foto guardada de las aplicaciones.', 'No photo of the applications is kept.'))); return; }
  list.replaceChildren(node('div', 'tab-tools', el('span', 'hint', tr('Foto del ', 'Photo of ') + when(answer.photo.taken) + (answer.photo.expires ? tr(' · se borra el ', ' · deleted on ') + when(answer.photo.expires) : '') + (answer.photo.stored ? tr(' · ocupa ', ' · it takes ') + size(answer.photo.stored) : '')),
    button(answer.check?.running ? tr(`Abriéndolas: quedan ${answer.check.left}`, `Opening them: ${answer.check.left} left`) : tr('Abrir todas una vez', 'Open them all once'), async () => { const done = await api('/api/yesterday/check', {}); if (!done.ok) notice(done.error_es ? tr(done.error_es, done.error) : said(done), {bad: true}); was = ''; await load(); }, 'small'),
    button(tr('Borrar la foto', 'Delete the photo'), async () => { if (await sure(tr('¿Borrar la foto? Después no se puede volver a la versión anterior.', 'Delete the photo? After that nothing can go back to the earlier version.'), tr('Borrar la foto', 'Delete the photo'))) { const done = await api('/api/yesterday/delete', {confirm: true}); if (!done.ok) notice(said(done), {bad: true}); load(); } }, 'ghost danger small')),
    ...answer.apps.map(app => row(app, answer.check)));
  if (answer.check?.running) { const first = list.querySelectorAll('.tab-tools button')[0]; if (first) first.disabled = true; clearTimeout(load.soon); load.soon = setTimeout(load, 1500); }
  const asked = answer.apps.find(app => app.id === new URLSearchParams(location.hash.split('?')[1] || '').get('app'));
  if (asked && /^#hub\/yesterday\?/.test(location.hash)) { history.replaceState(null, '', '#hub/yesterday'); if (!asked.on_yesterday) ask(asked); }
}
function row(app, check) {
  const seen = check?.done?.find(one => one.app === app.id), told = check?.now === app.id ? tr('Abriéndola', 'Opening it') : seen ? tr(...RESULT[seen.result] || RESULT.skipped) : '';
  const can = ['whole', 'partial'].includes(app.state);
  return node('article', 'pg-card', node('div', 'pg-head', appIcon(app.id), node('div', 'pg-title', el('h3', '', app.name || app.id), el('small', '', !can ? tr(...(WHY[app.state] || ['Sin foto', 'No photo'])) : app.on_yesterday ? tr('Está en la versión anterior', 'It is on the earlier version') : app.changed ? tr('Ha cambiado desde la foto', 'It changed since the photo') : tr('Está igual que en la foto', 'It is as in the photo')), told ? el('small', seen?.result === 'down' ? 'err' : '', told) : null),
    can && app.on_yesterday ? button(tr('Volver a la versión nueva', 'Return to the new version'), () => back(app)) : can && app.changed ? button(tr('Volver a la versión anterior', 'Go back to the earlier version'), () => ask(app)) : null));
}
/** What was done since the photo is said before anything goes back. */
async function ask(app) {
  const known = await api(`/api/yesterday/app?wait=15&id=${encodeURIComponent(app.id)}`);
  api('/api/yesterday/seen', {id: app.id}).catch(() => {});
  dialog(app.name || app.id, (body, close) => {
    const parts = choice(tr('Qué vuelve', 'What goes back'), [['code,data', tr('El programa y los datos', 'The program and the data')], ['code', tr('Solo el programa', 'Only the program')], ['data', tr('Solo los datos', 'Only the data')]], 'code,data', () => {});
    const lost = known.lost?.lines, lines = Array.isArray(lost) ? lost : (tr('es', 'en') === 'es' ? lost?.es : lost?.en) || [];
    body.append(facts(known.app || app), lines.length ? node('div', 'pg-list', el('b', '', tr('Lo hecho desde entonces se aparta, no se borra:', 'What was done since is set aside, not deleted:')), node('ul', 'pg-steps', lines.map(line => el('li', '', text(line))))) : el('p', 'hint', known.ok ? tr('No hay nada hecho desde entonces.', 'Nothing was done since then.') : said(known)),
      parts, node('div', 'pg-actions', button(tr('Volver a la versión anterior', 'Go back to the earlier version'), () => { close(); return go(app, '/back', {app: app.id, parts: parts.value.split(',')}); }, 'primary small'), button(tr('Cancelar', 'Cancel'), close, 'ghost small')));
  });
}
/** The version it had, the one it has, whose data and what goes with it. */
function facts(app) {
  const since = app.since, rows = [[tr('La anterior', 'The earlier one'), app.then?.at ? when(app.then.at) : ''], [tr('La de ahora', 'The one now'), since?.count ? `${when(since.at)} · ${tr(`${since.count} ${since.count === 1 ? 'cambio' : 'cambios'} del programa`, `${since.count} program ${since.count === 1 ? 'change' : 'changes'}`)}` : ''], [tr('Datos de', 'Data from'), app.taken ? when(app.taken) : ''],
    [tr('Van con ella', 'Together with'), (app.modules || []).join(', ')], [tr('Por qué volvió', 'Why it went back'), app.standing?.why === 'auto' ? [tr('la nueva no arrancaba', 'the new one did not start'), app.standing.reason].filter(Boolean).join(': ') : '']].filter(([, value]) => value);
  return node('dl', 'pg-facts', rows.flatMap(([name, value]) => [el('dt', '', name), el('dd', '', value)]));
}
/** Returning to the new version: what was done on the earlier one is said first. */
async function back(app) {
  const known = await api(`/api/yesterday/app?wait=15&id=${encodeURIComponent(app.id)}`).catch(() => null), lost = known?.lost?.lines, lines = (tr('es', 'en') === 'es' ? lost?.es : lost?.en) || [];
  dialog(app.name || app.id, (body, close) => body.append(facts(known?.app || app), lines.length ? node('div', 'pg-list', el('b', '', tr('Lo hecho en esta versión se aparta, no se borra:', 'What was done on this version is set aside, not deleted:')), node('ul', 'pg-steps', lines.map(line => el('li', '', text(line))))) : el('p', 'hint', tr('No se ha hecho nada en esta versión.', 'Nothing was done on this version.')),
    node('div', 'pg-actions', button(tr('Volver a la versión nueva', 'Return to the new version'), () => { close(); return go(app, '/undo', {app: app.id}); }, 'primary small'), button(tr('Cancelar', 'Cancel'), close, 'ghost small'))));
}
async function go(app, path, sent) {
  const answer = await api('/api/yesterday' + path, sent);
  if (!answer.ok) { notice(said(answer), {bad: true}); return; }
  dialog(app.name || app.id, async body => {
    const says = el('p', '', tr('Empezando…', 'Starting…')); says.setAttribute('role', 'status'); body.append(says);
    for (let n = 0; n < 300 && answer.job; n++) {
      const said = await api('/api/yesterday/job?id=' + encodeURIComponent(answer.job.id || answer.job)).catch(() => null), job = said?.job || said, phase = job?.phase;
      if (phase) says.textContent = [tr(...(PHASE[phase] || PHASE.preparing)), text(job.error || job.note)].filter(Boolean).join('. ');
      if (['done', 'failed', 'cut'].includes(phase)) break;
      await new Promise(done => setTimeout(done, 1500));
    }
    load();
  });
}
