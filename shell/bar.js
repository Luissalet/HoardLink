'use strict';
const root = document.documentElement.style;
const status = document.getElementById('status');
const load = document.getElementById('load');
const params = new URLSearchParams(location.search);
if (params.get('platform') === 'darwin') document.body.classList.add('mac');
document.title = params.get('name') || 'Hoard';

function setColours(c) {
  if (!c) return;
  if (c.bg) root.setProperty('--bg', c.bg);
  if (c.fg) root.setProperty('--fg', c.fg);
  if (c.muted) root.setProperty('--muted', c.muted);
  if (c.accent) root.setProperty('--accent', c.accent);
}

document.getElementById('menu').addEventListener('click', (e) => {
  const r = e.currentTarget.getBoundingClientRect();
  window.hoardBar.menu(r.left, r.bottom + 2);
});
// The words follow the system's language, like the menu this opens.
const es = !/^en/i.test(navigator.language || 'es');
document.documentElement.lang = es ? 'es' : 'en';
for (const name of ['title', 'aria-label']) document.getElementById('menu').setAttribute(name, es ? 'Menú de la ventana' : 'Window menu');
window.hoardBar.on('hoard:init', (d) => { setColours(d.colours); });
window.hoardBar.on('hoard:frame', (frame) => {
  document.body.classList.toggle('joined', Boolean(frame.joined));
  document.body.classList.toggle('glass', Boolean(frame.glass));
});
window.hoardBar.on('hoard:colours', setColours);
window.hoardBar.on('hoard:status', (s) => {
  load.classList.toggle('on', s.kind === 'loading');
  if (s.kind === 'error') { status.textContent = s.text; status.className = 'error'; }
  else if (s.kind === 'idle') { status.textContent = ''; status.className = ''; }
});
