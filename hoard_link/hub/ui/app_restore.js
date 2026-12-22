/* Restore at startup (app_restore facet) and the Hub's own start and stop. The Applications page has them behind «…»
   (apps_more.js, over window.hubRestore); the line shows by itself only while it restores or when some app did not start. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const { el, api, L, fmtWhen, toast } = H.ctx;
  const t = (es, en) => L({ es, en });
  const style = document.createElement("style");
  style.textContent = `
.hub-restore-line { display:flex; flex-wrap:wrap; align-items:center; gap:6px 14px; margin:0 0 14px; padding:8px 12px;
  border:1px solid var(--line, rgba(127,127,127,.25)); border-radius:10px; font-size:var(--hub-fs-1, 12px); color:var(--muted); }
.hub-restore-line[hidden] { display:none; }
.hub-restore-line .hub-restore-summary { flex:1; min-width:200px; }
.hub-restore-line .hub-restore-failed { color:var(--danger, #d9534f); }
.hub-restore-line button { min-height:28px; padding:2px 10px; font-size:var(--hub-fs-1, 12px); }
.hub-restore-line details { flex-basis:100%; }
.hub-restore-line details > summary { cursor:pointer; width:max-content; max-width:100%; }
.hub-restore-line ul { margin:6px 0 0; padding-left:18px; }
.hub-restore-line li { margin:2px 0; overflow-wrap:anywhere; }`;
  document.head.appendChild(style);

  const ACTIONS = { started: ["arrancada", "started"], adopted: ["ya estaba en marcha", "already running"],
    failed: ["no arrancó", "failed"], skipped: ["omitida", "skipped"] };
  let root, summary, retry, details, list, timer, last = null, asked = false, away = false, server = false;

  function counts(report) {
    const c = report?.counts || {};
    const parts = [];
    const one = n => n === 1;
    if (c.started) parts.push(`${c.started} ${t(one(c.started) ? "arrancada" : "arrancadas", "started")}`);
    if (c.adopted) parts.push(`${c.adopted} ${t("ya en marcha", "already running")}`);
    if (c.skipped) parts.push(`${c.skipped} ${t(one(c.skipped) ? "omitida" : "omitidas", "skipped")}`);
    return parts;
  }

  function render(r) {
    last = r;
    if (away) return;
    const report = r?.last;
    summary.replaceChildren();
    list.replaceChildren();
    const failed = (report?.items || []).filter(i => i.action === "failed");
    retry.hidden = !failed.length || !!r?.running;
    details.hidden = !(report?.items || []).length;
    root.hidden = !asked && !r?.running && !failed.length;
    if (r?.running) {
      summary.textContent = t("Restaurando las aplicaciones…", "Restoring the applications…");
    } else if (!report) {
      summary.textContent = t("Aún no hay ningún restaurado.", "No restore has run yet.");
    } else if (report.enabled === false) {
      summary.textContent = t("Último inicio: restaurado desactivado.", "Last start: restore turned off.");
    } else {
      const when = fmtWhen(report.finished_at || report.started_at);
      summary.append(`${t("Último restaurado", "Last restore")} · ${when} · ${report.duration_s ?? "?"} s: ` +
        (counts(report).join(", ") || t("nada que hacer", "nothing to do")));
      if (failed.length) summary.append(" · ", el("span", "hub-restore-failed", `${failed.length} ${t(failed.length === 1 ? "falló" : "fallaron", "failed")}`));
    }
    for (const item of report?.items || []) {
      const reason = item.reason_text ? L(item.reason_text) : "";
      const text = `${item.name || item.app}: ${t(...(ACTIONS[item.action] || [item.action, item.action]))}` +
        (reason ? ` — ${reason}` : "") + (item.detail ? ` (${item.detail})` : "") +
        (item.seconds !== undefined ? ` · ${item.seconds} s` : "");
      list.append(el("li", item.action === "failed" ? "hub-restore-failed" : "", text));
    }
  }

  async function load() {
    if (!root) return;
    let r;
    try { r = await api("/api/app-restore"); } catch { r = null; }
    if (!r || r.ok === false) { summary.textContent = t("No se pudo consultar el restaurado.", "Could not read the restore state."); return; }
    render(r);
    schedule(r.running ? 3000 : 20000);
  }

  function schedule(ms) {
    clearTimeout(timer);
    timer = setTimeout(() => { if (!document.hidden && !document.getElementById("hub-apps")?.hidden) load(); else schedule(ms); }, ms);
  }

  function labels() {
    retry.textContent = t("Reintentar las que fallaron", "Retry the failed ones");
    detailsSummary.textContent = t("Detalle", "Details");
    if (last) render(last);
  }

  let detailsSummary;
  const BUSY = { gpu: ["una app usa la gráfica", "an app is using the graphics card"], chat: ["el modelo está respondiendo", "the model is answering"],
    jobs: ["hay una tarea programada en marcha", "a scheduled task is running"], executors: ["hay una orden en marcha", "an order is running"],
    app_restore: ["se están restaurando las apps", "the apps are being restored"], agora_console: ["el Ágora tiene trabajo en marcha", "the Agora has work running"],
    integration: ["hay una integración en marcha", "an integration is running"], http: ["hay otra petición a medias", "another request is under way"] };
  async function changeServer(action) {
    const path = "/api/hub-lifecycle";
    const restarting = action === "restart";
    if (!await (await import("/ui/apps_more.js")).server(action)) return;
    try {
      const r = await api(path, { action });
      if (r?.blockers) throw new Error(`${restarting ? t("No se ha reiniciado", "Not restarted") : t("No se ha detenido", "Not stopped")}: ${r.blockers.map(b => BUSY[b] ? t(...BUSY[b]) : b).join(", ")}`);
      if (!r?.ok) throw new Error(r?.error || t("Sin respuesta", "No response"));
      toast(restarting ? t("Reiniciando el Hub…", "Restarting Hub…") : t("Deteniendo el Hub…", "Stopping Hub…"));
      for (let i = 0; i < 45; i++) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        let next;
        try { next = await api(path); } catch { next = null; }
        if (next?.generation && next.generation !== r.generation) return location.reload();
        if (next?.last_error) throw new Error(next.last_error);
        if (!restarting && !next?.ok && i > 1) {
          away = true; root.hidden = false;
          root.replaceChildren(el("strong", "", t("El Hub está detenido. Se arranca desde el PC.", "The Hub is stopped. It starts from the PC.")));
          return;
        }
      }
      throw new Error(t("No se pudo confirmar el cambio.", "Could not confirm the change."));
    } catch (error) {
      toast(error.message, "err");
    }
  }
  function mount() {
    const apps = document.getElementById("hub-apps");
    if (!apps || root) return;
    root = el("div", "hub-restore-line"); root.id = "hub-restore-line"; root.hidden = true;
    root.setAttribute("aria-live", "polite");
    summary = el("span", "hub-restore-summary");
    retry = el("button", "ghost"); retry.type = "button"; retry.hidden = true; retry.id = "hub-restore-retry";
    details = el("details"); details.hidden = true;
    detailsSummary = el("summary");
    list = el("ul");
    details.append(detailsSummary, list);
    root.append(summary, retry, details);
    api("/api/hub-lifecycle").then(r => { server = !!r?.available; }).catch(() => {});
    const anchor = apps.querySelector(".hub-startup-groups") || document.getElementById("hub-app-toolbar");
    if (anchor) anchor.after(root); else apps.prepend(root);
    window.hubRestore = {
      get on() { return last?.settings?.restore_on_start !== "off"; }, get server() { return server; },
      get said() { const r = last?.last; return !r ? "" : r.enabled === false ? t("Desactivado", "Turned off") : `${fmtWhen(r.finished_at || r.started_at)}${counts(r).length ? ", " + counts(r)[0] : ""}`; },
      show() { asked = details.open = true; render(last); root.scrollIntoView({ block: "nearest" }); },
      async toggle() {
        const on = last?.settings?.restore_on_start === "off";
        const r = await api("/api/app-restore/settings", { restore_on_start: on ? "on" : "off" });
        if (!r?.ok) return toast(r?.error || t("No se pudo guardar.", "Could not save."), "err");
        if (last) last.settings = { ...last.settings, restore_on_start: on ? "on" : "off" };
        toast(on ? t("Al arrancar, el Hub volverá a poner en marcha las apps que tenías abiertas.", "When it starts, the Hub will bring back the apps you had running.")
          : t("El Hub no restaurará las apps al iniciar.", "The Hub will not restore the apps at startup."));
      },
      change: changeServer,
    };
    retry.onclick = async () => {
      retry.disabled = true;
      const r = await api("/api/app-restore", { only_failed: true });
      retry.disabled = false;
      if (!r?.ok) toast(r?.error || t("No se pudo reintentar.", "Could not retry."), "err");
      load();
    };
    document.getElementById("btn-lang")?.addEventListener("click", () => setTimeout(labels, 0));
    labels();
    load();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount); else mount();
})();
