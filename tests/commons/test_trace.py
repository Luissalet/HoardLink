"""Trace context, schema and asynchronous export without a Hub listener."""
import asyncio
import json
from pathlib import Path
from threading import Event

import pytest

from hoard_link import family, trace


@pytest.fixture
def configured(tmp_path, monkeypatch):
    token = tmp_path / "fixture-token"
    token.write_text("demo-token", encoding="utf-8")
    monkeypatch.setenv("HOARD_TRACE", "1")
    monkeypatch.setattr(family, "_state", {**family.status(), "app": "test-suite", "token_file": str(token),
                                        "hub_url": "http://127.0.0.1:9", "enabled": True})
    return token


def test_nested_scopes_and_safe_schema(monkeypatch, configured):
    records = []
    monkeypatch.setattr(trace, "_exporter", type("Sink", (), {"enqueue": staticmethod(lambda _, row: records.append(row))})())
    with trace.incoming("a" * 32 + "/" + "b" * 32):
        with trace.span("understand", detail={"model": "local-q", "gpu": 1, "transcript": "PRIVATE"}) as parent:
            with trace.span("speak", detail={"engine": "invalid with prose", "fallback": True}) as child:
                assert trace.parse_header(trace.current_header()) == (child.trace_id, child.span_id)
                child.outcome = "fallback"
            assert trace.parse_header(trace.current_header()) == (parent.trace_id, parent.span_id)
    assert trace.current_header() is None
    assert (records[0]["trace_id"], records[0]["parent_id"]) == (parent.trace_id, parent.span_id)
    assert records[0]["detail"] == {"fallback": True}
    assert records[1]["detail"] == {"model": "local-q", "gpu": 1}
    assert records[1]["label_es"] == "Entender" and records[0]["label_en"] == "Speak"
    assert "PRIVATE" not in json.dumps(records)
    schema = json.loads((Path(trace.__file__).with_name("_data") / "trace-v1.schema.json").read_text("utf-8"))
    for record in records:
        assert set(record) == set(schema["required"])
        assert record["version"] == schema["properties"]["version"]["const"]
        trace.validate(record)
    with pytest.raises(ValueError, match="invalid hoard.trace"):
        trace.validate({**records[0], "label_es": "private free text"})


@pytest.mark.parametrize("exception,outcome", [(TimeoutError, "timeout"), (RuntimeError, "error"),
                                                (asyncio.CancelledError, "cancelled")])
def test_outcomes_do_not_copy_exceptions(monkeypatch, configured, exception, outcome):
    records = []
    monkeypatch.setattr(trace._exporter, "enqueue", lambda _, record: records.append(record))
    with pytest.raises(exception):
        with trace.span("execute"):
            raise exception("private failure")
    assert records[0]["outcome"] == outcome
    assert "private failure" not in json.dumps(records[0])


def test_exporter_batches_and_drops_hub_outage_without_blocking(configured, monkeypatch):
    sent, finished, release = Event(), Event(), Event()
    writes = []
    monkeypatch.setattr(trace, "_exporter", trace._Exporter())

    def unavailable(url, body, *, method, timeout, headers):
        writes.append((url, body, method, headers))
        sent.set()
        assert release.wait(2), "exporter remained blocked"
        finished.set()
        return None, None

    monkeypatch.setattr(trace, "fetch", unavailable)
    try:
        with trace.span("transcribe"):
            with trace.span("understand"):
                pass
        assert sent.wait(2)
        assert not finished.is_set()  # both caller scopes finished before the HTTP double did
        (url, body, method, headers), = writes
        assert url == "http://127.0.0.1:9" + trace.BATCH_PATH
        assert method == "POST" and headers == {"Authorization": "Bearer demo-token"}
        child, parent = body["spans"]
        assert child["parent_id"] == parent["span_id"]
        assert child["trace_id"] == parent["trace_id"]
    finally:
        release.set()
    assert finished.wait(2)


def test_local_switch_and_remote_targets_do_not_export_or_propagate(configured, monkeypatch):
    sent = []
    monkeypatch.setattr(trace._exporter, "enqueue", lambda _, record: sent.append(record))
    monkeypatch.setenv("HOARD_TRACE", "0")
    with trace.span("understand"):
        pass
    assert sent == []

    calls = []
    monkeypatch.setattr(family, "fetch", lambda url, body, **kwargs: (calls.append(kwargs["headers"]) or (None, None)))
    assert not family.call("editor", "render")["ok"]
    assert trace.HEADER not in calls[-1]

    monkeypatch.setenv("HOARD_TRACE", "1")
    monkeypatch.setitem(family._state, "hub_url", "https://remote.invalid")
    assert not family.call("editor", "render")["ok"]
    assert trace.HEADER not in calls[-1]
    monkeypatch.setattr(trace, "fetch", lambda *_a, **_kw: pytest.fail("unexpected remote trace"))
    trace._Exporter._send(("test-suite", "https://remote.invalid", str(configured)), [{}])


@pytest.mark.asyncio
async def test_fastapi_family_agent_middleware_binds_header_and_restores_context(monkeypatch):
    monkeypatch.setenv("HOARD_TRACE", "1")
    observed = []

    async def endpoint(*args):
        observed.append(trace.current_header())

    middleware = family._AgentCallsMiddleware(endpoint)
    header = f"{'a' * 32}/{'b' * 32}"
    scope = {"type": "http", "method": "POST", "path": "/api/agent/call",
             "headers": [(b"x-hoard-trace", header.encode())]}
    await middleware(scope, None, None)
    assert observed == [header]
    assert trace.current_header() is None
