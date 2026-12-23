/* Hoard Hub: what the small windows outside have in common. `shell` is the window that holds the page (shell/preload-outside.cjs);
   in a browser there is none and the page works the same, whole. */
import * as G from '/api/family/gestures.js';

export const shell = window.hoardOutside || null;
document.adoptedStyleSheets = [...document.adoptedStyleSheets, G.look];       // buttons, rows and fields, for what is drawn outside the layer
export const es = () => G.lang() === 'es';
export const tr = (spanish, english) => (es() ? spanish : english);
export const say = (what, data = {}) => shell?.say(what, data);

/** The shadow root where the gestures draw, once it is there. */
export async function layer() {
  await Promise.all([G.ready, G.styled]);
  for (;;) {
    const host = document.querySelector('hoard-gestures');
    const raiz = host?.shadowRoot?.querySelector('.raiz');
    if (raiz) return { host, raiz, notices: raiz.querySelector('.avisos') };
    await new Promise(requestAnimationFrame);
  }
}
/** Our own rules inside that layer, and the glass of the window. */
export function dress({ host, raiz }, css) {
  const sheet = new CSSStyleSheet();
  const same = [...document.styleSheets].flatMap((x) => { try { return [...x.cssRules]; } catch { return []; } }).find((r) => r.selectorText?.includes('body.raiz'))?.style.cssText || '';
  sheet.replaceSync(`.raiz{${same}}` + css);                // the same look inside
  host.shadowRoot.adoptedStyleSheets = [...host.shadowRoot.adoptedStyleSheets, sheet];
  const glass = () => { const g = document.documentElement.dataset.hoardGlass; if (g) raiz.dataset.hoardGlass = g; else delete raiz.dataset.hoardGlass; };
  glass();
  new MutationObserver(glass).observe(document.documentElement, { attributes: true, attributeFilter: ['data-hoard-glass'] });
}
addEventListener('storage', (e) => {
  if (e.key === 'hub.theme') { if (e.newValue === 'light') document.documentElement.dataset.theme = 'light'; else delete document.documentElement.dataset.theme; }
  if (e.key === 'hub.lang' && e.newValue) location.reload();
});

export const get = (path) => fetch(path, { credentials: 'same-origin' }).then((r) => r.json());
export async function post(path, body = {}) {
  let answer = null;
  try { answer = await (await fetch(path, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json(); }
  catch { throw new Error(tr('El Hub no responde', 'The Hub is not answering')); }
  if (!answer || answer.ok === false) throw new Error(G.both(answer?.error) || tr('No se pudo', 'It could not be done'));
  return answer;
}
export { G };
