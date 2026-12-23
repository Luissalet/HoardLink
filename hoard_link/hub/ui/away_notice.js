// The Hub without a connection, on the phone: the page opens with what was seen last, says so at the bottom and keeps what is decided
// until the connection is back (docs/commons/offline.md). On the computer of the Hub there is always a Hub to ask.
import '/api/family/offline.js';
import {bus, button, dialog, el, node, notice, tr, when} from '/ui/page_parts.js';

const off = window.hoardOffline, here = /^(localhost|127\.|\[::1\])/.test(location.hostname);
const WHAT = [[/^\/api\/(proposals|night\/(deliveries|suggestion)|comeback|waiting)/, 'Una decisión', 'A decision'], [/^\/api\/capture/, 'Algo capturado', 'Something captured'], [/^\/api\/desk/, 'Un cambio en la Mesa', 'A change on the Desk'],
  [/^\/api\/summary/, 'Un aviso resuelto', 'A notice settled'], [/^\/api\/agenda/, 'Un cambio en la agenda', 'A change in the agenda']];
const name = row => { const found = WHAT.find(([path]) => path.test(row.url)); return row.title || (found ? tr(found[1], found[2]) : tr('Un cambio', 'A change')); };
let left = [], sign = null, away = !off.online;

async function count() { left = await off.waiting().catch(() => []); paint(); }
function paint() {
  const wait = left.filter(row => !row.error).length, bad = left.length - wait;
  const said = [off.online ? '' : tr('Sin conexión. Se ve lo último guardado', 'No connection. This is what was kept last'), wait ? tr(`${wait} por enviar`, `${wait} to send`) : '', bad ? tr(`${bad} sin enviar`, `${bad} not sent`) : ''].filter(Boolean).join(' · ');
  document.body.classList.toggle('is-away', !off.online);
  if (!said) { sign?.remove(); sign = null; return; }
  if (!sign) { sign = button('', open, 'ghost small'); sign.classList.add('pg-away'); sign.setAttribute('role', 'status'); document.body.append(sign); }
  sign.textContent = said;
}
function open() {
  dialog(off.online ? tr('Por enviar', 'To send') : tr('Sin conexión', 'No connection'), (body, close) => {
    const again = async () => { const out = await off.flush(); await count(); if (!out.ok || !off.online) notice(tr('El Hub sigue sin contestar.', 'The Hub still does not answer.')); else close(); };
    if (left.length) body.append(node('ul', 'pg-lines', left.map(row => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', name(row)), el('small', '', row.error || when(row.at / 1000))),
      node('div', 'pg-actions', row.error ? button(tr('Reintentar', 'Try again'), async () => { await off.retry(row.id); close(); await count(); }, 'small') : null, button(tr('Quitar', 'Remove'), async () => { await off.drop(row.id); close(); await count(); }, 'ghost small')))))));
    else body.append(el('p', 'hint', tr('Lo que decidas sale al volver la conexión.', 'What you decide is sent when the connection is back.')));
    body.append(node('div', 'pg-actions', button(tr('Probar ahora', 'Try now'), again, 'primary small')));
  });
}
addEventListener('hoard-offline', ({detail}) => {
  if (['queued', 'sent', 'failed', 'dropped'].includes(detail.what)) void count(); else if (['online', 'offline'].includes(detail.what)) paint();
  if (detail.what === 'offline') away = true;
  if (detail.what === 'online' && away || detail.what === 'sent') { away = false; clearTimeout(count.timer); count.timer = setTimeout(() => !document.activeElement?.matches('input,textarea,select') && !document.querySelector('dialog[open]') && dispatchEvent(new HashChangeEvent('hashchange')), 600); }
  if (detail.what === 'failed') notice(`${name(detail)}: ${detail.error}`, {bad: true});
});
bus.addEventListener('lang', paint);
let forced = false; try { forced = Boolean(localStorage.getItem('hub.offline')); } catch (_) { /* no storage */ }
if (!here || forced) void off.register();
void count();
