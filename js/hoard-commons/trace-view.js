// Read-only browser component for the Hub's hoard.trace/v1 spans.
export const TRACE_VERSION = "hoard.trace/v1";

const ID = /^[a-f0-9]{32}$/;
const ROOT_PARENT = "0".repeat(32);
const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}(?![\s\S])/;
const STAGES = new Map([
  ["transcribe", ["Transcribir", "Transcribe"]], ["understand", ["Entender", "Understand"]],
  ["speak", ["Hablar", "Speak"]], ["execute", ["Ejecutar", "Execute"]],
]);
const VITRUVIUS_VOICE_STAGES = new Map([
  ["voice.turn", ["Turno de voz", "Voice turn"]],
  ["voice.cut", ["Corte", "End of turn"]],
  ["voice.upload", ["Subida de audio", "Audio upload"]],
  ["voice.transcribe", ["Transcripción", "Transcription"]],
  ["voice.transcribe_reserve", ["Transcripción de reserva", "Fallback transcription"]],
  ["voice.understand", ["Interpretación", "Interpretation"]],
  ["voice.local_understand", ["Análisis local", "Local parsing"]],
  ["voice.speak", ["Primer audio", "First audio"]],
  ["voice.cache", ["Lectura de caché", "Cache read"]],
  ["voice.execute", ["Ejecutar", "Execute"]],
]);
const TOOL_LABEL = ["Llamada a herramienta", "Tool call"];
const LABELS = new Map([...STAGES.values(), TOOL_LABEL, ["Etapa", "Stage"]]);
const COPY = {
  es: { title: "Traza de llamadas", empty: "No hay tramos para esta traza.",
    start: "Inicio", duration: "Duración", model: "Modelo", engine: "Motor", parent: "Tramo padre",
    outside: "fuera de esta lista", fallbackUsed: "Proveedor de reserva",
    unknownApp: "Desconocido", unknownOperation: "Operación desconocida",
    outcomes: { ok: "Correcto", error: "Error", fallback: "Reserva", cancelled: "Cancelado", timeout: "Tiempo agotado" } },
  en: { title: "Call trace", empty: "No spans for this trace.",
    start: "Start", duration: "Duration", model: "Model", engine: "Engine", parent: "Parent span",
    outside: "outside this list", fallbackUsed: "Fallback provider",
    unknownApp: "Unknown", unknownOperation: "Unknown operation",
    outcomes: { ok: "OK", error: "Error", fallback: "Fallback", cancelled: "Cancelled", timeout: "Timed out" } },
};
const OUTCOMES = new Set(Object.keys(COPY.en.outcomes));

const isId = (value) => typeof value === "string" && value.length === 32 && value !== ROOT_PARENT && ID.test(value);
const isName = (value) => typeof value === "string" && NAME.test(value);
const isTime = (value) => typeof value === "number" && value >= 0 && value <= 1e15;

function catalogName(names, id) {
  const name = isName(id) ? names?.get(id) : null;
  return typeof name === "string" && name.trim() ? name : null;
}

/** Project one trace using names from a catalog supplied separately by the host. */
export function traceTimeline(traceId, records, { catalog } = {}) {
  const spans = new Map();
  if (isId(traceId) && Array.isArray(records)) {
    for (const record of records) {
      const span = record?.type === "trace.span" ? record.data : record;
      if (span?.version !== TRACE_VERSION || span.trace_id !== traceId || !isId(span.span_id) ||
          (span.parent_id !== null && !isId(span.parent_id)) ||
          ![span.caller, span.callee, span.operation].every(isName) ||
          !LABELS.has(span.label_es) || LABELS.get(span.label_es) !== span.label_en ||
          !isTime(span.started_at) || !isTime(span.duration_ms) || !OUTCOMES.has(span.outcome)) continue;
      const stage = STAGES.get(span.operation)
        ?? (span.caller === "vitruvius" ? VITRUVIUS_VOICE_STAGES.get(span.operation) : undefined);
      const operation = stage ? span.operation : catalogName(catalog?.operations, span.operation);
      const [label_es, label_en] = stage ?? (operation ? TOOL_LABEL : [null, null]);

      const detail = {};
      const model = catalogName(catalog?.models, span.detail?.model);
      const engine = catalogName(catalog?.engines, span.detail?.engine);
      if (model) detail.model = model;
      if (engine) detail.engine = engine;
      const gpu = span.detail?.gpu;
      if (Number.isInteger(gpu) && gpu >= 0 && gpu <= 255) detail.gpu = gpu;
      if (span.detail?.fallback === true) detail.fallback = true;
      spans.set(span.span_id, {
        span_id: span.span_id, parent_id: span.parent_id,
        caller: catalogName(catalog?.apps, span.caller), callee: catalogName(catalog?.apps, span.callee),
        operation, label_es, label_en,
        started_at: span.started_at, duration_ms: span.duration_ms, outcome: span.outcome, detail,
      });
    }
  }

  const chronological = [...spans.values()].sort((a, b) => a.started_at - b.started_at);
  const first = chronological[0]?.started_at ?? 0;
  let elapsedMs = 0;
  for (const span of chronological) {
    span.offsetMs = (span.started_at - first) * 1000;
    elapsedMs = Math.max(elapsedMs, span.offsetMs + span.duration_ms);
  }
  return { traceId: isId(traceId) ? traceId : null, elapsedMs, spans: chronological };
}

