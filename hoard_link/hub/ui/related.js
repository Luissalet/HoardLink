/* The family's recorded links in Search, item previews and Home. */
(() => {
  "use strict";
  const {el, api, L, toast} = window.HubFacets.ctx;
  const tr = (es, en) => L({es, en});
  const title = () => tr("Ver relacionados", "See related");

  function button(label, action) {
    const node = el("button", "ghost small", label);
    node.type = "button";
    node.onclick = action;
    return node;
  }

  async function openRelated(node) {
    const opener = window.HubOpenUri;
    const where = await opener.resolve(node.uri);
    return opener.openHit({uri: node.uri, title: node.label, open: where});
  }

  async function load(panel, uri, open = openRelated) {
    const failed = tr("No se pudieron consultar los enlaces.", "Could not read the family links.");
    const status = el("p", "", tr("Buscando enlaces de familia…", "Finding family links…"));
    status.setAttribute("role", "status");
    panel.replaceChildren(status);
    try {
      const links = await api("/api/refs?" + new URLSearchParams({uri}));
      if (!links?.ok) throw new Error();
      const nodes = new Map(links.nodes.filter(node => node.uri !== links.uri).map(node => [node.uri, node]));
      const list = el("ul", "hub-related-list");
      for (const edge of links.edges) {
        const node = nodes.get(edge.from === links.uri ? edge.to : edge.from);
        if (!node) continue;
        const row = el("li", "");
        const link = button(node.label || node.uri, async () => {
          try { await open(node); }
          catch (_) { toast(tr("No se pudo abrir el elemento.", "Could not open the item."), "err"); }
        });
        const publish = button(tr("Publicar vínculo en la memoria", "Publish link to memory"), async () => {
          publish.disabled = true;
          try {
            const answer = await api("/api/refs/publish", {id: edge.id});
            if (!answer?.ok) throw new Error();
            publish.textContent = tr("Vínculo publicado", "Link published");
            toast(publish.textContent, "ok");
          } catch (_) {
            publish.disabled = false;
            toast(tr("La memoria no pudo guardar el vínculo.", "The memory could not save the link."), "err");
          }
        });
        row.append(link, publish);
        list.append(row);
      }
      if (list.children.length) status.replaceWith(list);
      else status.textContent = tr("Este elemento aún no tiene enlaces de familia.", "This item has no family links yet.");
    } catch (_) {
      status.textContent = failed;
      panel.append(button(tr("Reintentar", "Retry"), () => load(panel, uri, open)));
    }
  }

  function linkForm(item, refresh) {
    const details = el("details", "hub-related-create");
    const form = el("form", "");
    const label = el("label", "", tr("Dirección de familia", "Family address"));
    const input = el("input");
    input.type = "text";
    input.inputMode = "url";
    input.autocomplete = "off";
    input.placeholder = "hoard://…";
    input.required = true;
    const submit = el("button", "primary small", tr("Vincular", "Link"));
    submit.type = "submit";
    const status = el("p", "", "");
    status.setAttribute("role", "status");
    label.append(input);
    form.append(label, submit, status);
    details.append(el("summary", "", tr("Vincular por dirección", "Link by address")), form);
    form.onsubmit = async event => {
      event.preventDefault();
      const target = input.value.trim().split("#", 1)[0];
      submit.disabled = true;
      status.textContent = tr("Guardando vínculo…", "Saving link…");
      try {
        const answer = await api("/api/refs", {from: item.uri.split("#", 1)[0], to: target, from_label: item.title});
        if (!answer?.ok) throw new Error();
        input.value = "";
        status.textContent = tr("Vínculo guardado", "Link saved");
        await refresh();
      } catch (_) {
        status.textContent = tr("No se pudo guardar el vínculo. Comprueba la dirección.", "Could not save the link. Check the address.");
      } finally {
        submit.disabled = false;
      }
    };
    return details;
  }

  function show(item) {
    const dialog = el("dialog", "hub-related-dialog");
    const heading = el("h2", "", title());
    heading.id = "hub-related-title";
    dialog.setAttribute("aria-labelledby", heading.id);
    const head = el("header", "");
    const close = button(tr("Cerrar", "Close"), () => dialog.close());
    close.autofocus = true;
    const panel = el("div", "hub-related-panel");
    head.append(heading, close);
    const refresh = () => load(panel, item.uri);
    dialog.append(head, el("p", "", item.title || item.uri), panel, linkForm(item, refresh));
    dialog.addEventListener("close", () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
    refresh();
  }

  window.HubRelated = {linkForm, load, show, title};
})();
