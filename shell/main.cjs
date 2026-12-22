'use strict';
// Hoard Window — one desktop window per Hoard app, and the house next to the clock.
//
// Every app opens in a process of its own with its own profile (--user-data-dir): lib/window.cjs is the window, lib/places.cjs
// remembers where it was with each set of monitors, lib/glass.cjs decides whether Windows draws a blurred desktop behind it.
// The Hub's process (--hoard-id=_hub) is also the house outside its windows: lib/house.cjs keeps the icon next to the clock,
// the palette over any program, the tray at the edge of the screen and what waits for a decision.
//
// The command line is read by lib/args.cjs.

// The ambient views of the monitors are another program that shares this folder and its Electron.
if (process.argv.some((a) => a.startsWith('--hoard-panels='))) return void require('./panels.cjs');

const { app, dialog, Menu, nativeTheme, shell } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const args = require('./lib/args.cjs').parse();

if (!args.url) {
  console.error('hoard-window: --hoard-url is required');
  app.exit(2);
} else {
  start();
}

function start() {
  const { logger, readJson } = require('./lib/files.cjs');
  const { Hub, dataFolder } = require('./lib/hub.cjs');
  const { setLanguage, tr, lang } = require('./lib/words.cjs');

  const dataDir = args.dataDir || path.join(app.getPath('appData'), 'hoard-window', args.id);
  app.setPath('userData', dataDir);
  // A window opened by a background process (the hub) is not given the foreground; Chromium's native occlusion tracking then
  // treats it as hidden and never paints it. A desktop app window is never "occluded" for us.
  app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion');
  app.commandLine.appendSwitch('disable-backgrounding-occluded-windows');
  // Six connections to an address are few for the windows of an app that keeps streams of its own open: here there is no limit.
  app.commandLine.appendSwitch('ignore-connections-limit', '127.0.0.1,localhost');
  app.setName(args.name);
  if (process.platform === 'win32') app.setAppUserModelId(`hoard.${args.id}`);
  const log = logger(path.join(dataDir, 'hoard-window.log'));

  const { again, make } = require('./lib/renew.cjs');
  const code = make(__dirname);
  // One window per app: a second launch shows the first, at the address it was given, or opens the small window it names.
  if (!app.requestSingleInstanceLock({ url: args.url, home: args.home, hidden: args.hidden, window: args.window, name: args.name, icon: args.icon, width: args.width, height: args.height, relaunch: args.relaunch, code })) { app.exit(0); return; }

  const isHub = args.id === '_hub' && /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(new URL(args.url).origin);
  const hubData = dataFolder(dataDir, args.id);
  const hub = new Hub({ dataDir: hubData, url: isHub ? new URL(args.url).origin : '', starter: args.relaunch, log });
  const settings = () => ({ glass: 'auto', theme: 'system', ...readJson(path.join(hubData, 'outside.json')) });
  let window = null;
  let house = null;
  let capture = null;
  let quitting = false;

  app.on('child-process-gone', (_e, d) => log('child-process-gone', d));
  app.on('before-quit', () => { quitting = true; capture?.close(); });
  // Windows is closing the session: the place is already kept, and nothing asks.
  const quit = () => { quitting = true; app.quit(); };

  function isHubPage(url) {
    if (!isHub) return false;
    try {
      const page = new URL(url);
      const at = page.pathname.replace(/\/+$/, '') || '/';
      return page.origin === hub.url && (['/', '/agora', '/programs', '/capture'].includes(at) || at.startsWith('/outside/') || /^\/purchases\/\d+\/home$/.test(at));
    } catch { return false; }
  }

  /** The browser gets a session of its own for a page of the Hub. */
  async function openExternal(url) {
    if (isHubPage(url)) {
      const ticket = await hub.ticket();
      if (ticket) {
        const page = new URL(url);
        page.hash = new URLSearchParams({ 'hub-session': ticket, view: page.hash.slice(1) }).toString();
        url = page.href;
      }
    }
    return shell.openExternal(url);
  }

  const refresh = () => { const wc = window?.view?.webContents; if (wc && !wc.isDestroyed() && isHubPage(wc.getURL())) wc.send('hoard:hub-session-refresh'); };

  // ---- while nothing answers
  const act = {
    hub: () => ({ id: 'start-hub', label: tr('Encender el Hub', 'Start the Hub'), main: true }),
    app: () => ({ id: 'start', label: tr('Encender', 'Start'), main: true }),
    again: () => ({ id: 'again', label: tr('Volver a intentar', 'Try again'), main: true }),
    log: () => ({ id: 'log', label: tr('Abrir el registro', 'Open the log') }),
  };
  const hubLog = path.join(hubData, 'logs', 'hub.log');
  function lastLines(file, count = 12) {
    try { return fs.readFileSync(file, 'utf8').trimEnd().split(/\r?\n/).slice(-count).join('\n'); } catch { return ''; }
  }
  let saying = null;
  async function waiter(mine, say) {
    const since = Date.now();
    saying = (state) => say({ lang: lang(), since, ...state });
    if (isHub) {
      const starting = { what: tr('Encendiendo el Hub', 'Starting the Hub'), counts: true };
      if (!args.starting && !(await hub.start()) && !hub.canStart) {
        saying({ what: tr('El Hub está apagado', 'The Hub is off'), how: tr('Se abre en cuanto lo enciendas.', 'It opens as soon as you start it.') });
        return;
      }
      saying(starting);
      setTimeout(() => {
        if (window?.waiting !== mine) return;
        saying({ what: tr('El Hub no ha arrancado en 45 segundos', 'The Hub has not started in 45 seconds'), log: lastLines(hubLog), actions: [act.again(), act.log()] });
      }, 45000);
      return;
    }
    let row = null;
    try { row = (await hub.ask(`/api/apps/${encodeURIComponent(args.id)}`, { timeout: 4000 })).data; } catch { /* the Hub is off too */ }
    if (window?.waiting !== mine) return;
    if (!row) saying({ what: tr(`${args.name} está apagado`, `${args.name} is off`), how: tr('El Hub también.', 'So is the Hub.'), actions: hub.canStart ? [act.hub()] : [] });
    else if (['starting', 'running'].includes(row.state)) saying({ what: tr(`Encendiendo ${args.name}`, `Starting ${args.name}`), counts: true });
    else saying({ what: tr(`${args.name} está apagado`, `${args.name} is off`), actions: [act.app()] });
  }
  async function waitDo(what) {
    if (what === 'log') { shell.openPath(hubLog); return; }
    if (isHub) { hub.starting = 0; args.starting = false; if (window?.waiting) waiter(window.waiting, (s) => window.view.webContents.send('hoard:wait', s)); return; }
    saying?.({ what: tr(`Encendiendo ${args.name}`, `Starting ${args.name}`), counts: true, since: Date.now() });
    try {
      if (what === 'start-hub') { await hub.start(); await hub.arrive(60000); }
      const { data } = await hub.ask(`/api/apps/${encodeURIComponent(args.id)}/start`, { method: 'POST', body: {}, timeout: 120000 });
      if (data && data.ok === false) throw new Error(data.error || '');
    } catch (err) {
      saying?.({ what: tr(`${args.name} no ha arrancado`, `${args.name} did not start`), how: String(err.message || err).slice(0, 300), actions: [act.app()] });
    }
  }

  // ---- closing the Hub
  const BUSY = { integration: ['una integración', 'an integration'], executors: ['ejecuciones', 'runs'], agora_console: ['agentes del Ágora', 'agents of the Agora'], app_restore: ['apps arrancando', 'apps starting'],
    jobs: ['tareas', 'jobs'], chat: ['un chat con un modelo', 'a chat with a model'], http: ['peticiones', 'requests'] };
  let closing = false;
  async function closeHub() {
    if (closing) return;
    closing = true;
    const stop = (body) => hub.ask('/api/hub-lifecycle', { method: 'POST', body }).then((r) => r.data || {});
    try {
      if (!await hub.answers()) { quit(); return; }
      let result = await stop({ action: 'stop' });
      if (!result.ok && result.blockers) {
        // GPU reservations are kept on disk and the apps holding them go on without the Hub.
        const what = result.blockers.filter((b) => b !== 'gpu').map((b) => (BUSY[b] ? tr(...BUSY[b]) : b)).join(', ');
        const { response } = !what ? { response: 0 } : await dialog.showMessageBox({
          type: 'question', title: args.name, message: tr('El Hub tiene trabajo en marcha', 'The Hub has work under way'), detail: `${tr('En curso', 'Under way')}: ${what}.`,
          buttons: [tr('Cerrar de todos modos', 'Close anyway'), tr('Cancelar', 'Cancel')], defaultId: 1, cancelId: 1, noLink: true,
        });
        if (response !== 0) return;
        result = await stop({ action: 'stop', force: true });
      }
      if (!result.ok) throw new Error(result.error || tr('El Hub no ha aceptado el cierre', 'The Hub did not accept to close'));
      for (let i = 0; i < 40; i += 1) {
        await new Promise((done) => { setTimeout(done, 500); });
        if (!await hub.answers()) { quit(); return; }
      }
      throw new Error(tr('El Hub sigue respondiendo', 'The Hub still answers'));
    } catch (err) {
      log('close-hub', String(err));
      dialog.showErrorBox(args.name, `${tr('No se ha podido cerrar el Hub.', 'The Hub could not be closed.')} ${err.message || err}`);
    } finally { closing = false; }
  }

  // ---- the taskbar pin. Windows pins a window by the command that reopens it, and wants its icon in an .ico: the app's PNG
  // is wrapped in one (a PNG-in-ICO, 256 px) next to the window's other files.
  function taskbarIcon(image, folder = dataDir) {
    if (!image || image.isEmpty()) return '';
    try {
      const png = image.resize({ width: 256, height: 256, quality: 'best' }).toPNG();
      const head = Buffer.alloc(22);
      head.writeUInt16LE(1, 2);            // type: icon
      head.writeUInt16LE(1, 4);            // one image
      head.writeUInt16LE(1, 10);           // colour planes (width/height 0 = 256)
      head.writeUInt16LE(32, 12);          // bits per pixel
      head.writeUInt32LE(png.length, 14);
      head.writeUInt32LE(22, 18);          // image offset
      const file = path.join(folder, 'hoard-window.ico');
      const data = Buffer.concat([head, png]);
      let same = false;
      try { same = fs.readFileSync(file).equals(data); } catch { /* not there yet */ }
      if (!same) fs.writeFileSync(file, data);
      return file;
    } catch (err) { log('taskbar-icon', String(err)); return ''; }
  }
  function makePinnable(win, icon, one = args, folder = dataDir) {
    if (process.platform !== 'win32' || typeof win.setAppDetails !== 'function') return;
    const quoted = (a) => (/[\s"]/.test(a) ? `"${a.replace(/"/g, '\\"')}"` : a);
    const own = [process.execPath, ...process.argv.slice(1).filter((a) => !/^--hoard-(relaunch=|starting$|hidden$)/.test(a))];
    const details = { appId: `hoard.${args.id}${one.window ? `.${one.window}` : ''}`, relaunchCommand: one.relaunch || own.map(quoted).join(' '), relaunchDisplayName: one.name };
    const ico = taskbarIcon(icon, folder);
    if (ico) { details.appIconPath = ico; details.appIconIndex = 0; }
    try { win.setAppDetails(details); } catch (err) { log('pinnable-failed', String(err)); }
  }

  // ---- small windows: a page of the app with its own name, icon, size and place, in the same process so the session is one
  // (the mini apps of Faustus). The process ends with its last window.
  const small = new Map();
  let parts = null;                  // what a window needs; there from whenReady on
  function openSmall(asked) {
    const had = small.get(asked.window);
    if (had?.win) {
      had.show();
      if (had.mine(asked.url) && had.view.webContents.getURL().split('#')[0] !== asked.url && /[?#]/.test(asked.url)) had.go(asked.url);
      return;
    }
    const { AppWindow } = require('./lib/window.cjs');
    const folder = path.join(dataDir, 'small', asked.window);
    fs.mkdirSync(folder, { recursive: true });
    const one = { ...args, ...asked, home: asked.url };
    const it = new AppWindow({ args: one, dataDir: folder, hub, glass: parts.glass, log, openExternal, waiter: (_mine, say) => say({ lang: lang(), since: Date.now(), what: tr(`${args.id === 'faustus' ? 'Faustus' : args.name} no contesta`, `${args.id === 'faustus' ? 'Faustus' : args.name} does not answer`), how: tr('Se abre en cuanto conteste.', 'It opens as soon as it answers.') }), closed: () => { small.delete(asked.window); setTimeout(renew, 200); if (!small.size && !window) { hub.close(); app.quit(); } } });
    small.set(asked.window, it);
    makePinnable(it.win, it.icon, one, folder);
    it.show();
  }

  // The Hub has started with newer files than these: again with them, at once if nothing of the house is in sight, else when it is put away.
  let stale = false;
  function renew() {
    if (!stale || quitting || !house || small.size || window?.win?.isVisible()) return;
    if (house.pages.some((page) => !page.win.isDestroyed() && page.win.isVisible())) { setTimeout(renew, 5000); return; }
    log('renew', { was: code });
    app.relaunch({ args: again(process.argv.slice(1)) });
    quit();
  }

  app.on('second-instance', (_e, argv, _dir, data) => {
    const said = { ...require('./lib/args.cjs').parse(argv), ...data };
    if (data?.code && data.code !== code) { stale = true; setTimeout(renew, 200); }
    if (said.window) { openSmall(said); return; }
    if (!window && !data?.hidden && parts) { parts.main({ ...args, ...said }); window.show(); return; }      // until now it only had small windows
    const asked = data?.url || said.url;
    const home = data?.home || said.home;
    if (data?.hidden) return;
    window?.show();
    refresh();
    // The Hub opening one thing of an app whose window is already there.
    const plain = (u) => { try { const x = new URL(u); return (x.pathname === '/' && !x.search && !x.hash) || (home && x.href === new URL(home).href); } catch { return true; } };
    if (window && asked && window.mine(asked) && !plain(asked) && window.view.webContents.getURL() !== asked) window.go(asked);
  });

  let glass = null;
  /** The settings changed: the theme, the glass and the house follow. */
  function reread() {
    const { theme } = settings();
    nativeTheme.themeSource = ['dark', 'light'].includes(theme) ? theme : 'system';
    glass?.look();
    house?.changed();
  }

  app.whenReady().then(() => {
    const { AppWindow, wire } = require('./lib/window.cjs');
    const glassOf = require('./lib/glass.cjs');
    setLanguage(hubData);
    Menu.setApplicationMenu(null);
    nativeTheme.themeSource = ['dark', 'light'].includes(settings().theme) ? settings().theme : 'system';
    glass = glassOf.follow(() => settings().glass, (material, why) => { log('glass', material, why); window?.setGlass(material); for (const w of small.values()) w.setGlass(material); house?.setGlass(material); });
    log('start', { url: args.url, id: args.id, electron: process.versions.electron, glass: glass.material, why: glass.why });
    const main = (one) => {
      window = new AppWindow({
        args: one, dataDir, hub, glass, log, home: isHub, hubOrigin: isHub ? hub.url : '', openExternal, waiter, waitDo, beforeHome: refresh,
        closes: () => quitting || !house, closed: () => { window = null; if (small.size && !quitting) return; house?.close(); hub.close(); app.quit(); }, arrived: () => { args.starting = false; },
      });
      makePinnable(window.win, window.icon, one);
      window.win.on('hide', () => setTimeout(renew, 200));
      window.win.on('query-session-end', () => { quitting = true; window.save(); });
    };
    parts = { glass, main };
    wire();
    if (args.window) openSmall(args); else main(args);
    if (isHub) {
      const { ipcMain } = require('electron');
      ipcMain.handle('hoard:hub-session-ticket', ({ senderFrame, sender }) => (senderFrame && senderFrame === sender.mainFrame && isHubPage(senderFrame.url) ? hub.ticket() : null));
      // Works in any program. Another key goes in outside.json ("capture_keys"); it is read when the window opens.
      if (args.outside) capture = require('./capture.cjs').install({ origin: hub.url, ticket: () => hub.ticket(), icon: window.icon, keys: [].concat(settings().capture_keys || []), log });
      if (args.outside && window.icon) {
        const { House } = require('./lib/house.cjs');
        house = new House({ args, dataDir, hubData, hub, glass, log, window, settings, closeHub, refresh, openExternal, capture, reread });
      }
    }
    if (!(args.hidden && house)) window?.show();
    fs.watchFile(path.join(hubData, 'outside.json'), { interval: 4000, persistent: false }, reread);
    app.on('gpu-info-update', () => { const g = app.getGPUFeatureStatus(); if (g.gpu_compositing !== start.gpu) { start.gpu = g.gpu_compositing; log('gpu', start.gpu); } });
  });
  app.on('window-all-closed', () => app.quit());
}
