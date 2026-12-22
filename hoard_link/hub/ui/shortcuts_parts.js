// Pieces of the Shortcuts page: nodes, the list to choose from, texts with data in them, and a thing as it really looks.
import {closeMenu, esc, icon, lang, mark, norm, phone, tint, tr, when} from '/ui/desk_text.js';

export const T = o => o && typeof o === 'object' ? (o[lang()] || o.es || o.en || '') : String(o ?? '');
export function h(sel, props, ...kids) {
  const [tag, ...cls] = sel.split('.'), n = document.createElement(tag || 'div');
  if (cls.length) n.className = cls.join(' ');
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) n[k] = v; else if (k === 'html') n.innerHTML = v; else if (k === 'value' || k === 'checked' || k === 'disabled') n[k] = v; else n.setAttribute(k, v === true ? '' : v);
  }
  n.append(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false)); return n;
}
export const ic = (name, cls) => { const t = document.createElement('template'); t.innerHTML = icon(name, cls || ''); return t.content.firstElementChild; };
export const appMark = app => h('i.h-canal', {style: `--hoard-tono:${tint(app)};--tono:${tint(app)}`});
export const post = (path, body) => ask('POST', path, body);
export const get = path => ask('GET', path);
async function ask(method, path, body) {
  try {
    const res = await fetch('/api/shortcuts' + path, method === 'POST' ? {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})} : {});
    const data = await res.json().catch(() => ({})); if (data.ok === undefined) data.ok = res.ok; data.http = res.status; return data;
  } catch (_) { return {ok: false, http: 0, error: tr('El Hub no responde', 'The Hub is not answering')}; }
}
// An error said in both languages comes as «es / en».
export const said = r => { const t = r?.problems?.[0] ? T(r.problems[0]) : String(r?.error || tr('No se pudo', 'It could not be done')); const p = t.split(' / '); return p.length === 2 ? p[lang() === 'es' ? 0 : 1] : t; };
export const base = type => String(type || 'data').split('/')[0];
export const button = (text, onclick, cls = '', more = {}) => h('button.h-btn' + cls, {type: 'button', onclick, ...more}, text);
export const iconBtn = (name, label, onclick, cls = '.h-btn-0') => h('button.h-btn.h-btn-i' + cls, {type: 'button', onclick, 'aria-label': label, title: label}, ic(name));
export const seg = (options, value, pick, label) => h('div.h-seg', {role: 'group', 'aria-label': label || null}, options.map(([id, text]) => h('button.is-plain', {type: 'button', 'aria-pressed': String(id === value), onclick: () => pick(id)}, text)));
/** A part of a sentence that can be touched. */
export const slot = (text, open, {empty = false} = {}) => h('button.at-h.is-plain' + (empty ? '.vacio' : ''), {type: 'button', 'aria-haspopup': 'listbox', onclick: e => open(e.currentTarget)}, text);

