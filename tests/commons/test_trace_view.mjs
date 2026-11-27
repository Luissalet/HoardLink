import assert from "node:assert/strict";
import { test } from "node:test";
import { TRACE_VERSION, traceTimeline } from "../../js/hoard-commons/trace-view.js";

const traceId = "a".repeat(32);
const parentId = "b".repeat(32);
const childId = "c".repeat(32);
const root = {
  version: TRACE_VERSION, trace_id: traceId, span_id: parentId, parent_id: null,
  caller: "editor", callee: "runtime", operation: "reply",
  label_es: "Llamada a herramienta", label_en: "Tool call",
  started_at: 1_800_000_000, duration_ms: 400, outcome: "ok", detail: {},
};
const child = {
  ...root, span_id: childId, parent_id: parentId, operation: "speak", label_es: "Hablar", label_en: "Speak",
  started_at: root.started_at + .125, duration_ms: 375, outcome: "fallback",
  detail: { engine: "local-voice", model: "voice.1", gpu: 0, fallback: true },
};

test("sorts event envelopes and raw spans, groups by trace ID and measures a shared timeline", () => {
  const otherTrace = { ...root, trace_id: "d".repeat(32), duration_ms: 50_000 };
  const { spans, elapsedMs } = traceTimeline(traceId, [{ type: "trace.span", data: child }, otherTrace, root]);
  assert.deepEqual(spans.map((span) => [span.span_id, span.parent_id, span.offsetMs]), [
    [parentId, null, 0], [childId, parentId, 125],
  ]);
  assert.equal(elapsedMs, 500);
  assert.deepEqual(spans[1].detail, child.detail);
});

test("keeps the last valid span per ID across repeated event polls", () => {
  const updated = { ...child, duration_ms: 20, outcome: "timeout" };
  const invalid = { ...updated, outcome: "arbitrary" };
  const timeline = traceTimeline(traceId, [child, root, { type: "trace.span", data: updated }, invalid]);
  assert.equal(timeline.spans.length, 2);
  assert.equal(timeline.spans[1].outcome, "timeout");
  assert.equal(timeline.spans[1].duration_ms, 20);
  assert.equal(timeline.elapsedMs, 400);
});

test("projects only trace metadata and rejects non-contract labels, names and timestamps", () => {
  const privateText = "Private user text <img src=x>";
  const result = traceTimeline(traceId, [
    { ...root, arguments: { text: privateText }, result: privateText, message: privateText,
      detail: { model: privateText, engine: "synth", gpu: 256, error: privateText } },
    { ...child, label_en: privateText }, { ...child, operation: "bad\n" },
    { ...child, version: "hoard.trace/v2" }, { ...child, duration_ms: Infinity },
    { ...child, started_at: "1.5" }, { ...child, parent_id: "0".repeat(32) },
  ]);
  assert.equal(result.spans.length, 1);
  assert.deepEqual(result.spans[0].detail, { engine: "synth" });
  assert.doesNotMatch(JSON.stringify(result), /Private|arguments|result|message/);
});

test("returns an empty trace for invalid input and keeps zero durations and partial traces usable", () => {
  assert.deepEqual(traceTimeline("0".repeat(32), [root]), { traceId: null, elapsedMs: 0, spans: [] });
  assert.deepEqual(traceTimeline(traceId, null), { traceId, elapsedMs: 0, spans: [] });
  const { spans, elapsedMs } = traceTimeline(traceId, [{ ...child, duration_ms: 0 }]);
  assert.equal(spans[0].offsetMs, 0);
  assert.equal(spans[0].duration_ms, 0);
  assert.equal(spans[0].parent_id, parentId);
  assert.equal(elapsedMs, 0);
});
