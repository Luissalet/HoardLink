/* Hoard Hub UI — global search ("Buscar" / "Search"): one box, every app's own search, results grouped by app.
   Ctrl+K focuses it from anywhere on the page. Spanish and English. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const ctx = H.ctx;
  const { el, api, toast, L } = ctx;

  const S = {
    label: { es: "Buscar", en: "Search" },
    ph: { es: "Busca en todas las apps y en el correo… (Ctrl+K)", en: "Search every app and the mail… (Ctrl+K)" },
    go: { es: "Buscar", en: "Search" },
    searching: { es: "buscando…", en: "searching…" },
    nothing: { es: "No encontramos contenido con esas palabras. Prueba con un término más corto o explora las aplicaciones por lo que hacen.", en: "No content matched those words. Try a shorter term or explore applications by purpose." },
    hits: { es: "resultados", en: "results" },
    in_ms: { es: "ms", en: "ms" },
    skipped: { es: "Sin búsqueda propia", en: "No search of their own" },
    err: { es: "no ha respondido", en: "did not answer" },
    open: { es: "Abrir", en: "Open" },
    own_mail: { es: "Correo y chats", en: "Mail and chats" },
    own_refs: { es: "Enlaces", en: "Links" },
    own_notify: { es: "Avisos", en: "Notifications" },
    hint: { es: "Busca una tarea, una aplicación, un proyecto o contenido guardado.", en: "Find a task, an application, a project or saved content." },
    passages: { es: "Pasajes", en: "Passages" },
    passages_tip: { es: "La memoria responde con el pasaje citado de cada documento", en: "The memory answers with the cited passage of each document" },
    also_in: { es: "También en", en: "Also in" },
  };
  const t = (k) => L(S[k]);
  const OWN = { mail: "own_mail", refs: "own_refs", notify: "own_notify" };
  const GLYPH = { mail: "@", refs: "↔", notify: "!" };
  let box, input, out, status, passages, tabKey = "search", request = 0;

  function injectCss() {
    if (document.getElementById("css-search")) return;
    const css = document.createElement("style");
    css.id = "css-search";
    css.textContent = `
      .sr-group { margin-top: 12px; }
      .sr-ghead { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; font-weight: 600; }
      .sr-ghead img, .sr-ghead .sr-glyph { width: 20px; height: 20px; border-radius: 5px; object-fit: cover; background: var(--hoard-sunken); flex: none; }
      .sr-ghead .sr-glyph { display: inline-flex; align-items: center; justify-content: center; font-size: var(--hub-fs-1, 12px); color: var(--accent-2); border: 1px solid var(--line); }
      .sr-ghead small { color: var(--muted); font-weight: 400; font-family: var(--mono); }
      .sr-hit { display: grid; gap: 1px; padding: 6px 10px; margin-bottom: 4px; border: 1px solid var(--line); border-radius: 9px; background: var(--card-2); cursor: pointer; }
      .sr-hit:hover { border-color: var(--hoard-border-hover); }
      .sr-hit .sr-title { font-weight: 600; }
      .sr-hit .sr-snip { color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .sr-hit .sr-url { color: var(--blue); font-size: var(--hub-fs-1, 12px); font-family: var(--mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .sr-hit .sr-loc, .sr-hit .sr-also { color: var(--muted); font-size: var(--hub-fs-1, 12px); font-family: var(--mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .sr-passages { display: inline-flex; align-items: center; gap: 4px; color: var(--muted); font-size: var(--hub-fs-1, 12px); cursor: pointer; }
      .sr-err { color: var(--red); font-size: var(--hub-fs-1, 12px); }
      .sr-skipped { margin-top: 12px; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
    `;
    document.head.appendChild(css);
  }

  async function openHit(group, hit) {
    if (hit.url) { window.open(hit.url, "_blank", "noopener"); return; }
    if (group.own) return;
    const r = await api(`/api/apps/${encodeURIComponent(group.app)}/open`, { mode: "window" });
    if (!r.ok) toast(r.error || "error", "err");
  }

  async function run() {
    const revision = ++request;
    const q = input.value.trim();
    out.innerHTML = "";
    if (!q) { status.textContent = ""; return; }
    const destinations = window.hubSearchDestinations?.(q) || [];
    if (destinations.length) {
      const local = el('section','sr-destinations'); local.appendChild(el('h2','',L({es:'Aplicaciones y herramientas',en:'Applications and tools'})));
      for (const item of destinations) {
        const a = el('a','sr-destination',item.title); a.href = item.href;
        if(item.description) a.appendChild(el('small','',item.description));
        if (item.app_id) a.onclick = () => window.hubFocusApplication?.(item.app_id);
        local.appendChild(a);
      }
      out.appendChild(local);
    }
    status.textContent = t("searching");
    let r;
    try { r = await api(`/api/search?q=${encodeURIComponent(q)}&limit=8${passages?.checked ? "&passages=1" : ""}`); }
    catch (_) { r = {ok:false,error:L({es:'No se ha podido completar la búsqueda. Vuelve a intentarlo.',en:'Search could not be completed. Please try again.'})}; }
    if (revision !== request) return;
    if (!r.ok) { status.textContent = L({es:'No se ha podido consultar el contenido. Los accesos a aplicaciones y proyectos siguen disponibles.',en:'Content could not be searched. Application and project shortcuts are still available.'}); const retry=el('button','ghost',L({es:'Reintentar',en:'Retry'}));retry.onclick=run;out.appendChild(retry);return; }
    status.textContent = `${destinations.length + r.hits} ${t("hits")}`;
    const withHits = r.groups.filter((g) => g.results.length);
    const failed = r.groups.filter((g) => !g.results.length && g.error);
    if (!withHits.length && !destinations.length) {out.appendChild(el("div", "hint", t("nothing")));const explore=el('a','hub-text-link',L({es:'Explorar aplicaciones',en:'Explore applications'}));explore.href='#hub/apps';out.appendChild(explore);}
    for (const g of withHits) {
      const box2 = el("div", "sr-group");
      const head = el("div", "sr-ghead");
      if (g.own) head.appendChild(el("span", "sr-glyph", GLYPH[g.app] || "·"));
      else { const img = el("img"); img.src = (window.hubAppIcon ? window.hubAppIcon(g.app) : `/api/apps/${encodeURIComponent(g.app)}/icon`); img.alt = ""; img.onerror = () => img.remove(); head.appendChild(img); }
      head.appendChild(el("span", "", g.own ? t(OWN[g.app] || "label") : g.name));
      box2.appendChild(head);
      for (const h of g.results) {
        const row = el("button", "sr-hit"); row.type = "button";
        row.appendChild(el("div", "sr-title", h.title));
        if (h.snippet) row.appendChild(el("div", "sr-snip", h.snippet));
        if (h.locator) row.appendChild(el("div", "sr-loc", `§ ${h.locator}`));
        if (Array.isArray(h.also_in) && h.also_in.length) {
          row.appendChild(el("div", "sr-also", `${t("also_in")}: ${h.also_in.map((d) => d.title || d.uri).join(" · ")}`));
        }
        if (h.url) row.appendChild(el("div", "sr-url", h.url));
        row.onclick = () => openHit(g, h);
        box2.appendChild(row);
      }
      out.appendChild(box2);
    }
    const nos = (r.skipped || []).filter((s) => s.reason === "no search tool");
    for (const s of (r.skipped || []).filter((x) => x.hint)) out.appendChild(el("div", "sr-skipped", `${s.app}: ${s.hint}`));
    if(failed.length || nos.length) {
      const details=el('details','sr-source-status');details.appendChild(el('summary','',L({es:'Algunas fuentes no se han podido consultar · ver detalle',en:'Some sources could not be searched · view details'})));
      for(const g of failed)details.appendChild(el('p','',`${g.name || g.app}: `+(g.error==='module_disabled'?L({es:'búsqueda desactivada en esta fuente',en:'search is disabled for this source'}):t('err'))));
      if(nos.length)details.appendChild(el('p','',`${t('skipped')}: ${nos.map(s=>s.app).join(', ')}`));
      const technical=el('details','');technical.appendChild(el('summary','',L({es:'Información técnica',en:'Technical information'})),el('pre','',JSON.stringify(failed.map(g=>({source:g.app,tool:g.tool,error:g.error})),null,2)));details.appendChild(technical);out.appendChild(details);
    }
  }

  function focusSearch() {
    const toggle = document.getElementById("family-toggle");
    const body = document.getElementById("family-body");
    if (body && body.hidden && toggle) toggle.click();
    const btn = document.querySelector(`#family-tabs .tab[data-tab="${tabKey}"]`);
    if (btn) btn.click();
    if (input) { input.focus(); input.select(); }
  }

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); focusSearch(); }
  });

  H.register("search", {
    placement: "tab",
    label: S.label,
    order: 20,
    mount(container) {
      injectCss();
      box = container;
      const tools = el("div", "tab-tools");
      input = el("input", "sr-q"); input.type = "search"; input.placeholder = t("ph"); input.setAttribute("aria-label", t("ph"));
      input.onkeydown = (e) => { if (e.key === "Enter") run(); };
      const btn = el("button", "primary small", t("go")); btn.onclick = run;
      const toggle = el("label", "sr-passages"); toggle.title = t("passages_tip");
      passages = el("input"); passages.type = "checkbox";
      passages.onchange = () => { if (input.value.trim()) run(); };
      toggle.appendChild(passages); toggle.appendChild(el("span", "", t("passages")));
      status = el("span", "hint");
      const hint = el("span", "hint", t("hint"));
      for (const x of [input, btn, toggle, status, hint]) tools.appendChild(x);
      box.appendChild(tools);
      out = el("div", "sr-out"); box.appendChild(out);
    },
    load() { if (input) input.placeholder = t("ph"); },
  });
})();
