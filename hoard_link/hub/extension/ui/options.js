// The settings: where the Hub is, the shortcuts, what is said of each page, and the sites that are left alone.
import { ask, begin, el, fill } from './base.js';
import { DEFAULTS, cleanBase, saveSettings } from '../lib/hub.js';
import { cleanSite } from '../lib/quiet.js';
import { say } from '../lib/words.js';

const main = document.querySelector('main'); const NS = 'http://www.w3.org/2000/svg';
const cross = () => { const s = document.createElementNS(NS, 'svg'); s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('class', 'h-ic'); const p = document.createElementNS(NS, 'path'); p.setAttribute('d', 'M4 4l8 8M12 4l-8 8'); s.append(p); return s; };
async function draw() {
  const { set, lang } = await begin(); const w = say(lang); document.title = `Hoard, ${w.options.toLowerCase()}`;
  const said = el('span', { role: 'status' }); const change = async (patch) => { await saveSettings(patch); await ask('settings:changed').catch(() => {}); };
  const greet = async () => { said.textContent = ''; const got = await ask('hello').catch(() => null); said.textContent = got ? w.connected(got.hub) : w.offline; };
  const address = (key) => el('input.h-campo', { type: 'url', value: set[key], placeholder: DEFAULTS[key], spellcheck: 'false', 'aria-label': key === 'hubUrl' ? w.hubAddress : w.linksAddress, onchange: async (e) => { const clean = cleanBase(e.target.value, DEFAULTS[key]); e.target.value = clean; await change({ [key]: clean }); greet(); } });
  const choice = (key, options) => el('div.h-seg', { role: 'group' }, Object.entries(options).map(([value, name]) => el('button', { type: 'button', 'aria-pressed': String(set[key] === value), onclick: async () => { await change({ [key]: value }); draw(); } }, name)));
  const flip = (key, label) => el('input.h-int', { type: 'checkbox', checked: set[key], 'aria-label': label, onchange: (e) => change({ [key]: e.target.checked }) });
  const line = (label, control, detail) => el('div.dato', null, el('span', null, label), el('div', null, control), detail ? el('small', null, detail) : null);
  const sites = (list, remove) => (list.length ? el('ul.sitios', null, list.map((site) => el('li', null, site, el('button.h-btn.h-btn-0.h-btn-i', { type: 'button', title: w.remove, 'aria-label': `${w.remove}: ${site}`, onclick: async () => { await remove(site); draw(); } }, cross())))) : null);
  const field = el('input.h-campo', { type: 'text', placeholder: w.site, 'aria-label': w.quietTitle, spellcheck: 'false' }); const wrong = el('div.h-error', { hidden: true }, w.badSite);
  const keys = await chrome.commands.getAll(); const granted = ((await chrome.permissions.getAll()).origins || []).filter((o) => !/\/\/(127\.0\.0\.1|localhost)\//.test(o));
  fill(main, el('h1', null, w.options),
    el('section', null, line(w.hubAddress, address('hubUrl')), line('', said), line(w.linksAddress, address('linksUrl'))),
    el('section', null, el('h2', null, w.shortcuts), ...keys.filter((k) => k.description).map((k) => line(k.description, k.shortcut ? el('kbd.h-tecl', null, k.shortcut) : el('span', { style: 'color:var(--hoard-tinta-3)' }, w.none))), el('p', { style: 'margin-top:8px' }, w.ctrlK), el('button.h-btn', { type: 'button', onclick: () => chrome.tabs.create({ url: 'chrome://extensions/shortcuts' }) }, w.change)),
    el('section', null, line(w.knownLabel, flip('known', w.knownLabel), w.knownDetail), line(w.agentLabel, flip('agent', w.agentLabel))),
    el('section', null, el('h2', null, w.quietTitle), el('p', null, w.quietDetail), sites(set.quiet, (site) => change({ quiet: set.quiet.filter((x) => x !== site) })),
      el('form.nuevo', { onsubmit: async (e) => { e.preventDefault(); const site = cleanSite(field.value); wrong.hidden = Boolean(site); field.setAttribute('aria-invalid', String(!site)); if (!site) return; await change({ quiet: [...new Set([...set.quiet, site])].sort(), allowed: set.allowed.filter((x) => x !== site) }); draw(); } }, field, el('button.h-btn', { type: 'submit' }, w.add)), wrong,
      set.allowed.length ? el('h2', { style: 'margin-top:14px' }, w.allowed) : null, sites(set.allowed, (site) => change({ allowed: set.allowed.filter((x) => x !== site) })),
      granted.length ? el('h2', { style: 'margin-top:14px' }, w.permitted) : null, sites(granted.map((o) => o.replace(/\/\*$/, '')), (origin) => chrome.permissions.remove({ origins: [origin + '/*'] }))),
    el('section', null, line(w.themeLabel, choice('theme', w.themes)), line(w.langLabel, choice('lang', w.langs))));
  greet();
}
await draw();
