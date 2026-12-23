// Hoard Hub — facet loader (0.7).
// Asks /api/facets which UI scripts to load at startup or on the first visit to a tab.
//   HubFacets.register(id, {placement: "tab"|"top"|"header", label: {es, en}, mount(container, ctx), load(ctx), order})
// A "tab" facet gets a button in the family panel and a body next to Events/Rules/…; a "top" facet a section
// above the family panel (Today); a "header" facet a slot in the top bar (the sphere selector).
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; };
  const lang = () => { try { return localStorage.getItem("hub.lang") || ((navigator.language || "en").toLowerCase().startsWith("es") ? "es" : "en"); } catch (e) { return "en"; } };
  const L = (o) => (o && typeof o === "object") ? (o[lang()] ?? o.en ?? o.es ?? "") : String(o ?? "");
  async function api(path, body, method) {
    const opts = body === undefined && !method ? {} : { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) };
    const res = await fetch(path, opts);
    let data = null;
    try { data = await res.json(); } catch (e) { data = { ok: false, error: `HTTP ${res.status}` }; }
    if (data && data.ok === undefined) data.ok = res.ok;
    return data;
  }
  function toast(msg, kind = "info", detail = "") {
    const box = $("#toasts"); if (!box) return;
    const e = el("div", `toast ${kind}`, msg);
    if (detail) e.appendChild(el("small", "", detail));
    box.appendChild(e); setTimeout(() => e.remove(), kind === "err" ? 9000 : 4500);
  }
  function fmtWhen(v) {
    if (!v) return "";
    const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
    if (isNaN(d)) return String(v);
    return d.toLocaleString(lang() === "es" ? "es-ES" : undefined, { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  const registry = [];
  const pendingDefinitions = new Map(), scriptLoads = new Map();
  let focused = null;
  const remember = event => {const facet=registry.find(f=>f._root?.contains(event.target) || f._btn?.contains(event.target));if(facet)focused=facet;};
  document.addEventListener('pointerdown',remember,true);
  document.addEventListener('focusin',remember,true);
  function changedFields(before, after) {
    return Object.fromEntries(Object.entries(after).filter(([key,value]) => JSON.stringify(value) !== JSON.stringify(before?.[key]))
      .map(([key,value]) => [key,value && typeof value === 'object' && !Array.isArray(value) && before?.[key] && typeof before[key] === 'object'
        ? changedFields(before[key],value) : value]));
  }
  const ctx = { $, el, api, toast, lang, L, fmtWhen, changedFields, bus: new EventTarget() };
  window.HubFacets = {
    ctx,
    register(id, spec) {
      const tab = pendingDefinitions.get(id);
      if (tab) {
        Object.assign(tab, spec);
        pendingDefinitions.delete(id);
      } else registry.push({id, ...spec});
    },
    async copilotContext() {
      const active = !$('#family-panel')?.hidden && registry.find(f => f._btn?.classList.contains('on'));
      const candidates = registry.filter(f => f === active && !$('#family-body')?.hidden || ['top','header'].includes(f.placement) && !f._root?.hidden);
      const parts = await Promise.all(candidates.map(f => f.copilot?.context ? f.copilot.context(ctx) : f === active ? {active_objects:[],view:{section:f.id}} : null));
      const selected = parts.find(part => part?.view?.editor_mode === 'modal') || parts[candidates.indexOf(focused)] || parts[candidates.indexOf(active)] ||
        parts.find(part => part?.pending_forms?.length) ||
        (active && !$('#family-body')?.hidden ? {active_objects:[],view:{section:active.id}} : null);
      return selected ? {...selected,pending_forms:parts.flatMap(part => part?.pending_forms || [])} : null;
    },
    async refreshCopilot() {
      const active = !$('#family-panel')?.hidden && registry.find(f => f._btn?.classList.contains('on'));
      await Promise.allSettled(registry.filter(f => f === active && !$('#family-body')?.hidden || ['top','header'].includes(f.placement) && !f._root?.hidden && f.copilot)
        .map(f => f.copilot?.refresh ? f.copilot.refresh(ctx) : f.load?.(ctx)));
    },
  };

  function loadScript(name) {
    if (!scriptLoads.has(name)) {
      const promise = new Promise((resolve, reject) => {
        const tag = document.createElement("script");
        tag.src = `/ui/${name}`;
        tag.async = false;
        tag.onload = resolve;
        tag.onerror = () => {
          scriptLoads.delete(name);
          tag.remove();
          reject(new Error(`Could not load ${name}`));
        };
        document.body.appendChild(tag);
      });
      scriptLoads.set(name, promise);
    }
    return scriptLoads.get(name);
  }

  async function loadDeferredTab(f) {
    if (f._loading || !f._scripts) return;
    f._loading = true;
    const box = f._root;
    const status = el("p", "muted", L({es: "Cargando pestaña…", en: "Loading tab…"}));
    status.setAttribute("role", "status");
    box.replaceChildren(status);
    box.setAttribute("aria-busy", "true");
    try {
      await Promise.all(f._scripts.map(loadScript));
      if (pendingDefinitions.has(f.id)) throw new Error("Missing tab registration");
      box.replaceChildren();
      f.mount?.(box, ctx);
      delete f._scripts;
    } catch (_) {
      if (pendingDefinitions.has(f.id)) f._scripts.forEach(name => scriptLoads.delete(name));
      status.textContent = L({es: "No se pudo cargar la pestaña.", en: "Could not load the tab."});
      const retry = el("button", "ghost small", L({es: "Reintentar", en: "Retry"}));
      retry.type = "button";
      retry.onclick = () => loadDeferredTab(f);
      box.replaceChildren(status, retry);
      return;
    } finally {
      box.removeAttribute("aria-busy");
      f._loading = false;
    }
    if (!box.hidden && !$("#family-panel")?.hidden) f.load?.(ctx);
  }

  function mountTab(f) {
    const tabs = $("#family-tabs"); const body = $("#family-body");
    if (!tabs || !body) return;
    const btn = el("button", "tab"); btn.dataset.tab = f.id;
    const b = el("b", "", L(f.label)); btn.appendChild(b);
    const badge = el("span", "badge"); badge.id = `${f.id}-badge`; btn.appendChild(badge);
    tabs.appendChild(btn);
    const box = el("div", "tab-body facet-body"); box.id = `tab-${f.id}`; box.hidden = true;
    f._root = box;
    body.appendChild(box);
    if (!f._scripts) f.mount?.(box, ctx);
    f._select = ({ openPanel = true } = {}) => {
      if (window.hubShowTab) window.hubShowTab(f.id, { openPanel });
      document.querySelectorAll("#family-tabs .tab").forEach((x) => x.classList.toggle("on", x.dataset.tab === f.id));
      document.querySelectorAll("#family-body .tab-body").forEach((x) => { x.hidden = x.id !== `tab-${f.id}`; });
      try { localStorage.setItem("hub.ftab", f.id); } catch (e) { /* ignore */ }
      if (!f._scripts) f.load?.(ctx);
      else if (openPanel) loadDeferredTab(f);
    };
    btn.onclick = () => f._select();
    f._btn = btn; f._label = b;
  }
  function mountTop(f) {
    const anchor = $("#family-panel") || $("main");
    const sec = el("section", "facet-top"); sec.id = `facet-${f.id}`;
    f._root = sec;
    anchor.parentNode.insertBefore(sec, anchor);
    f.mount && f.mount(sec, ctx);
    f.load && f.load(ctx);
  }
  function mountHeader(f) {
    const bar = $(".top-actions") || $("header");
    const slot = el("span", "facet-slot"); slot.id = `facet-${f.id}`;
    f._root = slot;
    bar.insertBefore(slot, bar.firstChild);
    f.mount && f.mount(slot, ctx);
    f.load && f.load(ctx);
  }
  function relabel() { for (const f of registry) if (f._label) f._label.textContent = L(f.label); }

  async function boot() {
    let info;
    try { info = await api("/api/facets"); } catch (e) { window.dispatchEvent(new Event('hub:facets-ready')); return; }
    if (!info || !info.ok) { window.dispatchEvent(new Event('hub:facets-ready')); return; }
    const scripts = new Set();
    for (const f of info.facets || []) {
      if (f.deferred_tab) {
        const tab = {...f.deferred_tab, placement: "tab", _scripts: f.ui_scripts};
        pendingDefinitions.set(tab.id, tab);
        registry.push(tab);
      } else for (const name of f.ui_scripts || []) scripts.add(name);
    }
    // Load startup scripts concurrently, with their original execution order.
    await Promise.allSettled([...scripts].map(loadScript));
    registry.sort((a, b) => (a.order || 50) - (b.order || 50));
    for (const f of registry) {
      try {
        if (f.placement === "top") mountTop(f);
        else if (f.placement === "header") mountHeader(f);
        else mountTab(f);
      } catch (e) { console.error("facet", f.id, e); }
    }
    let saved = "";
    try { saved = localStorage.getItem("hub.ftab") || ""; } catch (e) { /* ignore */ }
    const mine = registry.find((f) => f.id === saved && f._btn);
    if (mine) mine._select({ openPanel: false });
    else if (saved && !document.getElementById(`tab-${saved}`) && window.hubShowTab) window.hubShowTab('events', { openPanel: false });
    const langBtn = $("#btn-lang");
    if (langBtn) langBtn.addEventListener("click", () => setTimeout(() => { relabel(); ctx.bus.dispatchEvent(new Event("lang")); for (const f of registry) if (f.placement !== "tab" || (f._btn && f._btn.classList.contains("on"))) f.load && f.load(ctx); }, 0));
    window.dispatchEvent(new Event('hub:facets-ready'));
    // facets poll on their own clock (ctx.every); one shared timer keeps it cheap
    setInterval(() => { for (const f of registry) if (f.tick && (f.placement !== "tab" || (!$('#family-panel').hidden && !$('#family-body').hidden && f._btn?.classList.contains("on")))) { try { f.tick(ctx); } catch (e) { /* ignore */ } } }, 5000);
  }
  // A page of its own that only borrows these helpers (capture.html) has no tabs to fill.
  if (document.currentScript?.dataset.alone !== undefined) return;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
