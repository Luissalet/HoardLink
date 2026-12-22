/* «Enviar a…» / «Send to…»: hand an item to another app, from Search, its preview or Home. The receivers come from
   GET /api/family/handoffs (what each app declares it takes, checked against its live catalogue) with the fields of
   their payload; what the item says of itself is already filled in. Sending starts an errand of one step
   (POST /api/flows), so a lost answer or a stopped app leaves it resumable in «Encargos entre apps». */
(() => {
  "use strict";
  const ctx = window.HubFacets.ctx;
  const {el, api, L, toast} = ctx;
  const M = {
    title: ["Enviar a…", "Send to…"],
    loading: ["Consultando qué aplicaciones lo aceptan…", "Finding the applications that take it…"],
    empty: ["Ninguna aplicación acepta este tipo de elemento.", "No application takes this kind of item."],
    failed: ["No se pudieron consultar los destinos.", "Could not check the destinations."],
    prepare: ["Preparar", "Prepare"],
    send: ["Enviar", "Send"],
    sending: ["Enviando…", "Sending…"],
    project: ["Proyecto compartido", "Shared project"],
    no_project: ["Sin proyecto", "No project"],
    start_failed: ["No se pudo enviar. Lo escrito sigue aquí.", "Could not send it. What you wrote is still here."],
    saved: ["Encargo guardado sin terminar.", "Errand saved, not finished."],
    done: ["Enviado.", "Sent."],
    view: ["Ver encargo", "View errand"],
    open_result: ["Abrir resultado", "Open result"],
    opening_failed: ["No se pudo abrir el resultado.", "Could not open the result."],
    retry: ["Reintentar", "Retry"],
    close: ["Cerrar", "Close"],
    stopped: ["parada", "stopped"],
    start: ["Arrancar", "Start"],
    starting: ["Arrancando…", "Starting…"],
    start_error: ["No se pudo arrancar.", "Could not start it."],
    missing: ["no lo ofrece ahora", "does not offer it now"],
    bad_json: ["Revisa este dato: no es JSON válido.", "Check this value: it is not valid JSON."],
    bad_ref: ["Escribe una dirección hoard://…", "Write a hoard://… address"],
    optional: ["opcional", "optional"],
    this_item: ["este elemento", "this item"],
  };
  const t = key => L({es: M[key][0], en: M[key][1]});
  // Names of the fields the family's receivers share; any other is shown as the app calls it.
  const FIELD = {title: ["Título", "Title"], note: ["Nota", "Note"], caption: ["Texto", "Caption"], url: ["Dirección web", "Web address"],
    origin_title: ["Título del origen", "Origin title"], channel: ["Canal", "Channel"], material: ["Material", "Material"],
    unit: ["Unidad", "Unit"], currency: ["Moneda", "Currency"], start: ["Empieza", "Starts"], end: ["Termina", "Ends"],
    due: ["Fecha", "Due"], key: ["Clave", "Key"], state: ["Estado", "State"], source: ["Origen", "Source"], target: ["Destino", "Target"],
    original: ["Original", "Original"], excerpt: ["Fragmento", "Excerpt"], quantity: ["Cantidad", "Quantity"], claim: ["Hipótesis", "Claim"]};
  // A title the app wrote wins; one that only repeats the field's name (the usual generated one) does not.
  const fieldName = f => {
    const plain = f.name.replaceAll("_", " ");
    if (f.title && f.title.toLowerCase() !== plain.toLowerCase()) return f.title;
    return FIELD[f.name] ? L({es: FIELD[f.name][0], en: FIELD[f.name][1]}) : (f.title || plain);
  };

  function button(cls, text, action) {
    const node = el("button", cls, text);
    node.type = "button";
    node.onclick = action;
    return node;
  }
  function actionLabel(action) {
    return action.label?.[ctx.lang()] || action.title || action.tool.replaceAll("_", " ");
  }
  /** $origin, $project, $title… anywhere in a template become what they stand for. */
  function bind(value, marks) {
    if (Array.isArray(value)) return value.map(item => bind(item, marks));
    if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, bind(v, marks)]));
    return typeof value === "string" && Object.hasOwn(marks, value) ? marks[value] : value;
  }

  let serial = 0;
  /** One control of the form; returns read(): the value, undefined when left empty, or throws with the reason. */
  function control(form, field, marks) {
    const id = `sr-handoff-${++serial}`;
    const label = el("label", "", fieldName(field));
    label.htmlFor = id;
    if (!field.required) label.append(el("small", "muted", ` · ${t("optional")}`));
    const choices = Array.isArray(field.enum) ? field.enum : null;
    const area = field.type === "json" || field.name === "excerpt" || field.name === "note";
    const input = el(choices ? "select" : area ? "textarea" : "input");
    input.id = id;
    input.dataset.field = field.name;
    if (field.description) input.title = field.description;
    const origin = marks.$origin;
    const address = origin.uri + (origin.locator ? "#" + origin.locator : "");
    if (choices) {
      input.append(new Option("", ""));
      choices.forEach((value, i) => input.append(new Option(String(value), String(i))));
      if (choices.includes(field.default)) input.value = String(choices.indexOf(field.default));
    } else if (field.type === "json") {
      input.rows = 5;
      input.spellcheck = false;
      if (field.required) input.value = JSON.stringify(bind(field.example, marks), null, 1);
    } else if (["ref", "refs", "quote", "quotes"].includes(field.type)) {
      input.type = "text";
      input.placeholder = "hoard://…";
      if (field.required) input.value = address;
    } else if (field.type === "boolean") {
      input.type = "checkbox";
      input.checked = field.default === true;
    } else {
      if (!area) input.type = ["integer", "number"].includes(field.type) ? "number" : field.format === "date" ? "date" : "text";
      if (field.type === "number") input.step = "any";
      const start = bind(field.default, marks);
      if (start !== undefined && start !== null) input.value = start;
    }
    input.required = field.required && input.type !== "checkbox";
    form.append(label, input);
    const asRef = text => {
      const [uri, ...rest] = text.trim().split("#");
      if (!/^hoard:\/\/[a-z0-9][a-z0-9_-]*\/\S+$/.test(uri)) throw Object.assign(new Error(t("bad_ref")), {input});
      const locator = rest.join("#");
      return uri === origin.uri && locator === (origin.locator || "") ? origin
        : {uri, revision: uri === origin.uri ? origin.revision : "1", ...(locator ? {locator} : {})};
    };
    const quoteOf = ref => ({source: ref, excerpt: marks.$excerpt || marks.$title || ref.uri});
    return () => {
      if (choices) return input.value === "" ? undefined : choices[Number(input.value)];
      if (input.type === "checkbox") return input.checked;
      if (!input.value.trim()) return undefined;
      switch (field.type) {
        case "ref": return asRef(input.value);
        case "refs": return input.value.split(/[\s,]+/).filter(Boolean).map(asRef);
        case "quote": return quoteOf(asRef(input.value));
        case "quotes": return input.value.split(/[\s,]+/).filter(Boolean).map(asRef).map(quoteOf);
        case "words": return input.value.split(",").map(x => x.trim()).filter(Boolean);
        case "json":
          try { return JSON.parse(input.value); } catch (_) { throw Object.assign(new Error(t("bad_json")), {input}); }
        default: return input.type === "number" ? input.valueAsNumber : input.value;
      }
    };
  }

  async function prepare(box, action, hit, item, options) {
    const origin = {uri: hit.ref, revision: String(hit.revision || item?.revision || "1"), ...(hit.locator ? {locator: hit.locator} : {})};
    const marks = {$origin: origin, $title: hit.title || item?.title || "", $excerpt: hit.snippet || "",
      $url: /^https?:/.test(hit.url || "") ? hit.url : ""};
    const form = el("form", "sr-handoff-form");
    form.append(el("strong", "", `${action.app_name} · ${actionLabel(action)}`));
    const fields = (action.composer?.fields || []).map(field => [field, control(form, field, marks)]);
    const projectLabel = el("label", "", t("project"));
    const projectField = el("select");
    projectLabel.htmlFor = projectField.id = `sr-handoff-${++serial}`;
    projectField.append(new Option(t("no_project"), ""));
    form.append(projectLabel, projectField);
    const status = el("div", "sr-handoff-result");
    status.setAttribute("role", "status");
    const submit = button("primary small", t("send"));
    submit.type = "submit";
    form.append(submit, status);
    box.replaceChildren(form);
    form.querySelector("input, textarea, select")?.focus({preventScroll: true});
    let request = null;                                  // the same errand while nothing written changes
    form.addEventListener("input", () => { request = null; });
    const preferred = hit.scope || options.scope;
    let projects = [];
    api("/api/family/handoffs?projects=1").then(reply => {
      projects = reply?.ok ? reply.projects : [];
      for (const project of projects) projectField.append(new Option(project.name, project.id));
      if (projects.some(project => project.id === preferred?.project)) projectField.value = preferred.project;
    }).catch(() => {});

    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      const payload = bind(action.composer?.defaults || {}, marks);
      try {
        for (const [field, read] of fields) {
          const value = read();
          if (value !== undefined) payload[field.name] = value;
        }
      } catch (error) {
        status.textContent = error.message;
        error.input?.focus();
        return;
      }
      const project = projects.find(entry => entry.id === projectField.value);
      const ref = project ? {revision: "1", ...project.ref} : {uri: origin.uri, revision: origin.revision};
      const scope = {sphere: project?.sphere || preferred?.sphere || "personal"};
      if (project) scope.project = project.id;
      else if (preferred?.project) scope.project = preferred.project;
      const flow = "envio-" + crypto.randomUUID();
      // A declared receiver follows the delivery contract: it gets every field of it, also when its schema is brief.
      request ||= {flow_id: flow, title: `${marks.$title || origin.uri} → ${action.app_name}`,
        scope, project: ref, origin: options.origin?.() || undefined,
        steps: [{id: action.tool, app: action.app, tool: action.tool,
          arguments: {v: 1, flow_id: flow, request_id: `${flow}.${action.tool}`, origin, scope, project: ref, payload}}]};
      submit.disabled = true;
      status.textContent = t("sending");
      try {
        const reply = await api("/api/flows", request);
        if (!reply?.ok) throw new Error(reply?.error || "");
        window.HubFlows?.refresh?.();
        const step = reply.steps[0];
        const view = el("a", "hub-text-link", t("view"));
        view.href = "#hub/flows?" + new URLSearchParams({flow_id: reply.flow_id});
        status.replaceChildren(el("span", "", step.status === "done" ? t("done") : t("saved") + (step.error ? ` ${step.error}` : "")), view);
        options.onSaved?.(view);
        if (step.result?.uri) status.append(button("ghost small", t("open_result"), () => options.openResult(step.result)));
        if (step.status !== "done") submit.disabled = false;
      } catch (error) {
        status.textContent = t("start_failed") + (error.message ? ` ${error.message}` : "");
        submit.disabled = false;
      }
    });
  }

  /** The list of receivers of ``hit`` ({ref, title, locator, revision, snippet, scope, url}) inside a <details>. */
  function destinations(hit, options) {
    const details = el("details", "sr-handoffs");
    const notice = el("p", "muted");
    notice.setAttribute("role", "status");
    notice.hidden = true;
    const output = el("div", "sr-handoff-results");
    const composer = el("div", "sr-handoff-composer");
    details.append(el("summary", "", t("title")), notice, output, composer);
    let loading = false, loaded = false;
    async function load(again = false) {
      if (loading || (loaded && !again)) return;
      loading = true;
      notice.hidden = false;
      notice.textContent = t("loading");
      try {
        const reply = await api("/api/family/handoffs?" + new URLSearchParams({uri: hit.ref}));
        if (!reply?.ok) throw new Error();
        const {actions, unavailable} = reply;
        loaded = true;
        if (!actions.length && !unavailable.length) { output.replaceChildren(); notice.textContent = t("empty"); return; }
        const list = el("ul", "sr-handoff-list");
        for (const action of actions) {
          const li = el("li");
          const go = button("ghost small sr-handoff-go", `${action.app_name} · ${actionLabel(action)}`, () => prepare(composer, action, hit, reply.item, options));
          if (action.description) go.title = action.description;
          li.append(go);
          list.append(li);
        }
        for (const action of unavailable) {
          const li = el("li", "is-off");
          li.append(el("span", "", `${action.app_name} · ${actionLabel(action)} · ${t(action.reason === "stopped" ? "stopped" : "missing")} `));
          if (action.reason === "stopped" && action.launchable) {
            const start = button("ghost small", `${t("start")} ${action.start_name}`, async () => {
              start.disabled = true;
              start.textContent = t("starting");
              const res = await api(`/api/apps/${encodeURIComponent(action.start)}/start`, {wait: true}).catch(() => null);
              if (!res?.ok) { toast(res?.error || t("start_error"), "err"); start.disabled = false; start.textContent = `${t("start")} ${action.start_name}`; return; }
              await load(true);
            });
            li.append(start);
          }
          list.append(li);
        }
        output.replaceChildren(list);
        notice.hidden = true;
      } catch (_) {
        notice.replaceChildren(t("failed") + " ", button("ghost small", t("retry"), () => load(true)));
      } finally { loading = false; }
    }
    details.addEventListener("toggle", () => { if (details.open) load(); });
    return {details, load};
  }

  async function openResult(ref) {
    const opener = window.HubOpenUri;
    try {
      const where = await opener.resolve(ref.uri, ref.locator);
      return await opener.openHit({uri: ref.uri, locator: ref.locator, open: where});
    } catch (_) { toast(t("opening_failed"), "err"); return null; }
  }

  /** The same list in a dialog, for a page without room for it (Home, a preview). */
  function openDialog(item, origin = {view: "today", hash: "#hub/search", label: ""}) {
    const dialog = el("dialog", "hub-handoff-dialog");
    dialog.setAttribute("aria-labelledby", "hub-handoff-title");
    const heading = el("h2", "", t("title"));
    heading.id = "hub-handoff-title";
    const close = button("ghost small", t("close"), () => dialog.close());
    close.autofocus = true;
    const head = el("header", "");
    head.append(heading, close);
    const {details, load} = destinations({...item, ref: item.ref || item.uri}, {
      origin: () => origin,
      onSaved: link => link.addEventListener("click", () => dialog.close()),
      async openResult(ref) { if ((await openResult(ref))?.ok) dialog.close(); },
    });
    details.querySelector("summary").hidden = true;
    details.open = true;
    dialog.append(head, el("p", "", item.title || item.uri), details);
    dialog.addEventListener("close", () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
    load();
  }

  window.HubHandoffs = {details: (hit, options) => destinations(hit, options).details, openFromHome: openDialog, openDialog, title: () => t("title")};
})();
