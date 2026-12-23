/* The app host: which apps are loaded, asleep or on their own process, and the few settings it has. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const { el, api, L } = H.ctx;
  const text = (es, en) => L({ es, en });
  const states = { loaded: ["Cargada", "Loaded"], loading: ["Cargando", "Loading"], asleep: ["En reposo", "Asleep"], stopping: ["Cerrando", "Closing"],
    alone: ["En su propio proceso", "On its own process"], closed: ["Parada", "Stopped"] };
  let box, timer;
  const mb = (n) => n == null ? "—" : `${Math.round(n)} MB`;
  const ago = (s) => s == null ? "—" : s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`;
  async function change(body, button) {
    if (button) button.disabled = true;
    const r = await api("/api/app-host", body);
    if (r && r.ok === false) H.ctx.toast(L({ es: r.error_es || r.error, en: r.error }), "err");
    else draw(r);
    return r;
  }
  function action(label, onclick, disabled = false) {
    const b = el("button", "ghost small", label); b.type = "button"; b.disabled = disabled; b.onclick = () => onclick(b); return b;
  }
  function draw(d) {
    if (!box || !d || !d.apps) return;
    if (box.contains(document.activeElement) && document.activeElement.tagName === "INPUT" && document.activeElement.type === "number") return;
    box.replaceChildren();
    const tools = el("div", "tab-tools");
    const all = el("label", "hint", " " + text("Cargar las apps al usarlas", "Load apps when they are used"));
    const check = el("input"); check.type = "checkbox"; check.checked = d.enabled; check.onchange = () => change({ enabled: check.checked }); all.prepend(check);
    const idle = el("label", "hint", text("Reposo tras ", "Sleep after "));
    const minutes = el("input"); minutes.type = "number"; minutes.min = 1; minutes.max = 1440; minutes.value = d.idle_minutes; minutes.style.width = "5em";
    minutes.onchange = () => { minutes.blur(); change({ idle_minutes: Number(minutes.value) }); };
    idle.append(minutes, document.createTextNode(text(" min sin uso", " min unused")));
    tools.append(all, idle, el("span", "hint", d.front
      ? text(`${d.loaded} cargadas, ${d.asleep} en reposo, ${mb(d.memory_mb)}`, `${d.loaded} loaded, ${d.asleep} asleep, ${mb(d.memory_mb)}`)
      : text("El anfitrión está parado.", "The app host is stopped.")));
    box.append(tools);
    const table = el("table", "hub-table"), head = el("tr");
    for (const name of [["App", "App"], ["Estado", "State"], ["Memoria", "Memory"], ["Sin uso", "Unused"], ["", ""]]) head.append(el("th", "", text(...name)));
    table.append(head);
    for (const a of d.apps) {
      const tr = el("tr"), state = el("td", a.state === "loaded" ? "ok" : "muted", text(...(states[a.state] || [a.state, a.state])));
      if (!a.hosted) state.textContent = text("Siempre en su proceso", "Always its own process");
      const why = [a.error, a.port_taken, a.library === "own" ? text("Usa su copia del código común", "Uses its own copy of the shared code") : ""].filter(Boolean).join(" · ");
      if (why) state.append(el("div", "hint", why));
      const buttons = el("td");
      if (a.hosted && a.state === "asleep") buttons.append(action(text("Cargar", "Load"), (b) => change({ app: a.id, action: "load" }, b)));
      if (a.hosted && a.state === "loaded" && a.sleep) buttons.append(action(text("Poner en reposo", "Put to sleep"), (b) => change({ app: a.id, action: "sleep" }, b), !!a.open_requests));
      buttons.append(action(a.hosted ? text("Dejar en su proceso", "Keep on its own process") : text("Alojar", "Host"), (b) => change({ app: a.id, hosted: !a.hosted }, b)));
      const name = el("td", "", a.name);
      if (!a.sleep) name.append(el("div", "hint", text("Trabaja por su cuenta: no se pone en reposo", "Works on its own: never sleeps")));
      tr.append(name, state, el("td", "num", mb(a.memory_mb)), el("td", "num", a.state === "loaded" ? ago(a.unused_s) : "—"), buttons);
      table.append(tr);
    }
    const wide = el("div", "hub-table-wrap"); wide.append(table); box.append(wide);
    if (d.own_process.length) {
      const rest = el("details"); rest.append(el("summary", "", text(`Con proceso propio (${d.own_process.length})`, `With their own process (${d.own_process.length})`)));
      for (const a of d.own_process) rest.append(el("p", "hint", `${a.name}: ${L(a.why)}`));
      box.append(rest);
    }
  }
  async function load() { if (box) draw(await api("/api/app-host")); }
  window.hubAppHost = { sleep: (id) => change({ app: id, action: "sleep" }) };
  H.register("app_host", { placement: "tab", label: { es: "Memoria de las apps", en: "App memory" }, order: 80,
    mount(container) { box = el("div"); container.append(box); clearInterval(timer); timer = setInterval(() => { if (box.offsetParent && !document.hidden) load(); }, 5000); }, load });
})();
