'use strict';
// Spanish or English: the Hub's own setting, else the system's.
const path = require('node:path');
const { app } = require('electron');
const { readJson } = require('./files.cjs');

let language = '';
function setLanguage(dataDir) {
  const said = readJson(path.join(dataDir, 'hub.json')).language;
  language = /^(es|en)/.test(said || '') ? said.slice(0, 2) : (app.getPreferredSystemLanguages?.()[0] || app.getLocale() || 'es').startsWith('es') ? 'es' : 'en';
  return language;
}
const lang = () => language || 'es';
const tr = (es, en) => (lang() === 'es' ? es : en);
/** {es, en} from the Hub, or a plain text. */
const both = (v) => (v && typeof v === 'object' ? v[lang()] ?? v.es ?? v.en ?? '' : String(v ?? ''));

module.exports = { both, lang, setLanguage, tr };
