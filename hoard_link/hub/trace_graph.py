"""Live, read-only call metrics projected from the retained trace bus."""

from collections import defaultdict
from math import ceil

from .. import trace
from .facets import Facet
from .trace_catalog import canonical_app

WINDOWS = (5, 15, 60)
RECENT_TRACES = 5
_CALL_LABEL = trace.LABELS["call"][1]
_REMOTE_STAGES = {trace.LABELS[key][1] for key in ("transcribe", "understand", "speak", "execute")}


def _connection(span):
    caller, callee = span["caller"], span["callee"]
    if span["label_en"] == _CALL_LABEL or (caller != callee and span["label_en"] in _REMOTE_STAGES):
        return caller, callee
    return None


def _project(spans, selected):
    """Find recent traces in receipt order and count each recorded span once."""
    groups = defaultdict(list)
    trace_ids = {}
    seen = set()
    unique = []
    for span in spans:
        trace_id = span["trace_id"]
        key = trace_id, span["span_id"]
        if key in seen:
            continue
        seen.add(key)
        if selected:
            unique.append(span)
        pair = _connection(span)
        if pair is None:
            continue
        groups[pair].append(span)
        if pair == selected and len(trace_ids) < RECENT_TRACES:
            trace_ids.setdefault(trace_id, [])

    for span in unique:
        if span["trace_id"] in trace_ids:
            trace_ids[span["trace_id"]].append(span)

    edges = []
    for (caller, callee), group in groups.items():
        times = sorted(span["duration_ms"] for span in group)
        count = len(times)
        errors = sum(span["outcome"] in ("error", "timeout") for span in group)
        edges.append({"caller": caller, "callee": callee, "calls": count,
                      "p50_ms": times[ceil(0.50 * count) - 1], "p95_ms": times[ceil(0.95 * count) - 1],
                      "errors": errors, "error_rate": errors / count})
    edges.sort(key=lambda edge: (-edge["calls"], edge["caller"], edge["callee"]))
    traces = [{"trace_id": ident, "spans": rows} for ident, rows in trace_ids.items()]
    return edges, traces


class TraceGraphFacet(Facet):
    id = "trace_graph"
    ui_scripts = ("trace_graph.js",)

    @classmethod
    def tools(cls):
        return [{
            "name": "hub_trace_graph",
            "description": "Read recent calls, p50/p95 and error rate from the local trace bus. Pass a caller and callee for their latest traces.",
            "inputSchema": {"type": "object", "properties": {
                "window_minutes": {"type": "integer", "enum": list(WINDOWS), "default": 15},
                "caller": {"type": "string"}, "callee": {"type": "string"},
            }, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        }]

    def handlers(self):
        return {"hub_trace_graph": lambda args: self.snapshot(**args)}

    def get(self, req):
        if req.path != "/api/trace/graph":
            return None
        minutes = req.q_int("window_minutes", 15)
        if req.q("window_minutes") not in (None, *map(str, WINDOWS)):
            minutes = 0
        return self.snapshot(minutes, req.q("caller"), req.q("callee"))

    def snapshot(self, window_minutes=15, caller=None, callee=None):
        if type(window_minutes) is not int or window_minutes not in WINDOWS:
            return {"ok": False, "status": 400, "error": "window_minutes must be 5, 15 or 60"}
        selected = None
        if caller is not None or callee is not None:
            if not (trace.is_name(caller) and trace.is_name(callee)):
                return {"ok": False, "status": 400, "error": "caller and callee must both be app IDs"}
            selected = canonical_app(caller), canonical_app(callee)

        as_of, spans = self.hub.events.trace_window(window_minutes * 60)
        edges, traces = _project(spans, selected)
        ids = {edge[key] for edge in edges for key in ("caller", "callee")}
        for item in traces:
            ids.update(span[key] for span in item["spans"] for key in ("caller", "callee"))
        names = {canonical_app(app.id): app.name for app in self.hub.apps}
        return {"ok": True, "as_of": as_of, "window_minutes": window_minutes, "edges": edges,
                "apps": {ident: names.get(ident, ident) for ident in sorted(ids)}, "traces": traces}
