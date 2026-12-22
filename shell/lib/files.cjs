'use strict';
// Small JSON files and a log, next to the window's profile. Nothing here throws: a window opens without its memory.
const fs = require('node:fs');
const path = require('node:path');

function readJson(file, fallback = {}) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); } catch { return fallback; }
}

/** Written beside and moved over, so a power cut never leaves half a file. */
function writeJson(file, value) {
  const draft = `${file}.${process.pid}.tmp`;
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(draft, JSON.stringify(value));
    fs.renameSync(draft, file);
    return true;
  } catch {
    try { fs.unlinkSync(draft); } catch { /* it was not there */ }
    return false;
  }
}

function logger(file, max = 1024 * 1024) {
  let checked = false;
  return (...parts) => {
    const line = `${new Date().toISOString()} ${parts.map((p) => (typeof p === 'string' ? p : JSON.stringify(p))).join(' ')}\n`;
    try {
      if (!checked) {
        checked = true;
        fs.mkdirSync(path.dirname(file), { recursive: true });
        if (fs.existsSync(file) && fs.statSync(file).size > max) fs.renameSync(file, `${file}.old`);
      }
      fs.appendFileSync(file, line);
    } catch { /* the log is a nicety */ }
  };
}

module.exports = { readJson, writeJson, logger };
