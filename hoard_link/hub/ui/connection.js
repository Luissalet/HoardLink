// The Hub's page without a connection: on a phone it installs the worker, and anywhere it says what is still to be sent.
import '/api/family/offline.js';
import {$, el, esc, menu, notice, tr, when} from '/ui/desk_text.js';

const off = window.hoardOffline, here = /^(localhost|127\.|\[::1\])/.test(location.hostname);
let left = [], draw = () => {}, away = !off.online;
const WHAT = [
  [/^\/api\/(proposals|night\/(deliveries|suggestion)|comeback)\//, 'Una decisión', 'A decision', 'ok'],
  [/^\/api\/night\/queue/, 'Para esta noche', 'For tonight', 'moon'],
  [/^\/(api\/)?capture/, 'Algo que has guardado', 'Something you kept', 'plus'],
  [/^\/api\/tray/, 'La bandeja', 'The tray', 'tray'],
  [/^\/api\/(desk|matters)/, 'Un cambio en la mesa', 'A change on the desk', 'shelves'],
  [/^\/api\/summary/, 'Un aviso resuelto', 'A notice settled', 'bell'],
  [/^\/api\/agenda/, 'Un cambio en la agenda', 'A change in the calendar', 'deadline'],
];
const what = row => { const w = WHAT.find(([p]) => p.test(row.url)); return {label: row.title || (w ? tr(w[1], w[2]) : tr('Un cambio', 'A change')), icon: w?.[3] || 'note'}; };
async function count() { left = await off.waiting().catch(() => []); show(); }
// A phone has no status bar: it says it next to the title.
function show() {
  draw();
  const short = line(true), at = $('#m-line');
  if (!short) return at?.remove();
  const b = at || el('<button type="button" id="m-line" class="h-btn h-btn-0 h-btn-s solo-m"></button>');
  b.textContent = short; b.onclick = () => open(b);
  if (!at) $('#bar h1')?.after(b);
}

/** What the status bar says: nothing while there is a Hub and nothing waits. */
export function line(short = false) {
  const wait = left.filter(r => !r.error).length, bad = left.length - wait;
  if (short) return [off.online ? '' : tr('Sin conexión', 'No connection'), wait && off.online ? tr(`${wait} por enviar`, `${wait} to send`) : wait || '', bad ? tr(`${bad} sin hacer`, `${bad} not done`) : ''].filter(Boolean).join(' · ');
  const text = [off.online ? '' : tr('Sin conexión', 'No connection'), wait ? tr(`${wait} por enviar`, `${wait} to send`) : '', bad ? tr(bad === 1 ? '1 sin hacer' : `${bad} sin hacer`, `${bad} not done`) : ''].filter(Boolean).join(' · ');
  return text ? `<button type="button" class="${off.online && !bad ? '' : 'toca'}" data-e="off">${esc(text)}</button>` : '';
}
export function open(at) {
  menu(at, [
    ...left.map(r => ({...what(r), detail: r.error ? r.error : when(r.at / 1000), run: () => r.error ? again(at, r) : off.flush().then(count)})),
    left.length ? '-' : {head: tr('Se ve lo último que se guardó. Lo que decidas sale al volver la conexión.', 'You see what was kept last. What you decide is sent when the connection is back.')},
    {label: tr('Probar ahora', 'Try now'), icon: 'open', run: async () => { const out = await off.flush(); await count(); if (!out.ok || !off.online) notice(tr('El Hub sigue sin contestar', 'The Hub still does not answer')); }},
  ]);
}
const again = (at, r) => menu(at, [{head: r.error}, {label: tr('Volver a intentarlo', 'Try again'), icon: 'open', run: () => off.retry(r.id).then(count)}, {label: tr('Descartar', 'Discard'), icon: 'x', run: () => off.drop(r.id).then(count)}]);

export function start(paint, refresh) {
  draw = paint;
  addEventListener('hoard-offline', ({detail}) => {
    if (['queued', 'sent', 'failed', 'dropped'].includes(detail.what)) void count();
    if (detail.what === 'online' || detail.what === 'offline') show();
    // The worker says «online» to every page that opens: only who was without a connection has something to ask again.
    if (detail.what === 'offline') away = true;
    if (detail.what === 'online' && away || detail.what === 'sent') { away = false; clearTimeout(start.t); start.t = setTimeout(refresh, 400); }
    if (detail.what === 'failed') notice(`${what(detail).label}: ${detail.error}`, null, {bad: true});
  });
  // This computer always has its Hub at hand; a phone on the road does not.
  let forced = false; try { forced = !!localStorage.getItem('hub.offline'); } catch (_) { /* no storage */ }
  if (!here || forced) void off.register();
  void count();
}
