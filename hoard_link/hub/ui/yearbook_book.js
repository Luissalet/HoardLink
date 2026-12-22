// Hoard Hub — the yearbook as a book: pages of 170 × 240 mm composed from what hoard_link/hub/yearbook_edit.py decides.
//   const { pages, places } = await Yearbook.compose(book, { src });     the pages, for the screen (scaled) and for the PDF
//   const page = Yearbook.flow(book, { src });                            the same in one column, for a narrow screen
// The same code composes both, so what is seen is what is printed. No pictures are cropped by more than a sliver, none is
// stretched, and nothing is set smaller to make it fit: what does not fit goes to the next page.
(() => {
  "use strict";
  const W = 133, H = 196, GAP = 4.4;                 // the text block and the space between pictures, in mm
  const WORDS = {
    es: { contents: "Contenido", threads: "Hilos", pairs: "La primera y la última", open: "Sigue abierto", index: "Índice", told: "Se cuenta en la página", also: "También", a: "a" },
    en: { contents: "Contents", threads: "Threads", pairs: "First and latest", open: "Still open", index: "Index", told: "Told on page", also: "Also", a: "to" },
  };
  const TONES = { argus: 164, atlas: 329, babel: 145, baird: 54, boltagon: 106, borges: 20, cassandra: 188, cicero: 2, coase: 82, cook: 28, cookhoard: 28, daguerre: 299, dantzig: 11, darwin: 98, funes: 220,
    galton: 248, gamerhoard: 278, gulliver: 116, hermes: 182, home: 60, hyde: 46, hypatia: 278, kafka: 125, laplace: 195, ledger: 319, links: 257, lumiere: 339, midas: 268, mopple: 208, nightingale: 238,
    nikias: 68, phidias: 226, phileas: 309, prometheus: 61, prospero: 350, pygmalion: 154, repos: 230, scribe: 90, seurat: 30, silver: 173, talos: 233, tantalus: 135, vitruvius: 202, vulcan: 39, writer: 75 };
  const tone = (app) => TONES[app] ?? [...String(app)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 360, 7);
  const el = (tag, cls = "", ...kids) => { const n = document.createElement(tag); if (cls) n.className = cls; n.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== "")); return n; };
  const ratio = (p) => Math.max(.2, Math.min(5, (p?.w || 4) / (p?.h || 3)));

  /** Text whose quoted titles open their thing. */
  function linked(node, text, refs = []) {
    let rest = String(text ?? "");
    const marks = refs.flatMap((r) => [[`«${r.title}»`, r], [`“${r.title}”`, r], [r.title, r]]);
    while (rest) {
      let at = -1, hit = null;
      for (const [form, ref] of marks) { const i = rest.indexOf(form); if (i >= 0 && (at < 0 || i < at || (i === at && form.length > hit[0].length))) { at = i; hit = [form, ref]; } }
      if (!hit) break;
      const quoted = /^[«“]/.test(hit[0]) ? 1 : 0;
      node.append(rest.slice(0, at + quoted));
      const a = el("a", "yb-a", hit[1].title);
      thing(a, hit[1].uri, hit[1].title);
      node.append(a);
      rest = rest.slice(at + hit[0].length - quoted);
      marks.splice(0, marks.length, ...marks.filter((m) => m[1] !== hit[1]));      // once each
    }
    node.append(rest);
    return node;
  }
  /** Mark a node as a thing: it opens, Space looks at it. */
  function thing(node, uri, title, type) {
    if (!uri) return node;
    node.dataset.hoardThing = uri;
    node.dataset.hoardTitle = title;
    if (type) node.dataset.hoardType = type;
    node.tabIndex = 0;
    if (node.tagName !== "A") node.setAttribute("role", "link");
    return node;
  }
  /** What can be taken out with one touch. */
  const removable = (node, key, name) => { node.dataset.ybOut = key; node.dataset.ybName = name; return node; };
  const editable = (node, key) => { if (key) node.dataset.ybText = key; return node; };

  function parts(book, opts) {
    const T = WORDS[book.lang] ?? WORDS.en, src = opts.src ?? ((p) => p.file);
    const folio = (key, cls = "yb-folio") => { const n = el("span", cls); n.dataset.ybRef = key; return n; };

    const img = (item, w, h, cls = "") => {
      const n = el("img", `yb-img ${cls}`);
      n.src = src(item.picture, item);
      n.alt = item.title ?? "";
      n.decoding = "sync";
      if (w) n.style.width = `${w}mm`;
      if (h) n.style.height = `${h}mm`;
      return n;
    };
    const caption = (item, cls = "") => {
      const text = el("span", "yb-cap-text");
      editable(text, item.key).append(item.caption ?? "");
      const n = el("figcaption", `yb-cap ${cls}`, el("b", "", item.title), " ", text);
      if (item.story) n.append(" ", el("span", "yb-told", `${T.told} `, folio(`story:${item.story}`, "yb-inline"), "."));
      return n;
    };
    const figure = (item, w, h, cls = "") => {
      const n = el("figure", `yb-fig ${cls}`, img(item, w, h), caption(item));
      if (w) n.style.width = `${w}mm`;
      return removable(thing(n, item.uri, item.title, item.type), item.uri, item.title);
    };
    const passage = (item, cls = "") => {
      const words = el("blockquote", "yb-quote");
      for (const line of String(item.quote).split(/\n+/)) words.append(el("p", "", line));
      return removable(thing(el("figure", `yb-passage ${cls}`, words, caption(item)), item.uri, item.title, item.type), item.uri, item.title);
    };
    const note = (item) => removable(thing(el("figure", "yb-note", caption(item)), item.uri, item.title, item.type), item.uri, item.title);
    const also = (list) => {
      const box = el("div", "yb-also");
      for (const group of list) {
        const line = el("p", "", el("b", "", group.head), " ");
        group.rows.forEach((r, i) => line.append(...(i ? [", "] : []), removable(thing(el("a", "yb-a", r.title), r.uri, r.title), r.uri, r.title)));
        box.append(line);
      }
      return box;
    };
    const lead = (c) => c.lead?.text ? linked(editable(el("p", "yb-lead"), c.lead.key), c.lead.text, c.lead.refs) : null;
    const opener = (c) => el("header", "yb-opener", el("h2", "yb-month", c.name, c.year ? el("small", "", ` ${c.year}`) : null), lead(c));

    /** The threads: a band for each, as thick as what was done, in the order they appear. */
    const ribbons = (rows, columns, { width = W, band = 15, labels = true, bleed = 0 } = {}) => {
      const NS = "http://www.w3.org/2000/svg", s = (tag, attrs, ...kids) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); n.append(...kids); return n; };
      const step = width / columns.length, x = (i) => step * (i + .5), top = labels ? 8 : 1, height = top + rows.length * band + 2, most = Math.min(6.4, band * .46);
      const svg = s("svg", { viewBox: `${-bleed} 0 ${width + bleed * 2} ${height}`, class: "yb-ribbons", role: "img", "aria-label": rows.map((r) => r.title).join(", ") });
      svg.style.width = `${width + bleed * 2}mm`;
      svg.style.marginInline = `${-bleed}mm`;
      if (labels) columns.forEach((c, i) => svg.append(s("text", { x: x(i), y: 3, class: "yb-col", "text-anchor": "middle" }, c.short), s("line", { x1: x(i), x2: x(i), y1: 5, y2: height, class: "yb-grid" })));
      rows.forEach((r, n) => {
        const y = top + n * band + band * .66, live = r.values.map((v, i) => (v ? i : -1)).filter((i) => i >= 0);
        if (!live.length) return;
        const first = live[0], last = live.at(-1), end = r.ended ? columns.findIndex((c) => c.key === r.ended) : -1;
        const g = s("g", { class: "yb-ribbon", style: `--tone:${tone(r.app)}` });
        const from = r.before ? -bleed : x(first) - step * .3, open = r.state === "open";
        g.append(s("line", { x1: from, x2: x(last), y1: y, y2: y, class: "yb-hair" }));
        if (open && last < columns.length - 1) g.append(s("line", { x1: x(last), x2: width + bleed, y1: y, y2: y, class: "yb-hair yb-dots" }));
        const point = r.values.map((v, i) => [x(i), v * most / 2]);
        if (r.before && r.values[0]) point.unshift([-bleed, point[0][1] * .8]); else point.unshift([x(0) - step * .5, 0]);
        point.push(r.values.at(-1) && open ? [width + bleed, point.at(-1)[1]] : [x(columns.length - 1) + step * .5, 0]);
        const side = (sign) => point.map(([px, t], i) => { if (!i) return `${px} ${y + sign * t}`; const [qx, q] = point[i - 1], m = (px - qx) / 2; return `C ${qx + m} ${y + sign * q} ${px - m} ${y + sign * t} ${px} ${y + sign * t}`; });
        const back = [...point].reverse().map(([px, t], i, all) => { if (!i) return `L ${px} ${y + t}`; const [qx, q] = all[i - 1], m = (px - qx) / 2; return `C ${qx + m} ${y + q} ${px - m} ${y + t} ${px} ${y + t}`; });
        g.append(s("path", { d: `M ${side(-1).join(" ")} ${back.join(" ")} Z`, class: "yb-band" }));
        if (end >= 0) g.append(s("circle", { cx: x(Math.max(end, last)), cy: y, r: Math.max(1.1, r.values[last] * most / 2 * .5), class: "yb-knot" }));
        const label = s("text", { x: r.before ? 0 : Math.min(from, width * .62), y: y - most * .5 - 1.7, class: "yb-name" }, r.title);
        g.append(label);
        r.said.forEach((said, i) => { if (said) { const hit = s("rect", { x: x(i) - step / 2, y: y - band * .4, width: step, height: band * .8, class: "yb-hit" }); hit.append(s("title", {}, `${columns[i].name}: ${said}`)); g.append(hit); } });
        if (r.uri) { thing(g, r.uri, r.title, r.type); removable(g, r.uri, r.title); }
        svg.append(g);
      });
      return svg;
    };
    const openRow = (o) => {
      const words = editable(el("p", ""), o.key);
      words.append(o.text);
      const n = el("li", "yb-open-row", o.picture ? img(o, null, null) : null, el("div", "", el("h3", "", o.title), words));
      return removable(thing(n, o.uri, o.title, o.type), `open:${o.uri}`, o.title);
    };
    const pairSide = (p, v, cls, w, h) => {
      const body = v.picture ? img({ ...v, title: p.title }, w, h) : el("blockquote", "yb-quote", el("p", "", v.text));
      return thing(el("figure", `yb-side ${cls}`, body, el("figcaption", "yb-cap", v.when)), v.uri, p.title, p.type);
    };
    const indexRow = (r) => {
      const n = el("p", "yb-entry");
      n.append(thing(el("a", "yb-a", r.title), r.uri, r.title, r.type), ", ");
      n.dataset.ybPlaces = r.places.filter((k) => k !== "more").join("\n");
      return n;
    };
    return { T, folio, img, caption, figure, passage, note, also, lead, opener, ribbons, openRow, pairSide, indexRow };
  }

  /** Pictures in rows of one height, each at its own proportion: the arrangement that fills `room` mm best, or null. */
  function rowsFor(items, room, { least = 27, most = 84, caption = 10.5 } = {}) {
    const n = items.length;
    let best = null;
    const walk = (at, rows, used, lowest, heights) => {
      if (used > room) return;
      if (at === n) {
        const spare = room - used, even = Math.max(...heights) - Math.min(...heights);
        const cost = spare + even * .35 + (rows.length > 1 && rows.at(-1).items.length === 1 && rows.at(-1).h >= most ? 12 : 0);
        if (!best || cost < best.cost) best = { cost, rows: rows.map((r) => ({ ...r })) };
        return;
      }
      for (let k = 1; k <= Math.min(4, n - at); k++) {
        const group = items.slice(at, at + k), sum = group.reduce((a, i) => a + ratio(i.picture), 0);
        const h = Math.min(most, (W - GAP * (k - 1)) / sum);
        if (h < least || group.some((i) => h * ratio(i.picture) < 25)) continue;
        // A picture alone may be smaller than the width; its caption goes beside it.
        walk(at + k, [...rows, { items: group, h }], used + h + (rows.length ? GAP + 1 : 0) + (k === 1 && h * ratio(group[0].picture) < W - 34 ? 0 : caption), Math.min(lowest, h), [...heights, h]);
      }
    };
    if (n) walk(0, [], 0, 999, []);
    return best?.rows ?? null;
  }

  async function compose(book, opts = {}) {
    const host = opts.host ?? document.body.appendChild(el("div", "yb-host"));
    const p = parts(book, opts), { T } = p, pages = [], places = {};
    await document.fonts?.ready;

    const add = (cls = "", { foot = "", key = "", blank = false } = {}) => {
      const number = pages.length + 1, page = el("article", `yb-page ${number % 2 ? "yb-right" : "yb-left"} ${cls}`);
      page.dataset.page = number;
      const body = el("div", "yb-body");
      page.append(body);
      if (!blank) page.append(el("footer", "yb-foot", el("span", "", String(number)), el("span", "", foot)));
      if (key && !places[key]) places[key] = number;
      page.dataset.key = key;
      host.append(page);
      pages.push(page);
      return { page, body, number };
    };
    const drop = (made) => { made.page.remove(); pages.pop(); for (const k of Object.keys(places)) if (places[k] === made.number) delete places[k]; };
    const mm = 96 / 25.4, tall = (node) => node.getBoundingClientRect().height / mm;
    const over = (body) => (body.scrollHeight - body.clientHeight) / mm;

    // -- cover and title ----------------------------------------------------------------------------------------------
    const cover = add("yb-cover", { blank: true, key: "cover" });
    cover.page.style.setProperty("--cloth", book.cover.cloth);
    host.style.setProperty("--cloth", book.cover.cloth);
    if (book.cover.picture) {
      const r = ratio(book.cover.picture), w = Math.min(104, 92 * r), n = el("div", "yb-tipped", p.img({ picture: book.cover.picture, title: "" }, w, w / r));
      n.dataset.ybCover = "1";
      cover.body.append(n);
    }
    cover.body.append(editable(el("h1", "", book.cover.title.text), book.cover.title.key), book.cover.dates.text ? editable(el("p", "", book.cover.dates.text), book.cover.dates.key) : "");
    add("yb-guard", { blank: true });
    const title = add("yb-title", { blank: true, key: "title" });
    title.body.append(el("h1", "", book.cover.title.text));
    const contents = el("ol", "yb-contents");
    const line = (key, text, cls = "") => { const row = el("li", cls, el("a", "", text), p.folio(key)); row.dataset.ybGo = key; contents.append(row); };
    title.body.append(contents);

    // -- threads ----------------------------------------------------------------------------------------------------------
    if (book.ribbon.length >= 2) {
      const page = add("yb-threads", { foot: T.threads, key: "ribbon" });
      page.body.append(el("h2", "yb-month", T.threads), p.ribbons(book.ribbon, book.columns, { band: Math.min(17, 162 / book.ribbon.length), bleed: 20 }));
      line("ribbon", T.threads);
    }

    // -- a month ------------------------------------------------------------------------------------------------------------
    const isShort = (c) => c.empty || (!c.hero && !c.items.some((i) => i.picture) && !(c.also ?? []).length && c.items.length <= 4);
    const heroFor = (c) => {
      if (!c.hero) return [{ kind: "none" }];
      if (!c.hero.picture) return [{ kind: "quote" }];
      const r = ratio(c.hero.picture);
      // As wide as the paper, trimmed by a seventh at most; when that is too tall, as wide as the text.
      if (r >= 1.2) return [...[1, .93, .86].map((k) => ({ kind: "wide", h: 170 / r * k, r })).filter((o) => o.h <= 130), ...[133, 104, 84].map((w) => ({ kind: "inset", w, r }))];
      if (r >= .86) return [108, 96, 84, 72].map((w) => ({ kind: "inset", w, r }));
      return [88, 80, 70, 60].map((w) => ({ kind: "tall", w, r }));
    };
    /** One page with the opening, the large thing and the notes; `pics` fill what is left. False when it does not fit. */
    const monthPage = (c, hero, pics, notes, quotes, also) => {
      const made = add(`yb-chapter yb-with-${hero.kind}`, { foot: c.name, key: `chapter:${c.key}` }), { page, body } = made;
      if (hero.kind === "wide") {
        const n = p.figure(c.hero, 170, null, "yb-bleed");
        n.querySelector("img").style.height = `${hero.h}mm`;
        n.style.width = "";
        page.prepend(n);
        body.style.top = `${hero.h + 7}mm`;
        body.append(p.opener(c));
        if (!(c.lead?.refs ?? []).some((r) => r.uri === c.hero.uri)) body.append(removable(el("div", "yb-hero-cap", p.caption(c.hero)), c.hero.uri, c.hero.title));
      } else if (hero.kind === "tall") {
        const n = p.figure(c.hero, hero.w, hero.w / hero.r, "yb-edge");
        const top = el("div", "yb-top", p.opener(c));
        top.style.width = `${150 - hero.w - 6}mm`;
        page.prepend(n);
        body.append(top);
        top.style.minHeight = `${Math.max(0, tall(n) - 19 + 6)}mm`;
      } else {
        body.append(p.opener(c));
        if (hero.kind === "inset") {
          const n = p.figure(c.hero, null, null, "yb-inset");
          Object.assign(n.querySelector("img").style, { width: `${hero.w}mm`, height: `${hero.w / hero.r}mm` });
          if (hero.w > 100) n.classList.add("yb-under");
          body.append(n);
        }
        if (hero.kind === "quote") body.append(p.passage(c.hero, "yb-large"));
      }
      for (const q of quotes) body.append(p.passage(q));
      const middle = el("div", "yb-rows"), bottom = el("div", "yb-notes", notes.map(p.note));
      body.append(middle);
      if (notes.length) body.append(bottom);
      if (also?.length) body.append(p.also(also));
      if (over(body) > .4) { drop(made); return null; }
      if (pics.length && !fill(body, middle, pics)) { drop(made); return null; }
      return made;
    };
    /** Rows of pictures in the room left in the page. */
    const fill = (body, middle, pics, most) => {
      const space = (n, side) => (n.classList.contains("yb-notes") ? 0 : parseFloat(getComputedStyle(n)[side]) / mm || 0);      // the notes hang from the foot
      const used = [...body.children].filter((n) => n !== middle).reduce((a, n) => a + tall(n) + space(n, "marginTop") + space(n, "marginBottom"), 0);
      let room = body.clientHeight / mm - used - 6;
      for (let tries = 0; tries < 7; tries++) {
        const rows = rowsFor(pics, room, { most: most ?? 84 });
        if (!rows) return false;
        middle.replaceChildren(...rows.map((row) => {
          const alone = row.items.length === 1 && row.h * ratio(row.items[0].picture) < W - 34;
          return el("div", `yb-row${alone ? " yb-alone" : ""}`, row.items.map((i) => { const n = p.figure(i, alone ? null : row.h * ratio(i.picture), null); Object.assign(n.querySelector("img").style, { width: `${row.h * ratio(i.picture)}mm`, height: `${row.h}mm` }); return n; }));
        }));
        const extra = over(body);
        if (extra <= .4) return true;
        room -= extra + .5;
      }
      return false;
    };
    const month = (c) => {
      const pics = c.items.filter((i) => i.picture), quotes = c.items.filter((i) => !i.picture && i.quote), notes = c.items.filter((i) => !i.picture && !i.quote);
      const small = (o) => o.kind === "inset" && o.w < 100 && o.r >= 1.2;
      for (const hero of heroFor(c)) if ((!small(hero) || pics.length < 3) && monthPage(c, hero, pics, notes, quotes, c.also)) return;
      // Two pages: the opening and its words, then the pictures.
      const options = heroFor(c).flatMap((hero) => [2, 1, 0].filter((k) => !k || pics.length - k >= 2).map((k) => [hero, k]));
      for (const [hero, k] of options) {
        if (!monthPage(c, hero, pics.slice(0, k), notes, quotes, pics.length ? [] : c.also)) continue;
        const rest = pics.slice(k), more = c.also?.length ? c.also : null;
        while (rest.length || (more && pics.length && !more.done)) {
          let count = rest.length, made = null;
          for (; count >= 0 && !made; count--) {
            made = add("yb-chapter yb-plates", { foot: c.name, key: `chapter:${c.key}` });
            const middle = el("div", "yb-rows"), last = count === rest.length;
            made.body.append(middle);
            if (last && more) made.body.append(p.also(more));
            if (count && !fill(made.body, middle, rest.slice(0, count), 118)) { drop(made); made = null; continue; }
            if (last && more) more.done = true;
          }
          if (!made || (rest.length && count < 0)) break;
          rest.splice(0, count + 1);
        }
        return;
      }
      const made = add("yb-chapter", { foot: c.name, key: `chapter:${c.key}` });
      made.body.append(p.opener(c), el("div", "yb-notes", notes.map(p.note)));
    };
    /** Several short months share a page. */
    const shorts = (list) => {
      let made = null;
      for (const c of list) {
        const block = el("section", `yb-short${c.empty ? " yb-empty" : ""}`, p.opener(c), c.items.length ? el("div", "yb-notes", c.items.map((i) => (i.quote ? p.passage(i) : p.note(i)))) : null);
        if (made) { made.body.append(block); if (over(made.body) > .4) { block.remove(); made = null; } }
        if (!made) { made = add("yb-chapter yb-shorts", { foot: c.name }); made.body.append(block); }
        places[`chapter:${c.key}`] ??= made.number;
        made.page.querySelector(".yb-foot span:last-child").textContent = list.length > 1 && list[0] !== c ? "" : c.name;
      }
    };

    // -- a story ------------------------------------------------------------------------------------------------------------------
    const story = (s) => {
      const key = `story:${s.id}`, pics = s.items.filter((i) => i.picture), best = pics.length >= 3 ? [...pics].sort((a, b) => Math.min(2, ratio(b.picture)) - Math.min(2, ratio(a.picture)))[0] : null;
      const strip = s.items.filter((i) => i !== best);
      const head = (page) => {
        page.body.append(removable(el("header", "yb-story-head", editable(el("h2", "", s.title.text), s.title.key)), key, s.title.text), linked(editable(el("p", "yb-story-text"), s.text.key), s.text.text, s.text.refs));
        if (s.ribbon?.length) page.body.append(p.ribbons(s.ribbon, book.columns, { band: 17 }));
      };
      const beads = (body, items, room) => {
        const list = el("ol", "yb-beads");
        body.append(list);
        for (const scale of [2.2, 1.9, 1.65, 1.45, 1.3, 1.15, 1, .88, .76, .66, .56, .48, .4]) {
          list.replaceChildren(...items.map((i) => {
            const d = new Date(`${i.at}T12:00:00`), when = d.toLocaleDateString(book.lang === "es" ? "es-ES" : "en-GB", { day: "numeric", month: "short" }).replace(".", "");
            const w = i.picture ? Math.min(109, 46 * Math.sqrt(ratio(i.picture)) * scale) : 0;
            const inner = i.picture ? p.figure(i, w, w / ratio(i.picture)) : i.quote ? p.passage(i) : p.note(i);
            if (i.picture) { inner.style.width = ""; if (w > 78) inner.classList.add("yb-under"); }
            return el("li", i.picture ? "" : "yb-plain", el("time", "", when), inner);
          }));
          if (tall(list) <= room && over(body) <= .4) return true;
        }
        list.remove();
        return false;
      };
      const one = add("yb-story", { foot: s.title.text, key });
      head(one);
      if (!best || strip.length < 2) {
        if (beads(one.body, s.items, 196)) return;
      }
      if (best) {
        const r = ratio(best.picture), room = 196 - [...one.body.children].reduce((a, n) => a + tall(n) + 6, 0) - 12;
        const w = Math.min(133, room * r);
        if (w >= 60) one.body.append(p.figure(best, w, w / r, "yb-last")); else strip.unshift(best);
      }
      const two = add("yb-story", { foot: s.title.text });
      if (!beads(two.body, strip, 197)) two.body.append(el("div", "yb-notes", strip.map(p.note)));
    };

    // -- in order ------------------------------------------------------------------------------------------------------------------------
    const stories = [...book.stories], waiting = [];
    const flush = (all = false) => {
      for (const s of [...waiting]) {
        const spread = s.items.filter((i) => i.picture).length >= 3;      // two pages, to be seen together
        if (!spread || pages.length % 2 || all) { waiting.splice(waiting.indexOf(s), 1); story(s); }
      }
    };
    let group = [];
    const close = () => { if (group.length) { shorts(group); group = []; } };
    for (const c of book.chapters) {
      if (isShort(c)) group.push(c);
      else { close(); month(c); }
      const here = stories.filter((s) => s.after === c.key || (c.empty && s.after >= c.key && s.after <= c.last.slice(0, 7)));
      if (here.length) { close(); for (const s of here) { stories.splice(stories.indexOf(s), 1); waiting.push(s); } }
      flush();
    }
    close();
    waiting.push(...stories);
    flush(true);

    // -- first and last ---------------------------------------------------------------------------------------------------------------------
    book.pairs.forEach((pair, n) => {
      const page = add("yb-pair", { foot: T.pairs, key: n ? "" : "pairs" });
      if (!n) { page.body.append(el("h2", "yb-month", T.pairs)); line("pairs", T.pairs); }
      page.body.append(removable(thing(el("h3", "yb-pair-title", pair.title), pair.uri, pair.title, pair.type), `pair:${pair.uri}`, pair.title));
      if (pair.first.picture) {
        const a = ratio(pair.first.picture), b = ratio(pair.last.picture), big = Math.min(133, 88 * b), small = Math.min(76, 58 * a);
        page.body.append(p.pairSide(pair, pair.first, "yb-first", small, small / a), pair.between ? el("p", "yb-between", pair.between) : "", p.pairSide(pair, pair.last, "yb-latest", big, big / b));
      } else page.body.append(p.pairSide(pair, pair.first, "yb-first"), p.pairSide(pair, pair.last, "yb-latest"));
      if (!places[`pairs`]) places.pairs = page.number;
    });
    if (book.open.length) {
      const page = add("yb-open", { foot: T.open, key: "open" });
      page.body.append(el("h2", "yb-month", T.open), el("ul", "yb-open-list", book.open.map(p.openRow)));
      while (over(page.body) > .4 && page.body.querySelector("li")) page.body.querySelector("li:last-child").remove();
      line("open", T.open);
    }

    // -- index and colophon -----------------------------------------------------------------------------------------------------------------------
    const rest = [...book.index];
    let last = null;
    if (rest.length > 8) line("index", T.index);
    while (rest.length > (last ? 0 : 8) || (last && rest.length)) {
      const page = add("yb-index", { foot: T.index, key: last ? "" : "index" });
      if (!last) page.body.append(el("h2", "yb-month", T.index));
      const columns = [el("div", "yb-half"), el("div", "yb-half")], box = el("div", "yb-halves", ...columns);
      page.body.append(box);
      for (const column of columns) while (rest.length) {
        const entry = p.indexRow(rest[0]);
        const list = entry.dataset.ybPlaces.split("\n");
        entry.append(el("span", "yb-pages", "000, ".repeat(Math.min(5, list.length)).slice(0, -2)));
        column.append(entry);
        if (over(page.body) > .4) { entry.remove(); break; }
        rest.shift();
      }
      last = page;
    }
    // Even, and the back cover alone.
    const end = add("yb-colophon", { blank: true });
    end.body.append(editable(el("p", "", book.colophon.text), book.colophon.key));
    if (pages.length % 2 === 0) add("yb-guard", { blank: true });
    const back = add("yb-cover yb-back", { blank: true });
    back.page.style.setProperty("--cloth", book.cover.cloth);

    // -- the numbers of the pages ---------------------------------------------------------------------------------------------------------------------
    const order = [];
    for (const c of book.chapters) if (!c.empty) order.push([`chapter:${c.key}`, c.name, places[`chapter:${c.key}`]]);
    for (const s of book.stories) order.push([`story:${s.id}`, s.title.text, places[`story:${s.id}`], "yb-tale"]);
    const tail = [...contents.children].filter((n) => n.dataset.ybGo !== "ribbon");
    tail.forEach((n) => n.remove());
    for (const [key, text, , cls] of order.sort((a, b) => a[2] - b[2] || (a[3] ? 1 : -1))) line(key, text, cls);
    contents.append(...tail);
    for (const page of pages) {
      for (const n of page.querySelectorAll("[data-yb-ref]")) n.textContent = places[n.dataset.ybRef] ?? "";
      for (const n of page.querySelectorAll("[data-yb-places]")) {
        const where = [...new Set(n.dataset.ybPlaces.split("\n").map((k) => pageOf(pages, places, k, n.querySelector("a").dataset.hoardThing)).filter(Boolean))].sort((a, b) => a - b);
        n.querySelector(".yb-pages").replaceChildren(...where.flatMap((v, i) => { const a = el("a", "", String(v)); a.href = `#p${v}`; a.dataset.ybPage = v; return i ? [", ", a] : [a]; }));
      }
      page.id = `p${page.dataset.page}`;
    }
    return { pages, places, host };
  }
  /** The page where a thing of a place is, which can be the second of its month. */
  function pageOf(pages, places, key, uri) {
    const first = places[key];
    if (!first) return null;
    for (let n = first; n <= Math.min(first + 2, pages.length); n++) if ([...pages[n - 1].querySelectorAll("[data-hoard-thing]")].some((x) => x.dataset.hoardThing === uri)) return n;
    return first;
  }

  /** One column, for a narrow screen. The same parts, no pages. */
  function flow(book, opts = {}) {
    const p = parts(book, opts), { T } = p, root = el("div", "yb-flow");
    root.style.setProperty("--cloth", book.cover.cloth);
    const section = (key, cls, ...kids) => { const n = el("section", `yb-section ${cls}`, ...kids); n.dataset.key = key; n.id = `s-${key}`; root.append(n); return n; };
    section("cover", "yb-cover", book.cover.picture ? el("div", "yb-tipped", p.img({ picture: book.cover.picture, title: "" })) : null, editable(el("h1", "", book.cover.title.text), book.cover.title.key), book.cover.dates.text ? el("p", "", book.cover.dates.text) : null);
    const list = el("ol", "yb-contents");
    section("title", "yb-title", list);
    const goes = (key, text, cls = "") => { const row = el("li", cls, el("a", "", text)); row.dataset.ybGo = key; list.append(row); };
    if (book.ribbon.length >= 2) { goes("ribbon", T.threads); section("ribbon", "yb-threads", el("h2", "yb-month", T.threads), p.ribbons(book.ribbon, book.columns, { width: 96, band: 13 })); }
    const pictures = (items) => {
      const box = el("div", "yb-rows");
      for (let i = 0; i < items.length;) {
        const two = i + 1 < items.length && ratio(items[i].picture) + ratio(items[i + 1].picture) < 2.9 ? 2 : 1, group = items.slice(i, i + two);
        box.append(el("div", "yb-row", group.map((x) => { const f = p.figure(x); f.style.flex = `${ratio(x.picture)} 1 0`; return f; })));
        i += two;
      }
      return box;
    };
    const tell = (s) => {
      goes(`story:${s.id}`, s.title.text, "yb-tale");
      section(`story:${s.id}`, "yb-story", removable(el("header", "yb-story-head", editable(el("h2", "", s.title.text), s.title.key)), `story:${s.id}`, s.title.text), linked(editable(el("p", "yb-story-text"), s.text.key), s.text.text, s.text.refs),
        s.ribbon?.length ? p.ribbons(s.ribbon, book.columns, { width: 96, band: 15 }) : null, el("div", "yb-beads", s.items.map((i) => (i.picture ? p.figure(i) : i.quote ? p.passage(i) : p.note(i)))));
    };
    const left = [...book.stories];
    for (const c of book.chapters) {
      if (!c.empty) goes(`chapter:${c.key}`, c.name);
      const pics = c.items.filter((i) => i.picture), words = c.items.filter((i) => !i.picture);
      section(`chapter:${c.key}`, `yb-chapter${c.empty ? " yb-empty" : ""}`, c.hero?.picture ? p.figure(c.hero, null, null, "yb-bleed") : null, p.opener(c), c.hero && !c.hero.picture ? p.passage(c.hero, "yb-large") : null,
        pictures(pics), words.length ? el("div", "yb-notes", words.map((i) => (i.quote ? p.passage(i) : p.note(i)))) : null, c.also?.length ? p.also(c.also) : null);
      for (const s of left.filter((x) => x.after === c.key || (c.empty && x.after >= c.key && x.after <= c.last.slice(0, 7)))) { left.splice(left.indexOf(s), 1); tell(s); }
    }
    left.forEach(tell);
    if (book.pairs.length) {
      goes("pairs", T.pairs);
      section("pairs", "yb-pair", el("h2", "yb-month", T.pairs), ...book.pairs.flatMap((x) => [removable(thing(el("h3", "yb-pair-title", x.title), x.uri, x.title, x.type), `pair:${x.uri}`, x.title), p.pairSide(x, x.first, "yb-first"), x.between ? el("p", "yb-between", x.between) : null, p.pairSide(x, x.last, "yb-latest")]));
    }
    if (book.open.length) { goes("open", T.open); section("open", "yb-open", el("h2", "yb-month", T.open), el("ul", "yb-open-list", book.open.map(p.openRow))); }
    section("colophon", "yb-colophon", el("p", "", book.colophon.text));
    const numbers = root.querySelectorAll(".yb-told");
    numbers.forEach((n) => { const key = n.querySelector("[data-yb-ref]").dataset.ybRef, s = book.stories.find((x) => `story:${x.id}` === key); n.replaceChildren(); if (s) { const a = el("a", "", s.title.text); a.dataset.ybGo = key; n.append(a); } });
    return root;
  }

  window.Yearbook = { compose, flow, tone, rowsFor };
})();
