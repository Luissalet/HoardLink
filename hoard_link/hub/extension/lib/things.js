// From what was read on a page to things the palette can hold: each with its material (docs/commons/materials.es.md), a
// title, a line of detail and something to look at. No browser API here, so it is tested on its own.
import { say } from './words.js';

const pad = (n) => String(n).padStart(2, '0');
const cell = (v) => (/[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
export const csvOf = (rows) => rows.map((r) => r.map((v) => cell(String(v ?? ''))).join(',')).join('\r\n') + '\r\n';
export const tsvOf = (rows) => rows.map((r) => r.map((v) => String(v ?? '').replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\n');

/** The address with the exact place in it, which any browser opens at the words. */
export function exactAddress(url, quote) {
  const base = String(url || '').split('#')[0]; const words = String(quote?.anchor?.exact || quote?.text || '').replace(/\s+/g, ' ').trim(); if (!base || !words) return base;
  const code = (s) => encodeURIComponent(s.trim()).replace(/-/g, '%2D'); const parts = words.split(' ');
  if (parts.length > 14) return `${base}#:~:text=${code(parts.slice(0, 6).join(' '))},${code(parts.slice(-6).join(' '))}`;
  const before = String(quote?.anchor?.prefix || '').trim().split(' ').slice(-3).join(' '); const after = String(quote?.anchor?.suffix || '').trim().split(' ').slice(0, 3).join(' ');
  return parts.length > 3 || !(before || after) ? `${base}#:~:text=${code(words)}` : `${base}#:~:text=${before ? code(before) + '-,' : ''}${code(words)}${after ? ',-' + code(after) : ''}`;
}

export function dayOf(iso, lang) {
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso || ''); if (!m) return String(iso || '').slice(0, 20);
  return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).toLocaleDateString(lang, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
}
export function priceOf(product, lang) {
  if (!product?.price) return ''; const raw = product.price.replace(/[^\d.,]/g, ''); const n = Number(/,\d{1,2}$/.test(raw) ? raw.replace(/\./g, '').replace(',', '.') : raw.replace(/,/g, ''));
  if (!Number.isFinite(n) || !raw) return [product.price, product.currency].filter(Boolean).join(' ');
  try { return n.toLocaleString(lang, { style: 'currency', currency: product.currency || 'EUR' }); } catch { return `${n} ${product.currency}`; }
}

/** What a quotation carries with it: who said it, where, when, and the address at the exact place. */
export function citation(page, quote, lang) {
  const url = exactAddress(page.canonical || page.url, quote);
  const from = [page.author, page.title && `«${page.title}»`, page.site !== page.author ? page.site : '', dayOf(page.published, lang)].filter(Boolean).join(', ');
  return `«${quote.text}»\n${from ? from + '. ' : ''}${url}`;
}

/** An iCalendar file with the event, in the time its page gives. */
export function icsOf(event) {
  const stamp = (iso) => {
    const m = /^(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):?(\d\d)(?::?(\d\d))?(?:\.\d+)?\s*(Z|[+-]\d\d:?\d\d)?)?/.exec(iso || ''); if (!m) return null;
    if (!m[4]) return [';VALUE=DATE', m[1] + m[2] + m[3]];
    if (!m[7]) return ['', `${m[1]}${m[2]}${m[3]}T${m[4]}${m[5]}${m[6] || '00'}`];
    const d = new Date(`${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6] || '00'}${m[7] === 'Z' ? 'Z' : m[7].replace(/^([+-]\d\d):?(\d\d)$/, '$1:$2')}`);
    return Number.isNaN(d.getTime()) ? null : ['', `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}T${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}Z`];
  };
  const start = stamp(event.start); if (!start) return ''; const end = stamp(event.end);
  const esc = (s) => String(s || '').replace(/([\\;,])/g, '\\$1').replace(/\r?\n/g, '\\n'); const fold = (l) => l.replace(/(.{70})(?=.)/gu, '$1\r\n ');
  const id = [...`${event.url}|${event.start}`].reduce((h, c) => (h * 31 + c.codePointAt(0)) >>> 0, 7).toString(16);
  return ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Hoard//Web//ES', 'BEGIN:VEVENT', `UID:${id}@hoard`, `DTSTAMP:${stamp(new Date().toISOString())[1]}`, `DTSTART${start[0]}:${start[1]}`, end && `DTEND${end[0]}:${end[1]}`,
    `SUMMARY:${esc(event.name)}`, event.place && `LOCATION:${esc(event.place)}`, event.description && `DESCRIPTION:${esc(event.description)}`, event.url && `URL:${event.url}`, 'END:VEVENT', 'END:VCALENDAR', ''].filter((l) => l || l === '').map(fold).join('\r\n');
}

const imageType = (src) => { const m = /\.(jpe?g|png|webp|gif|avif|svg)(?:[?#]|$)/i.exec(src || '') || /^data:image\/(\w+)/.exec(src || ''); return 'image/' + (m ? m[1].toLowerCase().replace('jpg', 'jpeg') : 'jpeg'); };
const facts = (rows) => ({ as: 'facts', items: rows.filter(([, , v]) => v).map(([es, en, value]) => ({ label: { es, en }, value: String(value) })) });

/** The things of a page, the chosen one first: [{key, what, type, title, detail, text | url, preview}]. */
export function itemsOf(grab, lang = 'es') {
  if (!grab?.page) return []; const w = say(lang); const { page } = grab; const out = [];
  const site = { as: 'link', url: page.url, title: page.title, site: page.site };
  const add = (key, what, type, title, detail, holds, blocks) => out.push({ key, what, type, title: String(title || page.title || '').slice(0, 200), detail: detail || '', ...holds, preview: { ok: true, v: 1, title: String(title || '').slice(0, 200), type, blocks: blocks.filter(Boolean) } });
  if (grab.quote?.text) {
    const { quote } = grab; const body = { uri: null, url: exactAddress(page.canonical || page.url, quote), title: page.title, text: quote.text, author: page.author || undefined, published: page.published || undefined, site: page.site, locator: quote.anchor?.heading || undefined };
    add('quote', 'quote', 'quote/json', quote.text.replace(/\s+/g, ' ').slice(0, 90), w.quote, { text: JSON.stringify(body) }, [{ as: 'text', text: quote.text.slice(0, 6000), format: 'plain', truncated: quote.text.length > 6000 }, facts([['De', 'From', page.title], ['Autor', 'Author', page.author], ['Fecha', 'Date', dayOf(page.published, lang)]]), site]);
  }
  (grab.tables || []).forEach((t, i) => {
    const rows = t.head ? t.rows : [t.rows[0].map((_, n) => `${w.column} ${n + 1}`), ...t.rows]; const body = rows.slice(1); const left = Math.max(0, (t.total || 0) - body.length);
    add(`table:${i}`, 'table', 'table/csv', t.title, w.rows(body.length, t.columns) + (left ? `, ${w.missing(left)}` : ''), { text: csvOf(rows) }, [{ as: 'table', columns: rows[0], rows: body.slice(0, 50), total: body.length }, site]);
  });
  if (grab.image?.src) {
    const { image } = grab; const by = [image.author && w.by(image.author), image.width ? `${image.width} × ${image.height}` : ''].filter(Boolean).join(', ');
    add('image', 'image', imageType(image.src), image.title, by, { url: image.src }, [{ as: 'image', src: image.shown || image.src, alt: image.alt, ...(image.width ? { width: image.width, height: image.height } : {}) }, facts([['Autor', 'Author', image.author], ['Licencia', 'Licence', image.license], ['Pie', 'Caption', image.caption], ['Página', 'Page', page.title]])]);
  }
  if (grab.recipe) add('recipe', 'recipe', 'recipe/json', grab.recipe.name, [grab.recipe.ingredients ? w.ingredients(grab.recipe.ingredients) : '', grab.recipe.yields].filter(Boolean).join(', '), { text: grab.recipe.json }, [grab.recipe.image && { as: 'image', src: grab.recipe.image, alt: grab.recipe.name }, recipeText(grab.recipe.json, w), site]);
  if (grab.product) {
    const p = grab.product; const stock = p.available === true ? w.inStock : p.available === false ? w.outOfStock : '';
    add('product', 'product', 'link/url', p.name, [priceOf(p, lang), stock].filter(Boolean).join(', '), { url: p.url }, [p.image && { as: 'image', src: p.image, alt: p.name }, facts([['Precio', 'Price', priceOf(p, lang)], ['Existencias', 'Stock', stock], ['Marca', 'Brand', p.brand], ['Vende', 'Seller', p.seller], ['Código', 'Code', p.gtin || p.sku], ['Tienda', 'Shop', page.site]]), site]);
  }
  if (grab.event && icsOf(grab.event)) { const e = grab.event; add('event', 'event', 'deadline/ics', e.name, [dayOf(e.start, lang) + (/T(\d\d:\d\d)/.exec(e.start) ? ' ' + /T(\d\d:\d\d)/.exec(e.start)[1] : ''), e.place].filter(Boolean).join(', '), { text: icsOf(e) }, [facts([['Empieza', 'Starts', e.start.replace('T', ' ').slice(0, 16)], ['Acaba', 'Ends', e.end.replace('T', ' ').slice(0, 16)], ['Dónde', 'Where', e.place]]), e.description && { as: 'text', text: e.description, format: 'plain' }, site]); }
  if (grab.person) { const p = grab.person; add('person', 'person', 'contact/json', p.name, [p.job, p.org].filter(Boolean).join(', '), { text: JSON.stringify({ name: p.name, emails: p.email ? [p.email] : [], phones: p.phone ? [p.phone] : [], role: p.job || undefined, organization: p.org || undefined, url: p.url, urls: [p.url, ...p.same], notes: p.description || undefined }) }, [p.image && { as: 'image', src: p.image, alt: p.name }, facts([['Trabajo', 'Job', p.job], ['En', 'At', p.org], ['Correo', 'E-mail', p.email], ['Teléfono', 'Phone', p.phone]]), site]); }
  if (grab.video?.url) { const v = grab.video; add('video', 'video', 'link/url', v.title, [v.author, v.seconds ? `${Math.floor(v.seconds / 60)}:${pad(v.seconds % 60)}` : ''].filter(Boolean).join(', '), { url: v.url }, [v.poster && { as: 'image', src: v.poster, alt: v.title }, { as: 'link', url: v.url, title: v.title, site: page.site }]); }
  if (grab.link?.url) add('link', 'link', 'link/url', grab.link.text, hostOf(grab.link.url), { url: grab.link.url }, [{ as: 'link', url: grab.link.url, title: grab.link.text, site: hostOf(grab.link.url) }]);
  add('page', 'page', 'link/url', page.title, [page.site, page.author].filter(Boolean).join(', '), { url: page.canonical || page.url }, [page.image && { as: 'image', src: page.image, alt: page.title }, page.description && { as: 'text', text: page.description, format: 'plain' }, site]);
  const first = { quote: 'quote', table: 'table:0' }[grab.chosen] || grab.chosen; const at = out.findIndex((x) => x.key === first);
  if (at > 0) out.unshift(...out.splice(at, 1));
  return out;
}
export const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } };
function recipeText(json, w) {
  try {
    const r = JSON.parse(json); const flat = (v) => (Array.isArray(v) ? v.flatMap(flat) : typeof v === 'object' && v ? flat(v.itemListElement || v.text || v.name) : v ? [String(v).trim()] : []);
    return { as: 'text', format: 'markdown', text: [`## ${w.ingredientsTitle}`, ...flat(r.recipeIngredient || r.ingredients).map((x) => `- ${x}`), '', `## ${w.steps}`, ...flat(r.recipeInstructions).map((x, i) => `${i + 1}. ${x}`)].join('\n').slice(0, 6000) };
  } catch { return null; }
}
