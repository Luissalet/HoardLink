/* What the Apps page keeps behind «…»: everything that is not done every day. What stops things asks first, and says what
   stays without them. */
import {$, tr, menu, ask} from '/ui/desk_text.js';

const apps = () => window.hubSnapshot?.()?.apps || [];
const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;

/** Whether everything is to be stopped (app.js asks, whoever pressed it). */
export async function stopAll() {
  const n = apps().filter(a => ['running', 'starting'].includes(a.state)).length;
  return !!await ask(tr('¿Parar todo?', 'Stop everything?'), [], {ok: tr('Parar todo', 'Stop all'), danger: true,
    text: tr(`Se ${n === 1 ? 'para' : 'paran'} ${many(n, 'app', 'apps')}, Faustus y los servicios. Las apps no vuelven hasta que las arranques.`, `${many(n, 'app stops', 'apps stop')}, and so do Faustus and the services. The apps stay stopped until you start them.`)});
}

/** The same for the Hub itself: away from its computer there is no way to start it again. */
export const server = action => action === 'restart'
  ? ask(tr('¿Reiniciar el Hub?', 'Restart the Hub?'), [], {ok: tr('Reiniciar', 'Restart'), text: tr('Vuelve solo en menos de un minuto. Las apps siguen en marcha.', 'It comes back by itself in less than a minute. The apps keep running.')})
  : ask(tr('¿Detener el Hub?', 'Stop the Hub?'), [], {ok: tr('Detener', 'Stop'), danger: true, text: tr('Te quedas sin él también en el móvil, y solo se arranca desde el PC: con su icono o al entrar en Windows. Las apps siguen en marcha.', 'It goes from the phone too, and only starts from the PC: with its icon or when you sign in to Windows. The apps keep running.')});

export function more(at) {
  const list = apps(), up = list.filter(a => a.state === 'running').length, press = id => () => $(id).click(), busy = $('#btn-stop-all').disabled;
  const back = window.hubRestore, old = window.hubYesterday;
  menu(at, [
    {label: tr('Arrancar todo', 'Start all'), icon: 'play', disabled: busy, run: press('#btn-start-all')},
    {label: tr('Parar todo', 'Stop all'), icon: 'stop', detail: list.length ? tr(`${up} en marcha`, `${up} running`) : '', disabled: busy, danger: true, run: press('#btn-stop-all')},
    {label: tr('Reescanear las carpetas', 'Read the folders again'), icon: 'folder', run: press('#btn-rescan')},
    '-',
    old && {label: tr('Versiones de ayer', "Yesterday's versions"), icon: 'undo', run: old.list},
    back && {label: tr('Restaurar las apps al iniciar', 'Restore the apps at startup'), icon: 'clock', detail: back.on ? tr('Sí', 'Yes') : tr('No', 'No'), run: back.toggle},
    back?.said && {label: tr('Último restaurado', 'Last restore'), icon: 'list', detail: back.said, run: back.show},
    back?.server && '-',
    back?.server && {label: tr('Reiniciar Hub', 'Restart Hub'), icon: 'bolt', run: () => back.change('restart')},
    back?.server && {label: tr('Detener Hub', 'Stop Hub'), icon: 'x', danger: true, run: () => back.change('stop')},
  ]);
}
