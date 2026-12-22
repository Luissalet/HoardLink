'use strict';
// The PC's shortcut to the capture door: a small window over whatever is on screen, with what is on the clipboard at hand.
// The clipboard is only offered: nothing is sent until the person says so in that window.
const { BrowserWindow, clipboard, globalShortcut, ipcMain, nativeImage, screen } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { tr } = require('./lib/words.cjs');

const KEYS = ['Control+Alt+G', 'Control+Shift+Alt+G'];
const SIZE = { width: 480, height: 560 };
const MIME = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', pdf: 'application/pdf', csv: 'text/csv', txt: 'text/plain' };
const MAX_FILE = 60 * 1024 * 1024;

/** What the clipboard holds: {file}, {image} or {text}. Newer Electrons read it as the web does, and answer later. */
async function held() {
  const file = copiedFile();
  if (file) return { file };
  let image = null;
  if (clipboard.readImage) image = clipboard.readImage();
  else {
    for (const item of await clipboard.read()) {
      const type = item.types.includes('image/png') ? 'image/png' : item.types.find((t) => t.startsWith('image/'));
      if (!type) continue;
      image = nativeImage.createFromBuffer(Buffer.from(await (await item.getType(type)).arrayBuffer()));
      break;
    }
  }
  if (image && !image.isEmpty()) return { image };
  const text = String(await clipboard.readText()).trim();
  return text ? { text } : {};
}

/** What is on it, small enough to look at: {kind: 'image' | 'file' | 'text', name?, text?, thumb?}. Null when it is empty. */
async function peek() {
  const { file, image, text } = await held();
  if (file) return { kind: 'file', name: path.basename(file) };
  if (image) return { kind: 'image', name: stamp(tr('Captura', 'Screenshot'), 'png'), thumb: image.resize({ height: 96 }).toDataURL() };
  return text ? { kind: 'text', text: text.slice(0, 300) } : null;
}

/** The same, whole, once the person has asked for it: {text} or {name, type, data (base64)}. */
async function take() {
  const { file, image, text } = await held();
  if (file) return { name: path.basename(file), type: MIME[path.extname(file).slice(1).toLowerCase()] || '', data: fs.readFileSync(file).toString('base64') };
  if (image) return { name: stamp(tr('Captura', 'Screenshot'), 'png'), type: 'image/png', data: image.toPNG().toString('base64') };
  return text ? { text } : null;
}

// A file copied in the Explorer. Only the first one is readable from here; several are dragged to the window.
function copiedFile() {
  if (process.platform !== 'win32' || !clipboard.readBuffer) return '';
  try {
    const name = clipboard.readBuffer('FileNameW').toString('utf16le').replace(/\0.*$/s, '');
    const info = name && path.isAbsolute(name) ? fs.statSync(name) : null;
    return info?.isFile() && info.size <= MAX_FILE ? name : '';
  } catch { return ''; }
}

function stamp(word, ext) {
  const d = new Date(), p = (n) => String(n).padStart(2, '0');
  return `${word} ${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}.${ext}`;
}

/** Bottom right of the screen the pointer is on, inside its work area. */
function placeOn(area) {
  const width = Math.min(SIZE.width, area.width - 32), height = Math.min(SIZE.height, area.height - 32);
  return { width, height, x: Math.round(area.x + area.width - width - 16), y: Math.round(area.y + area.height - height - 16) };
}

/** `origin`: the Hub. `ticket()`: a single use ticket for its write session. `keys`: another shortcut. Returns {open, key, close}. */
function install({ origin, ticket, icon, keys, log = () => {} }) {
  let win = null;
  const ours = (e) => win && !win.isDestroyed() && e.sender === win.webContents && e.senderFrame === e.sender.mainFrame && new URL(e.senderFrame.url).origin === origin;
  ipcMain.handle('hoard:capture-peek', (e) => (ours(e) ? peek() : null));
  ipcMain.handle('hoard:capture-take', (e) => (ours(e) ? take() : null));
  ipcMain.on('hoard:capture-close', (e) => { if (ours(e)) win.hide(); });

  async function open() {
    const bounds = placeOn(screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea);
    if (win && !win.isDestroyed()) {
      win.setBounds(bounds); win.show(); win.focus(); win.webContents.send('hoard:capture-shown');
      return win;
    }
    win = new BrowserWindow({
      ...bounds, title: tr('Capturar', 'Capture'), icon, show: false, alwaysOnTop: true, skipTaskbar: true, autoHideMenuBar: true, minimizable: false, maximizable: false, backgroundColor: '#212120',
      webPreferences: { preload: path.join(__dirname, 'preload-capture.cjs'), contextIsolation: true, sandbox: true, additionalArguments: [`--hoard-hub-origin=${origin}`] },
    });
    win.on('close', (e) => { if (!install.quitting) { e.preventDefault(); win.hide(); } });
    win.once('ready-to-show', () => { win.show(); win.focus(); });
    win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    const pass = await ticket();
    await win.loadURL(`${origin}/capture?mini=1${pass ? `#hub-session=${encodeURIComponent(pass)}` : ''}`).catch((err) => log('capture', String(err)));
    return win;
  }

  const key = (keys?.length ? keys : KEYS).find((k) => { try { return globalShortcut.register(k, open); } catch { return false; } }) || '';
  if (!key) log('capture', 'no shortcut was free');
  return { open, key, close: () => { install.quitting = true; if (key) globalShortcut.unregister(key); if (win && !win.isDestroyed()) win.destroy(); } };
}

module.exports = { install, peek, take, placeOn };
