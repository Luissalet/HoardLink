// The frame our own page is shown in, over a web page. It is a page of the extension inside a closed shadow root: the web
// page can neither read it nor write in it, and nothing of it is left when it closes. Each function here is sent to the
// page on its own (executeScript), so none uses anything from outside its body.

/** Opens the frame. `mode`: 'full' (the palette), 'strip' (a notice at the bottom) or 'by' (a small window by `place`). */
export function showOverlay(url, mode, place) {
  globalThis.__hoardOverlay?.close(false);
  const host = document.createElement('hoard-frame'); const shadow = host.attachShadow({ mode: 'closed' });
  const frame = document.createElement('iframe'); frame.src = url; frame.title = 'Hoard'; frame.allow = 'clipboard-write *; clipboard-read *';      // the address of the frame is another each time: its origin cannot be named
  const field = document.activeElement; const selection = getSelection(); const kept = selection?.rangeCount ? selection.getRangeAt(0).cloneRange() : null;
  const set = (node, rules) => { for (const [k, v] of Object.entries(rules)) node.style.setProperty(k, v, 'important'); };
  set(host, { all: 'initial', position: 'fixed', inset: '0', width: '100%', height: '100%', 'max-width': 'none', 'max-height': 'none', margin: '0', padding: '0', border: '0', background: 'transparent', overflow: 'visible', 'pointer-events': 'none', 'z-index': '2147483647', display: 'block' });
  const shape = (next, at) => {
    const base = { position: 'fixed', border: '0', margin: '0', padding: '0', background: 'transparent', 'color-scheme': 'normal', 'pointer-events': 'auto', transform: 'none', inset: 'auto', 'max-width': 'none', 'max-height': 'none' };
    if (next === 'strip') set(frame, { ...base, left: '50%', bottom: '0', width: 'min(700px, 100vw)', height: '96px', transform: 'translateX(-50%)' });
    else if (next === 'by') {
      const w = Math.min(at?.width || 336, innerWidth - 16), h = Math.min(at?.height || 240, innerHeight - 16); const x = at?.x ?? innerWidth / 2, y = at?.y ?? innerHeight / 3;
      const below = y + (at?.gap || 10) + h < innerHeight - 8; set(frame, { ...base, left: `${Math.max(8, Math.min(x - w / 2, innerWidth - w - 8))}px`, top: `${Math.max(8, below ? y + (at?.gap || 10) : y - h - (at?.gap || 10) - (at?.line || 20))}px`, width: `${w}px`, height: `${h}px` });
    } else set(frame, { ...base, left: '0', top: '0', width: '100vw', height: '100vh' });
  };
  shape(mode, place); shadow.append(frame);
  // over whatever the page has on top: its own open dialog or its full screen
  const top = [...document.querySelectorAll('dialog[open]')].filter((d) => { try { return d.matches(':modal'); } catch { return false; } }).pop() || document.fullscreenElement || document.body || document.documentElement;
  if ('popover' in host) host.popover = 'manual';
  top.append(host); try { host.showPopover?.(); } catch { /* an older browser: the z-index does it */ }
  frame.addEventListener('load', () => { if (mode !== 'strip') frame.focus({ preventScroll: true }); });
  globalThis.__hoardOverlay = {
    mode, shape(next, at) { this.mode = next; shape(next, at); if (next === 'strip') { frame.blur(); this.back(); } },
    back() { if (field && field !== document.body && field.isConnected) field.focus?.({ preventScroll: true }); if (kept && !getSelection().rangeCount) { try { getSelection().addRange(kept); } catch { /* the page changed */ } } },
    veil(away) { host.style.setProperty('visibility', away ? 'hidden' : 'visible', 'important'); frame.style.setProperty('visibility', away ? 'hidden' : 'visible', 'important'); },
    close(again = true) { host.remove(); globalThis.__hoardOverlay = null; if (again) this.back(); },
  };
  return true;
}
export function shapeOverlay(mode, place) { globalThis.__hoardOverlay?.shape(mode, place); return Boolean(globalThis.__hoardOverlay); }
/** Takes the frame out of sight for a moment (a picture of the page is taken) and says how wide the page is. */
export async function veilOverlay(away) { const it = globalThis.__hoardOverlay; it?.veil(away); if (away) await new Promise((next) => { requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(next, 30))); setTimeout(next, 300); }); return innerWidth; }
/** Closes the frame; with `only`, just when it is in that mode. Says whether there was one. */
export function closeOverlay(only) { const it = globalThis.__hoardOverlay; if (!it || (only && it.mode !== only)) return false; it.close(); return true; }

/** Gives the page the keys first (world MAIN, where the page's own shortcuts look at them). True when the page took them. */
export function offerKeys(keys) {
  const hoard = document.querySelector('hoard-gestures'); const spec = hoard ? { key: 'k', code: 'KeyK', keyCode: 75, ctrlKey: true } : keys;
  let node = document.activeElement || document.body; let view = window;
  for (let i = 0; i < 4 && node && node.tagName === 'IFRAME'; i += 1) { try { if (!node.contentDocument) break; view = node.contentWindow; node = node.contentDocument.activeElement || node.contentDocument.body; } catch { break; } }
  while (node?.shadowRoot?.activeElement) node = node.shadowRoot.activeElement;
  if (!node) return false;
  const make = (type) => { const e = new view.KeyboardEvent(type, { ...spec, bubbles: true, cancelable: true, composed: true }); for (const k of ['keyCode', 'which']) Object.defineProperty(e, k, { get: () => spec.keyCode }); return e; };
  const taken = !node.dispatchEvent(make('keydown')); node.dispatchEvent(make('keyup')); return taken || Boolean(hoard);
}

/** Puts something from the tray where the person dropped or left the caret: words in a field, a file in a file input. */
export function putInPage(item) {
  const under = item.at ? document.elementFromPoint(item.at.x, item.at.y) : null; const node = under || document.activeElement; if (!node) return 'nowhere';
  if (item.data) {
    const bytes = Uint8Array.from(atob(item.data), (c) => c.charCodeAt(0)); const file = new File([bytes], item.name, { type: item.mime }); const box = new DataTransfer(); box.items.add(file);
    const input = [node, node.closest?.('label,form,section,div')?.querySelector?.('input[type="file"]'), ...document.querySelectorAll('input[type="file"]')].find((n) => n?.matches?.('input[type="file"]') && !n.disabled);
    if (input) { input.files = box.files; for (const t of ['input', 'change']) input.dispatchEvent(new Event(t, { bubbles: true })); return 'file'; }
    const zone = under || document.querySelector('[class*="drop" i]'); if (!zone) return 'nowhere';
    for (const t of ['dragenter', 'dragover', 'drop']) zone.dispatchEvent(new DragEvent(t, { bubbles: true, cancelable: true, dataTransfer: box })); return 'drop';
  }
  const field = node.closest?.('input,textarea,[contenteditable=""],[contenteditable="true"]') || (node.isContentEditable ? node : null); if (!field || field.type === 'password') return 'nowhere';
  field.focus(); if (!document.execCommand('insertText', false, item.text)) { if (!('value' in field)) return 'nowhere'; field.setRangeText(item.text, field.selectionStart ?? field.value.length, field.selectionEnd ?? field.value.length, 'end'); field.dispatchEvent(new Event('input', { bubbles: true })); }
  return 'text';
}
