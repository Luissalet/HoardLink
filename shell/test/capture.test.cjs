'use strict';
// The capture window with a desktop that is not there: what it offers from the clipboard, and when it hands it over.
const test = require('node:test');
const assert = require('node:assert');
const Module = require('node:module');

const said = { text: '', image: null, handlers: {}, keys: {}, windows: [], sent: [] };
class Window {
  constructor(options) {
    Object.assign(this, { options, shown: false, gone: false, on: () => {}, once: (_e, fn) => { this.ready = fn; } });
    this.webContents = { mainFrame: { url: '' }, send: (...a) => said.sent.push(a), setWindowOpenHandler: () => {} };
    said.windows.push(this);
  }
  async loadURL(url) { this.webContents.mainFrame.url = url; this.ready?.(); }
  setBounds(b) { this.options = { ...this.options, ...b }; } show() { this.shown = true; } hide() { this.shown = false; } focus() {} destroy() { this.gone = true; } isDestroyed() { return this.gone; }
}
const picture = (bytes) => ({ isEmpty: () => !bytes, resize: () => ({ toDataURL: () => 'data:image/png;base64,eA==' }), toPNG: () => Buffer.from(bytes || '') });
const electron = {
  nativeImage: { createFromBuffer: (b) => picture(b.toString()) },
  BrowserWindow: Window, clipboard: { readText: () => said.text, readImage: () => picture(said.image), readBuffer: () => Buffer.alloc(0) },
  globalShortcut: { register: (k, fn) => { if (k === 'Control+Alt+G') return false; said.keys[k] = fn; return true; }, unregister: (k) => { delete said.keys[k]; } },
  ipcMain: { handle: (n, fn) => { said.handlers[n] = fn; }, on: (n, fn) => { said.handlers[n] = fn; } },
  screen: { getCursorScreenPoint: () => ({ x: 2000, y: 10 }), getDisplayNearestPoint: () => ({ workArea: { x: 1920, y: 0, width: 1920, height: 1032 } }) },
};
const load = Module._load;
Module._load = (name, ...rest) => (name === 'electron' ? electron : load(name, ...rest));
const { install, placeOn } = require('../capture.cjs');

test('it opens on the monitor of the pointer, whole, also on a small one', () => {
  assert.deepEqual(placeOn({ x: 1920, y: 0, width: 1920, height: 1032 }), { width: 480, height: 560, x: 3344, y: 456 });
  const small = placeOn({ x: 0, y: 0, width: 400, height: 300 });
  assert.ok(small.x >= 0 && small.y >= 0 && small.x + small.width <= 400 && small.y + small.height <= 300);
});

test('the clipboard is shown small, handed over whole when asked, and only to the page of the Hub', async () => {
  const door = install({ origin: 'http://127.0.0.1:5200', ticket: async () => 'one use', keys: [] });
  assert.equal(door.key, 'Control+Shift+Alt+G');                       // the first one belongs to another program
  await said.keys[door.key]();
  const [win] = said.windows, ours = { sender: win.webContents, senderFrame: win.webContents.mainFrame };
  assert.ok(win.shown && win.webContents.mainFrame.url === 'http://127.0.0.1:5200/capture?mini=1#hub-session=one%20use');
  assert.equal(await said.handlers['hoard:capture-peek'](ours), null);
  said.text = `  ${'a'.repeat(900)} `;
  assert.equal((await said.handlers['hoard:capture-peek'](ours)).text.length, 300);
  assert.equal((await said.handlers['hoard:capture-take'](ours)).text.length, 900);
  said.image = 'png';
  assert.equal((await said.handlers['hoard:capture-peek'](ours)).kind, 'image');
  const whole = await said.handlers['hoard:capture-take'](ours);
  assert.deepEqual([whole.type, Buffer.from(whole.data, 'base64').toString()], ['image/png', 'png']);
  assert.equal(said.handlers['hoard:capture-take']({ sender: {}, senderFrame: {} }), null);
  const { readImage } = electron.clipboard;                             // an Electron that reads the clipboard as the web does
  delete electron.clipboard.readImage;
  electron.clipboard.read = async () => [{ types: ['text/plain', 'image/png'], getType: async () => ({ arrayBuffer: async () => Buffer.from('new') }) }];
  assert.equal(Buffer.from((await said.handlers['hoard:capture-take'](ours)).data, 'base64').toString(), 'new');
  electron.clipboard.readImage = readImage;
  win.webContents.mainFrame.url = 'https://otro.sitio/';
  assert.equal(await said.handlers['hoard:capture-take'](ours), null);
  win.webContents.mainFrame.url = 'http://127.0.0.1:5200/capture';
  said.handlers['hoard:capture-close'](ours);
  assert.equal(win.shown, false);
  await door.open();
  assert.ok(win.shown && said.windows.length === 1 && said.sent[0][0] === 'hoard:capture-shown');
  door.close();
  assert.ok(win.gone && !Object.keys(said.keys).length);
});
