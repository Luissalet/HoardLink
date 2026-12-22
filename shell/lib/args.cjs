'use strict';
// What the launcher says on the command line: --hoard-url, --hoard-id, --hoard-name, --hoard-icon, --hoard-size=WxH,
// --hoard-home (the app's own address, when --hoard-url is a place inside it),
// --hoard-relaunch (base64url of the command a taskbar pin runs), --user-data-dir, --hoard-starting (somebody is already
// starting the Hub), --hoard-hidden (stay next to the clock), --hoard-outside=off and --hoard-window=<key>: a small window
// beside the app's main one, in the same profile.

function reader(argv) {
  return (name, fallback = '') => {
    const pre = `--${name}=`;
    const hit = argv.find((a) => a.startsWith(pre));
    return hit ? hit.slice(pre.length).replace(/^"|"$/g, '') : fallback;
  };
}

/** `"C:\…\pythonw.exe" "C:\…\relaunch.py" --app "links"` to its parts. */
function commandParts(line) {
  return [...String(line || '').matchAll(/"([^"]*)"|(\S+)/g)].map((m) => m[1] ?? m[2]);
}

function parse(argv = process.argv) {
  const get = reader(argv);
  const id = get('hoard-id', 'app').replace(/[^a-z0-9_.-]/gi, '') || 'app';
  const [w, h] = get('hoard-size', '1280x860').split('x').map((n) => parseInt(n, 10));
  let relaunch = '';
  try { relaunch = Buffer.from(get('hoard-relaunch'), 'base64url').toString('utf8').trim(); } catch { /* none */ }
  return {
    url: get('hoard-url'), home: get('hoard-home'), id, name: get('hoard-name', id), icon: get('hoard-icon'), dataDir: get('user-data-dir'),
    width: w || 1280, height: h || 860, relaunch, outside: get('hoard-outside', 'on') !== 'off',
    window: get('hoard-window').replace(/[^a-z0-9_.-]/gi, '').slice(0, 80),
    starting: argv.includes('--hoard-starting'), hidden: argv.includes('--hoard-hidden'),
  };
}

module.exports = { parse, commandParts };