// -- choosing from a list -----------------------------------------------------------------------------------------------
let up = null;
export function closePick() { if (up) { up.off(); up.node.remove(); const back = up.back; up = null; if (back?.isConnected) back.focus?.({preventScroll: true}); } }
/** groups: [{name, rows: [{label, detail, end, app, icon, run, words, on}]}], or a function of what is typed that gives them (a promise is fine). */
export function pick(at, groups, {placeholder = tr('Buscar', 'Search'), width = 340, first = 9, search = null, empty = ''} = {}) {
  closeMenu(); closePick();
  const node = h('div.at-pop.h.h-suelto', {role: 'dialog'}), list = h('div.at-pop-l', {role: 'listbox'}), back = document.activeElement;
  const live = typeof groups === 'function', total = live ? 99 : groups.reduce((n, g) => n + g.rows.length, 0);
  const input = h('input.at-pop-q', {type: 'text', placeholder, 'aria-label': placeholder, autocomplete: 'off', spellcheck: 'false'});
  if (search ?? total > 8) node.append(input);
  node.append(list); document.body.append(node); node.style.width = phone.matches ? '' : width + 'px';
  const open = new Set(); let turn = 0, rows = [], now = 0;
  const choose = r => { closePick(); r.run?.(); };
  const move = d => { if (!rows.length) return; rows[now]?.node.removeAttribute('aria-selected'); now = (now + d + rows.length) % rows.length; rows[now].node.setAttribute('aria-selected', 'true'); rows[now].node.scrollIntoView({block: 'nearest'}); };
  async function draw() {
    const mine = ++turn, q = norm(input.value), terms = q.split(/\s+/).filter(Boolean), all = live ? await groups(input.value.trim()) : groups;
    if (mine !== turn || !up) return;
    rows = []; const out = [];
    for (const g of all) {
      let found = !terms.length || live ? g.rows : g.rows.filter(r => { const hay = norm([r.label, r.detail, r.end, r.words].join(' ')); return terms.every(t => hay.includes(t)); });
      if (terms.length && !live) found = [...found].sort((a, b) => norm(b.label).startsWith(terms[0]) - norm(a.label).startsWith(terms[0]));
      if (!found.length) continue;
      if (g.name) out.push(h('h4', null, g.name));
      const key = g.name || '', cut = !terms.length && !open.has(key) && found.length > first + 2 ? first : found.length;
      for (const r of found.slice(0, cut)) {
        const n = h('button.at-op.is-plain' + (r.detail ? '.dos' : ''), {type: 'button', role: 'option', 'aria-current': r.on ? 'true' : null, onclick: () => choose(r)},
          r.icon ? ic(r.icon) : r.dot ? appMark(r.dot) : null, h('span.at-op-t', null, h('b', null, r.label), r.detail ? h('span', null, r.detail) : null), r.end ? h('small', null, r.app ? appMark(r.app) : null, r.end) : null);
        rows.push({node: n, r}); out.push(n);
      }
      if (cut < found.length) out.push(h('button.at-mas.is-plain', {type: 'button', onclick: () => { open.add(key); draw(); }}, tr(`${found.length - cut} más`, `${found.length - cut} more`)));
    }
    if (!rows.length) out.push(h('p.at-nada', null, empty || tr('Nada con esas palabras', 'Nothing with those words')));
    list.replaceChildren(...out); now = 0; if (terms.length || !input.isConnected) rows[0]?.node.setAttribute('aria-selected', 'true'); place();
  }
  function place() {
    if (phone.matches) return;
    const a = at.getBoundingClientRect(), b = node.getBoundingClientRect(), below = innerHeight - a.bottom - 40;
    node.style.left = Math.max(8, Math.min(a.left, innerWidth - b.width - 8)) + 'px'; node.style.maxHeight = Math.min(460, Math.max(below, a.top - 50)) + 'px';
    node.style.top = (below >= Math.min(300, b.height) || below > a.top ? a.bottom + 4 : Math.max(46, a.top - Math.min(460, node.getBoundingClientRect().height) - 4)) + 'px';
  }
  node.onkeydown = e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); rows[now]?.node.getAttribute('aria-selected') ? move(e.key === 'ArrowDown' ? 1 : -1) : move(0); }
    else if (e.key === 'Enter' && rows[now]) { if (document.activeElement?.classList.contains('at-mas')) return; e.preventDefault(); choose(rows[now].r); }
    else if (e.key === 'Escape') { e.preventDefault(); closePick(); }
    e.stopPropagation();
  };
  input.oninput = draw;
  const off = e => { if (!node.contains(e.target)) closePick(); };
  setTimeout(() => document.addEventListener('pointerdown', off, true));
  up = {node, back, off: () => document.removeEventListener('pointerdown', off, true)};
  draw().then(() => (input.isConnected && !phone.matches ? input : list.querySelector('button') || node).focus?.({preventScroll: true}));
  return node;
}

// -- a text with data in it ------------------------------------------------------------------------------------------------
const DATA = {'thing.title': ['Título', 'Title'], 'thing.summary': ['Resumen', 'Summary'], 'thing.project': ['Proyecto', 'Project'], 'thing.app': ['App', 'App'], 'thing.text': ['Texto', 'Text'], 'result.title': ['Título de lo que sale', 'Title of the result'],
  'result.text': ['Texto de lo que sale', 'Text of the result'], 'result.open': ['Enlace', 'Link'], 'result.uri': ['Dirección', 'Address'], today: ['Fecha de hoy', "Today's date"], count: ['Cuántas', 'How many']};
