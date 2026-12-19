import pytest
from pathlib import Path
from types import SimpleNamespace

from hoard_link import trace
from hoard_link.hub import tools
from hoard_link.hub.events import EventLog
from hoard_link.hub.trace_graph import TraceGraphFacet

from ._hub_fakes import http, make_hub, serve


def span(ident, ms, *, trace_id=1, caller="writer", callee="reader", parent=None, kind="call", outcome="ok"):
    operation = "lookup" if kind == "call" else kind
    return trace.Span(f"{trace_id:032x}", f"{ident:032x}", f"{parent:032x}" if parent else None,
                      caller, callee, operation, trace.LABELS[kind], 3600, ms, outcome).record()


@pytest.fixture
def clocked():
    now = [3600]
    log = EventLog(None, now=lambda: now[0], trace_tools=lambda _: {"lookup"},
                   trace_settings={"max_per_minute": 6000})
    facet = TraceGraphFacet(SimpleNamespace(events=log, apps=[
        SimpleNamespace(id="reader", name="Reader"),
        SimpleNamespace(id="writer", name="Writer"),
    ]))
    try:
        yield now, log, facet
    finally:
        log.close()


def test_metrics_use_receipt_window_and_keep_telemetered_stages_in_details(clocked):
    now, log, facet = clocked
    log.emit_trace_spans([span(1, 999, trace_id=2)], source="writer")
    log.emit("hub.call", {"text": "not trace data"})
    now[0] += 20 * 60
    first = span(2, 1, outcome="fallback")
    log.emit_trace_spans([first, first, span(3, 7, outcome="error"), span(4, 20, outcome="timeout"),
                          span(5, 100, kind="transcribe"),
                          span(6, 300, callee="writer", parent=2, kind="understand"),
                          span(7, 400, kind="stage", parent=2)], source="writer")
    result = facet.snapshot(5, "writer", "reader")
    assert result["as_of"] == now[0] and result["apps"] == {"reader": "Reader", "writer": "Writer"}
    assert result["edges"] == [{"caller": "writer", "callee": "reader", "calls": 4, "p50_ms": 7,
                                 "p95_ms": 100, "errors": 2, "error_rate": 0.5}]
    assert [row["span_id"] for row in result["traces"][0]["spans"]] == [f"{i:032x}" for i in range(7, 1, -1)]
    assert facet.snapshot(15)["edges"][0]["calls"] == 4
    assert facet.snapshot(60)["edges"][0]["calls"] == 5
    now[0] += 301
    assert facet.snapshot(5)["edges"] == []


def test_recent_traces_are_distinct_and_graph_reads_past_bus_query_limit(clocked):
    _, log, facet = clocked
    for start in range(1, 2081, trace.BATCH_LIMIT):
        log.emit_trace_spans([span(i, i, trace_id=i) for i in range(start, start + trace.BATCH_LIMIT)], source="writer")
    result = facet.snapshot(5, "writer", "reader")
    assert result["edges"][0]["calls"] == 2080
    assert [row["trace_id"] for row in result["traces"]] == [f"{i:032x}" for i in range(2080, 2075, -1)]


def test_http_and_agent_tool_only_read_retained_bus(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, [])
    server = serve(hub)
    url = hub.config.url.rstrip("/") + "/api/trace/graph"

    def forbidden(*args, **kwargs):
        pytest.fail("The trace reader contacted a Hoard")

    monkeypatch.setattr(hub, "app_tools", forbidden)
    monkeypatch.setattr(hub, "call_app", forbidden)
    try:
        hub.events.emit_trace_spans([span(9, 12, caller="ui", callee="hub")], source="hub")
        status, body = http(url)
        assert status == 200 and body["window_minutes"] == 15 and not body["traces"]
        assert body["edges"][0]["caller"] == "ui"
        assert body["edges"][0]["callee"] == "hub"
        for args in ("?window_minutes=oops", "?window_minutes=20", "?caller=ui", "?caller=ui&callee=bad%20id"):
            assert http(url + args)[0] == 400
        result = tools.call(hub, "hub_trace_graph", {"window_minutes": 5, "caller": "ui", "callee": "hub"})
        assert result["traces"][0]["spans"][0]["duration_ms"] == 12
        assert next(tool for tool in tools.all_tools() if tool["name"] == "hub_trace_graph")["annotations"]["readOnlyHint"]
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_packaged_timeline_matches_shared_component():
    root = Path(__file__).resolve().parents[2]
    for file in ("trace-view.js", "trace-view.css"):
        assert (root / "hoard_link" / "hub" / "ui" / file).read_bytes() == (root / "js" / "hoard-commons" / file).read_bytes()
