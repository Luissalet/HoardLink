/* Hub facet for the directed connections recorded on the local trace bus. */
(() => {
  "use strict";
  const ID = "trace_graph";
  const SVG = "http://www.w3.org/2000/svg";
  const COPY = {
    es: {
      title: "Quién llama a quién", range: "Ventana de tiempo", minutes: "min", retry: "Reintentar",
      loading: "Leyendo la traza…", fail: "No se pudo actualizar la traza.", live: "En directo",
      empty: "No se han registrado llamadas en este intervalo.",
      select: "Selecciona una conexión para consultar sus últimas trazas.", outgoing: "Origen", incoming: "Destino",
      connection: "Conexión", calls: "Llamadas", p50: "Mediana (p50)", p95: "p95", errors: "Errores",
      recent: "Trazas recientes", none: "No hay trazas de esta conexión en el intervalo.",
      timelineError: "No se pudo abrir el visor de trazas.", unknown: "Desconocido", ui: "Interfaz del Hub",
      stt: "Transcripción", tts: "Síntesis de voz",
    },
    en: {
      title: "Who calls whom", range: "Time window", minutes: "min", retry: "Retry",
      loading: "Reading trace data…", fail: "Trace data could not be refreshed.", live: "Live",
      empty: "No calls were recorded in this interval.",
      select: "Select a connection to inspect its latest traces.", outgoing: "Caller", incoming: "Callee",
      connection: "Connection", calls: "Calls", p50: "Median (p50)", p95: "p95", errors: "Errors",
      recent: "Recent traces", none: "There are no traces for this connection in the interval.",
      timelineError: "The trace viewer could not be loaded.", unknown: "Unknown", ui: "Hub interface",
      stt: "Transcription", tts: "Voice synthesis",
    },
  };
  const windows = [5, 15, 60];
  const pairKey = ({caller, callee}) => caller + "/" + callee;

  function vector(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function diagram(edges, names, words, selected) {
    const byName = (a, b) => names(a).localeCompare(names(b));
    const callers = [...new Set(edges.map(edge => edge.caller))].sort(byName);
    const callees = [...new Set(edges.map(edge => edge.callee))].sort(byName);
    const height = Math.max(callers.length, callees.length) * 43 + 57;
    const canvas = vector("svg", {viewBox: "0 0 420 " + height, "aria-hidden": "true"});
    const marker = vector("marker", {id: "hg-arrow", viewBox: "0 0 8 8", refX: 7, refY: 4,
      markerWidth: 6, markerHeight: 6, orient: "auto"});
    marker.append(vector("path", {d: "M0 0L8 4L0 8Z", fill: "context-stroke"}));
    const defs = vector("defs");
    defs.append(marker);
    canvas.append(defs);

    const place = (side, x) => {
      const first = (height - 57 - side.length * 43) / 2 + 54;
      return new Map(side.map((id, index) => [id, {x, y: first + index * 43}]));
    };
    const left = place(callers, 12), right = place(callees, 278);
    for (const edge of edges) {
      const y1 = left.get(edge.caller).y, y2 = right.get(edge.callee).y;
      const curve = "M142 " + y1 + " C190 " + y1 + " 230 " + y2 + " 275 " + y2;
      const key = pairKey(edge);
      const group = vector("g", {"data-graph-edge": key, class: key === selected ? "is-selected" : ""});
      group.append(vector("title", {}, names(edge.caller) + " → " + names(edge.callee)),
        vector("path", {d: curve, class: "trace-wire", "marker-end": "url(#hg-arrow)"}),
        vector("path", {d: curve, class: "trace-wire-target"}));
      canvas.append(group);
    }
    for (const [nodes, label] of [[left, words.outgoing], [right, words.incoming]]) {
      canvas.append(vector("text", {x: nodes === left ? 12 : 278, y: 20, class: "trace-map-label"}, label));
      for (const [id, {x, y}] of nodes) {
        const name = names(id), chars = Array.from(name);
        const display = chars.length > 16 ? chars.slice(0, 15).join("") + "…" : name;
        const node = vector("g");
        node.append(vector("title", {}, name),
          vector("rect", {x, y: y - 15, width: 130, height: 30, rx: 6, class: "trace-node"}),
          vector("text", {x: x + 8, y: y + 5, class: "trace-node-name"}, display));
        canvas.append(node);
      }
    }
    return canvas;
  }

  const hub = window.HubFacets;
  let root, ctx, guide, controls, status, updated, retry, empty, map, edgesHost, details;
  let minutes = 15, selection, response, pending, failed, traceView, traceFailed = false;
  let rosterSignature, detailSignature;
  const words = () => COPY[ctx.lang() === "es" ? "es" : "en"];
  const locale = () => ctx.lang() === "es" ? "es-ES" : "en-GB";
  const format = (options) => new Intl.NumberFormat(locale(), options);
  const name = (id) => {
    if (id === "unknown") return words().unknown;
    if (id === "hub") return "Hoard Hub";
    if (id === "ui") return words().ui;
    if (id === "stt" || id === "tts") return words()[id];
    return response?.apps?.[id] || id;
  };
  const element = (tag, cls, text) => ctx.el(tag, cls, text);

  function render() {
    const w = words();
    controls.setAttribute("aria-label", w.range);
    for (const btn of controls.children) {
      btn.textContent = btn.value + " " + w.minutes;
      btn.setAttribute("aria-pressed", String(Number(btn.value) === minutes));
    }
    empty.textContent = w.empty;
    retry.textContent = w.retry;
    retry.hidden = !failed;
    const message = failed ? w.fail : response ? w.live : w.loading;
    if (status.textContent !== message) status.textContent = message;
    status.classList.toggle("is-live", !!response && !failed);
    updated.textContent = response ? new Date(response.as_of * 1000).toLocaleTimeString(locale()) : "";
    const edges = response?.edges || [];
    empty.hidden = !response || edges.length > 0;
    map.hidden = edges.length === 0; guide.hidden = edges.length === 0;
    edgesHost.hidden = edges.length === 0;

    const signature = JSON.stringify([locale(), edges, response?.apps, selection && pairKey(selection)]);
    if (signature !== rosterSignature) {
      rosterSignature = signature;
      if (edges.length) {
        map.replaceChildren(diagram(edges, name, w, selection && pairKey(selection)));
        renderEdges(edges, w);
      } else {
        map.replaceChildren();
        edgesHost.replaceChildren();
      }
    }
    renderDetails(w);
  }

  function renderEdges(edges, w) {
    const focus = edgesHost.contains(document.activeElement) && document.activeElement.dataset.edge;
    const header = element("div", "trace-edge-grid trace-edge-header");
    const labels = [w.calls, w.p50, w.p95, w.errors];
    for (const label of [w.connection, ...labels]) header.append(element("span", "", label));
    const list = [header];
    const number = format({maximumFractionDigits: 1});
    const percent = format({style: "percent", maximumFractionDigits: 1});
    for (const edge of edges) {
      const {caller, callee, calls, p50_ms, p95_ms, error_rate} = edge;
      const row = element("button", "trace-edge-grid trace-edge");
      const key = pairKey(edge);
      row.type = "button";
      row.dataset.edge = key;
      row.setAttribute("aria-pressed", String(selection && pairKey(selection) === key || false));
      const route = element("span", "trace-route");
      route.append(element("span", "", name(caller)), element("span", "trace-arrow", "→"),
        element("span", "", name(callee)));
      row.append(route);
      const metrics = [number.format(calls), number.format(p50_ms) + " ms", number.format(p95_ms) + " ms",
        percent.format(error_rate)];
      metrics.forEach((value, index) => {
        const metric = element("span", "trace-edge-value", value);
        metric.dataset.label = labels[index];
        row.append(metric);
      });
      row.setAttribute("aria-label", [name(caller) + " → " + name(callee),
        ...metrics.map((value, index) => labels[index] + " " + value)].join(", "));
      row.onclick = () => choose(edge);
      list.push(row);
    }
    edgesHost.replaceChildren(...list);
    if (focus) {
      const row = list.find(node => node.dataset.edge === focus);
      (row || controls.querySelector('[aria-pressed="true"]'))?.focus({preventScroll: true});
    }
  }

  function renderDetails(w) {
    details.hidden = !selection;
    if (!selection) return;
    const records = response?.traces || [];
    const loading = !!pending && !records.length;
    const key = JSON.stringify([locale(), pairKey(selection), records, response?.apps, !!traceView, traceFailed, loading]);
    if (key === detailSignature) return;
    detailSignature = key;
    const prior = new Map(Array.from(details.querySelectorAll("details"), item => [item.dataset.traceId, item.open]));
    const active = document.activeElement?.closest("details")?.dataset.traceId;
    const heading = element("h2", "", w.recent);
    const route = element("p", "trace-detail-route", name(selection.caller) + " → " + name(selection.callee));
    details.replaceChildren(heading, route);
    if (loading) { details.append(element("p", "", w.loading)); return; }
    if (!records.length) { details.append(element("p", "", w.none)); return; }
    if (!traceView) { details.append(element("p", "", traceFailed ? w.timelineError : w.loading)); return; }
    const catalog = {apps: new Map(), operations: new Map(), models: new Map(), engines: new Map()};
    for (const id of Object.keys(response.apps)) catalog.apps.set(id, name(id));
    for (const {spans} of records) {
      for (const span of spans) {
        if (span.operation !== "unknown") catalog.operations.set(span.operation, span.operation);
        if (span.detail?.model && span.detail.model !== "unknown") catalog.models.set(span.detail.model, span.detail.model);
        if (span.detail?.engine && span.detail.engine !== "unknown") catalog.engines.set(span.detail.engine, span.detail.engine);
      }
    }
    records.forEach(({trace_id, spans}, index) => {
      const trace = element("details", "trace-detail");
      trace.dataset.traceId = trace_id;
      trace.open = prior.get(trace_id) ?? (prior.size === 0 && index === 0);
      const first = spans.reduce((earliest, span) => Math.min(earliest, span.started_at), Infinity);
      const time = new Date(first * 1000);
      const caption = element("summary", "", time.toLocaleString(locale(), {dateStyle: "short", timeStyle: "medium"}));
      const timeline = element("div", "trace-timeline");
      trace.append(caption, timeline);
      traceView(timeline, trace_id, spans, {lang: ctx.lang(), catalog});
      details.append(trace);
      if (active === trace_id) caption.focus({preventScroll: true});
    });
  }

  function choose(edge) {
    if (selection && pairKey(selection) === pairKey(edge)) return;
    selection = {caller: edge.caller, callee: edge.callee};
    if (response) response = {...response, traces: []};
    refresh();
  }

  async function refresh() {
    if (!root || root.hidden || root.closest("#family-panel")?.hidden || document.hidden) return;
    const query = new URLSearchParams({window_minutes: minutes, ...selection});
    const key = query.toString();
    if (pending?.key === key) { render(); return; }
    pending?.controller.abort();
    const request = {key, controller: new AbortController()};
    pending = request;
    render();
    try {
      const reply = await fetch("/api/trace/graph?" + key, {signal: request.controller.signal});
      const next = await reply.json();
      if (!reply.ok || !next.ok || !Array.isArray(next.edges)) throw new Error("Trace read failed");
      if (pending === request) { response = next; failed = false; }
    } catch (error) {
      if (pending === request && error.name !== "AbortError") failed = true;
    } finally {
      if (pending === request) {
        pending = undefined;
        render();
      }
    }
  }

  hub.register(ID, {
    placement: "tab", label: {es: COPY.es.title, en: COPY.en.title}, order: 82,
    mount(container, context) {
      root = container; ctx = context;
      root.classList.add("trace-graph");
      for (const basename of ["trace_graph.css", "trace-view.css"]) {
        const style = element("link");
        style.rel = "stylesheet"; style.href = "/ui/" + basename;
        document.head.append(style);
      }
      const toolbar = element("div", "trace-toolbar");
      controls = element("div", "hub-seg trace-windows");
      controls.setAttribute("role", "group");
      for (const value of windows) {
        const btn = element("button"); btn.type = "button"; btn.value = String(value);
        btn.onclick = () => { if (minutes !== value) { minutes = value; response = undefined; refresh(); } };
        controls.append(btn);
      }
      const health = element("div", "trace-connection-status");
      status = element("span"); status.setAttribute("role", "status");
      updated = element("time");
      retry = element("button", "ghost small"); retry.type = "button"; retry.onclick = refresh;
      health.append(status, updated, retry);
      toolbar.append(controls, health);
      const layout = element("div", "trace-layout");
      const overview = element("div", "trace-overview");
      const help = guide = element("p", "trace-guide", words().select); guide.hidden = true;
      map = element("div", "trace-map");
      map.onclick = event => {
        const key = event.target.closest("[data-graph-edge]")?.dataset.graphEdge;
        const edge = response?.edges.find(row => pairKey(row) === key);
        if (edge) choose(edge);
      };
      edgesHost = element("div", "trace-edges");
      empty = element("p", "trace-empty");
      overview.append(help, map, edgesHost, empty);
      details = element("section", "trace-details");
      layout.append(overview, details);
      root.append(toolbar, layout);
      ctx.bus.addEventListener("lang", () => { help.textContent = words().select; render(); });
      import("/ui/trace-view.js").then(module => { traceView = module.renderTraceView; render(); })
        .catch(() => { traceFailed = true; render(); });
      render();
    },
    load: refresh,
    tick: refresh,
  });
})();
