"""Trace API and retention using the real HTTP handler and in-memory transports."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event, RLock
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from hoard_link import family, trace
from hoard_link.hub import contract, events
from hoard_link.hub.core import Hub
from hoard_link.hub.events import EventLog, TRACE_TTL
from hoard_link.hub.registry import App
from hoard_link.hub.server import _HubHandler
from hoard_link.hub.stream_trace import FIRST_FORWARD_OPERATION, STREAM_OPERATION, GatewayTrace


CALL_PATH = "/api/apps/editor/call"
HUB_URL = "http://127.0.0.1:55647"
EDITOR_URL = "http://127.0.0.1:55648"
PRIVATE = "private dictation and transaction 12345"
AUTH = {"Authorization": "Bearer caller-token"}


def request(hub, path, body, headers):
    handler = _HubHandler.__new__(_HubHandler)
    handler.command, handler.hub, handler.path = "POST", hub, path
    data = json.dumps(body).encode()
    handler.headers = {**headers, "Content-Length": str(len(data))}
    handler.rfile = BytesIO(data)
    handler._facet = lambda *_: False
    handler._mcp_relay = lambda: False
    handler.ui_sessions = SimpleNamespace(accepts=lambda _: False)
    output = []
    handler._json = lambda payload, status=200: output.append((status, payload))
    handler.do_POST()
    assert len(output) == 1
    return output[0]


@pytest.fixture
def memory_hub(tmp_path):
    hub = Hub.__new__(Hub)
    hub.config = SimpleNamespace(isolated=True, url=HUB_URL)
    hub._trace_catalogues = {}
    hub._lock = RLock()
    token = tmp_path / "editor-token"
    token.write_text("editor-token", encoding="utf-8")
    app = App("editor", "Editor", "", "", EDITOR_URL, "/api/health", None, token_file=str(token),
              family={"link_check": {"tools": ["render"]}})
    hub._apps = {"editor": app, "boltagon": App("boltagon", "Voice", "", "", EDITOR_URL, "/api/health", None),
                 "caller": App("caller", "Caller", "", "", HUB_URL, "/api/health", None)}
    hub.events = EventLog(None, trace_tools=hub._trace_tools)
    hub.token_owner = {"caller-token": "caller", "editor-token": "editor", "legacy-token": "cyrano"}.get
    hub.facet = lambda _: None
    hub._safe_emit = lambda *_: None
    try:
        yield hub
    finally:
        hub.events.close()


def trace_rows(bus, count):
    deadline = monotonic() + 3
    while True:
        rows = bus.query(type=trace.EVENT_TYPE, newest_first=False)
        if len(rows) >= count or monotonic() >= deadline:
            assert len(rows) == count
            return rows
        sleep(0.01)


def reset_bus(hub, **settings):
    hub.events.close()
    hub.events = EventLog(None, trace_settings=settings, trace_tools=hub._trace_tools)
    return hub.events


def sample(caller="caller", callee="editor", trace_id="a" * 32):
    with trace.incoming(f"{trace_id}/{trace.ROOT_PARENT}"), trace.measure(caller, callee, "render") as stage:
        pass
    return stage.record()


def test_family_header_reaches_the_real_proxy_and_provider(memory_hub, tmp_path, monkeypatch):
    called = []
    exported = Event()
    monkeypatch.setattr(trace, "_exporter", trace._Exporter())

    def app_transport(url, payload, token, timeout, headers):
        assert url == EDITOR_URL + "/api/agent/call"
        assert payload["arguments"] == {"text": PRIVATE}
        assert token == "editor-token"
        called.append(headers[trace.HEADER])
        return 200, {"answer": PRIVATE, "path": PRIVATE}

    def hub_transport(url, body, *, method, timeout, headers):
        assert url in (HUB_URL + CALL_PATH, HUB_URL + trace.BATCH_PATH) and method == "POST"
        reply = request(memory_hub, urlsplit(url).path, body, headers)
        if url.endswith(trace.BATCH_PATH):
            assert reply == (200, {"ok": True, "accepted": 1})
            exported.set()
        return reply

    token = tmp_path / "caller-token"
    token.write_text("caller-token", encoding="utf-8")
    monkeypatch.setattr(family, "_state", {**family.status(), "app": "caller", "hub_url": HUB_URL,
                                        "token_file": str(token), "enabled": True})
    monkeypatch.setenv("HOARD_TRACE", "1")
    monkeypatch.setattr(family, "fetch", hub_transport)
    monkeypatch.setattr(trace, "fetch", hub_transport)
    monkeypatch.setattr(contract, "_post", app_transport)
    with trace.span("execute", callee="editor") as parent:
        reply = family.call("editor", "render", {"text": PRIVATE})
    assert reply["ok"] and reply["result"]["answer"] == PRIVATE
    assert exported.wait(2)
    rows = trace_rows(memory_hub.events, 2)
    app_row = next(row for row in rows if row["source"] == "caller")
    row = next(row for row in rows if row["source"] == "hub")
    assert app_row["data"] == parent.record()
    data = row["data"]
    trace.validate(data)
    assert row["source"] == "hub"
    assert (data["trace_id"], data["parent_id"]) == (parent.trace_id, parent.span_id)
    assert (data["caller"], data["callee"], data["operation"], data["outcome"]) == ("caller", "editor", "render", "ok")
    assert called == [f"{data['trace_id']}/{data['span_id']}"]
    assert PRIVATE not in json.dumps(row)
    assert "arguments" not in data and "result" not in data and data["detail"] == {}
    assert trace.current_header() is None


@pytest.mark.parametrize("mode,outcome,status", [("legacy", "fallback", 200), ("timeout", "timeout", 502),
                                                 ("failure", "error", 409)])
def test_proxy_records_one_private_outcome_on_errors_and_fallback(memory_hub, monkeypatch, mode, outcome, status):
    attempts = []

    def respond(url, payload, token, timeout, headers):
        attempts.append((url, headers[trace.HEADER]))
        if mode == "legacy":
            return (404, {"detail": "Not Found"}) if url.endswith("/call") else (200, {"value": PRIVATE})
        if mode == "timeout":
            return None, {"error": PRIVATE, "transport": "timeout"}
        return 409, {"error": PRIVATE}

    monkeypatch.setattr(contract, "_post", respond)
    code, _ = request(memory_hub, CALL_PATH, {"tool": "render", "arguments": {"secret": PRIVATE}},
                      {**AUTH, trace.HEADER: PRIVATE})
    assert code == status
    row, = trace_rows(memory_hub.events, 1)
    data = row["data"]
    assert data["outcome"] == outcome and data["parent_id"] is None
    assert PRIVATE not in json.dumps(row)
    expected = f"{data['trace_id']}/{data['span_id']}"
    assert attempts[0] == (EDITOR_URL + "/api/agent/call", expected)
    if mode == "legacy":
        assert attempts[1] == (EDITOR_URL + "/api/agent/render", expected)
        assert data["detail"] == {"fallback": True}


def test_disabled_apps_and_bus_failure_leave_calls_working(memory_hub, monkeypatch):
    calls = []

    def respond(url, payload, token, timeout, headers):
        calls.append(headers.get(trace.HEADER))
        return 200, {"result": True}

    monkeypatch.setattr(contract, "_post", respond)
    reset_bus(memory_hub, disabled_apps=["EDITOR", "boltagon"])
    assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
    # The requested id may be an alias for an opted-out registration.
    assert request(memory_hub, "/api/apps/cyrano/call", {"tool": "render"}, AUTH)[0] == 200
    assert calls == [None, None]
    assert memory_hub.events.query(type=trace.EVENT_TYPE) == []
    reset_bus(memory_hub)
    failed = Event()

    def fail(*args, **kwargs):
        failed.set()
        raise RuntimeError("trace storage failed")

    monkeypatch.setattr(memory_hub.events, "emit_trace_spans", fail)
    assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
    assert calls[-1] is not None and failed.wait(2)
    deadline = monotonic() + 2
    while memory_hub.events.trace_queue_dropped == 0 and monotonic() < deadline:
        sleep(0.01)
    assert memory_hub.events.trace_queue_dropped == 1


def test_batch_and_single_ingress_authenticate_and_reject_private_data(memory_hub):
    row = sample()
    invalid = {**row, "detail": {"text": PRIVATE}}
    endpoint = trace.BATCH_PATH
    assert request(memory_hub, endpoint, {"spans": [row]}, {})[0] == 401
    assert request(memory_hub, endpoint, {"spans": [row, invalid]}, AUTH) == (
        400, {"ok": False, "error": "invalid hoard.trace/v1 span"})
    assert request(memory_hub, endpoint, {"spans": [{**row, "caller": "editor"}]}, AUTH)[0] == 400
    assert request(memory_hub, "/api/events",
                   {"type": "Trace.Span", "source": "editor", "data": {**row, "arguments": PRIVATE}}, AUTH)[0] == 400
    assert request(memory_hub, endpoint, {"spans": [row] * (trace.BATCH_LIMIT + 1)}, AUTH)[0] == 400
    assert memory_hub.events.count() == 0
    assert request(memory_hub, endpoint, {"spans": [row, sample()]}, AUTH) == (200, {"ok": True, "accepted": 2})
    code, emitted = request(memory_hub, "/api/events",
                            {"type": "Trace.Span", "source": "editor", "data": sample()}, AUTH)
    assert code == 200 and emitted["event"]["source"] == "caller"
    assert [event["source"] for event in memory_hub.events.query()] == ["caller"] * 3


def test_vitruvius_voice_stages_survive_authenticated_ingress_and_readback(memory_hub):
    hub = memory_hub
    hub._apps["vitruvius"] = App("vitruvius", "Vitruvius", "", "", HUB_URL, "/api/health", None)
    hub.token_owner = {"voice-token": "vitruvius", "caller-token": "caller"}.get
    operations = (
        "voice.turn", "voice.cut", "voice.upload", "voice.transcribe", "voice.transcribe_reserve",
        "voice.understand", "voice.local_understand", "voice.speak", "voice.cache", "voice.execute",
    )
    spans = [{**sample(caller="vitruvius", callee="vitruvius"), "operation": stage} for stage in operations]
    # A voice prefix does not let a client send its own arbitrary operation names.
    spans.append({**sample(caller="vitruvius", callee="vitruvius"), "operation": "voice.private_text"})
    assert request(hub, trace.BATCH_PATH, {"spans": spans}, {"Authorization": "Bearer voice-token"}) == (
        200, {"ok": True, "accepted": len(spans)},
    )
    assert request(hub, trace.BATCH_PATH, {"spans": [{**spans[1], "caller": "caller"}]}, AUTH) == (
        200, {"ok": True, "accepted": 1},
    )
    rows = trace_rows(hub.events, len(spans) + 1)
    assert [row["data"]["operation"] for row in rows] == [*operations, "unknown", "unknown"]
    assert all(row["data"]["detail"] == {} for row in rows)
    for row in rows:
        trace.validate(row["data"])


@pytest.mark.parametrize("gpu", [0, 0.0, 1, 1.0, 255, 255.0])
def test_integral_gpu_is_stored_as_an_integer_on_both_ingress_routes(memory_hub, gpu):
    row = {**sample(), "detail": {"gpu": gpu}}
    assert request(memory_hub, trace.BATCH_PATH, {"spans": [row]}, AUTH) == (
        200, {"ok": True, "accepted": 1},
    )
    code, reply = request(memory_hub, "/api/events", {"type": trace.EVENT_TYPE, "data": row}, AUTH)
    assert code == 200
    rows = trace_rows(memory_hub.events, 2)
    assert reply["event"] == rows[-1]
    for event in rows:
        value = event["data"]["detail"]["gpu"]
        assert type(value) is int and value == gpu


@pytest.mark.parametrize("gpu", [1.5, True, False, "1", None, -1, 256.0, float("inf"), float("nan")])
def test_invalid_gpu_rejects_the_entire_batch(memory_hub, gpu):
    invalid = {**sample(), "detail": {"gpu": gpu}}
    assert request(memory_hub, trace.BATCH_PATH, {"spans": [sample(), invalid]}, AUTH)[0] == 400
    assert request(memory_hub, "/api/events", {"type": trace.EVENT_TYPE, "data": invalid}, AUTH)[0] == 400
    assert memory_hub.events.count() == 0


def test_sampling_is_consistent_by_trace_and_capped_per_caller():
    when = [120.0]
    bus = EventLog(None, now=lambda: when[0], trace_settings={"sample_rate": 0.5, "max_per_minute": 1})
    try:
        accepted = sample(trace_id="1" * 32)
        assert bus.emit(trace.EVENT_TYPE, sample(trace_id="f" * 32), source="caller") is None
        assert bus.emit(trace.EVENT_TYPE, accepted, source="caller")
        assert bus.emit(trace.EVENT_TYPE, accepted, source="caller") is None
        assert bus.emit(trace.EVENT_TYPE, sample(caller="another-app", trace_id="1" * 32), source="another-app")
        when[0] += 60
        assert bus.emit(trace.EVENT_TYPE, accepted, source="caller")
        assert bus.count() == 3
    finally:
        bus.close()


def test_trace_retention_does_not_prune_other_events(tmp_path):
    path = str(tmp_path / "events.db")
    when = [100.0]
    bus = EventLog(path, keep=2, now=lambda: when[0])
    try:
        first = bus.emit("ordinary.hello", {"value": 1})
        old = bus.emit(trace.EVENT_TYPE, sample(), source="caller")
        second = bus.emit("ordinary.hello", {"value": 2})
        bus.prune()
        assert {event["id"] for event in bus.query()} == {first["id"], old["id"], second["id"]}
        when[0] += TRACE_TTL
        assert bus.get(old["id"]) is None
        assert bus.query(type="trace.span") == []
        current = bus.emit(trace.EVENT_TYPE, sample(), source="caller")
    finally:
        bus.close()
    when[0] += TRACE_TTL
    reopened = EventLog(path, now=lambda: when[0])
    try:
        assert reopened.last_id == current["id"]
        assert reopened.stats()["total"] == 2
        assert reopened.get(current["id"]) is None
    finally:
        reopened.close()


def test_running_hub_expires_traces_without_readers(monkeypatch):
    when = [100.0]
    bus = EventLog(None, now=lambda: when[0])
    expired = Event()
    try:
        bus.emit(trace.EVENT_TYPE, sample(), source="caller")
        expire = bus._expire_trace_locked

        def notify():
            expire()
            if when[0] == 100 + TRACE_TTL:
                expired.set()

        monkeypatch.setattr(bus, "_expire_trace_locked", notify)
        bus.start_trace_retention()
        with bus._cv:
            when[0] += TRACE_TTL
            bus._cv.notify_all()
        assert expired.wait(2)
        with bus._lock:
            assert bus._db.execute("SELECT COUNT(*) FROM events").fetchone() == (0,)
    finally:
        bus.close()


def test_rejected_names_cannot_become_proxy_operations(memory_hub, monkeypatch):
    private_names = ("fixture-token-4026-not-real", "DictadoPrivado", "grabacion-4026.wav")
    wire_names = []

    def provider(url, payload, token, timeout, headers):
        wire_names.append(payload["name"])
        return 404, {"error": "Unknown tool"}

    monkeypatch.setattr(contract, "_post", provider)
    for name in private_names:
        assert request(memory_hub, CALL_PATH, {"tool": name, "arguments": {"synthetic": PRIVATE}}, AUTH)[0] == 404
    assert wire_names == list(private_names)
    rows = trace_rows(memory_hub.events, len(private_names))
    assert [row["data"]["operation"] for row in rows] == ["unknown"] * len(private_names)
    assert all(name not in json.dumps(rows) for name in private_names)


def test_operations_use_declared_or_previously_read_catalogue(memory_hub, monkeypatch):
    def provider(url, payload, token, timeout, headers):
        return 200, {"answer": PRIVATE}

    monkeypatch.setattr(contract, "_post", provider)
    tool = {"name": "preview_render"}
    monkeypatch.setattr(contract, "app_tools", lambda app: {"ok": True, "tools": [tool]})
    assert request(memory_hub, CALL_PATH, {"tool": tool["name"]}, AUTH)[0] == 200
    trace_rows(memory_hub.events, 1)
    assert memory_hub.app_tools("editor")["tools"] == [tool]
    assert request(memory_hub, CALL_PATH, {"tool": tool["name"]}, AUTH)[0] == 200
    trace_rows(memory_hub.events, 2)
    memory_hub.get("editor").url = "http://127.0.0.1:55649"
    assert request(memory_hub, CALL_PATH, {"tool": tool["name"]}, AUTH)[0] == 200
    rows = trace_rows(memory_hub.events, 3)
    assert [row["data"]["operation"] for row in rows] == ["unknown", "preview_render", "unknown"]


def test_batch_uses_known_technical_metadata_and_stage_names(memory_hub):
    bus = reset_bus(memory_hub, catalog={"models": ["studio-model"]})
    private_model = "fixture-token-4026-not-real"
    private_engine = "grabacion-4026.wav"
    spoof = {**sample(callee="private-callee"), "operation": "PrivateDictation",
             "detail": {"model": private_model, "engine": private_engine, "gpu": 1}}
    with trace.measure("caller", "stt", "transcribe", detail={"model": "studio-model", "engine": "faster-whisper"}) as stage:
        pass
    code, reply = request(memory_hub, trace.BATCH_PATH, {"spans": [spoof, stage.record()]}, AUTH)
    assert (code, reply) == (200, {"ok": True, "accepted": 2})
    invalid, valid = trace_rows(bus, 2)
    assert invalid["data"]["operation"] == invalid["data"]["callee"] == "unknown"
    assert invalid["data"]["detail"] == {"model": "unknown", "engine": "unknown", "gpu": 1}
    assert valid["data"]["operation"] == "transcribe"
    assert valid["data"]["detail"] == {"model": "studio-model", "engine": "faster-whisper"}
    assert private_model not in json.dumps(invalid) and private_engine not in json.dumps(invalid)
    tainted = {**spoof, "arguments": {"text": PRIVATE}}
    assert request(memory_hub, trace.BATCH_PATH, {"spans": [tainted]}, AUTH)[0] == 400


@pytest.mark.parametrize("disabled", ["boltagon", "cyrano"])
def test_batch_and_single_exclude_both_sides_of_voice_alias(memory_hub, disabled):
    bus = reset_bus(memory_hub, disabled_apps=[disabled])
    assert memory_hub.get("cyrano").id == "boltagon"
    for ident in ("boltagon", "cyrano"):
        assert request(memory_hub, trace.BATCH_PATH, {"spans": [sample(callee=ident)]}, AUTH) == (
            200, {"ok": True, "accepted": 0})
        as_alias = {"Authorization": "Bearer legacy-token"}
        assert request(memory_hub, trace.BATCH_PATH, {"spans": [sample(caller=ident)]}, as_alias) == (
            200, {"ok": True, "accepted": 0})
        code, body = request(memory_hub, "/api/events", {"type": "trace.span", "data": sample(callee=ident)}, AUTH)
        assert code == 200 and body["event"] is None
    assert bus.query(type=trace.EVENT_TYPE) == []


def test_persisted_voice_alias_uses_the_canonical_identity(memory_hub):
    as_alias = {"Authorization": "Bearer legacy-token"}
    assert request(memory_hub, trace.BATCH_PATH, {"spans": [sample(caller="cyrano")]}, as_alias) == (
        200, {"ok": True, "accepted": 1})
    row, = trace_rows(memory_hub.events, 1)
    assert row["source"] == row["data"]["caller"] == "boltagon"


@pytest.mark.parametrize("phase", ["storage", "subscriber"])
def test_proxy_replies_while_trace_storage_or_subscriber_is_blocked(memory_hub, monkeypatch, phase):
    bus = memory_hub.events
    blocked, release = Event(), Event()
    monkeypatch.setattr(contract, "_post", lambda *_: (200, {"ok": True}))

    def wait_for_release():
        blocked.set()
        assert release.wait(4)

    if phase == "storage":
        original = bus.emit_trace_spans

        def delayed(*args, **kwargs):
            wait_for_release()
            return original(*args, **kwargs)

        monkeypatch.setattr(bus, "emit_trace_spans", delayed)
    else:
        bus.subscribe(lambda _: wait_for_release())

    with ThreadPoolExecutor(max_workers=1) as requests:
        future = requests.submit(request, memory_hub, CALL_PATH, {"tool": "render"}, AUTH)
        try:
            assert blocked.wait(2)
            assert future.result(timeout=1)[0] == 200
        finally:
            release.set()
    trace_rows(bus, 1)


def test_gateway_keeps_root_and_fixed_operations_when_merged_with_the_bus(memory_hub):
    bus = memory_hub.events
    root_id = "a" * 32
    gateway = GatewayTrace(f"{root_id}/{trace.ROOT_PARENT}", "caller", "editor")
    gateway.forwarded(monotonic())
    gateway.outcome = "ok"
    entered, release = Event(), Event()

    def slow_listener(_):
        entered.set()
        release.wait(4)

    bus.subscribe(slow_listener)
    with ThreadPoolExecutor(max_workers=1) as publisher:
        pending = publisher.submit(gateway.emit, bus)
        try:
            assert entered.wait(2)
            pending.result(timeout=1)
        finally:
            release.set()

    parent, child = (row["data"] for row in trace_rows(bus, 2))
    assert parent["trace_id"] == child["trace_id"] == root_id
    assert parent["operation"] == STREAM_OPERATION and parent["parent_id"] is None
    assert child["operation"] == FIRST_FORWARD_OPERATION and child["parent_id"] == parent["span_id"]
    assert request(memory_hub, trace.BATCH_PATH, {"spans": [parent]}, AUTH) == (
        200, {"ok": True, "accepted": 1},
    )
    assert trace_rows(bus, 3)[-1]["data"]["operation"] == "unknown"


def test_proxy_drops_on_a_full_trace_queue_and_counts_it(memory_hub, monkeypatch):
    monkeypatch.setattr(events, "TRACE_QUEUE_CAPACITY", 2)
    bus = reset_bus(memory_hub)
    blocked, release = Event(), Event()
    monkeypatch.setattr(contract, "_post", lambda *_: (200, {"ok": True}))

    def slow_listener(_):
        blocked.set()
        assert release.wait(4)

    bus.subscribe(slow_listener)
    try:
        assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
        assert blocked.wait(2)
        for _ in range(3):
            assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
        assert bus.stats()["trace_queue_dropped"] == 1
    finally:
        release.set()
    trace_rows(bus, 3)