function element(document, tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Replace the host content with an accessible chronological list and duration bars. */
export function renderTraceView(host, traceId, records, { lang, catalog } = {}) {
  const document = host.ownerDocument;
  const language = /^en(?:-|$)/i.test(lang ?? document.documentElement.lang) ? "en" : "es";
  const words = COPY[language];
  const timeline = traceTimeline(traceId, records, { catalog });
  const format = new Intl.NumberFormat(language === "en" ? "en-GB" : "es-ES", { maximumFractionDigits: 1 });
  const ms = (number) => `${format.format(number)} ms`;

  const view = element(document, "section", "hoard-trace");
  view.lang = language;
  view.setAttribute("aria-label", words.title);
  const header = element(document, "header", "hoard-trace__header");
  header.append(element(document, "h2", "hoard-trace__heading", words.title));
  if (timeline.traceId) header.append(element(document, "code", "hoard-trace__id", timeline.traceId));
  view.append(header);

  if (!timeline.spans.length) {
    view.append(element(document, "p", "hoard-trace__empty", words.empty));
    host.replaceChildren(view);
    return view;
  }

  const byId = new Map(timeline.spans.map((span) => [span.span_id, span]));
  const list = element(document, "ol", "hoard-trace__list");
  list.setAttribute("role", "list");
  for (const span of timeline.spans) {
    const row = element(document, "li", "hoard-trace__row");
    const name = element(document, "div", "hoard-trace__name");
    name.append(element(document, "strong", "hoard-trace__label", span[`label_${language}`] ?? words.unknownOperation));
    if (span.operation) name.append(element(document, "code", "hoard-trace__operation", span.operation));
    const outcome = element(document, "span", "hoard-trace__outcome", words.outcomes[span.outcome]);
    outcome.dataset.outcome = span.outcome;
    const caller = span.caller ?? words.unknownApp;
    const callee = span.callee ?? words.unknownApp;
    const route = element(document, "p", "hoard-trace__route",
      language === "en" ? `${caller} to ${callee}` : `${caller} a ${callee}`);
    const times = element(document, "p", "hoard-trace__times",
      `${words.start} +${ms(span.offsetMs)} · ${words.duration} ${ms(span.duration_ms)}`);
    row.append(name, outcome, route, times);

    const { model, engine, gpu, fallback } = span.detail;
    const details = [];
    if (model) details.push(`${words.model} ${model}`);
    if (engine) details.push(`${words.engine} ${engine}`);
    if (gpu !== undefined) details.push(`GPU ${gpu}`);
    if (fallback && span.outcome !== "fallback") details.push(words.fallbackUsed);
    if (span.parent_id) {
      const parent = byId.get(span.parent_id);
      details.push(`${words.parent} ${parent ? parent.operation ?? words.unknownOperation : words.outside}`);
    }
    if (details.length) row.append(element(document, "p", "hoard-trace__detail", details.join(" · ")));

    const track = element(document, "div", "hoard-trace__track");
    track.setAttribute("aria-hidden", "true");
    const bar = element(document, "span", "hoard-trace__bar");
    const scale = timeline.elapsedMs || 1;
    bar.style.setProperty("--trace-start", `${span.offsetMs / scale * 100}%`);
    bar.style.setProperty("--trace-width", `${span.duration_ms / scale * 100}%`);
    track.append(bar);
    row.append(track);
    list.append(row);
  }
  view.append(list);
  host.replaceChildren(view);
  return view;
}
