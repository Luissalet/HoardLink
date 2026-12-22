// One line on the Desk when the house can do something it could not: what it is, and where it is tried. Looked at, it goes.
import {api, el, esc, icon, L, tr} from '/ui/desk_text.js';

const KEPT = 'hub.desk.news'; // the last answer: the line is there when the page opens, not a moment later
let host = null, key = '', D = (() => { try { return JSON.parse(localStorage.getItem(KEPT)); } catch (_) { return null; } })(), quiet = () => false;
const keep = () => { try { D ? localStorage.setItem(KEPT, JSON.stringify(D)) : localStorage.removeItem(KEPT); } catch (_) { /* this page only */ } };
export function mount(node, {past, mode} = {}) {
  host = node; quiet = () => { const b = mode?.()?.home?.blocks; return past?.() || (b?.length && !b.includes('news')); };
  addEventListener('hub:news-seen', () => { D = null; keep(); draw(); }); addEventListener('hashchange', () => { if (!location.hash || /^#mesa/.test(location.hash)) load(); });
  setInterval(() => { if (!document.hidden) load(); }, 15 * 60000); draw(); load();
}
async function load() { const d = await api('/api/can/news?limit=6'); if (d.ok) { D = {news: d.news.filter(x => x.told)}; keep(); draw(); } }     // only what somebody wrote for him to read
export function draw() {
  if (!host) return; const items = !quiet() && D?.news || [], now = JSON.stringify([items.map(x => x.id), document.documentElement.lang]); if (now === key) return; key = now;
  if (!items.length) { host.replaceChildren(); return; }
  const rest = items.length - 1, more = rest ? `<span class="t3">${esc(tr(`, y ${rest} ${rest > 1 ? 'cosas' : 'cosa'} más`, `, and ${rest} more`))}</span>` : '';
  const n = el(`<div class="mz-idea">${icon('bolt')}<p>${esc(L(items[0].says))}${more}</p><button class="h-btn h-btn-0 h-btn-s" type="button">${tr('Ahora no', 'Not now')}</button><a class="h-btn h-btn-s" href="#hub/can">${tr('Ver', 'See')}</a></div>`);
  n.querySelector('button').onclick = async () => { host.replaceChildren(); D = null; keep(); await api('/api/can/news/seen', {ids: items.map(x => x.id)}); };
  host.replaceChildren(n);
}
