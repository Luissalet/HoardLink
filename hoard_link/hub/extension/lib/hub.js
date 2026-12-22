// The Hub on this computer, and what the person has set. The Hub knows this extension by its origin, which no web page can
// use, so there is nothing to sign in to.

export const DEFAULTS = Object.freeze({
  hubUrl: 'http://127.0.0.1:8810',
  linksUrl: 'http://127.0.0.1:5181',     // only for «fold» when there is no Hub
  known: true,                           // say what is already known of the page one is on
  agent: true,                           // Faustus may use the tabs through its relay
  theme: 'auto',                         // auto, dark, light
  lang: 'auto',                          // auto, es, en
  quiet: [],                             // sites added to the quiet ones
  allowed: [],                           // sites taken out of them
});

export async function settings() {
  const kept = await chrome.storage.local.get(Object.keys(DEFAULTS));
  return { ...DEFAULTS, ...Object.fromEntries(Object.entries(kept).filter(([, v]) => v !== undefined && v !== null)) };
}
export const saveSettings = (patch) => chrome.storage.local.set(patch);

export const langOf = (set) => (set.lang === 'es' || set.lang === 'en' ? set.lang : /^(es|ca|gl|eu)/i.test(chrome.i18n.getUILanguage()) ? 'es' : 'en');
export const cleanBase = (url, fallback) => {
  try { const at = new URL(String(url || '').trim()); return /^https?:$/.test(at.protocol) ? at.origin : fallback; } catch { return fallback; }
};

export class HubError extends Error {
  constructor(message, status = 0, body = null) { super(message); this.name = 'HubError'; this.status = status; this.body = body; }
}

/** Ask the Hub. Throws HubError; status 0 when it does not answer. */
export async function hub(path, { method = 'GET', body, timeout = 15000 } = {}) {
  const base = cleanBase((await settings()).hubUrl, DEFAULTS.hubUrl);
  let answer;
  try {
    answer = await fetch(base + path, {
      method, credentials: 'omit', cache: 'no-store', signal: AbortSignal.timeout(timeout),
      headers: { 'X-Hoard-Request': '1', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    });
  } catch (error) { throw new HubError(error?.name === 'TimeoutError' ? 'timeout' : 'offline'); }
  let data = null;
  try { data = await answer.json(); } catch { data = null; }
  if (!answer.ok || !data || data.ok === false) throw new HubError(String(data?.error || data?.reason || `HTTP ${answer.status}`), answer.status, data);
  return data;
}
export const post = (path, body = {}, timeout) => hub(path, { method: 'POST', body, ...(timeout ? { timeout } : {}) });
