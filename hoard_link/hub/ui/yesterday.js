// Yesterday's version of an app: what would be left behind, going back, returning, and how it goes (facet yesterday).
// open(id) shows one app and list() every app of the photo. The Apps page and the front page's warnings use them.
import {$, $$, api, appName, el, esc, icon, L, mark, notice, num, tr, when, whenLong} from '/ui/desk_text.js';

if (!document.querySelector('link[href="/ui/yesterday.css"]')) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = '/ui/yesterday.css'; document.head.append(l); }

const PHASES = {stopping: ['Parando la app', 'Stopping the app'], preparing: ['Guardando lo de ahora', 'Setting aside what there is now'], moving: ['Cambiando la versión', 'Changing the version'],
  starting: ['Arrancando', 'Starting'], returning: ['No ha ido bien: dejándolo como estaba', 'It did not work: putting it back as it was'], running: ['Cambiando la versión en la Spark', 'Changing the version on the Spark']};
const ORDER = ['stopping', 'preparing', 'moving', 'starting'];
const PARTS = [['', ['Todo', 'Everything']], ['code', ['Solo el programa', 'Only the program']], ['data', ['Solo los datos', 'Only the data']]];
export const size = n => n >= 1e9 ? num(n / 1e9, 1) + ' GB' : num(Math.max(1, n / 1e6), 0) + ' MB';
export const NONE = {no_room: ['No cabía', 'It did not fit'], failed: ['No se pudo hacer', 'It could not be made'], missing: ['Su Spark estaba apagada', 'Its Spark was off'], planned: ['Sin acabar', 'Not finished']};
const said = r => tr(r.error_es || r.error, r.error) || tr('No se ha podido', 'It could not be done');
const plain = s => s.replace(/^[\w.]*?(\w+(?:Error|Exception)): /, '');
let shut = null;

