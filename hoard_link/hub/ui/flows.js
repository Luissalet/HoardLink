/* The family's saved deliveries and their latest receipts. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const { el, api, L, toast } = H.ctx;
  const route = "/api/family/flows";
  const label = {es: "Encargos entre apps", en: "Cross-app deliveries"};
  const tr = (es, en) => L({es, en});
  const states = {
    waiting: ["Pendiente", "Waiting"],
    sending: ["Enviando…", "Sending…"],
    pending: ["En curso", "In progress"],
    uncertain: ["Respuesta pendiente de comprobar", "Receipt needs checking"],
    failed: ["Fallido", "Failed"],
    done: ["Terminado", "Done"],
  };
  let root, loadId = 0;

  function button(text, fn) {
    const node = el("button", "ghost small", text);
    node.type = "button";
    node.onclick = fn;
    return node;
  }

  function sourceURL(flow) {
    const {page, query, filters, selected} = flow.context || {};
    if (page === "home") return "#hub/home";
    if (typeof query !== "string" || !query) return "";
    const params = new URLSearchParams({q: query});
    for (const [key, value] of Object.entries(filters || {})) {
      if (["view", "match", "order", "app", "kind", "scope"].includes(key) && value) params.set(key, value);
    }
    if (selected?.uri) {
      params.set("selected", selected.uri);
      if (selected.locator) params.set("locator", selected.locator);
    }
    return "#hub/search?" + params;
  }

  async function openRef(ref) {
    const opener = window.HubOpenUri;
    if (!opener) return;
    try {
      const where = await opener.resolve(ref.uri, ref.locator);
      const session = window.hoardHubSession || window.hoardWindow || localStorage.getItem("hub.ui.session");
      if (!session && where.action === "open" && where.url) {
        window.open(where.url, "_blank", "noopener");
      } else {
        await opener.openHit({uri: ref.uri, locator: ref.locator, open: where});
      }
    } catch (_) {
      toast(tr("No se pudo abrir el resultado.", "Could not open the result."), "err");
    }
  }

  function card(flow) {
    const box = el("section", "card hub-flow");
    const heading = el("h3", "", flow.context?.title || flow.flow_id);
    const steps = el("ol", "hub-flow-steps");
    heading.style.overflowWrap = "anywhere";
    const finished = flow.steps.filter(step => step.status === "done").length;
    const summary = el("p", "muted", tr(`${finished} de ${flow.steps.length} pasos terminados`,
      `${finished} of ${flow.steps.length} steps finished`));
    for (const step of flow.steps) {
      const item = el("li", "hub-flow-step", `${step.id} · ${step.app} · ${tr(...states[step.status])}`);
      item.dataset.state = step.status;
      if (step.result?.uri) item.append(button(tr("Abrir resultado", "Open result"), () => openRef(step.result)));
      steps.append(item);
    }
    const actions = el("div", "tab-tools");
    const pending = flow.steps.find(step =>
      step.status !== "done" && (step.status !== "failed" || step.retryable)
      && step.needs.every(id => flow.steps.some(other => other.id === id && other.status === "done")));
    if (pending) {
      const resume = button(tr("Continuar", "Resume"), async () => {
        resume.disabled = true;
        try {
          const result = await api(route + "/resume", {flow_id: flow.flow_id});
          if (!result?.ok) throw new Error();
          window.HubTodayHome?.deliveriesChanged?.();
          box.replaceWith(card(result));
        } catch (_) {
          toast(tr("No se pudo continuar el encargo.", "Could not resume the delivery."), "err");
        } finally {
          resume.disabled = false;
        }
      });
      actions.append(resume);
    }
    const source = sourceURL(flow);
    if (source) {
      const a = el("a", "hub-text-link", source === "#hub/home" ? tr("Volver a Inicio", "Back to Home")
        : tr("Volver a la búsqueda", "Back to search"));
      a.href = source;
      actions.append(a);
    }
    box.append(heading, summary, steps, actions);
    return box;
  }

  async function load() {
    const request = ++loadId;
    const id = new URLSearchParams(location.hash.split("?")[1]).get("flow_id");
    const back = el("a", "hub-text-link", tr("Ver todos los encargos", "See all deliveries"));
    back.href = "#hub/flows";
    const status = el("p", "muted", tr("Cargando encargos…", "Loading deliveries…"));
    status.setAttribute("role", "status");
    root.replaceChildren(status);
    root.setAttribute("aria-busy", "true");
    try {
      const reply = await api(id ? route + "?" + new URLSearchParams({flow_id: id}) : route);
      if (request !== loadId) return;
      if (!reply?.ok) throw new Error();
      if (id) root.replaceChildren(back, card(reply));
      else if (reply.flows.length) root.replaceChildren(...reply.flows.map(card));
      else status.textContent = tr("Todavía no hay encargos entre aplicaciones.", "There are no cross-app deliveries yet.");
    } catch (_) {
      if (request !== loadId) return;
      status.textContent = tr("No se pudieron cargar los encargos.", "Could not load the deliveries.");
      root.append(button(tr("Reintentar", "Retry"), load));
      if (id) root.append(back);
    } finally {
      if (request === loadId) root.setAttribute("aria-busy", "false");
    }
  }

  H.register("flows", {
    placement: "tab", label, order: 22,
    mount(container) { root = container; },
    load,
  });
})();