let words = {};
export const wordsOf = w => { words = w || {}; };
const first = w => w ? w[0].toUpperCase() + w.slice(1) : '';
export const dataName = (path, fields) => T(fields?.find(f => f.path === path)?.label) || (DATA[path] ? tr(...DATA[path]) : ((last, w = words[last] || words[last.replace(/_id$/, '')]) => first(w ? tr(...w) : last.replace(/_/g, ' ')))(path.split('.').pop()));
/** An input where ${thing.title} is a word in a box. `fields()` gives what can be named; `onchange(text)` hears every change. */
export function dataText(value, {fields, onchange, lines = false, placeholder = '', label = ''}) {
  const chip = path => h('span.at-d', {contenteditable: 'false', 'data-p': path}, dataName(path, fields()));
  const box = h('div.h-campo.at-t' + (lines ? '.largo' : ''), {contenteditable: 'true', role: 'textbox', 'aria-multiline': String(lines), 'aria-label': label || placeholder, 'data-ph': placeholder, spellcheck: 'true'});
  const fill = text => { box.replaceChildren(); let at = 0; for (const m of String(text ?? '').matchAll(/\$\{([\w.-]+)\}/g)) { box.append(text.slice(at, m.index), chip(m[1])); at = m.index + m[0].length; } box.append(String(text ?? '').slice(at)); mark(); };
  const read = n => [...n.childNodes].map(c => c.nodeType === 3 ? c.data : c.dataset?.p ? '${' + c.dataset.p + '}' : c.nodeName === 'BR' ? '\n' : (c.nodeName === 'DIV' ? '\n' : '') + read(c)).join('');
  const mark = () => box.classList.toggle('nada', !read(box).trim());
  const tell = () => { mark(); onchange(read(box).replace(/\u00a0/g, ' ').replace(lines ? /\n{3,}/g : /\s*\n\s*/g, lines ? '\n\n' : ' ').replace(/^\n|\n$/g, '')); };
  box.oninput = tell;
  box.onkeydown = e => { if (e.key === 'Enter' && !lines) e.preventDefault(); if (e.key !== 'Escape') e.stopPropagation(); };
  box.onpaste = e => { e.preventDefault(); document.execCommand('insertText', false, e.clipboardData.getData('text/plain')); };
  let spot = null;
  box.onblur = () => { const s = getSelection(); spot = s.rangeCount && box.contains(s.getRangeAt(0).startContainer) ? s.getRangeAt(0).cloneRange() : null; };
  const add = iconBtn('plus', tr('Poner un dato', 'Put in a value'), e => pick(e.currentTarget, [{rows: fields().map(f => ({label: T(f.label), end: String(f.value || '').slice(0, 40), run: () => {
    const c = chip(f.path); if (spot && box.contains(spot.startContainer)) { spot.deleteContents(); spot.insertNode(c); } else box.append(c); c.after('\u00a0'); tell(); box.focus(); getSelection().collapse(c.nextSibling, 1);
  }}))}], {width: 320}), '.h-btn-0.h-btn-s');
  fill(value); return h('div.at-tx', null, box, add);
}

// -- a thing as it looks ------------------------------------------------------------------------------------------------------
let gestures = null;
export const painter = () => gestures ||= import('/api/family/gestures.js').catch(() => null);
export function mini(thing, cls = '') {
  const box = h('div.at-mini' + cls, {'data-t': base(thing?.type)}); painter();
  if (thing?.uri) box.append(h('hoard-preview', {uri: thing.uri, small: true, fill: true, type: thing.type}));
  else if (thing?.text) { const p = h('hoard-preview', {small: true, fill: true}); painter().then(() => { p.data = {blocks: [{as: 'text', text: thing.text, format: /markdown/.test(thing.type) ? 'markdown' : 'plain'}]}; }); box.append(p); }
  else box.append(ic(base(thing?.type)));
  return box;
}
export function seen(thing, {meta = '', cls = '', appName = a => a} = {}) {
  const more = [thing.app ? appName(thing.app) : '', meta || thing.summary || (thing.updated ? when(thing.updated) : '')].filter(Boolean);
  const box = h('div.at-ve' + cls, thing.uri ? {'data-hoard-thing': thing.uri, tabindex: '0', role: 'button', title: thing.title || ''} : null, mini(thing),
    h('div.at-ve-t', null, h('b', null, thing.title || thing.name || thing.path || ''), h('small', null, thing.app ? appMark(thing.app) : null, h('span', null, more.join(', '))), thing.path ? h('small.ruta', {title: thing.path}, thing.path) : null));
  if (thing.uri) { const look = () => window.hoardGestures?.preview?.(thing.uri, {from: box.firstChild}); box.onclick = look; box.onkeydown = e => { if (e.key === 'Enter') look(); }; }
  return box;
}
export {esc, mark};
