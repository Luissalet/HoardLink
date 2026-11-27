"""Trace API and retention using the real HTTP handler and in-memory transports."""
from __future__ import annotations

from io import BytesIO
import json
from threading import Event, RLock
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from hoard_link import family, trace
from hoard_link.hub import contract
from hoard_link.hub.core import Hub
from hoard_link.hub.events import EventLog, TRACE_TTL
from hoard_link.hub.registry import App
from hoard_link.hub.server import _HubHandler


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
    hub.events = EventLog(None)
    hub._lock = RLock()
    token = tmp_path / "editor-token"
    token.write_text("editor-token", encoding="utf-8")
    app = App("editor", "Editor", "", "", EDITOR_URL, "/api/health", None, token_file=str(token))
    hub._apps = {"editor": app, "boltagon": App("boltagon", "Voice", "", "", EDITOR_URL, "/api/health", None)}
    hub.token_owner = {"caller-token": "caller", "editor-token": "editor"}.get
    hub.facet = lambda _: None
    hub._safe_emit = lambda *_: None
    try:
        yield hub
    finally:
        hub.events.close()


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
    app_row, row = memory_hub.events.query(type=trace.EVENT_TYPE)
    assert app_row["source"] == "caller" and app_row["data"] == parent.record()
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
    row, = memory_hub.events.query(type=trace.EVENT_TYPE)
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
    memory_hub.events.close()
    memory_hub.events = EventLog(None, trace_settings={"disabled_apps": ["EDITOR", "boltagon"]})
    assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
    # The requested id may be an alias for an opted-out registration.
    assert request(memory_hub, "/api/apps/cyrano/call", {"tool": "render"}, AUTH)[0] == 200
    assert calls == [None, None]
    assert memory_hub.events.query(type=trace.EVENT_TYPE) == []
    memory_hub.events.close()
    memory_hub.events = EventLog(None)

    def fail(*args, **kwargs):
        raise RuntimeError("trace storage failed")

    monkeypatch.setattr(memory_hub.events, "emit_trace_spans", fail)
    assert request(memory_hub, CALL_PATH, {"tool": "render"}, AUTH)[0] == 200
    assert calls[-1] is not None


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
