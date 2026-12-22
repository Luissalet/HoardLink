// A tab as the browser shows it: a web page as its HTML (what one sees signed in), a PDF, DOCX or EPUB as its bytes, read
// with the person's session.
import { wholePage } from '../page/grab.js';

const DOCUMENT = /\.(pdf|docx|epub)(?:$|[?#])/i;
export function base64(buffer) {
  const bytes = new Uint8Array(buffer); let out = '';
  for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(out);
}

/** {html} for a page, {data, content_type} for a document. */
export async function captureTab(tab) {
  let page = null;
  if (!DOCUMENT.test(tab.url)) {
    try { page = (await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: wholePage }))[0]?.result || null; } catch { page = null; }
  }
  if (page && /html|xml/i.test(page.contentType || '')) return { html: page.html.slice(0, 30 * 1024 * 1024) };
  const answer = await fetch(tab.url, { credentials: 'include' });
  if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
  return { data: base64(await answer.arrayBuffer()), content_type: answer.headers.get('content-type') || '' };
}

function loaded(tabId) {
  return new Promise((resolve) => {
    const done = (id, info) => { if (id === tabId && info.status === 'complete') { chrome.tabs.onUpdated.removeListener(done); resolve(); } };
    chrome.tabs.onUpdated.addListener(done);
    chrome.tabs.get(tabId).then((t) => { if (t.status === 'complete') { chrome.tabs.onUpdated.removeListener(done); resolve(); } });
  });
}

/** With Links and no Hub: the page is handed to Links from a tab of Links itself, as its own extension does. */
export async function foldWithoutHub(tab, taken, base) {
  const target = await chrome.tabs.create({ url: `${base}/#/bandeja`, index: tab.index + 1, active: true }); await loaded(target.id);
  const body = { url: tab.url, title: tab.title || '', ...(taken.html ? { html: taken.html } : { data_base64: taken.data, content_type: taken.content_type }) };
  const [res] = await chrome.scripting.executeScript({ target: { tabId: target.id }, world: 'MAIN', args: [body], func: async (sent) => {
    const response = await fetch('/api/capture', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(sent) }); const out = await response.json().catch(() => ({}));
    if (!response.ok) return { ok: false, error: out.error || `HTTP ${response.status}` };
    location.hash = out.reader_url; return { ok: true, id: out.id, title: out.title, existing: out.existing };
  } });
  return res?.result || { ok: false, error: 'Links' };
}
