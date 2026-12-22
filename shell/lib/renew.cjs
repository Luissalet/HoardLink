'use strict';
// The program of the window stays for days next to the clock. When the Hub starts with newer files, it has to be those.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

/** What the shell is made of, in a word: another one when any of its files changes. */
function make(root) {
  const parts = [];
  for (const folder of ['', 'lib', 'pages', 'win']) {
    let names = [];
    try { names = fs.readdirSync(path.join(root, folder)).sort(); } catch { /* it has none */ }
    for (const name of names) {
      if (!/\.(cjs|js|html|css|py)$/.test(name)) continue;
      const { size, mtimeMs } = fs.statSync(path.join(root, folder, name));
      parts.push(`${folder}/${name}:${size}:${Math.round(mtimeMs)}`);
    }
  }
  return crypto.createHash('sha1').update(parts.join('|')).digest('hex').slice(0, 12);
}

/** How it starts again: as it did, next to the clock. */
const again = (argv) => [...argv.filter((a) => !/^--hoard-(starting|hidden)$/.test(a)), '--hoard-hidden'];

module.exports = { again, make };
