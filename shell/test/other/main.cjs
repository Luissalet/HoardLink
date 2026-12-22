'use strict';
// Another program, for the tests: a window with a text and nothing of the family.
const { app, BrowserWindow } = require('electron');
app.whenReady().then(() => {
  const w = new BrowserWindow({ x: 200, y: 120, width: 700, height: 420, title: 'Otro programa' });
  w.setMenu(null);
  w.loadURL('data:text/html,<title>Otro programa</title><textarea autofocus rows=4 cols=50></textarea>');
});
