'use strict';
// What the capture window may ask of the PC: look at the clipboard, take it when the person says so, and go away.
const { contextBridge, ipcRenderer } = require('electron');
if (process.isMainFrame && process.argv.includes(`--hoard-hub-origin=${location.origin}`)) {
  contextBridge.exposeInMainWorld('hoardCapture', {
    peek: () => ipcRenderer.invoke('hoard:capture-peek'),
    take: () => ipcRenderer.invoke('hoard:capture-take'),
    close: () => ipcRenderer.send('hoard:capture-close'),
    onShown: (fn) => { ipcRenderer.on('hoard:capture-shown', () => fn()); },
  });
}
