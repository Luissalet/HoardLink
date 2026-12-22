'use strict';
// The palette while the Hub is off: a note is kept and handed over when it is back, and the Hub is started.
const shell = window.hoardOutside;
const es = (navigator.language || 'es').startsWith('es');
const tr = (a, b) => (es ? a : b);
const input = document.getElementById('text');
const rows = document.getElementById('rows');
let active = 0;
let starting = false;
input.placeholder = tr('Apuntar algo', 'Note something down');

function list() {
  const text = input.value.trim();
  return [text && { label: tr(`Apuntar: ${text}`, `Note down: ${text}`), run: () => { shell.say('note', { text, source: 'shortcut', key: crypto.randomUUID() }); input.value = ''; shell.say('mode', { mode: 'none' }); } },
    { label: starting ? tr('Encendiendo el Hub', 'Starting the Hub') : tr('Encender el Hub', 'Start the Hub'), run: () => { starting = true; shell.say('start'); draw(); } }].filter(Boolean);
}
function draw() {
  const all = list();
  active = Math.min(active, all.length - 1);
  rows.replaceChildren(...all.map((r, i) => {
    const b = document.createElement('button');
    const label = document.createElement('b');
    label.textContent = r.label;
    b.append(label);
    b.setAttribute('aria-selected', String(i === active));
    b.onclick = r.run;
    return b;
  }));
  const note = document.createElement('p');
  note.textContent = tr('El Hub está apagado. Lo que apuntes entra en cuanto vuelva.', 'The Hub is off. What you note comes in as soon as it is back.');
  rows.append(note);
}
input.addEventListener('input', () => { active = 0; draw(); });
addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { e.preventDefault(); shell.say('mode', { mode: 'none' }); } else if (e.key === 'Enter') { e.preventDefault(); list()[active]?.run(); } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = list().length; active = (active + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; draw(); }
});
shell.on((m) => {
  if (m.do === 'open') { active = 0; draw(); input.focus(); requestAnimationFrame(() => setTimeout(() => shell.say('seen', { n: m.n }), 0)); }
  if (m.do === 'gone') input.value = '';
});
draw();
shell.say('ready');
