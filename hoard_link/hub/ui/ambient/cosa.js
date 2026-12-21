/* One thing of an app, big: a reference picture, a page to follow, a table. A text is cut in pages that fit. */
let page = 0, pages = 1;
const flat = block => ({as: block.as, src: block.src, images: block.images?.map(i => i.src), image: block.image, poster: block.poster, text: block.text, format: block.format, columns: block.columns,
  rows: block.rows, items: block.items, title: block.title, url: block.url, label: block.label});
export default {
  name: {es: 'Una cosa', en: 'A thing'}, every: 60, grows: false, events: ['*.changed', '*.saved', '*.updated', 'materials.*'],
  async load(ctx) { const d = await ctx.api(`/api/screens/feed?view=cosa&uri=${encodeURIComponent(ctx.params.uri || '')}`); return {found: d.found, title: d.title, type: d.type, blocks: d.blocks.map(flat)}; },
  actions: ctx => (pages > 1 ? [{label: {es: 'Anterior', en: 'Previous'}, run: () => { page = (page + pages - 1) % pages; ctx.repaint(); }}, {label: {es: 'Siguiente', en: 'Next'}, run: () => { page = (page + 1) % pages; ctx.repaint(); }}] : []),
  paint(root, data, ctx) {
    const {el, tr, L} = ctx;
    pages = 1;
    if (!data.found) { root.append(el('p', 'gris', tr('Esto ya no está', 'This is no longer there'))); return; }
    const pictures = data.blocks.flatMap(b => (b.as === 'image' ? [b.src] : b.as === 'gallery' ? b.images : [b.image || b.poster].filter(Boolean))).filter(Boolean);
    if (pictures.length) {
      pages = pictures.length; page %= pages;
      const img = el('img', 'foto'); img.alt = data.title; img.src = pictures[page]; root.append(ctx.tame(img)); return;
    }
    const title = el('p', '', el('b', '', data.title)), body = el('div'), table = data.blocks.find(b => b.as === 'table'), facts = data.blocks.find(b => b.as === 'facts'), text = data.blocks.find(b => b.as === 'text' || b.as === 'code');
    root.append(el('div', 'pila', title, body));
    if (facts) for (const f of facts.items || []) { const row = el('div', 'fila', el('span', 'menor', L(f.label)), el('span', 'crece', f.value)); row.dataset.ambLeast = 1; body.append(row); }
    if (table) {
      const rows = (table.rows || []).map((r, n) => { const row = el('tr', '', r.slice(0, 5).map(c => el('td', /^[-\d.,\s€%$]+$/.test(String(c)) ? 'num' : '', String(c ?? '')))); row.dataset.ambLeast = 2 + n; return row; });
      body.append(el('table', '', table.columns?.length ? el('tr', '', table.columns.slice(0, 5).map(c => el('th', '', c))) : null, rows));
    } else if (text) {
      body.className = text.as === 'code' ? '' : 'lee'; body.style.maxWidth = '34em';
      const parts = String(text.text || '').replace(/^#+\s*/gm, '').replace(/[*_`]{1,3}/g, '').split(/\n{2,}/).filter(p => p.trim());
      const mark = el('span', 'menor tenue', `   99 ${tr('de', 'of')} 99`); title.append(mark);
      const high = ctx.h - (body.offsetTop - title.offsetTop) - 2 * ctx.u, cut = [[]];
      const block = () => { const p = el('p'); p.style.marginBottom = '.6em'; body.append(p); cut.at(-1).push(p); return p; };
      for (const p of parts) {                                   // pages by what really fits: a paragraph can go on in the next one
        let into = block();
        for (const bit of p.match(/[^.!?…]+[.!?…]*[»”"')\]]*\s*/g) || [p]) {
          const words = document.createTextNode(bit); into.append(words);
          if (body.scrollHeight <= high || (cut.at(-1).length === 1 && into.childNodes.length === 1)) continue;
          words.remove(); if (!into.childNodes.length) { into.remove(); cut.at(-1).pop(); }
          body.replaceChildren(); cut.push([]); into = block(); into.append(words);
        }
      }
      pages = cut.length; page %= pages; body.replaceChildren(...cut[page]);
      if (pages > 1) mark.textContent = `   ${page + 1} ${tr('de', 'of')} ${pages}`; else mark.remove();
    }
  },
};
