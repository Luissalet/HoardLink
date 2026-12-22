// What every page of the extension shares: talking to the worker, the look and language the person has set, and the family's
// gestures (common/gestures.js, the same file every app serves) told that their Hub is the one on this computer.
import { DEFAULTS, cleanBase, langOf, settings } from '../lib/hub.js';

/** Ask the worker; what it could not do comes as an error with its words. */
export async function ask(what, data = {}) {
  const answer = await chrome.runtime.sendMessage({ what, ...data });
  if (!answer?.ok) throw Object.assign(new Error(answer?.error || 'offline'), { status: answer?.status });
  return answer.result;
}

const light = matchMedia('(prefers-color-scheme: light)');
let theme = 'auto';
const dress = () => { document.documentElement.dataset.theme = theme === 'light' || (theme === 'auto' && light.matches) ? 'light' : 'dark'; };
light.addEventListener('change', dress);

/** Sets the language and the look; gives {set, lang, hubUrl}. */
export async function begin() {
  const set = await settings(); const lang = langOf(set); theme = set.theme; document.documentElement.lang = lang; dress();
  return { set, lang, hubUrl: cleanBase(set.hubUrl, DEFAULTS.hubUrl) };
}

/** Requests of this page still on their way: the frame waits for them before it goes. */
export const pending = { count: 0, last: 0 };

/** Loads the gestures with `config` (window.hoardGestures) and gives them back ready. */
export async function gestures(config, hubUrl) {
  const send = globalThis.fetch.bind(globalThis);
  globalThis.fetch = async (input, init) => {
    if (String(input).endsWith('/common/gestures/info')) return Response.json({ ok: true, app: 'web', name: 'Web', hub: hubUrl, things: false, open: [] });
    pending.count += 1; try { return await send(input, init); } finally { pending.count -= 1; pending.last = Date.now(); }
  };
  window.hoardGestures = config;
  const module = await import('../common/gestures.js'); await module.styled; await module.ready;
  return window.hoardGestures;
}

/** Puts these in place of what there was; what is null is left out. */
export const fill = (node, ...children) => node.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
export function el(spec, props, ...children) {
  const [tag, ...classes] = spec.split('.'); const node = document.createElement(tag || 'div'); if (classes.length) node.className = classes.join(' ');
  for (const [k, v] of Object.entries(props || {})) { if (v === undefined || v === null || v === false) continue; if (k.startsWith('on')) node.addEventListener(k.slice(2), v); else if (k in node && typeof v !== 'string') node[k] = v; else node.setAttribute(k, v === true ? '' : v); }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false)); return node;
}
