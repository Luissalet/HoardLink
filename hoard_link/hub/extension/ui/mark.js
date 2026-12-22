// The small window of a highlight: its note, its colour, and whether the highlights of this site show by themselves.
import { ask, el } from './base.js';

const COLOURS = { amber: '#e7ad3c', green: '#62b86e', blue: '#5ca0de', pink: '#e0769c' };
export function open({ start, tabId, w, leave }) {
  const { mark } = start; if (!mark) { leave(); return; }
  let color = mark.color || 'amber'; let gone = false;
  const note = el('textarea.h-campo', { 'aria-label': w.noteHint, placeholder: w.noteHint, maxlength: '2000' }); note.value = mark.note || '';
  const host = (() => { try { return new URL(start.url).hostname.replace(/^www\./, ''); } catch { return ''; } })(); const origin = (() => { try { return new URL(start.url).origin + '/*'; } catch { return ''; } })();
  const finish = async () => {
    if (gone) return; gone = true; const patch = {}; if (note.value.trim() !== (mark.note || '')) patch.note = note.value.trim(); if (color !== (mark.color || 'amber')) patch.color = color;
    if (Object.keys(patch).length) await ask('mark:save', { tabId, id: mark.id, patch }).catch(() => {}); leave();
  };
  const tints = el('div.tintas', { role: 'group', 'aria-label': w.colour }, Object.entries(COLOURS).map(([name, value]) => el('button', { type: 'button', title: w.colours[name], 'aria-label': w.colours[name], 'aria-pressed': String(name === color), style: `--c:${value}`, onclick: (e) => { color = name; for (const b of tints.children) b.setAttribute('aria-pressed', String(b === e.currentTarget)); } })));
  const always = !start.allowed && origin ? el('label.siempre', null, el('span.h-crece', { title: w.always(host) }, w.always(host)), el('input.h-int', { type: 'checkbox', onchange: async (e) => { const box = e.currentTarget; const yes = await chrome.permissions.request({ origins: [origin] }).catch(() => false); box.checked = yes; } })) : null;
  document.body.append(el('form.marca.h-suelto', { role: 'dialog', 'aria-label': w.highlight, onsubmit: (e) => { e.preventDefault(); finish(); } }, el('p.cita', { title: mark.text }, mark.text), note, always,
    el('div.pie', null, tints, el('button.h-btn.h-btn-0', { type: 'button', onclick: async () => { gone = true; await ask('mark:remove', { tabId, id: mark.id }).catch(() => {}); leave(); } }, w.remove), el('button.h-btn.h-btn-1', { type: 'submit' }, w.done))));
  note.focus();
  addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); finish(); } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey || !e.shiftKey && e.target === note)) { e.preventDefault(); finish(); } });
  addEventListener('blur', () => { setTimeout(() => { if (!document.hasFocus()) finish(); }, 150); });
}
