// What the person has chosen on a page, and what the page says of itself. Injected when the person asks for something and
// not before; it reads, and leaves nothing behind. Everything it returns is data written by a stranger: it is shown and
// kept as text, never run or obeyed.

/** Runs in the page (executeScript): it must not use anything from outside its own body. `target` is what a right click named. */
export function grabPage(target) {
  const tidy = (s, n = 400) => String(s ?? '').replace(/[\s\u00a0]+/g, ' ').trim().slice(0, n);
  const abs = (u) => { if (!u) return ''; try { const x = new URL(u, document.baseURI); return /^(https?|blob|data):$/.test(x.protocol) ? x.href : ''; } catch { return ''; } };
  const meta = (...names) => { for (const n of names) { const v = tidy(document.querySelector(`meta[property="${n}"],meta[name="${n}"],meta[itemprop="${n}"]`)?.content, 1000); if (v) return v; } return ''; };
  const list = (v) => (Array.isArray(v) ? v : v === undefined || v === null || v === '' ? [] : [v]);
  const nameOf = (v) => tidy(list(v).map((x) => (typeof x === 'object' ? x.name || x.legalName || '' : x)).filter(Boolean).join(', '), 200);
  const urlIn = (v) => abs(list(v).map((x) => (typeof x === 'object' ? x.url || x.contentUrl || x['@id'] || '' : x)).find(Boolean) || '');
  const seen = (node) => { if (!node || !node.isConnected) return false; const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== 'hidden'; };
  const inView = (node) => { const r = node.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; };

  // ---- what the page says of itself: structured data first, then its meta tags
  const said = [];
  for (const script of document.querySelectorAll('script[type="application/ld+json" i]')) {
    if (script.textContent.length > 2_000_000) continue;
    let data = null; try { data = JSON.parse(script.textContent.replace(/^\s*(\/\/)?<!\[CDATA\[|\]\]>\s*$/g, '')); } catch { continue; }
    const walk = (node, depth) => {
      if (Array.isArray(node)) { node.slice(0, 200).forEach((x) => walk(x, depth)); return; }
      if (!node || typeof node !== 'object' || depth > 4) return;
      if (node['@type']) said.push(node);
      if (node['@graph']) walk(node['@graph'], depth + 1);
      for (const k of ['mainEntity', 'mainEntityOfPage', 'about', 'itemListElement', 'item']) if (node[k] && typeof node[k] === 'object') walk(node[k], depth + 1);
    };
    walk(data, 0);
  }
  const micro = (type) => {                    // the same words written in the markup itself
    const root = document.querySelector(`[itemtype*="schema.org/${type}" i]`); if (!root) return null;
    const read = (scope) => {
      const out = { '@type': (scope.getAttribute('itemtype') || '').split('/').pop() };
      for (const node of scope.querySelectorAll('[itemprop]')) {
        if (node.parentElement?.closest('[itemscope]') !== scope) continue;
        const value = node.hasAttribute('itemscope') ? read(node) : node.getAttribute('content') || node.getAttribute('datetime') || (node.tagName === 'IMG' ? node.currentSrc || node.src : node.tagName === 'A' || node.tagName === 'LINK' ? node.href : tidy(node.innerText || node.textContent, 4000));
        for (const key of node.getAttribute('itemprop').split(/\s+/)) out[key] = out[key] === undefined ? value : [...list(out[key]), value];
      }
      return out;
    };
    return read(root);
  };
  const typed = (...types) => { const is = (x) => list(x['@type']).some((t) => types.includes(String(t).replace(/^.*[/#]/, ''))); const found = said.filter(is); return found.sort((a, b) => Object.keys(b).length - Object.keys(a).length)[0] || types.map(micro).find(Boolean) || null; };

  const canonical = abs(document.querySelector('link[rel="canonical" i]')?.getAttribute('href') || '');
  const article = typed('Article', 'NewsArticle', 'BlogPosting', 'TechArticle', 'ScholarlyArticle', 'Report', 'ReportageNewsArticle', 'OpinionNewsArticle', 'MedicalScholarlyArticle');
  const page = {
    url: location.href,
    canonical: canonical && new URL(canonical).host === location.host ? canonical : '',
    title: tidy(meta('og:title', 'citation_title', 'dc.title') || nameOf(article?.headline) || document.title || location.hostname, 300),
    lang: (document.documentElement.lang || '').slice(0, 12),
    site: tidy(meta('og:site_name', 'application-name', 'citation_journal_title') || nameOf(article?.publisher), 120) || location.hostname.replace(/^www\./, ''),
    author: nameOf(article?.author) || meta('author', 'article:author', 'citation_author', 'dc.creator').replace(/^https?:\/\/\S+$/, '') || tidy(document.querySelector('[rel="author" i],[itemprop="author" i],.byline,.author')?.textContent, 120),
    published: tidy(article?.datePublished || meta('article:published_time', 'citation_publication_date', 'citation_date', 'dc.date', 'date') || document.querySelector('time[datetime]')?.getAttribute('datetime'), 40),
    description: tidy(meta('og:description', 'description', 'twitter:description'), 500),
    image: abs(meta('og:image', 'og:image:url', 'twitter:image')),
    license: urlIn(article?.license) || abs(document.querySelector('a[rel~="license" i],link[rel~="license" i]')?.getAttribute('href') || ''),
    doi: meta('citation_doi', 'dc.identifier').replace(/^doi:/i, ''),
    type: document.contentType, hoard: Boolean(document.querySelector('hoard-gestures')),
  };

  // ---- the parts one can take
  const headingOf = (node) => { let last = ''; for (const h of document.querySelectorAll('h1,h2,h3,h4,h5,h6,caption')) { if (h.compareDocumentPosition(node) & 4) last = tidy(h.textContent, 160) || last; else break; } return last; };
  function tableOf(node) {
    if (!node) return null;
    const grid = node.tagName !== 'TABLE'; const rows = []; let head = 0; let total = 0; let spans = [];
    const lines = grid ? [...node.querySelectorAll('[role="row"]')] : [...node.rows].filter((r) => r.closest('table') === node);
    for (const line of lines) {
      if (!seen(line)) continue;
      total += 1; if (rows.length >= 5000) continue;
      const cells = grid ? [...line.querySelectorAll('[role="gridcell"],[role="cell"],[role="columnheader"],[role="rowheader"]')] : [...line.cells]; const row = [];
      const take = () => { while (spans[row.length]?.left > 0) { spans[row.length].left -= 1; row.push(spans[row.length].value); } };
      for (const cell of cells) {
        take(); if (row.length >= 200) break;
        const field = cell.querySelector('input:not([type=hidden]):not([type=password]),select');
        const value = tidy(cell.innerText || (field ? (field.tagName === 'SELECT' ? field.selectedOptions[0]?.text : field.type === 'checkbox' ? (field.checked ? '✓' : '') : field.value) : '') || cell.querySelector('img')?.alt || cell.getAttribute('aria-label'), 4000);
        const down = Math.min(1000, cell.rowSpan || 1); const across = Math.min(200, cell.colSpan || 1);
        for (let i = 0; i < across; i += 1) { if (down > 1) spans[row.length] = { left: down - 1, value }; row.push(value); }
      }
      take(); if (!row.some(Boolean)) continue;
      if (rows.length === head && cells.length && (cells.every((c) => c.tagName === 'TH' || c.getAttribute('role') === 'columnheader') || !grid && line.parentElement.tagName === 'THEAD')) head += 1;
      rows.push(row);
    }
    const wide = Math.max(0, ...rows.map((r) => r.length)); if (rows.length < 2 || wide < 2) return null;
    for (const r of rows) while (r.length < wide) r.push('');
    if (head > 1) { const top = rows.splice(0, head); rows.unshift(top[0].map((_, i) => [...new Set(top.map((r) => r[i]).filter(Boolean))].join(', '))); head = 1; }
    const label = node.getAttribute('aria-labelledby') && document.getElementById(node.getAttribute('aria-labelledby').split(' ')[0]);
    return { title: tidy(node.caption?.innerText || node.getAttribute('aria-label') || label?.textContent || headingOf(node) || page.title, 160), rows, head: head > 0, total: Math.max(total - head, Number(node.getAttribute('aria-rowcount')) || 0), columns: wide };
  }
  const isTable = (node) => node && (node.matches('[role="grid"],[role="table"],[role="treegrid"]') || (node.tagName === 'TABLE' && node.getAttribute('role') !== 'presentation' && node.rows.length > 1 && !node.querySelector('table') && [...node.rows].some((r) => r.cells.length > 1)));
  const tableAt = (node) => { let at = node instanceof Element ? node : node?.parentElement; while (at) { if (at.matches('table,[role="grid"],[role="table"],[role="treegrid"]') && isTable(at)) return at; at = at.parentElement; } return null; };

  function imageOf(node, src) {
    if (!node && !src) return null;
    const img = node?.tagName === 'PICTURE' ? node.querySelector('img') : node;
    const shown = abs(src || img?.currentSrc || img?.src || img?.getAttribute?.('data-src') || ''); if (!shown) return null;
    let best = shown; let width = 0;
    for (const set of [img?.srcset, ...[...(img?.closest?.('picture')?.querySelectorAll('source') || [])].map((s) => s.srcset)]) {
      for (const part of String(set || '').split(/,\s+(?=\S)/)) { const [u, w] = part.trim().split(/\s+/); const n = parseFloat(w) || 0; if (/w$/.test(w || '') && n > width && n <= 5000 && abs(u)) { width = n; best = abs(u); } }
    }
    const linked = img?.closest?.('a[href]')?.href || ''; if (/\.(jpe?g|png|webp|gif|avif)([?#]|$)/i.test(linked) && !/\/(wiki|File:)/.test(linked)) best = linked;
    const figure = img?.closest?.('figure,[itemtype*="ImageObject" i],.wp-caption,.thumb'); const caption = tidy((figure?.querySelector('figcaption,.wp-caption-text,.thumbcaption,[itemprop="caption"]') || {}).innerText, 500);
    const file = (u) => { try { return decodeURIComponent(new URL(u).pathname.split('/').pop()); } catch { return ''; } };
    const known = said.filter((x) => list(x['@type']).includes('ImageObject')).concat(said.flatMap((x) => list(x.image)).filter((x) => x && typeof x === 'object'))
      .find((x) => [x.contentUrl, x.url, x['@id']].some((u) => u && (abs(u) === shown || abs(u) === best || (file(abs(u)) && file(abs(u)) === file(best)))));
    const credit = figure?.querySelector('[class*="credit" i],[class*="copyright" i],[class*="author" i],[itemprop="copyrightHolder"],[itemprop="author"],[itemprop="creditText"],small,cite');
    const written = /(?:^|[\s.(|])(?:foto(?:graf[ií]a)?|imagen|ilustraci[oó]n|autor[ae]?|cr[eé]dito|photo(?:graph)?|image|illustration|credit|courtesy)\s*(?:de|by|of|por)?\s*[:|/]?\s+([^.|()]{2,80})|(?:©|\(c\)|copyright)\s*(?:\d{4}\s*)?([^.|()]{2,80})/i.exec(caption);
    return {
      src: best, shown, alt: tidy(img?.alt || '', 300), caption, title: tidy(img?.alt || caption || known?.name || img?.title || page.title, 200),
      author: nameOf(known?.creator || known?.author || known?.copyrightHolder) || tidy(known?.creditText, 160) || tidy(credit?.innerText, 160).replace(/^(foto|photo|imagen|image|cr[eé]dito|credit|©|\(c\))\s*(de|by|por)?\s*[:|/]?\s*/i, '') || tidy(written?.[1] || written?.[2], 120),
      license: urlIn(known?.license) || tidy(known?.copyrightNotice, 200) || abs(figure?.querySelector('a[rel~="license" i],a[href*="creativecommons.org/licenses"]')?.getAttribute('href') || ''),
      width: img?.naturalWidth || 0, height: img?.naturalHeight || 0,
      box: img?.getBoundingClientRect ? (({ x, y, width: w, height: h }) => ({ x, y, width: w, height: h }))(img.getBoundingClientRect()) : null,
    };
  }

  const embed = (src) => { const m = /(?:youtube(?:-nocookie)?\.com\/embed\/|youtu\.be\/)([\w-]{6,})/.exec(src || ''); if (m) return `https://www.youtube.com/watch?v=${m[1]}`; const v = /player\.vimeo\.com\/video\/(\d+)/.exec(src || ''); return v ? `https://vimeo.com/${v[1]}` : ''; };
  function videoOf(node) {
    const about = typed('VideoObject'); const frame = [...document.querySelectorAll('iframe[src]')].map((f) => embed(f.src)).find(Boolean) || '';
    const own = node || [...document.querySelectorAll('video')].filter((v) => seen(v) && v.getBoundingClientRect().width > 200).sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0];
    const kind = meta('og:type'); const main = /^video/.test(kind) || /(^|\.)(youtube\.com|vimeo\.com|twitch\.tv|dailymotion\.com)$/.test(location.hostname) && /watch|video|\/\d+|shorts|clip/.test(location.href);
    const file = own && /^https?:/.test(own.currentSrc || own.src || '') ? own.currentSrc || own.src : '';
    if (!own && !frame && !main && !about) return null;
    const url = main ? location.href : file || frame || urlIn(about?.contentUrl) || location.href;
    return { url, title: tidy(nameOf(about?.name) || own?.title || own?.getAttribute('aria-label') || page.title, 200), poster: abs(own?.poster || '') || urlIn(about?.thumbnailUrl) || page.image, author: nameOf(about?.author || about?.creator), seconds: Math.round(own?.duration) || 0, at: own && !own.paused ? Math.floor(own.currentTime) : Math.floor(own?.currentTime || 0), main: main || Boolean(node) || /^video/.test(kind) };
  }

  function productOf() {
    const p = typed('Product', 'IndividualProduct', 'ProductGroup', 'Book', 'Vehicle'); const offers = p && list(p.offers).flatMap((o) => (o.offers ? [o, ...list(o.offers)] : [o])).filter((o) => o && typeof o === 'object');
    const offer = offers?.find((o) => o.price !== undefined || o.lowPrice !== undefined || o.priceSpecification) || {}; const spec = list(offer.priceSpecification)[0] || {};
    const price = String(offer.price ?? offer.lowPrice ?? spec.price ?? meta('product:price:amount', 'og:price:amount') ?? '').trim();
    if (!(p && (price || offers.length)) && !(/product/.test(meta('og:type')) || price)) return null;
    return {
      name: nameOf(p?.name) || page.title, price: price.slice(0, 40), currency: tidy(offer.priceCurrency || spec.priceCurrency || meta('product:price:currency', 'og:price:currency'), 8), brand: nameOf(p?.brand || p?.manufacturer),
      image: urlIn(p?.image) || page.image, gtin: tidy(p?.gtin13 || p?.gtin || p?.gtin12 || p?.gtin8 || p?.isbn, 40), sku: tidy(p?.sku || p?.mpn, 60), seller: nameOf(offer.seller),
      available: /InStock|LimitedAvailability|OnlineOnly/i.test(offer.availability || '') ? true : /OutOfStock|SoldOut|Discontinued/i.test(offer.availability || '') ? false : null, url: page.canonical || page.url, description: tidy(p?.description || page.description, 600),
    };
  }
  function recipeOf() {
    const r = typed('Recipe'); if (!r) return null;
    const text = JSON.stringify({ '@context': 'https://schema.org', url: page.canonical || page.url, ...r }); if (text.length > 400_000) return null;
    return { name: nameOf(r.name) || page.title, json: text, ingredients: list(r.recipeIngredient || r.ingredients).length, yields: tidy(list(r.recipeYield)[0], 60), author: nameOf(r.author), image: urlIn(r.image) || page.image };
  }
  function eventOf() {
    const e = typed('Event', 'MusicEvent', 'TheaterEvent', 'SportsEvent', 'BusinessEvent', 'Festival', 'ExhibitionEvent', 'ScreeningEvent', 'EducationEvent', 'LiteraryEvent', 'ComedyEvent', 'DanceEvent', 'SocialEvent', 'FoodEvent', 'CourseInstance');
    if (!e || !e.startDate) return null; const where = list(e.location)[0] || {}; const address = typeof where === 'string' ? where : where.address;
    return { name: nameOf(e.name) || page.title, start: tidy(e.startDate, 40), end: tidy(e.endDate, 40), place: tidy([nameOf(where), typeof address === 'object' && address ? [address.streetAddress, address.addressLocality].filter(Boolean).join(', ') : typeof where === 'object' ? address : ''].filter(Boolean).join(', '), 300), url: page.canonical || page.url, description: tidy(e.description, 1000) };
  }
  function personOf() {
    const profile = /profile/.test(meta('og:type')) || said.some((x) => list(x['@type']).includes('ProfilePage')); const p = typed('Person'); if (!p || !(profile || said.length < 4 && !article)) return null;
    const name = nameOf(p.name); if (!name) return null; const contact = list(p.contactPoint)[0] || {};
    return { name, job: nameOf(p.jobTitle), org: nameOf(p.worksFor || p.affiliation), email: tidy(p.email || contact.email, 120).replace(/^mailto:/, ''), phone: tidy(p.telephone || contact.telephone, 40), image: urlIn(p.image), url: page.canonical || page.url, same: list(p.sameAs).map(abs).filter(Boolean).slice(0, 12), description: tidy(p.description, 400) };
  }

  // ---- what is chosen: what the right click named, a selection, what the pointer or the focus is on, and else the page
  const out = { page, chosen: '', target: target || null };
  const selection = getSelection(); const field = document.activeElement; let range = selection && selection.rangeCount && !selection.isCollapsed ? selection.getRangeAt(0) : null;
  let words = range ? selection.toString() : '';
  if (!words.trim() && field && /^(TEXTAREA|INPUT)$/.test(field.tagName) && /^(|text|search|url|textarea)$/.test(field.type || '') && field.selectionEnd > field.selectionStart) { words = field.value.slice(field.selectionStart, field.selectionEnd); range = null; }
  if (!words.trim() && target?.selectionText) words = target.selectionText;
  words = words.replace(/\r\n?/g, '\n').replace(/[ \t\u00a0]+/g, ' ').replace(/ ?\n ?/g, '\n').replace(/\n{3,}/g, '\n\n').trim().slice(0, 200_000);

  const under = [...document.querySelectorAll(':hover')].reverse(); const tables = [];
  const addTable = (node, only) => { if (!node || tables.some((t) => t.node === node)) return; const table = tableOf(node); if (table) tables.push({ node, table: only ? { ...table, ...only(table) } : table }); };
  let around = null;
  if (range) {
    around = tableAt(range.commonAncestorContainer) || [...(range.commonAncestorContainer.querySelectorAll?.('table') || [])].find((t) => isTable(t) && range.intersectsNode(t) && tidy(t.innerText, 1e6).length > words.length * 0.6);
    if (around) {
      const marked = around.tagName === 'TABLE' ? [...around.rows].filter((r) => range.intersectsNode(r) && selection.containsNode(r, true)) : [];
      const several = marked.length > 1 || around.contains(range.commonAncestorContainer) === false; if (several) out.chosen = 'table'; addTable(around);
    }
  }
  const media = target?.mediaType; const src = target?.srcUrl; const bySrc = (sel) => src && [...document.querySelectorAll(sel)].find((n) => [n.currentSrc, n.src].includes(src));
  const pointed = under.find((n) => /^(IMG|PICTURE|VIDEO)$/.test(n.tagName)) || under[0]?.querySelector?.(':scope > img, :scope > picture > img');
  if (media === 'image') { out.image = imageOf(bySrc('img') || null, src); out.chosen = 'image'; }
  else if (media === 'video') { out.video = videoOf(bySrc('video') || null); out.chosen = 'video'; }
  else if (words) { if (!out.chosen) out.chosen = 'quote'; }
  else if (target?.linkUrl) out.chosen = 'link';
  if (words) {
    out.quote = { text: words };
    const anchor = range && globalThis.hoardText?.anchorOf(range); if (anchor) out.quote.anchor = anchor;
  }
  if (!out.image && pointed && pointed.tagName !== 'VIDEO' && pointed.getBoundingClientRect().width >= 80) { out.image = imageOf(pointed); if (!out.chosen && out.image) out.chosen = 'image'; }
  if (!out.video) out.video = videoOf(pointed?.tagName === 'VIDEO' ? pointed : null);
  if (!out.chosen && pointed?.tagName === 'VIDEO' && out.video) out.chosen = 'video';
  const hoveredTable = tableAt(under[0]); addTable(hoveredTable); if (!out.chosen && hoveredTable && tables.length) out.chosen = 'table';
  const focused = field?.closest?.('a[href]'); const link = target?.linkUrl ? { url: abs(target.linkUrl), node: [...document.links].find((a) => a.href === target.linkUrl) } : { url: '', node: focused || under.find((n) => n.tagName === 'A' && n.href) };
  const href = link.url || abs(link.node?.getAttribute('href') || ''); if (/^https?:/.test(href) && href.split('#')[0] !== location.href.split('#')[0]) { out.link = { url: href, text: tidy(link.node?.innerText || link.node?.title || link.node?.getAttribute('aria-label') || href, 200) }; if (!out.chosen && focused) out.chosen = 'link'; }
  for (const node of [...document.querySelectorAll('table,[role="grid"],[role="table"],[role="treegrid"]')].filter((n) => isTable(n) && seen(n)).sort((a, b) => Number(inView(b)) - Number(inView(a))).slice(0, 12)) { if (tables.length >= 4) break; addTable(node); }
  out.tables = tables.map((t) => t.table);
  if (!out.image) { const big = [...document.images].filter((i) => seen(i) && inView(i) && i.naturalWidth > 300 && i.clientWidth > 200).sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0]; if (big) out.image = { ...imageOf(big), guess: true }; }
  out.product = productOf(); out.recipe = recipeOf(); out.event = eventOf(); out.person = personOf();
  if (!out.chosen) out.chosen = out.recipe ? 'recipe' : out.product ? 'product' : out.event ? 'event' : out.video?.main ? 'video' : out.person ? 'person' : 'page';
  if (!out.recipe) delete out.recipe; if (!out.product) delete out.product; if (!out.event) delete out.event; if (!out.person) delete out.person; if (!out.video) delete out.video;
  return out;
}

/** The page as the browser shows it (what you see signed in), for Links. */
export function wholePage() {
  return { url: location.href, title: document.title, contentType: document.contentType, html: document.documentElement.outerHTML };
}

/** The readable words of the page, for Faustus: its main part, block by block, without menus or forms. */
export function readablePage(most) {
  const root = document.querySelector('article') && document.querySelectorAll('article').length === 1 ? document.querySelector('article') : document.querySelector('main,[role="main"]') || document.body;
  const skip = 'script,style,noscript,template,nav,footer,aside,form,button,select,textarea,input,iframe,svg,canvas,[aria-hidden="true"],[hidden],[role="navigation"],[role="banner"],[role="contentinfo"],[role="search"],[role="dialog"]';
  const lines = []; let line = '';
  const flush = () => { const t = line.replace(/[\s\u00a0]+/g, ' ').trim(); if (t) lines.push(t); line = ''; };
  const walk = (node) => {
    if (node.nodeType === 3) { line += node.data; return; } if (node.nodeType !== 1 || (node !== root && node.matches(skip))) return;
    const tag = node.tagName; const style = getComputedStyle(node); if (style.display === 'none' || style.visibility === 'hidden') return;
    if (tag === 'BR') { flush(); return; } const block = !/^(inline|contents|ruby)/.test(style.display); if (block) flush();
    if (/^H[1-6]$/.test(tag)) line = '#'.repeat(Number(tag[1])) + ' '; else if (tag === 'LI') line = '- '; else if (tag === 'IMG' && node.alt) line += ` [${node.alt}] `;
    if (/^T[DH]$/.test(tag) && node.previousElementSibling) { line = (lines.pop() || '') + ' | '; }
    for (const child of (node.shadowRoot || node).childNodes) walk(child);
    if (block) flush();
  };
  walk(root); const text = lines.join('\n').replace(/\n(?=# )/g, '\n\n');
  return { url: location.href, title: document.title, text: text.slice(0, most), cut: text.length > most, total: text.length, selection: String(getSelection() || '').trim().slice(0, 20000) };
}

/** The bytes of a picture as the page can read them, or null when its server does not let the page. */
export async function pictureBytes(src) {
  try {
    const answer = await fetch(src, { credentials: 'include', cache: 'force-cache' }); if (!answer.ok) return null;
    const blob = await answer.blob(); if (!/^image\//.test(blob.type) || blob.size > 40 * 1024 * 1024) return null;
    return await new Promise((resolve) => { const r = new FileReader(); r.onload = () => resolve({ type: blob.type, data: String(r.result).split(',')[1] || '' }); r.onerror = () => resolve(null); r.readAsDataURL(blob); });
  } catch { return null; }
}