function sheet(title) {
  shut?.();
  const w = el(`<div class="mz-dlg ay h"><div class="h-velo"></div><div class="h-dialogo h-suelto" role="dialog" aria-modal="true" aria-label="${esc(title)}" tabindex="-1"><h2>${esc(title)}</h2><div class="ay-rueda"></div><div class="h-pie"></div></div></div>`);
  const back = document.activeElement;
  const close = () => { if (!w.isConnected) return; w.remove(); shut = null; back?.isConnected && back.focus?.(); if (/^#hub\/apps\?versions?=/.test(location.hash)) history.replaceState(history.state, '', '#hub/apps'); };
  w.addEventListener('keydown', e => { if (e.key === 'Escape') close(); e.stopPropagation(); });
  $('.h-velo', w).onclick = close;
  document.body.append(w); $('.h-dialogo', w).focus({preventScroll: true});
  shut = close;
  return {w, close, title: t => { $('h2', w).textContent = t; $('.h-dialogo', w).setAttribute('aria-label', t); }, body: $('.ay-rueda', w), foot(...buttons) { $('.h-pie', w).replaceChildren(...buttons); }};
}
const button = (label, run, kind = '') => { const b = el(`<button type="button" class="h-btn ${kind}">${esc(label)}</button>`); b.onclick = () => run(b); return b; };
const fact = (name, value) => `<div class="h-dato"><span>${esc(name)}</span><span>${value}</span></div>`;

/** One app: the version it had and the one it has, what is not in the other one, and the button. */
export async function open(id) {
  const d = sheet(tr('Versión de ayer', "Yesterday's version"));
  d.body.innerHTML = `<p class="h-carga">${tr('Leyendo', 'Reading')}</p>`;
  d.foot(button(tr('Cerrar', 'Close'), d.close));
  const r = await api('/api/yesterday/app?id=' + encodeURIComponent(id));
  if (!d.w.isConnected) return;
  if (!r.ok) { d.body.innerHTML = `<p class="t2">${esc(said(r))}</p>`; return; }
  api('/api/yesterday/seen', {id: r.app.id});
  if (r.app.running) return follow(d, r.app, r.app.running.id, r.app.running.what);
  draw(d, r);
}

function draw(d, r) {
  const a = r.app, name = appName(a.name), standing = a.on_yesterday, job = a.standing || {};
  let parts = '';
  d.title(standing ? tr(`${name} está en la versión de ayer`, `${name} is on yesterday's version`) : tr(`${name}: volver a la versión de ayer`, `${name}: go back to yesterday's version`));
  const since = r.app.since, facts = [];
  if (standing && job.why === 'auto' && job.reason) facts.push(fact(tr('Por qué', 'Why'), `${tr('La nueva no arrancaba', 'The new one did not start')}<small class="ay-causa">${esc(plain(job.reason))}</small>`));
  if (a.then?.at) facts.push(fact(tr('La de ayer', "Yesterday's"), esc(whenLong(a.then.at))));
  if (!standing && since?.count) facts.push(fact(tr('La de ahora', 'The one now'), `${esc(whenLong(since.at))} <small>${esc(tr(`${num(since.count)} ${since.count === 1 ? 'cambio' : 'cambios'} del programa`, `${num(since.count)} program ${since.count === 1 ? 'change' : 'changes'}`))}</small>`));
  if (a.taken && !standing) facts.push(fact(tr('Datos de', 'Data from'), esc(whenLong(a.taken))));
  if (a.modules?.length) facts.push(fact(tr('Van con ella', 'Together with'), esc(a.modules.map(appName).join(', '))));
  d.body.innerHTML = `${facts.join('')}${a.changed === false && !standing ? `<p class="t2">${tr('El programa es el mismo que ayer: solo volverían sus datos.', 'The program is the same as yesterday: only its data would go back.')}</p>` : ''}
    <section class="ay-lista" aria-live="polite"><h3>${standing ? tr('Hecho en esta versión, y se guarda aparte', 'Done on this version, and set aside') : tr('Se guarda aparte y deja de verse', 'Set aside and out of sight')}</h3><div class="ay-que"><p class="h-carga">${tr('Comparando con la foto', 'Comparing with the photo')}</p></div></section>
    ${standing ? '' : `<div class="h-seg" role="group" aria-label="${tr('Qué vuelve', 'What goes back')}">${PARTS.map(([k, t]) => `<button type="button" data-p="${k}" aria-pressed="${k === ''}">${tr(...t)}</button>`).join('')}</div><p class="t3 ay-nota"></p>`}`;
  const go = button(standing ? tr('Volver a la nueva', 'Return to the new one') : tr('Volver a la de ayer', "Go back to yesterday's"), async b => {
    b.disabled = true; b.setAttribute('aria-busy', 'true');
    const said_ = await api('/api/yesterday/' + (standing ? 'undo' : 'back'), {app: a.id, ...(parts ? {parts: [parts]} : {})});
    if (!said_.ok) { b.disabled = false; b.removeAttribute('aria-busy'); return error(d, said(said_)); }
    if (said_.already) return open(a.id);
    follow(d, a, said_.job, said_.what);
  }, 'h-btn-1');
  d.foot(button(tr('Cancelar', 'Cancel'), d.close), go);
  const note = () => {
    const box = $('.ay-nota', d.w); if (!box) return;
    const until = r.photo?.expires ? tr(`Hasta el ${when(r.photo.expires)} puedes volver a la nueva.`, `Until ${when(r.photo.expires)} you can return to the new one.`) : '';
    if (a.id === 'hub') { box.innerHTML = esc(tr('El Hub de ayer no tiene esta página. Para volver al nuevo:', "Yesterday's Hub does not have this page. To return to the new one:")) + ` <code>python "${esc((r.photo?.root || '') + (/\\/.test(r.photo?.root) ? '\\' : '/'))}run.py" deshaz hub</code>`; return; }
    box.textContent = parts === 'code' && r.lost?.fits === false ? tr('La de ayer no entiende los datos de ahora: si no arranca, se queda la nueva.', "Yesterday's does not understand the data of now: if it does not start, the new one stays.") : until;
  };
  for (const b of $$('[data-p]', d.w)) b.onclick = () => { parts = b.dataset.p; $$('[data-p]', d.w).forEach(o => o.setAttribute('aria-pressed', String(o === b))); $('.ay-lista', d.w).classList.toggle('fuera', parts === 'code'); note(); };
  note();
  (async () => {
    let seen = r;
    for (let n = 0; !seen.lost && n < 8 && d.w.isConnected; n++) seen = await api(`/api/yesterday/app?id=${encodeURIComponent(a.id)}&wait=15`);
    const box = $('.ay-que', d.w); if (!box) return;
    r.lost = seen.lost;
    const lost = seen.lost, lines = lost?.lines?.[tr('es', 'en')];
    box.innerHTML = !lost ? `<p class="t2">${tr('Aún no se sabe. Puedes volver igual.', 'It is not known yet. You can go back all the same.')}</p>` : !lost.ok ? `<p class="t2">${esc(said(lost))}</p>` : lines?.length
      ? `<ul>${lines.map(line => { const [head, ...rest] = line.split(': '); return `<li>${rest.length ? `<b>${esc(head[0].toUpperCase() + head.slice(1))}</b> ${esc(rest.join(': '))}` : esc(line)}</li>`; }).join('')}</ul>` : `<p class="t2">${standing ? tr('Nada', 'Nothing') : tr('Nada: no se ha hecho nada desde la foto', 'Nothing: nothing was done since the photo')}</p>`;
    note();
  })();
}

function error(d, text, log) {
  $('.ay-mal', d.w)?.remove();
  const box = el(`<div class="ay-mal" role="alert"><p class="h-error">${esc(text)}</p>${log?.length ? `<details><summary>${tr('Lo que dijo', 'What it said')}</summary><pre></pre></details>` : ''}</div>`);
  if (log?.length) $('pre', box).textContent = log.join('\n');
  d.body.append(box); box.scrollIntoView({block: 'nearest'});
}

/** A change under way. The dialog can be closed: it goes on, and a notice says how it ended. */
async function follow(d, a, job, what) {
  const name = appName(a.name), back = what === 'back';
  d.title(back ? tr(`${name} vuelve a la versión de ayer`, `${name} goes back to yesterday's version`) : tr(`${name} vuelve a la versión nueva`, `${name} returns to the new version`));
  d.body.innerHTML = '<div class="h-prog"></div><p class="t2 ay-paso" role="status"></p>';
  d.foot(button(tr('Cerrar', 'Close'), d.close));
  let missed = 0;
  for (;;) {
    const r = await api('/api/yesterday/job?id=' + encodeURIComponent(job)), j = r.job || {};
    if (a.id === 'hub' && r.http === 404) return location.reload();       // it is yesterday's Hub who answers
    if (!r.ok) { if (++missed > 90) return d.w.isConnected && error(d, said(r)); } else {
      missed = 0;
      if (d.w.isConnected) { $('.ay-paso', d.w).textContent = tr(...(PHASES[j.phase] || PHASES.stopping)); $('.h-prog', d.w)?.style.setProperty('--v', j.phase === 'done' ? 1 : (ORDER.indexOf(j.phase) + 1) / 5 || .5); }
      if (['done', 'failed', 'cut'].includes(j.phase)) {
        dispatchEvent(new CustomEvent('hub:version', {detail: {app: a.id}}));
        if (j.phase === 'done') {
          d.close();
          const warned = j.warnings?.length ? tr('. Alguna dependencia no se ha podido poner en su versión', '. Some package could not be put on its version') : '';
          return notice((back ? tr(`${name} está en la versión de ayer`, `${name} is on yesterday's version`) : tr(`${name} está en la versión nueva`, `${name} is on the new version`)) + warned, back ? {label: tr('Volver a la nueva', 'Return to the new one'), run: () => open(a.id)} : null);
        }
        const text = L(j.error) || (j.phase === 'cut' ? tr('Se ha cortado a mitad. Al abrirla, vuelve a quedar como estaba.', 'It was cut half way. When it is opened, it is left as it was.') : tr('No se ha podido', 'It could not be done'));
        if (!d.w.isConnected) return notice(`${name}: ${text}`, {label: tr('Ver', 'See'), run: () => open(a.id)}, {bad: true});
        d.title(back ? tr(`${name} sigue en la versión nueva`, `${name} stays on the new version`) : tr(`${name} sigue en la versión de ayer`, `${name} stays on yesterday's version`));
        d.body.replaceChildren(); error(d, text, j.log);
        return d.foot(button(tr('Cerrar', 'Close'), d.close), button(tr('Repetir', 'Try again'), () => open(a.id)));
      }
    }
    await new Promise(done => setTimeout(done, 700));
  }
}

const stateOf = a => a.running ? tr('Cambiando', 'Changing') : a.unsure ? tr('Por confirmar', 'To be confirmed') : a.on_yesterday ? tr('En la de ayer', "On yesterday's") : NONE[a.state] ? tr(...NONE[a.state]) : a.changed ? '' : tr('Sin cambios', 'No changes');
const RESULT = {ok: ['Arranca', 'It starts'], back: ['Ha vuelto a la de ayer', "It went back to yesterday's"], down: ['No arranca', 'It does not start'], skipped: ['No se ha abierto', 'Not opened'], older: ['Abierta desde antes', 'Open since before']};

/** Every app of the photo, Faustus and the Hub too; opening them all once; and removing the photo. */
export async function list() {
  const d = sheet(tr('Versiones de ayer', "Yesterday's versions"));
  const paint = r => {
    if (!d.w.isConnected) return;
    if (!r.ok || !r.apps?.length) { d.body.innerHTML = `<p class="t2">${esc(r.ok ? tr('No hay foto de las apps', 'There is no photo of the apps') : said(r))}</p>`; return d.foot(button(tr('Cerrar', 'Close'), d.close)); }
    const c = r.check, done = new Map((c?.done || []).map(x => [x.app, x]));
    d.body.innerHTML = `<p class="t3">${r.photo ? esc(tr(`${whenLong(r.photo.taken)}. Ocupa ${size(r.photo.stored || 0)} y se borra el ${when(r.photo.expires)}.`, `${whenLong(r.photo.taken)}. It takes ${size(r.photo.stored || 0)} and is deleted on ${when(r.photo.expires)}.`)) : ''}</p>`;
    for (const a of [...r.apps].sort((x, y) => y.on_yesterday - x.on_yesterday || appName(x.name).localeCompare(appName(y.name)))) {
      const seen = done.get(a.id), row = el(`<button type="button" class="h-fila">${mark(a.id)}<span class="h-crece">${esc(appName(a.name))}</span><small class="${seen?.result === 'down' ? 'h-error' : ''}">${esc(c?.now === a.id ? tr('Abriendo', 'Opening') : seen && !a.on_yesterday ? tr(...RESULT[seen.result]) : stateOf(a))}</small>${icon('right')}</button>`);
      row.disabled = !!NONE[a.state]; row.onclick = () => open(a.id); d.body.append(row);
    }
    const all = button(c?.running ? tr(`Quedan ${c.left}`, `${c.left} left`) : tr('Abrir todas una vez', 'Open them all once'), async () => { const s = await api('/api/yesterday/check', {}); if (!s.ok) return error(d, said(s)); load(); });
    all.disabled = !!c?.running;
    d.foot(...(r.photo ? [button(tr('Borrar la foto', 'Delete the photo'), () => remove(d, r), 'h-btn-0 ay-borra')] : []), all, button(tr('Cerrar', 'Close'), d.close));
    if (c?.running) setTimeout(load, 1500);
  };
  const load = async () => { const top = d.body.scrollTop; paint(await api('/api/yesterday?fresh=1')); d.body.scrollTop = top; };
  d.body.innerHTML = `<p class="h-carga">${tr('Leyendo', 'Reading')}</p>`; d.foot(button(tr('Cerrar', 'Close'), d.close));
  load();
}

function remove(d, r) {
  const on = r.apps.filter(a => a.on_yesterday).map(a => appName(a.name));
  d.title(tr('Borrar la foto', 'Delete the photo'));
  d.body.innerHTML = `<p class="t2">${esc(tr(`Libera ${size(r.photo.stored || 0)}. Después no se podrá volver a la versión de ayer.`, `It frees ${size(r.photo.stored || 0)}. After that there is no going back to yesterday's version.`))}</p>${on.length ? `<p class="t2">${esc(tr(`Se queda lo de ${on.join(', ')}, que está en la de ayer.`, `What belongs to ${on.join(', ')} stays: it is on yesterday's.`))}</p>` : ''}`;
  d.foot(button(tr('Cancelar', 'Cancel'), list), button(tr('Borrar', 'Delete'), async b => {
    b.disabled = true;
    const s = await api('/api/yesterday/delete', {confirm: true});
    if (!s.ok) { b.disabled = false; return error(d, s.away?.length ? tr(`${s.away.join(', ')} no contesta: su parte se borra cuando vuelva.`, `${s.away.join(', ')} does not answer: its part is deleted when it is back.`) : said(s)); }
    d.close(); dispatchEvent(new CustomEvent('hub:version', {detail: {}})); notice(tr('Foto borrada', 'Photo deleted'));
  }, 'h-btn-x h-lleno'));
}
