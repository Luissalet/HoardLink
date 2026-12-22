// Hoard Hub — the yearbook on the screen (/yearbook): choose the stretch and the apps, wait for it, leaf through it, take out or
// word otherwise anything, and keep it as a PDF. The pages come from yearbook_book.js, the same ones the PDF has.
//   #                      choose           #yb-…            the book        #yb-…/chapter:2026-03   a place of it
(() => {
  "use strict";
  const root = document.getElementById("yearbook"), es = () => document.documentElement.lang !== "en", tr = (a, b) => (es() ? a : b);
  const h = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else if (k === "class") n.className = v; else if (k === "style") n.style.cssText = v; else if (k in n && typeof v !== "string") n[k] = v; else n.setAttribute(k, v === true ? "" : v);
    }
    n.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false && k !== ""));
    return n;
  };
  const icon = (d) => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 16 16"); s.setAttribute("class", "h-ic"); s.setAttribute("aria-hidden", "true"); const p = document.createElementNS(s.namespaceURI, "path"); p.setAttribute("d", d); s.append(p); return s; };
  const ICONS = { back: "M10 3 5 8l5 5", next: "m6 3 5 5-5 5", close: "m4 4 8 8M12 4l-8 8", dots: "M3 8h.01M8 8h.01M13 8h.01", list: "M3 4h10M3 8h10M3 12h7" };
  const api = async (path, body) => {
    try {
      const r = await fetch(`/api/yearbook${path}`, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      return await r.json();
    } catch { return { ok: false, error: tr("El Hub no contesta", "The Hub does not answer") }; }
  };
  const both = (v) => (v && typeof v === "object" ? v[es() ? "es" : "en"] ?? v.es : v ?? "");
  const day = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d, 12).toLocaleDateString(es() ? "es-ES" : "en-GB", { day: "numeric", month: "long", year: "numeric" }); };
  const narrow = matchMedia("(max-width: 860px)");
  let view = null;                                                         // what is on the screen: { stop(), key(event) }

  // -- small things --------------------------------------------------------------------------------------------------------
  const toasts = h("div", { class: "yk-toasts" });
  function toast(text, { action, run, bad } = {}) {
    const n = h("div", { class: "h-toast h-suelto", role: bad ? "alert" : "status" }, text, action ? h("button", { class: "h-btn h-btn-0 h-btn-s", onclick: () => { n.remove(); run(); } }, action) : null);
    toasts.replaceChildren(n);
    setTimeout(() => n.remove(), bad ? 9000 : 5500);
  }
  function menu(at, rows) {
    document.querySelector(".h-menu")?.remove();
    const box = h("div", { class: "h-menu h-suelto", role: "menu" }), away = (e) => { if (!box.contains(e.target)) shut(); }, shut = () => { box.remove(); removeEventListener("pointerdown", away, true); at.focus(); };
    for (const r of rows) box.append(r === null ? h("hr") : r instanceof Node ? r : h("button", { class: `h-fila${r.danger ? " h-btn-x" : ""}`, role: "menuitem", onclick: () => { shut(); r.run(); } }, h("span", { class: "h-crece" }, r.title), r.detail ? h("small", {}, r.detail) : null));
    document.body.append(box);
    const a = at.getBoundingClientRect(), b = box.getBoundingClientRect();
    box.style.left = `${Math.max(8, Math.min(innerWidth - b.width - 8, a.right - b.width))}px`;
    box.style.top = `${a.bottom + 4}px`;
    box.addEventListener("keydown", (e) => {
      const all = [...box.querySelectorAll("button")], i = all.indexOf(document.activeElement);
      if (e.key === "Escape") shut(); else if (e.key === "ArrowDown") all[(i + 1) % all.length].focus(); else if (e.key === "ArrowUp") all[(i - 1 + all.length) % all.length].focus(); else return;
      e.preventDefault(); e.stopPropagation();
    });
    addEventListener("pointerdown", away, true);
    box.querySelector("button")?.focus();
  }
  function ask(title, text, verb, run) {
    const shut = () => { veil.remove(); box.remove(); before?.focus?.(); }, before = document.activeElement;
    const veil = h("div", { class: "h-velo", onclick: shut });
    const box = h("form", { class: "h-dialogo h-suelto", role: "dialog", "aria-modal": "true", "aria-label": title, onsubmit: (e) => { e.preventDefault(); shut(); run(); }, onkeydown: (e) => { if (e.key === "Escape") shut(); e.stopPropagation(); } },
      h("h2", {}, title), text, h("div", { class: "h-pie" }, h("button", { class: "h-btn", type: "button", onclick: shut }, tr("Cancelar", "Cancel")), h("button", { class: "h-btn h-btn-x h-lleno" }, verb)));
    document.body.append(veil, box);
    box.querySelector("button").focus();
  }
  const bar = (...kids) => h("header", { class: "yk-bar h-barra h-arriba" }, ...kids);
  const show = (next, ...nodes) => { view?.stop?.(); view = next; root.replaceChildren(...nodes, toasts); };

  // -- choosing ----------------------------------------------------------------------------------------------------------------
  async function setup() {
    document.title = tr("Anuario", "Yearbook");
    const now = new Date(), year = now.getMonth() < 1 ? now.getFullYear() - 1 : now.getFullYear();
    const months = es() ? ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"] : ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    const month = months[now.getMonth()];
    const quick = [[String(year), String(year)], [month[0].toUpperCase() + month.slice(1), month], [tr("Últimos 90 días", "Last 90 days"), tr("los últimos 90 días", "the last 90 days")]];
    let range = null, chosen = new Map(), asked = 0;
    const said = h("p", { class: "yk-span", "aria-live": "polite" });
    const text = h("input", { class: "h-campo", type: "search", "aria-label": tr("Otro periodo", "Another stretch"), placeholder: tr("Marzo, un proyecto, desde que empecé la novela", "March, a project, since I began the novel") });
    const seg = h("div", { class: "h-seg", role: "group", "aria-label": tr("Cuándo", "When") }, quick.map(([label, q], i) => h("button", { "aria-pressed": String(!i), onclick: () => { text.value = ""; pick(q); } }, label)));
    const apps = h("div", { class: "yk-apps" }), aside = h("div", { class: "yk-aside" }), note = h("span"), go = h("button", { class: "h-btn h-btn-1", disabled: true, onclick: make }, tr("Hacer el anuario", "Make the yearbook"));
    const privates = [["money", tr("Dinero", "Money")], ["health", tr("Salud", "Health")], ["mail", tr("Correo", "Mail")]].map(([id, label]) => { const box = h("input", { type: "checkbox", class: "h-int", value: id }); aside.append(h("label", {}, box, label)); return box; });
    const paint = () => {
      const waking = [...chosen.values()].filter((a) => a.box.checked && a.starts).length, any = [...chosen.values()].some((a) => a.box.checked) || privates[0].checked;
      go.disabled = !range || !any;
      note.textContent = waking ? tr(`Arranca ${waking === 1 ? "una app parada" : `${waking} apps paradas`} y las deja como estaban`, `Starts ${waking === 1 ? "one stopped app" : `${waking} stopped apps`} and leaves them as they were`) : "";
    };
    async function pick(q) {
      const turn = ++asked;
      for (const [i, b] of [...seg.children].entries()) b.setAttribute("aria-pressed", String(quick[i][1] === q));
      const got = await api(`/sources?when=${encodeURIComponent(q)}`);
      if (turn !== asked) return;
      if (!got.ok) { range = null; said.dataset.bad = ""; said.textContent = tr(`Nada con «${q}». Prueba con un mes, dos fechas o el título de algo tuyo`, `Nothing for “${q}”. Try a month, two dates or the title of something of yours`); paint(); return; }
      delete said.dataset.bad;
      range = got.range;
      said.textContent = `${["year", "month"].includes(range.kind) ? "" : `${both(range.label)}: `}${day(range.from)} ${tr("a", "to")} ${day(range.to)}`;
      const before = new Map([...chosen].map(([id, a]) => [id, a.box.checked]));
      chosen = new Map();
      apps.replaceChildren(...got.apps.filter((a) => a.private !== "money").map((a) => {
        const box = h("input", { type: "checkbox", class: "h-cas", checked: before.get(a.id) ?? a.on, onchange: paint });
        chosen.set(a.id, { ...a, box });
        return h("label", { class: "yk-app" }, box, h("span", {}, both(a.name)), a.starts ? h("small", {}, tr("parada", "stopped")) : null);
      }));
      if (!got.apps.length) apps.replaceChildren(h("div", { class: "h-vacio" }, h("b", {}, tr("Ninguna app guarda nada de esas fechas", "No app keeps anything from those dates"))));
      paint();
    }
    async function make() {
      go.disabled = true;
      const got = await api("/make", { range, apps: [...chosen.values()].filter((a) => a.box.checked).map((a) => a.id), about: privates.filter((b) => b.checked).map((b) => b.value), lang: es() ? "es" : "en" });
      if (got.ok || got.code === "busy") location.hash = got.id; else { toast(got.error, { bad: true }); paint(); }
    }
    let wait = 0;
    text.addEventListener("input", () => { clearTimeout(wait); wait = setTimeout(() => pick(text.value.trim() || quick[0][1]), 450); });
    privates.forEach((b) => b.addEventListener("change", paint));
    const all = (on) => { for (const a of chosen.values()) a.box.checked = on; paint(); };
    const shelf = h("ul", { class: "yk-shelf" });
    show({ stop: () => clearTimeout(wait) }, bar(h("a", { class: "h-btn h-btn-0", href: "/" }, icon(ICONS.back), "Hub"), h("b", {}, tr("Anuario", "Yearbook"))),
      h("main", { class: "yk-main" }, h("div", { class: "yk-setup" },
        h("div", {}, h("section", { class: "yk-block" }, h("h2", {}, tr("Cuándo", "When")), h("div", { class: "yk-when" }, seg, text), said),
          h("section", { class: "yk-block" }, h("div", { class: "yk-head" }, h("h2", {}, tr("Qué cuenta", "What counts")), h("button", { class: "h-btn h-btn-0 h-btn-s", onclick: () => all(true) }, tr("Todas", "All")), h("button", { class: "h-btn h-btn-0 h-btn-s", onclick: () => all(false) }, tr("Ninguna", "None"))), apps),
          h("section", { class: "yk-block" }, h("h2", {}, tr("Fuera, salvo que lo metas", "Left out, unless you let it in")), aside), h("div", { class: "yk-go" }, go, note)),
        h("aside", {}, shelf))));
    pick(quick[0][1]);
    const made = await api("");
    shelf.replaceChildren(...(made.books ?? []).map((b) => h("li", {}, h("button", { class: "yk-book", onclick: () => { location.hash = b.id; } }, h("i", { style: `--cloth:${b.cloth ?? "#36363a"}` }, both(b.title)), h("small", {}, b.state === "ready" ? day(new Date(b.made).toLocaleDateString("sv-SE")) : b.state === "working" ? tr("Haciéndose", "Being made") : tr("Sin acabar", "Unfinished"))))));
  }

  // -- making --------------------------------------------------------------------------------------------------------------------
  function making(id, first) {
    let live = true;
    const line = h("p", { "aria-live": "polite" }), fill = h("div", { class: "h-prog", role: "progressbar" });
    const paint = (card) => {
      const p = card.progress ?? { done: 0, total: 1 };
      fill.style.setProperty("--v", String(p.stage === "pictures" ? .7 + .3 * p.done / Math.max(1, p.total) : .7 * p.done / Math.max(1, p.total)));
      line.textContent = p.stage === "pictures" ? tr(`Imágenes: ${p.done} de ${p.total}`, `Pictures: ${p.done} of ${p.total}`) : p.now ? tr(`${p.now}: ${p.done} de ${p.total}`, `${p.now}: ${p.done} of ${p.total}`) : tr("Preguntando a las apps", "Asking the apps");
    };
    show({ stop: () => { live = false; } }, bar(h("a", { class: "h-btn h-btn-0", href: "#" }, icon(ICONS.back), tr("Anuario", "Yearbook")), h("b", {}, both(first.title))),
      h("main", { class: "yk-main" }, h("div", { class: "yk-making" }, line, fill, h("div", {}, h("button", { class: "h-btn", onclick: async () => { live = false; await api(`/${id}/stop`, {}); location.hash = ""; } }, tr("Cancelar", "Cancel"))))));
    paint(first);
    (async () => { while (live) { await new Promise((r) => setTimeout(r, 600)); if (!live) return; const got = await api(`/${id}?lang=${es() ? "es" : "en"}`); if (!live) return; if (got.state === "working") paint(got); else return open(id, ""); } })();
  }
  function broken(id, got) {
    const cut = got.state === "cut";
    show({}, bar(h("a", { class: "h-btn h-btn-0", href: "#" }, icon(ICONS.back), tr("Anuario", "Yearbook"))), h("main", { class: "yk-main" }, h("div", { class: "h-vacio" }, h("b", {}, cut ? tr("Se quedó a medias", "It was cut short") : got.id ? tr("No se pudo hacer", "It could not be made") : tr("Ese anuario ya no está", "That yearbook is gone")), got.error && !cut ? h("span", {}, got.error) : null,
      got.id ? h("div", {}, h("button", { class: "h-btn", onclick: async () => { await api(`/${id}/again`, {}); open(id, ""); } }, tr("Hacerlo otra vez", "Make it again")), " ", h("button", { class: "h-btn h-btn-0", onclick: async () => { await api(`/${id}/delete`, {}); location.hash = ""; } }, tr("Eliminar", "Delete"))) : h("a", { class: "h-btn", href: "#" }, tr("Hacer otro", "Make another")))));
  }

  // -- the book ------------------------------------------------------------------------------------------------------------------------
  async function open(id, place) {
    const got = await api(`/${id}?lang=${es() ? "es" : "en"}`);
    if (got.state === "working") return making(id, got);
    if (!got.book) return broken(id, got);
    reading(id, got, place);
  }
  function reading(id, first, place) {
    let data = first, made = null, at = 0, flowing = null, held = null, alive = true, turn = 0;
    const src = (p) => `/api/yearbook/${id}/pic/${p.file}`;
    const table = h("div", { class: "yk-table" }), scroll = h("div", { class: "yk-scroll" }), side = h("aside", { class: "yk-side", hidden: true }), index = h("nav", { class: "yk-index", "aria-label": tr("Contenido", "Contents") });
    const back = h("button", { class: "yk-turn yk-back", "aria-label": tr("Página anterior", "Previous page"), onclick: () => go(-1) }, icon(ICONS.back)), next = h("button", { class: "yk-turn yk-next", "aria-label": tr("Página siguiente", "Next page"), onclick: () => go(1) }, icon(ICONS.next));
    const shade = h("div", { class: "yk-shade" }), tool = h("div", { class: "yk-tool h-suelto", role: "toolbar", "aria-label": tr("Con esto", "With this"), hidden: true });
    const outs = h("button", { class: "h-btn h-btn-0", onclick: () => panelOut() }), title = h("b"), pdf = h("button", { class: "h-btn", onclick: savePdf }, tr("Guardar en PDF", "Save as PDF"));
    const more = h("button", { class: "h-btn h-btn-0 h-btn-i", "aria-label": tr("Más", "More"), onclick: () => menu(more, [
      { title: tr("Color de la tapa", "Colour of the cover"), run: cloths }, { title: tr("Volver a preguntar a las apps", "Ask the apps again"), run: async () => { const r = await api(`/${id}/again`, {}); if (r.ok) open(id, ""); else toast(r.error, { bad: true }); } },
      { title: tr("Hacer otro", "Make another"), run: () => { location.hash = ""; } }, null,
      { title: tr("Eliminar el anuario", "Delete the yearbook"), danger: true, run: () => ask(tr(`¿Eliminar «${data.book.cover.title.text}»?`, `Delete “${data.book.cover.title.text}”?`), tr("Se pierde lo que quitaste y cambiaste. Tus cosas siguen en sus apps.", "What you took out and changed is lost. Your things stay in their apps."), tr("Eliminar", "Delete"), async () => { await api(`/${id}/delete`, {}); location.hash = ""; }) }]) }, icon(ICONS.dots));
    const toc = h("button", { class: "h-btn h-btn-0 h-btn-i", "aria-label": tr("Contenido", "Contents"), onclick: () => flowing?.querySelector('[data-key="title"]').scrollIntoView({ behavior: "smooth" }) }, icon(ICONS.list));
    show({ stop: () => { alive = false; ended.abort(); removeEventListener("resize", sized); narrow.removeEventListener("change", render); }, key: keys }, bar(h("a", { class: "h-btn h-btn-0", href: "#", "aria-label": tr("Anuarios", "Yearbooks") }, icon(ICONS.back), h("span", { class: "yk-wide" }, tr("Anuarios", "Yearbooks"))), title, h("span", { class: "yk-grow" }), narrow.matches ? toc : null, outs, pdf, more), h("main", { class: "yk-main" }, table, scroll, side), index, tool);
    table.append(shade, back, next);

    // Composing: aside, and put on the table when it is ready.
    async function render(keep) {
      const mine = ++turn, key = typeof keep === "string" ? keep : where();
      document.title = title.textContent = data.book.cover.title.text;
      outs.textContent = tr(`Quitado: ${data.out.length}`, `Taken out: ${data.out.length}`);
      outs.hidden = !data.out.length;
      hold(null);
      table.hidden = index.hidden = narrow.matches; scroll.hidden = !narrow.matches;
      if (narrow.matches) {
        const top = scroll.scrollTop;
        flowing = window.Yearbook.flow(data.book, { src });
        scroll.replaceChildren(flowing);
        if (key && key !== "cover" && keep !== true) flowing.querySelector(`[data-key="${CSS.escape(key)}"]`)?.scrollIntoView(); else scroll.scrollTop = top;
        return;
      }
      const host = h("div", { class: "yb-host", style: "visibility:hidden;left:-99999px" });
      table.append(host);
      const fresh = await window.Yearbook.compose(data.book, { host, src });
      if (!alive || mine !== turn) { host.remove(); return; }
      made?.host.remove();
      made = fresh;
      host.style.visibility = host.style.left = "";
      host.classList.add("yk-laid");
      paintIndex();
      turnTo(key ? pageFor(key) : 1);
    }
    const spreadOf = (n) => (n <= 1 ? 1 : n - (n % 2));                      // the left page of a spread; the cover is alone
    const pageFor = (key) => (/^p\d+$/.test(key) ? Number(key.slice(1)) : made.places[key] ?? 1);
    const where = () => { if (narrow.matches) return ""; if (!made) return place; const p = [made.pages[at - 1], made.pages[at]].find((x) => x?.dataset.key); return p ? p.dataset.key : `p${at}`; };
    function turnTo(n) {
      const last = made.pages.length;
      at = spreadOf(Math.max(1, Math.min(last, n)));
      for (const p of made.pages) p.classList.remove("yk-on");
      made.pages[at - 1].classList.add("yk-on");
      if (at > 1 && at < last) made.pages[at]?.classList.add("yk-on");
      back.disabled = at <= 1; next.disabled = at >= last;
      hold(null);
      sized();
      const key = where(), rows = [...index.children], current = rows.find((b) => [at, at + (at > 1 ? 1 : 0)].includes(Number(b.dataset.page))) ?? rows.reverse().find((b) => Number(b.dataset.page) <= at);
      for (const b of index.children) b.setAttribute("aria-current", String(b === current));
      current?.scrollIntoView({ block: "nearest", inline: "center" });
      history.replaceState(null, "", `#${id}/${key}`);
    }
    const go = (d) => turnTo(d > 0 ? (at === 1 ? 2 : at + 2) : at - 2 < 2 ? (at <= 2 ? 1 : 2) : at - 2);
    function sized() {
      if (!made || narrow.matches) return;
      const mm = 96 / 25.4, one = 170 * mm, high = 240 * mm, box = table.getBoundingClientRect();
      const scale = Math.min((box.width - 150) / (one * 2), (box.height - 40) / high), left = (box.width - one * 2 * scale) / 2, top = (box.height - high * scale) / 2;
      const alone = at === 1 || at === made.pages.length;
      const shift = at === 1 ? -one * scale / 2 : alone ? one * scale / 2 : 0;            // the closed book, in the middle
      Object.assign(made.host.style, { transform: `translate(${Math.round(left + shift)}px, ${Math.round(top)}px) scale(${scale})` });
      Object.assign(shade.style, { left: `${left + (alone ? one * scale / 2 : 0)}px`, top: `${top}px`, width: `${one * scale * (alone ? 1 : 2)}px`, height: `${high * scale}px` });
    }
    function paintIndex() {
      const T = data.book, rows = [["cover", tr("Tapa", "Cover")], ...(made.places.ribbon ? [["ribbon", tr("Hilos", "Threads")]] : [])];
      const short = Object.fromEntries(T.columns.map((c) => [c.key, c]));
      const parts = [...T.chapters.filter((c) => !c.empty).map((c) => [`chapter:${c.key}`, T.columns.length > 14 ? c.name : /^\d{4}-\d\d$/.test(c.key) ? short[c.key]?.short ?? c.name : c.name]), ...T.stories.map((s) => [`story:${s.id}`, s.title.text, "yk-tale"])].sort((a, b) => made.places[a[0]] - made.places[b[0]]);
      rows.push(...parts, ...[["pairs", tr("Primera y última", "First and latest")], ["open", tr("Abierto", "Open")], ["index", tr("Índice", "Index")]].filter(([k]) => made.places[k]));
      index.replaceChildren(...rows.map(([key, text, cls]) => h("button", { class: cls ?? "", "data-page": String(made.places[key]), onclick: () => turnTo(made.places[key]) }, text)));
    }

    // Holding something: what can be done with it.
    function hold(node) {
      held?.classList.remove("yk-held");
      held = node;
      tool.hidden = !node;
      if (!node) return;
      node.classList.add("yk-held");
      const uri = node.dataset.hoardThing, key = node.dataset.ybOut, words = node.dataset.ybText ? node : node.querySelector("[data-yb-text]"), chapter = node.closest("[data-key^='chapter:']")?.dataset.key.slice(8), month = data.book.chapters.find((c) => c.key === chapter);
      const b = (label, run) => h("button", { class: "h-btn h-btn-0 h-btn-s", onclick: (e) => { e.stopPropagation(); run(); } }, label);
      tool.replaceChildren(...[
        key ? b(tr("Quitar", "Take out"), () => takeOut(node)) : null, words ? b(tr("Cambiar el texto", "Change the text"), () => write(words)) : null,
        uri && month && month.hero?.uri !== uri && !node.closest(".yb-lead, .yb-also") ? b(tr("Ponerlo delante", "Put it first"), () => change({ front: { chapter, uri } })) : null,
        node.classList.contains("yb-opener") && month?.more ? b(tr(`Más de ${month.name.toLowerCase()}`, `More from ${month.name}`), () => panelMore(month)) : null,
        uri && narrow.matches ? b(tr("Abrir", "Open"), () => openThing(uri)) : null].filter(Boolean));
      if (!tool.children.length) { tool.hidden = true; return; }
      const r = node.getBoundingClientRect(), t = tool.getBoundingClientRect();
      tool.style.left = `${Math.max(8, Math.min(innerWidth - t.width - 8, r.left))}px`;
      tool.style.top = `${r.top - t.height - 7 > 48 ? r.top - t.height - 7 : Math.min(innerHeight - t.height - 44, r.bottom + 7)}px`;
    }
    const target = (e) => { const n = e.target.closest?.("[data-yb-out], .yb-opener, [data-yb-text]"); return n && (table.contains(n) || scroll.contains(n)) ? n.closest("[data-yb-out]") ?? n.closest(".yb-opener") ?? n : null; };
    let leaving = 0;
    const over = (e) => { if (e.pointerType === "touch" || document.activeElement?.isContentEditable) return; const n = target(e); if (n) { clearTimeout(leaving); if (n !== held) hold(n); } else if (!tool.contains(e.target)) { clearTimeout(leaving); leaving = setTimeout(() => hold(null), 260); } };
    const ended = new AbortController();
    root.addEventListener("pointerover", over, { signal: ended.signal });
    tool.addEventListener("pointerenter", () => clearTimeout(leaving));
    const clicked = (e) => {
      if (tool.contains(e.target) || e.target.isContentEditable) return;
      const jump = e.target.closest?.("[data-yb-go], [data-yb-page]");
      if (jump) { e.preventDefault(); const key = jump.dataset.ybGo ?? `p${jump.dataset.ybPage}`; if (narrow.matches) flowing.querySelector(`[data-key="${CSS.escape(key)}"]`)?.scrollIntoView({ behavior: "smooth" }); else turnTo(pageFor(key)); return; }
      const thing = e.target.closest?.("[data-hoard-thing]");
      if (narrow.matches) { hold(target(e) === held ? null : target(e)); return; }
      if (thing && (table.contains(thing))) { e.preventDefault(); openThing(thing.dataset.hoardThing); }
    };
    table.addEventListener("click", clicked);
    scroll.addEventListener("click", clicked);
    async function openThing(uri) {
      toast(tr("Abriendo", "Opening"));
      const got = await api("/open", { uri });
      if (!got.ok) toast(got.error || tr("No se ha podido abrir", "It could not be opened"), { bad: true });
      else if (got.opened === false && got.url) window.open(got.url, "_blank"); else toasts.replaceChildren();
    }

    // Changing the book.
    async function change(what, said) {
      const got = await api(`/${id}/edit`, { ...what, lang: es() ? "es" : "en" });
      if (!got.ok) { toast(got.error, { bad: true }); return false; }
      data = got;
      await render(true && where());
      if (said) toast(said.text, { action: tr("Deshacer", "Undo"), run: said.undo });
      return true;
    }
    const takeOut = (node) => { const key = node.dataset.ybOut, name = node.dataset.ybName; return change({ out: { key, name } }, { text: tr(`Quitado «${name}»`, `Taken out: ${name}`), undo: () => change({ back: key }) }); };
    function write(node) {
      const key = node.dataset.ybText, before = node.textContent;
      hold(null);
      node.contentEditable = "plaintext-only";
      node.focus();
      getSelection().selectAllChildren(node);
      let done = false;
      const end = async (save) => {
        if (done) return;
        done = true;
        node.removeAttribute("contenteditable");
        const value = node.textContent.replace(/\s+/g, " ").trim();
        if (!save || value === before.trim()) { node.textContent = before; if (save !== null) render(where()); return; }
        await change({ text: { key, value } }, { text: tr("Texto cambiado", "Text changed"), undo: () => change({ text: { key, value: null } }) });
      };
      node.addEventListener("blur", () => end(true), { once: true });
      node.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); end(true); } else if (e.key === "Escape") end(false); });
    }
    const panel = (name, rows) => side.replaceChildren(h("header", {}, h("span", {}, name), h("button", { class: "h-btn h-btn-0 h-btn-i", "aria-label": tr("Cerrar", "Close"), onclick: () => { side.hidden = true; sized(); } }, icon(ICONS.close))), rows);
    function panelOut() {
      side.hidden = false;
      const rows = h("ul", {}, data.out.map((o) => h("li", {}, h("div", {}, o.name), h("button", { class: "h-btn h-btn-s", onclick: async () => { await change({ back: o.key }); if (data.out.length) panelOut(); else { side.hidden = true; sized(); } } }, tr("Devolver", "Put back")))));
      panel(tr("Quitado", "Taken out"), rows);
      sized();
    }
    async function panelMore(month) {
      const got = await api(`/${id}/more?chapter=${encodeURIComponent(month.key)}&lang=${es() ? "es" : "en"}`);
      if (!got.ok) return toast(got.error, { bad: true });
      side.hidden = false;
      panel(tr(`Más de ${month.name.toLowerCase()}`, `More from ${month.name}`), h("ul", {}, got.things.map((t) => h("li", {}, t.picture ? h("img", { src: src(t.picture), alt: "" }) : null, h("div", {}, t.title, h("small", {}, t.caption)), h("button", { class: "h-btn h-btn-s", onclick: async (e) => { e.target.closest("li").remove(); await change({ add: t.uri }); } }, tr("Poner", "Put in"))))));
      sized();
    }
    function cloths() {
      const box = h("div", { class: "yk-cloths" }, data.book.cover.cloths.map((c) => h("button", { style: `background:${c}`, "aria-label": c, "aria-pressed": String(c === data.book.cover.cloth), onclick: () => { document.querySelector(".h-menu")?.remove(); change({ cloth: c }).then(() => { if (!narrow.matches) turnTo(1); }); } })));
      setTimeout(() => menu(more, [box]), 0);
    }
    async function savePdf() {
      pdf.disabled = true;
      pdf.textContent = tr("Guardando", "Saving");
      const got = await api(`/${id}/pdf`, { lang: es() ? "es" : "en" });
      pdf.disabled = false;
      pdf.textContent = tr("Guardar en PDF", "Save as PDF");
      if (!got.ok) return toast(got.error, { bad: true });
      const a = h("a", { href: got.url, download: got.name });
      document.body.append(a); a.click(); a.remove();
      toast(tr(`Guardado, ${got.pages} páginas`, `Saved, ${got.pages} pages`), { action: tr("Abrir", "Open"), run: () => window.open(got.url, "_blank") });
    }

    function keys(e) {
      if (e.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
      const on = document.activeElement?.closest?.("[data-yb-out]") ?? held;
      if (e.key === "Delete" && on?.dataset.ybOut) { e.preventDefault(); takeOut(on); return; }
      if (e.key === "Enter" && document.activeElement?.dataset?.hoardThing) { e.preventDefault(); openThing(document.activeElement.dataset.hoardThing); return; }
      if (e.key === "Escape") { if (!side.hidden) { side.hidden = true; sized(); } hold(null); return; }
      if (narrow.matches || !made) return;
      const jump = { ArrowRight: () => go(1), PageDown: () => go(1), ArrowLeft: () => go(-1), PageUp: () => go(-1), Home: () => turnTo(1), End: () => turnTo(made.pages.length) }[e.key];
      if (jump) { e.preventDefault(); jump(); }
    }
    table.addEventListener("focusin", (e) => { const n = e.target.closest?.("[data-yb-out]"); if (n && e.target.matches(":focus-visible")) hold(n); });
    let rolled = 0;
    table.addEventListener("wheel", (e) => { const now = Date.now(); if (Math.abs(e.deltaY) < 12 || now - rolled < 320) return; rolled = now; go(Math.sign(e.deltaY)); }, { passive: true });
    addEventListener("resize", sized);
    narrow.addEventListener("change", render);
    render(place || "cover");
  }

  addEventListener("keydown", (e) => view?.key?.(e));
  const route = () => { const [id, ...rest] = decodeURIComponent(location.hash.slice(1)).split("/"); if (/^yb-[0-9a-f]{12}$/.test(id)) open(id, rest.join("/")); else setup(); };
  addEventListener("hashchange", route);
  route();
})();
