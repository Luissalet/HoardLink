/* Compose a cross-app delivery from a family reference in Search or Home. */
(() => {
  "use strict";
  const ctx = window.HubFacets.ctx;
  const {el, api, L, toast} = ctx;
  const messages = {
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
    retry: { es: "Reintentar", en: "Retry" },
    handoff_opening_failed: { es: "No se pudo abrir el resultado.", en: "Could not open the result." },
    handoff_title: { es: "Enviar a otra app", en: "Send to another app" },
    close: { es: "Cerrar", en: "Close" },
  };
  const t = key => L(messages[key]);
  function button(cls, text, action) {
    const node = el("button", cls, text);
    node.type = "button";
    node.onclick = action;
    return node;
  }

  function handoffDestinations(hit, options) {
    const details = el("details", "sr-handoffs");
    const output = el("div", "sr-handoff-results");
    const notice = el("p", "muted");
    notice.setAttribute("role", "status");
    notice.hidden = true;
    const composer = el("div", "sr-handoff-composer");
    details.append(el("summary", "", t("handoffs")), notice, output, composer);
    let loading = false;
    let loaded = false;
    async function load() {
      if (loading || loaded) return;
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
            () => prepareHandoff(composer, action, hit, label, options)));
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
    }
    details.addEventListener("toggle", () => { if (details.open) load(); });
    return {details, load};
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

  async function prepareHandoff(container, action, hit, label, options) {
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
      status.append(button("ghost small", t("retry"), () => prepareHandoff(container, action, hit, label, options)));
      return;
    }
    projectHint.textContent = t(projects.projects.length ? "handoff_project_choose" : "handoff_project_empty");
    const preferred = hit.scope || options.scope;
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
      request ||= {flow_id: crypto.randomUUID(), scope, project: project.ref,
        context: {title: hit.title, selected: origin, ...options.context()},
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
        options.onSaved?.(view);
        if (step.result?.uri) {
          const ref = step.result;
          status.append(button("ghost small", t("handoff_open_result"),
            () => options.openResult(ref)));
        }
      } catch (_) {
        status.textContent = t("handoff_start_failed");
        submit.disabled = false;
      }
    });
  }

  function openFromHome(item) {
    const dialog = el("dialog", "hub-handoff-dialog");
    dialog.setAttribute("aria-labelledby", "hub-handoff-title");
    const heading = el("h2", "", t("handoff_title"));
    heading.id = "hub-handoff-title";
    const close = button("ghost small", t("close"), () => dialog.close());
    close.autofocus = true;
    const head = el("header", "");
    head.append(heading, close);
    const {details, load} = handoffDestinations({...item, ref: item.uri}, {
      context: () => ({page: "home"}),
      onSaved: link => link.addEventListener("click", () => dialog.close()),
      async openResult(ref) {
        try {
          const opener = window.HubOpenUri;
          const where = await opener.resolve(ref.uri, ref.locator);
          if ((await opener.openHit({...ref, open: where}))?.ok) dialog.close();
        } catch (_) {
          toast(t("handoff_opening_failed"), "err");
        }
      },
    });
    details.querySelector("summary").hidden = true;
    details.open = true;
    dialog.append(head, el("p", "", item.title || item.uri), details);
    dialog.addEventListener("close", () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
    load();
  }

  window.HubHandoffs = {details: (hit, options) => handoffDestinations(hit, options).details, openFromHome};
})();
