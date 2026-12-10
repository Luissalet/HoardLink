/* Hoard Hub UI — the Search tab ("Buscar" / "Search"): the family's search engine.
   One box that searches while you type (a short wait, the previous request cancelled) the central memory first and
   each app's own search after it. Documents or passages; how the words must match (any, all, exact phrase, inside a
   word, word start); relevance or newest first; origin apps (several at once) and types as chips with the memory's own
   exact counts; all spheres or a selected sphere or project; pages with «load more»; how fresh
   each app's items are. Every result says how long ago it is from, marks the words it matched (the memory's
   matched_words), says where it opens and opens there through open_uri.js (the same code as the command palette),
   offers the memory's own page when its app cannot go to the exact place, copies its hoard:// URI or searches for
   related items. The state lives in the hash (#hub/search?q=…), so a search can be
   linked, reloaded and left with Back. Arrow keys move between results, Enter opens. Spanish and English. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const ctx = H.ctx;
  const { el, api, toast, L } = ctx;

  const PAGE = 20, WAIT_MS = 300, MIN_CHARS = 2, GROUP_SHOWN = 5;
  const MATCHES = ["text", "all", "phrase", "substring", "prefix", "any"];
  const DEFAULTS = { q: "", view: "documents", match: "text", order: "relevance", apps: [], kinds: [], scope: "" };

  const S = {
    label: { es: "Buscar", en: "Search" },
    ph: { es: "Busca en la memoria, las apps y el correo…", en: "Search the memory, the apps and the mail…" },
    go: { es: "Buscar", en: "Search" },
    documents: { es: "Documentos", en: "Documents" },
    passages: { es: "Pasajes", en: "Passages" },
    view: { es: "Resultados como", en: "Results as" },
    match: { es: "Coincidencia", en: "Match" },
    m_text: { es: "Cualquier palabra", en: "Any word" },
    m_any: { es: "Palabras y significado", en: "Words and meaning" },
    m_all: { es: "Todas las palabras", en: "All words" },
    m_phrase: { es: "Frase exacta", en: "Exact phrase" },
    m_substring: { es: "Dentro de palabra", en: "Inside a word" },
    m_prefix: { es: "Empieza por", en: "Word start" },
    order: { es: "Orden", en: "Order" },
    o_relevance: { es: "Relevancia", en: "Relevance" },
    o_recent: { es: "Más reciente", en: "Newest first" },
    scope: { es: "Ámbito", en: "Scope" },
    scope_all: { es: "Todo", en: "Everything" },
    scope_sphere: { es: "Esfera", en: "Sphere" },
    scope_personal: { es: "Personal", en: "Personal" },
    scope_work: { es: "Trabajo", en: "Work" },
    scope_unavailable: { es: "La memoria solo ha consultado el ámbito exacto. Actualízala para buscar también en sus proyectos y mundos.", en: "The memory searched the exact scope. Update it to also search its projects and worlds." },
    apps: { es: "Apps", en: "Apps" },
    kinds: { es: "Tipos", en: "Types" },
    filters: { es: "Filtros", en: "Filters" },
    selected: { es: "Último resultado abierto", en: "Last opened result" },
    saved: { es: "Búsquedas guardadas", en: "Saved searches" },
    save_search: { es: "Guardar esta búsqueda", en: "Save this search" },
    remove_search: { es: "Quitar", en: "Remove" },
    saved_empty: { es: "Todavía no hay búsquedas guardadas.", en: "There are no saved searches yet." },
    saved_failed: { es: "No se pudieron actualizar las búsquedas guardadas.", en: "Could not update saved searches." },
    handoffs: { es: "Destinos", en: "Destinations" },
    handoff_loading: { es: "Consultando destinos…", en: "Finding destinations…" },
    handoff_empty: { es: "Ninguna aplicación acepta este tipo de elemento.", en: "No application accepts this item type." },
    handoff_failed: { es: "No se pudieron consultar los destinos.", en: "Could not check the destinations." },
    handoff_unavailable: { es: "No disponible", en: "Unavailable" },
    handoff_prepare: { es: "Preparar envío", en: "Prepare delivery" },
    handoff_send: { es: "Enviar", en: "Send" },
    handoff_sending: { es: "Enviando…", en: "Sending…" },
    handoff_project: { es: "Proyecto compartido", en: "Shared project" },
    handoff_project_choose: { es: "Elige un proyecto", en: "Choose a project" },
    handoff_project_loading: { es: "Cargando proyectos…", en: "Loading projects…" },
    handoff_project_empty: { es: "No hay proyectos compartidos activos.", en: "There are no active shared projects." },
    handoff_project_failed: { es: "No se pudieron cargar los proyectos compartidos.", en: "Could not load shared projects." },
    handoff_start_failed: { es: "No se pudo iniciar el encargo.", en: "Could not start the delivery." },
    handoff_started: { es: "Encargo guardado. Consulta su estado para continuarlo.", en: "Delivery saved. Check its status to continue it." },
    handoff_done: { es: "Envío terminado.", en: "Delivery complete." },
    handoff_flow: { es: "Ver encargo", en: "View delivery" },
    handoff_open_result: { es: "Abrir resultado", en: "Open result" },
    links_loading: { es: "Buscando enlaces de familia…", en: "Finding family links…" },
    links_empty: { es: "Este elemento aún no tiene enlaces de familia.", en: "This item has no family links yet." },
    links_failed: { es: "No se pudieron consultar los enlaces.", en: "Could not read the family links." },
    related_title: { es: "Buscar por el título", en: "Search by title" },
    link_choose: { es: "Elegir para vincular", en: "Choose for linking" },
    link_target: { es: "Vincular aquí", en: "Link here" },
    link_source: { es: "Seleccionado para vincular", en: "Selected for linking" },
    link_created: { es: "Elementos vinculados", en: "Items linked" },
    link_failed: { es: "No se pudo crear el vínculo.", en: "Could not create the link." },
    publish_link: { es: "Publicar vínculo en la memoria", en: "Publish link to memory" },
    link_published: { es: "Vínculo publicado", en: "Link published" },
    publish_failed: { es: "La memoria no pudo guardar el vínculo.", en: "The memory could not save the link." },
    clear: { es: "Quitar filtros", en: "Clear filters" },
    hint: { es: "Escribe al menos dos letras. Busca un documento, una nota, una persona o un pasaje concreto.", en: "Type at least two letters. Find a document, a note, a person or a specific passage." },
    searching: { es: "Buscando…", en: "Searching…" },
    memory: { es: "Memoria central", en: "Central memory" },
    others: { es: "Otras fuentes", en: "Other sources" },
    destinations: { es: "Aplicaciones y herramientas", en: "Applications and tools" },
    nothing: { es: "No hay resultados con esas palabras.", en: "Nothing matches those words." },
    try_any: { es: "Probar con cualquier palabra", en: "Try any word" },
    explore: { es: "Explorar aplicaciones", en: "Explore applications" },
    of: { es: "de", en: "of" },
    results: { es: "resultados", en: "results" },
    result: { es: "resultado", en: "result" },
    in_memory: { es: "en la memoria", en: "in the memory" },
    candidates: { es: "coincidencias o parecidos en la memoria", en: "word or meaning matches in the memory" },
    in_apps: { es: "en las apps", en: "in the apps" },
    more: { es: "Cargar más", en: "Load more" },
    show_more: { es: "Mostrar más", en: "Show more" },
    searched: { es: "Se buscó", en: "Searched" },
    dropped: { es: "Descartadas", en: "Dropped" },
    too_short: { es: "Demasiado cortas", en: "Too short" },
    prefixed: { es: "Como inicio de palabra", en: "As word starts" },
    open: { es: "Abrir", en: "Open" },
    preview: { es: "Vista previa", en: "Preview" },
    copy: { es: "Copiar URI", en: "Copy URI" },
    copied: { es: "URI copiada", en: "URI copied" },
    related: { es: "Ver relacionados", en: "See related" },
    also_in: { es: "También en", en: "Also in" },
    stopped: { es: "parada", en: "stopped" },
    cancel: { es: "Cancelar", en: "Cancel" },
    down: { es: "La memoria central no está en marcha: solo responden las búsquedas propias de las apps.", en: "The central memory is not running: only the apps' own searches answer." },
    absent: { es: "La memoria central no está instalada: solo responden las búsquedas propias de las apps.", en: "The central memory is not installed: only the apps' own searches answer." },
    error: { es: "La memoria central no ha respondido. Las apps sí se han consultado.", en: "The central memory did not answer. The apps were still searched." },
    building: { es: "Preparando el índice para buscar dentro de las palabras; reintentando", en: "Preparing the index to search inside words; retrying" },
    failed: { es: "No se ha podido completar la búsqueda.", en: "The search could not be completed." },
    retry: { es: "Reintentar", en: "Retry" },
    fresh: { es: "Frescura de la memoria", en: "Memory freshness" },
    late: { es: "va atrasada", en: "is behind" },
    last_ok: { es: "última importación correcta", en: "last good import" },
    failing: { es: "la última importación falló", en: "the last import failed" },
    up_to_date: { es: "al día", en: "up to date" },
    recorded: { es: "último dato", en: "latest item" },
    sources_failed: { es: "Algunas fuentes no se han podido consultar · ver detalle", en: "Some sources could not be searched · view details" },
    no_search: { es: "Sin búsqueda propia", en: "No search of their own" },
    no_answer: { es: "no ha respondido", en: "did not answer" },
    searching_sources: { es: "Consultando otras fuentes…", en: "Searching other sources…" },
    page: { es: "página", en: "page" },
    line: { es: "línea", en: "line" },
    fragment: { es: "fragmento", en: "fragment" },
    section: { es: "sección", en: "section" },
    at: { es: "en", en: "at" },
    older_memory: { es: "La memoria central es de una versión anterior: faltan recuentos, fechas o palabras resaltadas.", en: "The central memory is an older version: counts, dates or highlighted words are missing." },
    filters_memory: { es: "Con tipos o ámbito solo se consulta la memoria central.", en: "With types or a scope only the central memory is searched." },
    results_label: { es: "Resultados de la búsqueda", en: "Search results" },
  };
  const t = (k) => L(S[k]);
  const count = (n) => `${n} ${t(n === 1 ? "result" : "results")}`;
  const es = () => ctx.lang() === "es";
  const OWN = { mail: { es: "Correo y chats", en: "Mail and chats" }, refs: { es: "Enlaces", en: "Links" }, notify: { es: "Avisos", en: "Notifications" } };
  const KINDS = {
    document: ["documento", "document"], note: ["nota", "note"], person: ["persona", "person"], link: ["enlace", "link"],
    message: ["mensaje", "message"], mail: ["correo", "mail"], task: ["tarea", "task"], event: ["evento", "event"],
    skill: ["habilidad", "skill"], fact: ["dato", "fact"], entity: ["entidad", "entity"], photo: ["foto", "photo"],
    file: ["fichero", "file"], recipe: ["receta", "recipe"], project: ["proyecto", "project"], article: ["artículo", "article"],
  };

  let st = { ...DEFAULTS, apps: [], kinds: [] };
  let linkSource = null, linkBanner = null;
  let root, input, statusLine, live, controlsBox, chipsBox, termsBox, notesBox, freshBox, destBox, list, othersBox, moreBtn;
  let seq = 0, controller = null, timer = 0, retryTimer = 0, lastKey = null, builtLang = "";
  let memHits = [], total = null, hasMore = false, words = [], facets = null;
  let secondary = new Map(), pendingSources = new Set(), sourceSections = new Map();
  let memoryState = "", nextOffset = 0;
  let scopeCatalogue = null, scopeRequest = null, globalScopeUnavailable = false;
  let browserReadViaGet = false;

  // ---- state in the hash ---------------------------------------------------------------------------------------
  function fromHash() {
    const m = /^#hub\/search(?:\?(.*))?$/.exec(location.hash);
    const p = new URLSearchParams(m?.[1] || "");
    const match = p.get("match");
    return {
      q: p.get("q") || "", view: p.get("view") === "passages" ? "passages" : "documents",
      match: MATCHES.includes(match) ? match : DEFAULTS.match, order: p.get("order") === "recent" ? "recent" : "relevance",
      apps: [...new Set((p.get("app") || "").split(",").map((x) => x.trim()).filter(Boolean))],
      kinds: (p.get("kind") || "").split(",").map((x) => x.trim()).filter(Boolean), scope: p.get("scope") || "",
      selected: p.get("selected") ? {uri: p.get("selected"), locator: p.get("locator") || ""} : null,
    };
  }
  function toHash(s) {
    const p = new URLSearchParams();
    if (s.q.trim()) p.set("q", s.q.trim());
    if (s.view !== "documents") p.set("view", s.view);
    if (s.match !== DEFAULTS.match) p.set("match", s.match);
    if (s.order !== "relevance") p.set("order", s.order);
    if (s.apps.length) p.set("app", s.apps.join(","));
    if (s.kinds.length) p.set("kind", s.kinds.join(","));
    if (s.scope) p.set("scope", s.scope);
    if (s.selected?.uri) {
      p.set("selected", s.selected.uri);
      if (s.selected.locator) p.set("locator", s.selected.locator);
    }
    const qs = p.toString();
    return "#hub/search" + (qs ? "?" + qs : "");
  }
  const keyOf = (s) => JSON.stringify([s.q.trim(), s.view, s.match, s.order, [...s.apps].sort(), [...s.kinds].sort(), s.scope]);
  function writeHash(push) {
    const hash = toHash(st);
    if (location.hash === hash) return;
    if (!push && !location.hash.startsWith("#hub/search")) return;          // typing never moves another page
    history[push ? "pushState" : "replaceState"](history.state, "", location.pathname + location.search + hash);
  }

  // ---- small helpers -------------------------------------------------------------------------------------------
  const fold = (s) => String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  function highlight(text, terms) {
    const frag = document.createDocumentFragment();
    text = String(text || "");
    const ws = [...new Set(terms.map(fold).filter((w) => w.length >= 2))].sort((a, b) => b.length - a.length);
    if (!ws.length || !text) { frag.append(text); return frag; }
    let folded = "";
    const map = [];
    for (let i = 0; i < text.length; i++) { for (const ch of fold(text[i])) { folded += ch; map.push(i); } }
    const ranges = [];
    for (const w of ws) {
      let at = folded.indexOf(w);
      while (at >= 0) { ranges.push([map[at], map[at + w.length - 1] + 1]); at = folded.indexOf(w, at + w.length); }
    }
    ranges.sort((a, b) => a[0] - b[0]);
    const merged = [];
    for (const r of ranges) { const last = merged[merged.length - 1]; if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]); else merged.push([...r]); }
    let pos = 0;
    for (const [a, b] of merged) {
      if (a > pos) frag.append(text.slice(pos, a));
      const m = document.createElement("mark"); m.textContent = text.slice(a, b); frag.append(m);
      pos = b;
    }
    frag.append(text.slice(pos));
    return frag;
  }
  function readableLocator(loc) {
    const s = String(loc || "").trim();
    if (!s) return "";
    let m;
    if ((m = /^(?:page|pag|pg|p)\s*[:.#]?\s*(\d+)$/i.exec(s))) return `${t("page")} ${m[1]}`;
    if ((m = /^(?:line|l)\s*[:.#]?\s*(\d+)(?:\s*-\s*(\d+))?$/i.exec(s))) return `${t("line")} ${m[1]}${m[2] ? "–" + m[2] : ""}`;
    if ((m = /^(?:chunk|part|c)\s*[:.#]?\s*(\d+)$/i.exec(s))) return `${t("fragment")} ${m[1]}`;
    if ((m = /^(?:section|sec)\s*[:.#]\s*(.+)$/i.exec(s))) return `${t("section")} ${m[1]}`;
    if ((m = /^(?:t|time)\s*[:=]\s*(\d+)(?:\.\d+)?s?$/i.exec(s))) { const n = +m[1]; return `${t("at")} ${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`; }
    return s;
  }
  const kindLabel = (k) => (KINDS[k] ? KINDS[k][es() ? 0 : 1] : k);
  const apps = () => window.hubApplications?.() || [];
  const appName = (id, fallback) => apps().find((a) => a.id === id)?.name || fallback || id;
  function originLabel(h) {
    const where = h.open || {};
    if (where.hosted_in) return `${where.guest_name || appName(h.app)} · ${where.app_name || where.hosted_in}`;
    return appName(h.app, h.app);
  }
  function when(value) {
    if (!value) return "";
    const d = new Date(value);
    return isNaN(d) ? String(value).slice(0, 10) : d.toLocaleDateString(es() ? "es-ES" : undefined, { day: "numeric", month: "short", year: "numeric" });
  }
  // A hit's date as time ago, with the full date on hover; the plain date when the page has no shared helper.
  function dateTag(value) {
    const node = el("time", "sr-date", window.HubOpenUri?.relative(value) || when(value));
    const d = new Date(value);
    if (!isNaN(d)) node.dateTime = d.toISOString();
    node.title = window.HubOpenUri?.absolute(value) || String(value);
    return node;
  }
  // The words to mark in a hit: what the memory says it matched; the words of the query for anything else.
  const mark = (text, h) => (window.HubOpenUri ? window.HubOpenUri.markedHit(text, h, words) : highlight(text, words));
  function ago(seconds) {
    if (seconds == null) return "";
    const units = [[86400, ["día", "días"], ["day", "days"]], [3600, ["hora", "horas"], ["hour", "hours"]], [60, ["minuto", "minutos"], ["minute", "minutes"]]];
    for (const [size, sp, en] of units) {
      if (seconds >= size) { const n = Math.floor(seconds / size); const w = (es() ? sp : en)[n === 1 ? 0 : 1]; return es() ? `hace ${n} ${w}` : `${n} ${w} ago`; }
    }
    return es() ? "hace un momento" : "just now";
  }
  function icon(appId) {
    const img = el("img", "sr-icon"); img.alt = ""; img.width = img.height = 20;
    img.src = window.hubAppIcon ? window.hubAppIcon(appId) : `/api/apps/${encodeURIComponent(appId)}/icon`;
    img.onerror = () => { if (!img.src.endsWith("/ui/fallback-icon.svg")) img.src = "/ui/fallback-icon.svg"; };
    return img;
  }
  function button(cls, text, onclick) { const b = el("button", cls, text); b.type = "button"; if (onclick) b.onclick = onclick; return b; }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* fall back below */ }
    const area = el("textarea"); area.value = text; area.setAttribute("readonly", ""); area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area); area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    area.remove();
    return ok;
  }

  // ---- css -----------------------------------------------------------------------------------------------------
  function injectCss() {
    if (document.getElementById("css-search")) return;
    const css = document.createElement("style");
    css.id = "css-search";
    css.textContent = `
      .sr-box { display: grid; gap: 10px; }
      .sr-bar { display: flex; gap: 8px; align-items: center; }
      .sr-bar .sr-q { flex: 1; min-width: 0; }
      .sr-filters { display: grid; gap: 6px; justify-items: start; }
      .sr-filter-toggle { display: none; }
      .sr-quick-tools { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: start; }
      .sr-saved summary { display: flex; align-items: center; min-height: 36px; cursor: pointer; }
      .sr-saved-list { display: grid; gap: 4px; padding-inline-start: 20px; }
      .sr-saved-list li { overflow-wrap: anywhere; }
      .sr-saved-list button { margin-inline-start: 8px; }
      .sr-controls { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; }
      .sr-controls label { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .sr-seg { display: inline-flex; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
      .sr-seg button { border: 0; border-radius: 0; background: transparent; padding: 3px 10px; height: auto; color: var(--muted); }
      .sr-seg button[aria-pressed="true"] { background: var(--card-2); color: var(--text, inherit); font-weight: 600; }
      .sr-chips { display: grid; gap: 6px; }
      .sr-chiprow { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
      .sr-chiprow > span { color: var(--muted); font-size: var(--hub-fs-1, 12px); min-width: 42px; }
      .sr-chip { display: inline-flex; align-items: center; gap: 6px; height: auto; padding: 2px 9px; border: 1px solid var(--line); border-radius: 999px; background: var(--card-2); font-size: var(--hub-fs-1, 12px); }
      .sr-chip[aria-pressed="true"] { border-color: var(--accent-2, var(--blue)); background: color-mix(in srgb, var(--accent-2, #6aa) 18%, transparent); font-weight: 600; }
      .sr-chip small { color: var(--muted); font-family: var(--mono); }
      .sr-status { display: flex; flex-wrap: wrap; gap: 4px 12px; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .sr-terms b { color: var(--text, inherit); font-weight: 600; }
      .sr-note { padding: 8px 10px; border: 1px solid var(--line); border-radius: 9px; background: var(--card-2); font-size: var(--hub-fs-1, 12px); display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
      .sr-note.is-warn { border-color: var(--amber, #c90); }
      .sr-note.is-err { border-color: var(--red); }
      .sr-fresh { font-size: var(--hub-fs-1, 12px); color: var(--muted); }
      .sr-fresh .is-late { color: var(--amber, #c90); }
      .sr-fresh ul { margin: 4px 0 0; padding-left: 18px; }
      .sr-dest { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
      .sr-dest h2 { font-size: var(--hub-fs-1, 12px); color: var(--muted); margin: 0 6px 0 0; font-weight: 600; }
      .sr-dest a { padding: 2px 9px; border: 1px solid var(--line); border-radius: 999px; font-size: var(--hub-fs-1, 12px); }
      .sr-section > h2 { font-size: var(--hub-fs-2, 13px); margin: 6px 0; display: flex; align-items: center; gap: 8px; }
      .sr-section > h2 small { color: var(--muted); font-weight: 400; font-family: var(--mono); }
      .sr-list { display: grid; gap: 6px; }
      #tab-search .sr-hit { display: grid; grid-template-columns: minmax(0, 1fr) auto; column-gap: 12px; row-gap: 3px; margin: 0; padding: 8px 10px; border: 1px solid var(--line); border-radius: 9px; background: var(--card-2); box-shadow: none; outline: none; min-width: 0; }
      #tab-search .sr-hit > * { grid-column: 1; min-width: 0; }
      #tab-search .sr-hit > .sr-actions { grid-column: 2; grid-row: 1 / span 4; align-self: center; margin: 0; flex-wrap: nowrap; }
      #tab-search .sr-hit > .sr-confirm { grid-column: 1 / -1; }
      #tab-search .sr-others-title { font-size: var(--hub-fs-2, 13px); color: var(--muted); margin: 12px 0 4px; font-weight: 600; }
      #tab-search .sr-hit:hover { border-color: var(--hoard-border-hover, var(--line)); }
      #tab-search .sr-hit:focus-visible, #tab-search .sr-hit.is-active { border-color: var(--accent-2, var(--blue)); box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent-2, #6aa) 35%, transparent); }
      .sr-hit .sr-head { display: flex; gap: 8px; align-items: flex-start; min-width: 0; }
      .sr-hit .sr-icon { width: 20px; height: 20px; border-radius: 5px; flex: none; object-fit: cover; background: var(--hoard-sunken); }
      .sr-hit .sr-glyph { width: 20px; height: 20px; border-radius: 5px; flex: none; display: inline-flex; align-items: center; justify-content: center; border: 1px solid var(--line); color: var(--accent-2); font-size: 12px; }
      .sr-hit .sr-title { font-weight: 600; margin: 0; font-size: inherit; overflow-wrap: anywhere; }
      .sr-hit .sr-meta { display: flex; flex-wrap: wrap; gap: 2px 10px; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .sr-hit .sr-snip { color: var(--muted); font-size: var(--hub-fs-1, 12px); overflow-wrap: anywhere; }
      .sr-hit.has-preview .sr-snip { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
      .sr-hit mark { background: color-mix(in srgb, var(--amber, #fc0) 40%, transparent); color: inherit; border-radius: 2px; padding: 0 1px; }
      .sr-hit .sr-also, .sr-hit .sr-url { color: var(--muted); font-size: var(--hub-fs-1, 12px); font-family: var(--mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .sr-badge { font-size: 11px; padding: 0 6px; border-radius: 999px; border: 1px solid var(--line); }
      .sr-badge.is-exact { border-color: var(--green, #3a6); color: var(--green, #3a6); }
      .sr-badge.is-unavailable { border-color: var(--red); color: var(--red); }
      .sr-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px; }
      .sr-actions button { height: auto; padding: 2px 9px; font-size: var(--hub-fs-1, 12px); }
      .sr-handoffs, .sr-links { grid-column: 1 / -1; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .sr-links ul { padding-inline-start: 20px; }
      .sr-link-selection { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; }
      .sr-link-selection[hidden], .sr-link-target[hidden] { display: none; }
      .sr-handoffs summary { cursor: pointer; width: fit-content; }
      .sr-handoff-list { display: grid; gap: 6px; padding-inline-start: 20px; }
      .sr-handoff-list button { margin-inline-start: 6px; }
      .sr-handoff-form { display: grid; gap: 8px; max-width: 24rem; margin-block: 8px; }
      .sr-handoff-form label { display: grid; gap: 4px; min-width: 0; }
      .sr-handoff-form button { justify-self: start; }
      .sr-handoff-result { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
      .sr-hit.is-selected { border-color: var(--accent-2, var(--blue)); }
      .sr-confirm { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: var(--hub-fs-1, 12px); }
      .sr-more { justify-self: center; }
      .sr-empty { color: var(--muted); display: grid; gap: 8px; justify-items: start; }
      .sr-sources { font-size: var(--hub-fs-1, 12px); color: var(--muted); }
      .sr-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
      @media (max-width: 600px) {
        .sr-filter-toggle { display: inline-flex; min-height: 44px; align-items: center; }
        .sr-saved summary { min-height: 44px; }
        .sr-filters:not(.is-open) .sr-filter-options { display: none; }
        .sr-terms, .sr-fresh, .sr-dest { order: 1; }
        .sr-controls { gap: 6px 10px; }
        .sr-controls label { flex: 1 1 140px; }
        .sr-controls select { flex: 1; min-width: 0; }
        .sr-hit .sr-also, .sr-hit .sr-url { white-space: normal; overflow-wrap: anywhere; }
        #tab-search .sr-hit { grid-template-columns: minmax(0, 1fr); }
        #tab-search .sr-hit > .sr-actions { grid-column: 1; grid-row: auto; flex-wrap: wrap; margin-top: 2px; }
      }
    `;
    document.head.appendChild(css);
  }

  // ---- building the tab ----------------------------------------------------------------------------------------
  function select(name, options, value, onchange) {
    const label = el("label");
    label.appendChild(el("span", "", t(name)));
    const s = el("select", "sr-" + name); s.setAttribute("aria-label", t(name));
    for (const [v, text] of options) { const o = el("option", "", text); o.value = v; s.appendChild(o); }
    s.value = value; s.onchange = () => onchange(s.value);
    label.appendChild(s);
    return label;
  }
  function scopeOf(value) {
    if (!value) return null;
    try {
      const scope = value.startsWith("{") ? JSON.parse(value) : { sphere: value };
      return typeof scope?.sphere === "string" ? scope : null;
    }
    catch (_) { return null; }
  }

  function sphereName(sphere) {
    if (sphere === "work" || sphere === "trabajo") return t("scope_work");
    return sphere === "personal" ? t("scope_personal") : sphere;
  }

  function scopeName(scope) {
    return [sphereName(scope.sphere), scope.project, scope.world].filter(Boolean).join(" · ");
  }

  function scopeOptions() {
    const options = new Map([["", t(globalScopeUnavailable ? "scope_personal" : "scope_all")]]);
    for (const { sphere, project } of scopeCatalogue?.scopes || []) {
      options.set(sphere, `${t("scope_sphere")} · ${sphereName(sphere)}`);
      if (project) options.set(JSON.stringify({ sphere, project }), scopeName({ sphere, project }));
    }
    if (st.scope && !options.has(st.scope)) {
      options.set(st.scope, scopeName(scopeOf(st.scope) || { sphere: st.scope }));
    }
    return [...options];
  }

  function loadScopes() {
    if (scopeRequest) return;
    scopeRequest = fetch("/api/search/scopes").then((response) => response.json()).catch(() => null).then((catalogue) => {
      scopeCatalogue = catalogue;
      refreshScope();
    }).finally(() => { scopeRequest = null; });
  }

  function refreshScope() {
    const field = controlsBox.querySelector(".sr-scope");
    const options = scopeOptions();
    if (options.length === field.options.length && options.every(([value, name], i) => value === field.options[i].value && name === field.options[i].text)) return;
    field.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
    field.value = st.scope;
  }

  function buildControls() {
    controlsBox.replaceChildren();
    const seg = el("div", "sr-seg"); seg.setAttribute("role", "group"); seg.setAttribute("aria-label", t("view"));
    for (const v of ["documents", "passages"]) {
      const b = button("", t(v), () => { if (st.view !== v) { st.view = v; syncControls(); run({ push: true }); } });
      b.dataset.view = v; seg.appendChild(b);
    }
    controlsBox.appendChild(seg);
    controlsBox.appendChild(select("match", MATCHES.map((m) => [m, t("m_" + m)]), st.match, (v) => { st.match = v; run({ push: true }); }));
    controlsBox.appendChild(select("order", [["relevance", t("o_relevance")], ["recent", t("o_recent")]], st.order, (v) => { st.order = v; run({ push: true }); }));
    controlsBox.appendChild(select("scope", scopeOptions(), st.scope, (v) => { st.scope = v; run({ push: true }); }));
    syncControls();
  }
  function syncControls() {
    if (!controlsBox) return;
    if (input && input.value !== st.q) input.value = st.q;
    for (const b of controlsBox.querySelectorAll(".sr-seg button")) b.setAttribute("aria-pressed", String(b.dataset.view === st.view));
    const m = controlsBox.querySelector(".sr-match"); if (m) m.value = st.match;
    const o = controlsBox.querySelector(".sr-order"); if (o) o.value = st.order;
    refreshScope();
    controlsBox.querySelector(".sr-scope").value = st.scope;
  }

  function build() {
    root.replaceChildren();
    builtLang = ctx.lang();
    const box = el("div", "sr-box");
    const bar = el("div", "sr-bar tab-tools");
    input = el("input", "sr-q"); input.type = "search"; input.placeholder = t("ph"); input.setAttribute("aria-label", t("ph"));
    input.setAttribute("aria-controls", "sr-results"); input.autocomplete = "off";
    input.value = st.q;
    input.oninput = () => { st.q = input.value; clearTimeout(timer); timer = setTimeout(() => run(), WAIT_MS); };
    input.onkeydown = (e) => {
      if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); st.q = input.value; run({ push: true, force: true }); }
      else if (e.key === "ArrowDown") { const first = rows()[0]; if (first) { e.preventDefault(); focusRow(first); } }
    };
    bar.appendChild(input);
    bar.appendChild(button("primary small", t("go"), () => { clearTimeout(timer); st.q = input.value; run({ push: true, force: true }); }));
    box.appendChild(bar);
    linkBanner = el("div", "sr-link-selection");
    box.append(linkBanner);
    renderLinkSelection();
    const filters = el("div", "sr-filters");
    const options = el("div", "sr-filter-options");
    options.id = "sr-filter-options";
    const toggle = button("ghost small sr-filter-toggle", t("filters"), () => {
      toggle.setAttribute("aria-expanded", String(filters.classList.toggle("is-open")));
    });
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", options.id);
    controlsBox = el("div", "sr-controls");
    chipsBox = el("div", "sr-chips");
    options.append(controlsBox, chipsBox);
    const quick = el("div", "sr-quick-tools");
    quick.append(toggle, savedSearches(input));
    filters.append(quick, options);
    box.appendChild(filters);
    statusLine = el("div", "sr-status");
    termsBox = el("div", "sr-status sr-terms");
    box.appendChild(statusLine); box.appendChild(termsBox);
    notesBox = el("div", "sr-notes"); box.appendChild(notesBox);
    freshBox = el("div", "sr-fresh"); box.appendChild(freshBox);
    destBox = el("div", "sr-dest"); box.appendChild(destBox);
    list = el("div", "sr-list"); list.id = "sr-results"; list.setAttribute("role", "list"); list.setAttribute("aria-label", t("results_label"));
    list.addEventListener("keydown", onListKey);
    const memSection = el("section", "sr-section sr-memory");
    memSection.appendChild(list);
    box.appendChild(memSection);
    moreBtn = button("ghost sr-more", t("more"), () => run({ append: true })); moreBtn.hidden = true;
    box.appendChild(moreBtn);
    othersBox = el("div", "sr-others"); box.appendChild(othersBox);
    live = el("div", "sr-sr"); live.setAttribute("aria-live", "polite"); box.appendChild(live);
    root.appendChild(box);
    buildControls();
    idle();
  }

  function savedSearches(field) {
    const url = "/api/search/saved";
    const details = el("details", "sr-saved");
    const output = el("div", "sr-saved-content");
    output.setAttribute("role", "status");
    const save = button("ghost small", t("save_search"), () => {
      const state = new URLSearchParams(toHash({...st, q: field.value, selected: null}).split("?")[1] || "");
      const query = state.get("q");
      state.delete("q");
      if (query) update(url, {query, filters: Object.fromEntries(state)});
    });
    const enableSave = () => { save.disabled = !field.value.trim(); };
    field.addEventListener("input", enableSave);
    details.append(el("summary", "", t("saved")), save, output);
    details.addEventListener("toggle", () => {
      if (details.open) { enableSave(); update(url); }
    });
    async function update(path, params) {
      if (output.getAttribute("aria-busy") === "true") return;
      output.setAttribute("aria-busy", "true");
      try {
        if (params && !(await api(path, params))?.ok) throw new Error();
        const answer = await api(url);
        if (!answer?.ok) throw new Error();
        const list = el("ul", "sr-saved-list");
        for (const search of answer.searches) {
          const item = el("li", "");
          const link = el("a", "hub-text-link", search.query);
          link.href = "#hub/search?" + new URLSearchParams({q: search.query, ...search.filters});
          link.onclick = () => { details.open = false; };
          const remove = button("ghost small", t("remove_search"), () => update(url + "/remove", {id: search.id}));
          remove.setAttribute("aria-label", `${t("remove_search")} ${search.query}`);
          item.append(link, remove);
          list.append(item);
        }
        output.replaceChildren(list.children.length ? list : el("p", "", t("saved_empty")));
      } catch (_) {
        output.textContent = t("saved_failed");
      } finally {
        output.setAttribute("aria-busy", "false");
      }
    }
    return details;
  }

  // ---- keyboard ------------------------------------------------------------------------------------------------
  const rows = () => [...root.querySelectorAll(".sr-hit")].filter((r) => r.offsetParent !== null);
  function focusRow(row) {
    for (const r of root.querySelectorAll(".sr-hit")) { r.tabIndex = -1; r.classList.remove("is-active"); }
    row.tabIndex = 0; row.classList.add("is-active"); row.focus();
  }
  function onListKey(e) {
    const row = e.target.closest?.(".sr-hit");
    if (!row || e.target.closest("input, select, textarea")) return;
    const all = rows(), i = all.indexOf(row);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = all[i + (e.key === "ArrowDown" ? 1 : -1)];
      if (next) focusRow(next); else if (e.key === "ArrowUp") input.focus();
    } else if (e.key === "Home" && e.target === row) { e.preventDefault(); focusRow(all[0]); }
    else if (e.key === "End" && e.target === row) { e.preventDefault(); focusRow(all[all.length - 1]); }
    else if (e.key === "Enter" && e.target === row) { e.preventDefault(); row._open?.(); }
    else if (e.key === " " && e.target === row && row._preview) { e.preventDefault(); row._preview(); }
  }

  // ---- searching -----------------------------------------------------------------------------------------------
  function body(s, offset) {
    const b = { q: s.q.trim(), limit: PAGE, sources: "memory", passages: s.view === "passages", order: s.order, facets: offset === 0, dates: true, matched_terms: true };
    if (s.match === "prefix") { b.match = "all"; b.prefix = true; } else b.match = s.match;
    if (offset) b.offset = offset;
    if (s.apps.length) b.apps = [...s.apps];
    if (s.kinds.length) b.kinds = s.kinds;
    const scope = scopeOf(s.scope);
    if (scope) {
      b.scope = scope;
      if (!scope.world) b.scope_mode = scope.project ? "project" : "sphere";
    } else b.scope_mode = "all";
    return b;
  }

  async function searchRequest(args, signal) {
    if (!browserReadViaGet && !plainBrowser()) {
      const response = await fetch("/api/search", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(args), signal });
      const result = await response.json().catch(() => null);
      if (response.status !== 403 || result?.code !== "hub_ui_session_required") {
        return result || { ok: false, error: `HTTP ${response.status}` };
      }
      browserReadViaGet = true;
    }
    const params = new URLSearchParams(Object.entries(args).map(([key, value]) => [key, typeof value === "object" ? JSON.stringify(value) : String(value)]));
    if (Array.isArray(args.apps)) params.set("apps", args.apps.join(","));
    const response = await fetch("/api/search?" + params, { signal });
    return await response.json().catch(() => ({ ok: false, error: `HTTP ${response.status}` }));
  }

  async function run({ push = false, append = false, force = false, restore = false } = {}) {
    clearTimeout(timer); clearTimeout(retryTimer);
    const s = { ...st, apps: [...st.apps], kinds: [...st.kinds] };
    const q = s.q.trim();
    if (!append) {
      const key = keyOf(s);
      if (!force && key === lastKey && !push) return;
      if (!restore && key !== lastKey) st.selected = null;
      lastKey = key;
      writeHash(push);
      controller?.abort();
      ++seq;
      idle();
      controller = new AbortController();
    }
    if (q.length < (force ? 1 : MIN_CHARS)) return;
    const mine = seq, signal = controller.signal;
    const offset = append ? nextOffset : 0;
    busy(true, append);
    let r;
    try {
      r = await searchRequest(body(s, offset), signal);
    } catch (e) {
      if (e?.name === "AbortError" || mine !== seq) return;
      r = { ok: false, error: String(e) };
    }
    if (mine !== seq) return;
    busy(false, append);
    if (!r?.ok) { failed(r, append); return; }
    if (append) { appendPage(r, offset); return; }
    const sources = r.other_sources || [];
    pendingSources = new Set(sources.map((source) => source.app));
    render(r, s);
    if (restore && st.selected) root.querySelector(".sr-hit.is-selected")?.scrollIntoView({block: "nearest"});
    for (const source of sources) loadSource(s, source, mine, signal);
  }

  async function loadSource(s, source, mine, signal) {
    pendingSources.add(source.app);
    let response;
    try {
      response = await searchRequest({ q: s.q.trim(), limit: PAGE, sources: "apps", apps: [source.app] }, signal);
    } catch (e) {
      if (e?.name === "AbortError" || mine !== seq) return;
      response = { ok: false, error: String(e) };
    }
    if (mine !== seq) return;
    pendingSources.delete(source.app);
    secondary.set(source.app, { source, ...response });
    renderOthers(s);
  }

  function busy(on, append) {
    list.setAttribute("aria-busy", String(on));
    if (on && !append) statusLine.textContent = t("searching");
    if (append) { moreBtn.disabled = on; if (on) moreBtn.textContent = t("searching"); }
  }

  function idle() {
    memHits = []; total = null; hasMore = false; facets = null;
    secondary.clear(); pendingSources.clear(); sourceSections.clear();
    nextOffset = 0; memoryState = "";
    for (const b of [chipsBox, termsBox, notesBox, freshBox, destBox, list, othersBox]) b.replaceChildren();
    moreBtn.hidden = true;
    statusLine.textContent = t("hint");
  }

  function failed(r, append) {
    if (append) { moreBtn.disabled = false; moreBtn.textContent = t("more"); toast(r?.error || t("failed"), "err"); return; }
    idle();
    statusLine.textContent = "";
    const note = el("div", "sr-note is-err");
    note.appendChild(el("span", "", t("failed") + (r?.error ? ` (${r.error})` : "")));
    note.appendChild(button("ghost small", t("retry"), () => run({ force: true })));
    notesBox.appendChild(note);
  }

  // ---- rendering -----------------------------------------------------------------------------------------------
  function render(r, s) {
    const mem = (r.groups || []).find((g) => g.knowledge);
    memHits = mem ? [...mem.results] : [];
    total = typeof r.total === "number" ? r.total : memHits.length;
    nextOffset = memHits.length;
    memoryState = r.memory;
    hasMore = !!r.has_more;
    words = r.terms?.used?.length ? r.terms.used : s.q.trim().split(/\s+/);
    facets = r.facets?.ok ? r.facets : null;
    renderChips(r);
    renderTerms(r);
    renderNotes(r);
    renderFresh(r);
    renderDestinations(s.q.trim());
    list.replaceChildren();
    list.hidden = !memHits.length;
    memHits.forEach((h) => list.appendChild(hitRow(h, mem)));
    const firstRow = list.querySelector(".sr-hit"); if (firstRow) firstRow.tabIndex = 0;
    updateMore();
    renderOthers(s);
    if (r.memory === "building") scheduleRetry(r.retry_after_s || 5);
  }

  function appendPage(r, offset) {
    const mem = (r.groups || []).find((g) => g.knowledge);
    const fresh = mem ? mem.results : [];
    const seen = new Set(memHits.map((h) => h.id + "#" + (h.locator || "")));
    for (const h of fresh) {
      if (seen.has(h.id + "#" + (h.locator || ""))) continue;
      seen.add(h.id + "#" + (h.locator || ""));
      memHits.push(h);
      list.appendChild(hitRow(h, mem));
    }
    if (typeof r.total === "number") total = r.total;
    nextOffset = offset + fresh.length;
    hasMore = !!r.has_more && fresh.length > 0;
    updateMore();
    renderOthers(st);
    live.textContent = `${memHits.length} ${t("of")} ${total}`;
  }

  function updateMore() {
    moreBtn.disabled = false;
    moreBtn.hidden = !hasMore;
    moreBtn.textContent = `${t("more")} · ${memHits.length} ${t("of")} ${total}`;
  }

  function scheduleRetry(seconds) {
    let left = Math.max(1, Math.round(seconds));
    const note = notesBox.querySelector(".sr-building small");
    const tick = () => {
      if (note) note.textContent = ` ${left} s…`;
      if (left <= 0) { run({ force: true }); return; }
      left -= 1;
      retryTimer = setTimeout(tick, 1000);
    };
    tick();
  }

  function chip(text, count, pressed, onclick) {
    const b = button("sr-chip", "", onclick);
    b.setAttribute("aria-pressed", String(pressed));
    b.appendChild(el("span", "", text));
    if (count != null) b.appendChild(el("small", "", String(count)));       // the memory's own count: always exact
    return b;
  }
  function renderChips(r) {
    chipsBox.replaceChildren();
    let fa = facets;
    if (!fa && (memHits.length || st.apps.length || st.kinds.length)) {
      // No counts from the memory (an older version): the apps and types of this page and the chosen ones, without numbers.
      const a = new Set([...st.apps, ...memHits.map((h) => h.app).filter(Boolean)]), k = new Set([...st.kinds, ...memHits.map((h) => h.kind).filter(Boolean)]);
      fa = { apps: [...a].map((app) => ({ app, count: null })), kinds: [...k].map((kind) => ({ kind, count: null })) };
    }
    if (!fa) return;
    const appsRow = el("div", "sr-chiprow"); appsRow.setAttribute("role", "group"); appsRow.setAttribute("aria-label", t("apps"));
    appsRow.appendChild(el("span", "", t("apps")));
    for (const x of fa.apps || []) {
      const on = st.apps.includes(x.app);
      const c = chip(appName(x.app, x.name), (!st.apps.length || on) && st.match !== "any" ? x.count : null, on, () => { st.apps = on ? st.apps.filter((a) => a !== x.app) : [...st.apps, x.app]; syncControls(); run({ push: true }); });
      c.dataset.app = x.app;
      appsRow.appendChild(c);
    }
    const kindsRow = el("div", "sr-chiprow"); kindsRow.setAttribute("role", "group"); kindsRow.setAttribute("aria-label", t("kinds"));
    kindsRow.appendChild(el("span", "", t("kinds")));
    for (const x of fa.kinds || []) {
      const on = st.kinds.includes(x.kind);
      kindsRow.appendChild(chip(kindLabel(x.kind), (!st.kinds.length || on) && st.match !== "any" ? x.count : null, on, () => { st.kinds = on ? st.kinds.filter((k) => k !== x.kind) : [...st.kinds, x.kind]; run({ push: true }); }));
    }
    if ((fa.apps || []).length) chipsBox.appendChild(appsRow);
    if ((fa.kinds || []).length) chipsBox.appendChild(kindsRow);
    if (st.apps.length || st.kinds.length) {
      const clear = button("ghost small sr-clear", t("clear"), () => { st.apps = []; st.kinds = []; run({ push: true }); });
      (fa.kinds?.length ? kindsRow : appsRow).appendChild(clear);
      if (!chipsBox.contains(appsRow) && !chipsBox.contains(kindsRow)) chipsBox.appendChild(appsRow);
    }
  }

  function renderTerms(r) {
    termsBox.replaceChildren();
    const tm = r.terms || {};
    const part = (key, list_, bold) => {
      if (!list_?.length) return;
      const span = el("span", "sr-terms-" + key);
      span.appendChild(document.createTextNode(t(key) + ": "));
      list_.forEach((w, i) => { if (i) span.appendChild(document.createTextNode(", ")); span.appendChild(el(bold ? "b" : "span", "", w)); });
      termsBox.appendChild(span);
    };
    part("searched", tm.used, true);
    part("dropped", tm.dropped);
    part("too_short", tm.too_short);
    part("prefixed", tm.prefixed);
  }

  function renderNotes(r) {
    notesBox.replaceChildren();
    const note = (cls, text) => { const n = el("div", "sr-note " + cls); n.appendChild(el("span", "", text)); notesBox.appendChild(n); return n; };
    if (r.memory === "down") note("is-warn sr-down", t("down"));
    else if (r.memory === "absent") note("sr-absent", t("absent"));
    else if (r.memory === "error") { const n = note("is-err sr-error", t("error")); n.appendChild(button("ghost small", t("retry"), () => run({ force: true }))); }
    else if (r.memory === "building") { const n = note("is-warn sr-building", t("building")); n.appendChild(el("small", "", "…")); }
    if (r.sources === "memory" && (st.kinds.length || st.scope)) note("sr-memonly", t("filters_memory"));
    for (const s of (r.skipped || []).filter((x) => x.hint)) note("is-warn", `${appName(s.app)}: ${s.hint}`);
    const unsupported = r.providers?.mopple?.unsupported || [];
    if (r.memory === "up" && !st.scope) {
      globalScopeUnavailable = unsupported.includes("scope_mode");
      refreshScope();
    }
    if (r.memory === "up" && unsupported.includes("scope_mode")) note("is-warn sr-old-scope", t("scope_unavailable"));
    if (r.memory === "up" && unsupported.some((name) => name !== "scope_mode")) note("is-warn sr-older", t("older_memory"));
  }

  function renderFresh(r) {
    freshBox.replaceChildren();
    const fr = r.freshness;
    if (!fr || !Object.keys(fr).length) return;
    const entries = Object.entries(fr).sort((a, b) => Number(!!b[1].stale) - Number(!!a[1].stale) || a[0].localeCompare(b[0]));
    for (const [app, f] of entries.filter(([, f]) => f.stale)) {
      const n = el("div", "sr-note is-warn sr-late");
      n.appendChild(el("span", "", `${appName(app)} ${t("late")}: ` + (f.failing?.length ? t("failing") : f.lag_s != null ? `${t("last_ok")} ${ago(f.lag_s)}` : t("failing"))));
      freshBox.appendChild(n);
    }
    const det = el("details", "");
    det.appendChild(el("summary", "", t("fresh")));
    const ul = el("ul");
    for (const [app, f] of entries) {
      const li = el("li", f.stale ? "is-late" : "");
      const parts = [appName(app)];
      parts.push(f.stale ? t("late") : t("up_to_date"));
      if (f.lag_s != null) parts.push(`${t("last_ok")} ${ago(f.lag_s)}`);
      if (f.last_recorded) parts.push(`${t("recorded")} ${when(f.last_recorded)}`);
      li.textContent = parts.join(" · ");
      ul.appendChild(li);
    }
    det.appendChild(ul);
    freshBox.appendChild(det);
  }

  function renderDestinations(q) {
    destBox.replaceChildren();
    const items = window.hubSearchDestinations?.(q) || [];
    if (!items.length) return;
    destBox.appendChild(el("h2", "", t("destinations")));
    for (const item of items.slice(0, 8)) {
      const a = el("a", "sr-destination", item.title); a.href = item.href;
      if (item.description) a.title = item.description;
      if (item.app_id) a.onclick = () => window.hubFocusApplication?.(item.app_id);
      destBox.appendChild(a);
    }
  }

  function renderOthers(s) {
    const seen = new Set(memHits.flatMap((hit) => (hit.dedupe || []).map((key) => JSON.stringify(key))));
    const groups = [], failures = [], noSearch = [];
    for (const response of secondary.values()) {
      if (!response.ok || response.groups?.some((group) => group.error)
          || response.skipped?.some((item) => item.reason !== "no search tool")) failures.push(response.source);
      if (response.skipped?.some((item) => item.reason === "no search tool")) noSearch.push(appName(response.source.app, response.source.name));
      for (const group of response.groups || []) {
        const results = group.results.filter((hit) => {
          const keys = (hit.dedupe || []).map((key) => JSON.stringify(key));
          if (keys.some((key) => seen.has(key))) return false;
          for (const key of keys) seen.add(key);
          return true;
        });
        if (results.length) groups.push({ group, results });
      }
    }
    const shown = new Map(), sections = [];
    for (const { group: g, results } of groups) {
      const key = `${g.app}/${g.tool}`;
      const previous = sourceSections.get(key);
      if (previous?.results.length === results.length && results.every((hit, i) => hit === previous.results[i])) {
        shown.set(key, previous);
        sections.push(previous.node);
        continue;
      }
      const sec = el("section", "sr-section sr-group");
      const h = el("h2");
      if (g.own) { const glyph = el("span", "sr-glyph", { mail: "@", refs: "↔", notify: "!" }[g.app] || "·"); glyph.setAttribute("aria-hidden", "true"); h.appendChild(glyph); }
      else h.appendChild(icon(g.app));
      h.appendChild(el("span", "", g.own ? L(OWN[g.app] || S.label) : g.name));
      h.appendChild(el("small", "", String(results.length)));
      sec.appendChild(h);
      const box = el("div", "sr-list"); box.setAttribute("role", "list"); box.addEventListener("keydown", onListKey);
      results.forEach((x, i) => { const row = hitRow(x, g); if (i >= GROUP_SHOWN) row.hidden = true; box.appendChild(row); });
      sec.appendChild(box);
      if (results.length > GROUP_SHOWN) {
        const more = button("ghost small", `${t("show_more")} (${results.length - GROUP_SHOWN})`, () => { for (const row of box.children) row.hidden = false; more.remove(); });
        sec.appendChild(more);
      }
      shown.set(key, { results, node: sec });
      sections.push(sec);
    }
    sourceSections = shown;
    const title = othersBox.querySelector(".sr-others-title") || el("h2", "sr-others-title", t("others"));
    const nodes = sections.length ? [title, ...sections] : [];
    if (pendingSources.size) nodes.push(el("p", "sr-status", t("searching_sources")));
    if (failures.length || noSearch.length) {
      const open = othersBox.querySelector(".sr-sources")?.open;
      const det = el("details", "sr-sources");
      det.open = !!open;
      det.appendChild(el("summary", "", t("sources_failed")));
      for (const source of failures) {
        const line = el("p", "", `${appName(source.app, source.name)} ${t("no_answer")} `);
        const retry = button("ghost small", t("retry"), () => {
          retry.disabled = true;
          loadSource(s, source, seq, controller.signal);
        });
        retry.disabled = pendingSources.has(source.app);
        line.appendChild(retry);
        det.appendChild(line);
      }
      if (noSearch.length) det.appendChild(el("p", "", `${t("no_search")} · ${noSearch.join(", ")}`));
      nodes.push(det);
    }
    const others = groups.reduce((n, group) => n + group.results.length, 0);
    if (!memHits.length && !others && !pendingSources.size && memoryState !== "building") nodes.push(emptyState(s));
    // Keep an already rendered group in place while other sources finish.
    const wanted = new Set(nodes);
    for (const node of [...othersBox.children]) if (!wanted.has(node)) node.remove();
    let cursor = othersBox.firstChild;
    for (const node of nodes) {
      if (node !== cursor) othersBox.insertBefore(node, cursor);
      else cursor = cursor.nextSibling;
    }
    const summary = s.match === "any" && total ? `${total} ${t("candidates")}` : `${count(total)} ${t("in_memory")}`;
    statusLine.replaceChildren();
    if (memoryState === "up") statusLine.appendChild(el("span", "sr-count", summary));
    if (others) statusLine.appendChild(el("span", "", `${others} ${t("in_apps")}`));
    live.textContent = memoryState === "up" ? summary : (others ? count(others) : "");
  }

  function emptyState(s) {
    const box = el("div", "sr-empty");
    box.appendChild(el("p", "", t("nothing")));
    if (s.match !== DEFAULTS.match) box.appendChild(button("ghost small", t("try_any"), () => { st.match = DEFAULTS.match; syncControls(); run({ push: true }); }));
    if (st.apps.length || st.kinds.length) box.appendChild(button("ghost small", t("clear"), () => { st.apps = []; st.kinds = []; run({ push: true }); }));
    const explore = el("a", "hub-text-link", t("explore")); explore.href = "#hub/apps";
    box.appendChild(explore);
    return box;
  }

  function hitRow(h, g) {
    const row = el("article", "sr-hit"); row.tabIndex = -1; row.setAttribute("role", "listitem");
    if (h.ref) {
      row.dataset.ref = h.ref;
      row.dataset.locator = h.locator || "";
      selectRow(row);
    }
    const memory = !!g?.knowledge;
    const origin = memory ? h.app : g.app;
    const head = el("div", "sr-head");
    if (memory || !g.own) head.appendChild(icon((h.open && h.open.app) || origin));
    const title = el("h3", "sr-title"); title.appendChild(mark(h.title, h));
    head.appendChild(title);
    row.appendChild(head);
    const meta = el("div", "sr-meta");
    if (memory) meta.appendChild(el("span", "sr-app", originLabel(h)));
    if (h.scope?.sphere) meta.appendChild(el("span", "sr-scope-label", scopeName(h.scope)));
    if (h.kind) meta.appendChild(el("span", "sr-kind", kindLabel(h.kind)));
    if (h.date) meta.appendChild(dateTag(h.date));
    if (h.locator) { const loc = el("span", "sr-loc", "§ " + readableLocator(h.locator)); loc.title = h.locator; meta.appendChild(loc); }
    if (h.open) {
      const b = window.HubOpenUri?.badge(h.open) || { kind: h.open.exact ? "exact" : "home", text: h.open.exact ? "exact" : "home" };
      meta.appendChild(el("span", "sr-badge is-" + b.kind, b.text));
      if (h.open.action === "start") meta.appendChild(el("span", "sr-state", t("stopped")));
    }
    if (meta.children.length) row.appendChild(meta);
    if (h.snippet) { const sn = el("div", "sr-snip"); sn.appendChild(mark(h.snippet, h)); row.appendChild(sn); }
    if (Array.isArray(h.also_in) && h.also_in.length) row.appendChild(el("div", "sr-also", `${t("also_in")}: ${h.also_in.map((d) => d.title || d.uri).join(" · ")}`));
    if (!h.ref && h.url) row.appendChild(el("div", "sr-url", h.url));
    const actions = el("div", "sr-actions");
    const open = button("primary small sr-open", t("open"), () => openHit(h, g, row));
    const canOpen = !(h.open && (h.open.ok === false || h.open.action === "unavailable")) && (h.ref || h.url || !g.own || memory);
    open.disabled = !canOpen;
    actions.appendChild(open);
    // No exact place in its app and the memory runs: its own page of the item, next to the app's window.
    if (h.ref && window.HubOpenUri?.memoryPage(h.open)) {
      actions.appendChild(button("ghost small sr-memory-page", window.HubOpenUri.memoryLabel(), () => {
        rememberHit(h);
        if (plainBrowser()) window.open(h.open.memory_page.url, "_blank", "noopener");
        else window.HubOpenUri.openMemory({ uri: h.ref, locator: h.locator || "", title: h.title, open: h.open });
      }));
    }
    if (h.snippet || h.locator || h.dates) {
      row.classList.add("has-preview");
      row._preview = () => window.HubOpenUri?.showPreview({...h, uri: h.ref},
        {origin: memory ? originLabel(h) : g.name || origin, locator: readableLocator(h.locator),
          terms: [...words, ...st.q.split(/\s+/)], open: canOpen ? () => open.click() : null,
          openMemory: h.ref && window.HubOpenUri?.memoryPage(h.open) ? () => row.querySelector(".sr-memory-page")?.click() : null});
      const preview = button("ghost small sr-preview", t("preview"), row._preview);
      preview.setAttribute("aria-haspopup", "dialog");
      row.setAttribute("aria-keyshortcuts", "Space");
      actions.appendChild(preview);
    }
    if (h.ref) actions.appendChild(button("ghost small sr-copy", t("copy"), async () => { toast((await copyText(h.ref)) ? t("copied") : h.ref, "ok"); }));
    if (h.ref?.startsWith("hoard://")) {
      const links = el("section", "sr-links");
      links.hidden = true;
      const toggle = button("ghost small sr-related", t("related"), () => toggleLinks(h, toggle, links));
      toggle.setAttribute("aria-expanded", "false");
      const target = button("ghost small sr-link-target", t("link_target"),
        () => createResultLink(h, target, toggle, links));
      target.dataset.ref = h.ref;
      updateLinkTarget(target);
      actions.append(toggle, target);
      row.append(actions, links, handoffDestinations(h, row));
    } else {
      actions.appendChild(button("ghost small sr-related", t("related"), () => related(h)));
      row.appendChild(actions);
    }
    row._open = () => { if (!open.disabled) openHit(h, g, row); };
    row.addEventListener("focus", () => { for (const r of root.querySelectorAll(".sr-hit.is-active")) if (r !== row) r.classList.remove("is-active"); });
    return row;
  }

  function selectRow(row) {
    const picked = st.selected && row.dataset.ref === st.selected.uri && row.dataset.locator === st.selected.locator;
    row.classList.toggle("is-selected", !!picked);
    if (picked) row.setAttribute("aria-label", t("selected"));
    else row.removeAttribute("aria-label");
  }

  function rememberHit(hit) {
    st.selected = {uri: hit.ref, locator: hit.locator || ""};
    writeHash(false);
    for (const row of root.querySelectorAll(".sr-hit[data-ref]")) selectRow(row);
  }

  function handoffDestinations(hit, row) {
    const details = el("details", "sr-handoffs");
    const output = el("div", "sr-handoff-results");
    const notice = el("p", "muted");
    notice.setAttribute("role", "status");
    notice.hidden = true;
    const composer = el("div", "sr-handoff-composer");
    details.append(el("summary", "", t("handoffs")), notice, output, composer);
    let loading = false;
    let loaded = false;
    details.addEventListener("toggle", async () => {
      if (!details.open || loading || loaded) return;
      loading = true;
      notice.hidden = false;
      notice.textContent = t("handoff_loading");
      try {
        const reply = await api("/api/family/handoffs?" + new URLSearchParams({uri: hit.ref}));
        if (!reply?.ok) throw new Error();
        const {actions, unavailable} = reply;
        if (!actions.length && !unavailable.length) { notice.textContent = t("handoff_empty"); return; }
        const list = el("ul", "sr-handoff-list");
        for (const action of [...actions, ...unavailable]) {
          const label = action.label?.[ctx.lang()] || action.title || action.tool;
          const item = el("li", "", `${action.app_name} · ${label}${action.reason ? " · " + t("handoff_unavailable") : ""}`);
          if (action.composer) item.appendChild(button("ghost small", t("handoff_prepare"),
            () => prepareHandoff(composer, action, hit, row, label)));
          list.appendChild(item);
        }
        output.replaceChildren(list);
        notice.hidden = true;
        loaded = true;
      } catch (_) {
        notice.textContent = t("handoff_failed");
      } finally {
        loading = false;
      }
    });
    return details;
  }

  function handoffField(form, field) {
    const label = el("label", "", field.title || field.name.replaceAll("_", " "));
    const choices = field.enum || [];
    const control = el(choices.length ? "select" : "input");
    if (choices.length) {
      control.append(el("option", "", ""));
      control.options[0].value = "";
      choices.forEach((value, i) => { const option = el("option", "", String(value)); option.value = i; control.append(option); });
      if (choices.includes(field.default)) control.value = choices.indexOf(field.default);
    } else {
      control.type = {boolean: "checkbox", integer: "number", number: "number"}[field.type] ||
        (field.format === "date" ? "date" : "text");
      if (field.type === "number") control.step = "any";
      if (control.type === "checkbox") control.checked = field.default === true;
      else if (field.default != null) control.value = field.default;
    }
    control.required = field.required && control.type !== "checkbox";
    label.append(control);
    form.append(label);
    return () => {
      if (choices.length) return control.value === "" ? undefined : choices[Number(control.value)];
      if (control.type === "checkbox") return control.checked;
      if (control.value === "") return undefined;
      return control.type === "number" ? control.valueAsNumber : control.value;
    };
  }

  function bindHandoff(value, bindings) {
    if (Array.isArray(value)) return value.map(item => bindHandoff(item, bindings));
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, bindHandoff(item, bindings)]));
    }
    return typeof value === "string" && Object.hasOwn(bindings, value) ? bindings[value] : value;
  }

  async function prepareHandoff(container, action, hit, row, label) {
    const form = el("form", "sr-handoff-form");
    const projectLabel = el("label", "", t("handoff_project"));
    const projectField = el("select");
    projectField.required = true;
    const projectHint = el("option", "", t("handoff_project_loading"));
    projectHint.value = "";
    projectField.append(projectHint);
    projectLabel.append(projectField);
    const status = el("div", "sr-handoff-result");
    status.setAttribute("role", "status");
    form.append(el("strong", "", `${action.app_name} · ${label}`), projectLabel);
    const fields = action.composer.fields.map(field => [field.name, handoffField(form, field)]);
    const submit = button("primary small", t("handoff_send"));
    submit.type = "submit";
    submit.disabled = true;
    form.append(submit, status);
    container.replaceChildren(form);
    let request = null;
    form.addEventListener("input", () => { if (!submit.disabled) request = null; });

    const projects = await api("/api/family/handoffs?projects=1").catch(() => null);
    if (!projects?.ok) {
      projectHint.textContent = t("handoff_project_failed");
      status.append(button("ghost small", t("retry"), () => prepareHandoff(container, action, hit, row, label)));
      return;
    }
    projectHint.textContent = t(projects.projects.length ? "handoff_project_choose" : "handoff_project_empty");
    const preferred = hit.scope || scopeOf(st.scope);
    for (const project of projects.projects) {
      const option = el("option", "", project.name); option.value = project.id; projectField.append(option);
    }
    projectField.value = (projects.projects.find(project => project.id === preferred?.project) ||
      (projects.projects.length === 1 ? projects.projects[0] : null))?.id || "";
    submit.disabled = !projects.projects.length;
    if (projects.projects.length && form.isConnected) projectField.focus();

    form.addEventListener("submit", async event => {
      event.preventDefault();
      const project = projects.projects.find(item => item.id === projectField.value);
      if (!project || submit.disabled) return;
      const origin = {uri: hit.ref, ...(hit.locator ? {locator: hit.locator} : {}),
        ...(hit.revision ? {revision: hit.revision} : {})};
      const scope = {sphere: project.sphere || preferred?.sphere || "personal", project: project.id};
      if (preferred?.project === project.id && preferred.world) scope.world = preferred.world;
      const payload = bindHandoff(action.composer.defaults,
        {$origin: origin, $project: project.ref, $title: hit.title, $excerpt: hit.snippet || ""});
      for (const [name, read] of fields) {
        const value = read();
        if (value !== undefined) payload[name] = value;
      }
      const hash = new URLSearchParams(toHash({...st, selected: null}).split("?")[1]);
      hash.delete("q");
      request ||= {flow_id: crypto.randomUUID(), scope, project: project.ref,
        context: {title: hit.title, query: st.q.trim(), filters: Object.fromEntries(hash), selected: origin},
        steps: [{id: action.tool, app: action.app, tool: action.tool, arguments: {origin, payload}}]};
      submit.disabled = true;
      status.textContent = t("handoff_sending");
      try {
        const reply = await api("/api/family/flows", request);
        if (!reply?.ok) throw new Error();
        window.HubTodayHome?.deliveriesChanged?.();
        const step = reply.steps[0];
        const view = el("a", "hub-text-link", t("handoff_flow"));
        view.href = "#hub/flows?" + new URLSearchParams({flow_id: reply.flow_id});
        status.replaceChildren(el("span", "", t(step.status === "done" ? "handoff_done" : "handoff_started")), view);
        if (step.result?.uri) {
          const ref = step.result;
          status.append(button("ghost small", t("handoff_open_result"),
            () => openHit({ref: ref.uri, locator: ref.locator}, null, row)));
        }
      } catch (_) {
        status.textContent = t("handoff_start_failed");
        submit.disabled = false;
      }
    });
  }

  function related(h) {
    st = { ...st, q: h.title || "", apps: [], kinds: [] };
    syncControls();
    run({ push: true, force: true });
    input.focus();
  }

  function updateLinkTarget(control) {
    control.hidden = !linkSource || control.dataset.ref === linkSource.ref;
  }

  function renderLinkSelection() {
    linkBanner.hidden = !linkSource;
    linkBanner.replaceChildren();
    if (linkSource) {
      const label = el("span", "", `${t("link_source")} · ${linkSource.title}`);
      label.setAttribute("role", "status");
      linkBanner.append(label, button("ghost small", t("cancel"), () => {
        linkSource = null;
        renderLinkSelection();
        input.focus();
      }));
    }
    for (const control of root.querySelectorAll(".sr-link-target")) updateLinkTarget(control);
  }

  async function createResultLink(hit, control, toggle, panel) {
    const source = linkSource;
    if (!source || control.disabled) return;
    control.disabled = true;
    try {
      const result = await api("/api/refs", {from: source.ref, to: hit.ref, from_label: source.title, to_label: hit.title});
      if (!result?.ok) throw new Error();
      if (linkSource === source) linkSource = null;
      renderLinkSelection();
      toast(t("link_created"), "ok");
      if (toggle.isConnected) {
        await toggleLinks(hit, toggle, panel, true);
        toggle.focus({preventScroll: true});
      }
    } catch (_) {
      toast(t("link_failed"), "err");
    } finally {
      control.disabled = false;
    }
  }

  async function toggleLinks(hit, toggle, panel, show = false) {
    panel.hidden = !show && !panel.hidden;
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    if (panel.hidden || panel.dataset.loading) return;
    panel.dataset.loading = "true";
    const status = el("p", "", t("links_loading"));
    status.setAttribute("role", "status");
    const byTitle = button("ghost small sr-related-title", t("related_title"), () => related(hit));
    const choose = button("ghost small", t("link_choose"), () => {
      linkSource = {ref: hit.ref, title: hit.title};
      renderLinkSelection();
      input.focus({preventScroll: true});
    });
    panel.replaceChildren(status, byTitle, choose);
    try {
      const links = await api("/api/refs?" + new URLSearchParams({uri: hit.ref}));
      if (!links?.ok) throw new Error();
      const nodes = links.nodes.filter(node => node.uri !== links.uri);
      if (!nodes.length) { status.textContent = t("links_empty"); return; }
      const list = el("ul", "");
      const byURI = new Map(nodes.map(node => [node.uri, node]));
      for (const edge of links.edges) {
        const node = byURI.get(edge.from === links.uri ? edge.to : edge.from);
        if (!node) continue;
        const row = el("li", "");
        const link = button("ghost small", node.label || node.uri, async () => {
          try {
            const where = await window.HubOpenUri.resolve(node.uri, "");
            if (plainBrowser() && where.action === "open" && where.url) window.open(where.url, "_blank", "noopener");
            else await window.HubOpenUri.openHit({uri: node.uri, open: where});
          } catch (_) {
            toast(t("links_failed"), "err");
          }
        });
        const publish = button("ghost small", t("publish_link"), async () => {
          publish.disabled = true;
          try {
            const answer = await api("/api/refs/publish", {id: edge.id});
            if (!answer?.ok) throw new Error();
            publish.textContent = t("link_published");
            toast(t("link_published"), "ok");
          } catch (_) {
            toast(t("publish_failed"), "err");
            publish.disabled = false;
          }
        });
        row.append(link, publish);
        list.append(row);
      }
      status.replaceWith(list);
    } catch (_) {
      status.textContent = t("links_failed");
    } finally {
      delete panel.dataset.loading;
    }
  }

  function plainBrowser() {
    if (window.hoardHubSession || window.hoardWindow) return false;
    try { return !localStorage.getItem("hub.ui.session"); }
    catch (_) { return true; }
  }

  async function openHit(h, g, row, confirmed = false) {
    if (h.ref && window.HubOpenUri) {
      let where = h.open;
      try { if (!where?.action) where = await window.HubOpenUri.resolve(h.ref, h.locator || ""); }
      catch (error) { toast(String(error), "err"); return; }
      h.open = where;
      if (plainBrowser() && where.action === "open" && where.url) {
        rememberHit(h);
        window.open(where.url, "_blank", "noopener");
        return;
      }
      const ask = window.HubOpenUri.startQuestion(where);
      if (ask && !confirmed) { confirmStart(row, ask, () => openHit(h, g, row, true)); return; }
      if ((await window.HubOpenUri.openHit({ uri: h.ref, locator: h.locator || "", open: where }))?.ok) rememberHit(h);
      return;
    }
    if (h.url) { window.open(h.url, "_blank", "noopener"); return; }
    const appId = g?.knowledge ? h.app : g?.app;
    if (!appId || g?.own) return;
    const r = await api(`/api/apps/${encodeURIComponent(appId)}/open`, { mode: "window" });
    if (!r.ok) toast(r.error || "error", "err");
  }

  function confirmStart(row, ask, go) {
    row.querySelector(".sr-confirm")?.remove();
    const box = el("div", "sr-confirm"); box.setAttribute("role", "alertdialog"); box.setAttribute("aria-label", ask.text);
    box.appendChild(el("span", "", ask.text));
    const yes = button("primary small sr-confirm-yes", ask.confirm, () => { box.remove(); go(); });
    const no = button("ghost small", t("cancel"), () => { box.remove(); row.focus(); });
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); no.click(); } });
    box.appendChild(yes); box.appendChild(no);
    row.appendChild(box);
    yes.focus();
  }

  // ---- the facet -----------------------------------------------------------------------------------------------
  function fromLocation() {
    if (!root || !location.hash.startsWith("#hub/search")) return;
    const next = fromHash();
    if (keyOf(next) === lastKey) {
      st.selected = next.selected;
      for (const row of root.querySelectorAll(".sr-hit[data-ref]")) selectRow(row);
      return;
    }
    st = next;
    syncControls();
    run({ force: true, restore: true });
  }

  H.register("search", {
    placement: "tab",
    label: S.label,
    order: 20,
    mount(container) {
      injectCss();
      root = container;
      build();
    },
    load() {
      if (!root) return;
      if (builtLang !== ctx.lang()) { build(); lastKey = null; }
      loadScopes();
      fromLocation();
    },
  });
})();
