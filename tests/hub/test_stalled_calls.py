"""Calls between apps that keep failing the same way stop, and resume when the app comes back."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from hoard_link.hub import actions
from hoard_link.hub import tools as hub_tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.stalled_calls import AFTER, StalledCallsFacet, app_away, call_key
from tests.hub.conftest import free_port, write_manifest

REFUSED = {"ok": False, "status": None, "error": "not reachable"}


class FakeHub:
    def __init__(self):
        self.emitted, self.sent, self.closed_by_person = [], [], False
        self.apps = {i: SimpleNamespace(id=i, name=n, url="http://127.0.0.1:9", port=9) for i, n in (
            ("kafka", "Kafka"), ("ledger", "Ledger"))}
        self.listeners = []
        self.events = SimpleNamespace(subscribe=lambda fn: (self.listeners.append(fn), lambda: self.listeners.remove(fn))[1])

    def get(self, app_id):
        return self.apps.get(app_id)

    def _safe_emit(self, kind, data):
        self.emitted.append((kind, data))

    def automation_blocked(self, _app):
        return self.closed_by_person

    def facet(self, name):
        if name != "notify":
            return None
        return SimpleNamespace(_lang=lambda: "es", send=lambda title, body="", **kw: self.sent.append((title, body, kw)))


@pytest.fixture
def box():
    hub = FakeHub()
    state = SimpleNamespace(now=1000.0, alive=False)
    facet = StalledCallsFacet(hub, clock=lambda: state.now, alive=lambda app: state.alive)
    facet.start()

    def call(app="kafka", tool="deadlines_list", args=None, caller="tantalus", res=REFUSED):
        facet._alive_at.clear()
        held = facet.admit(hub.get(app), tool, args or {}, caller)
        if held is None:
            facet.record(hub.get(app), tool, args or {}, caller, dict(res))
        return held
    return SimpleNamespace(hub=hub, facet=facet, state=state, call=call)


def test_a_closed_app_stops_receiving_calls_and_resumes_when_it_starts(box):
    real = 0
    for n in range(5400):
        box.state.now += 16
        if box.call(tool=f"tool_{n % 7}", args={"id": n}, caller=("tantalus", "rule:x", "ledger")[n % 3]) is None:
            real += 1
    assert real == AFTER
    held = box.call()
    assert held["code"] == "app_away" and held["status"] is None and held["checks_itself"] and held["fix"] == "hub_start_app kafka"
    status = box.facet.status()
    assert status["count"] == 1 and status["avoided"] == 5400 - AFTER + 1
    assert len(box.hub.sent) == 1 and box.hub.sent[0][0] == "Kafka está cerrada"
    assert box.call(app="ledger", res={"ok": True, "status": 200}) is None, "another app is not affected"
    # The start event lifts it at once.
    box.hub.listeners[0]({"type": "hub.app.started", "data": {"app": "kafka"}})
    assert box.facet.status()["count"] == 0
    assert box.call(res={"ok": True, "status": 200}) is None
    assert [k for k, _ in box.hub.emitted] == ["hub.calls.stopped", "hub.calls.resumed"]


def test_an_app_opened_outside_the_hub_is_noticed_by_the_next_call(box):
    for _ in range(AFTER):
        box.call()
    assert box.call() is not None
    box.state.alive = True
    assert box.call(res={"ok": True, "status": 200}) is None and box.facet.status()["count"] == 0


def test_a_port_that_answers_for_an_app_that_is_not_there(box):
    """A tunnel to another machine listens while the app behind it is closed."""
    for _ in range(AFTER):
        box.call()
    box.state.alive = True
    real = 0
    for _ in range(500):
        box.state.now += 10
        real += box.call() is None
    assert real <= 8, real
    assert box.call()["code"] == "app_away" and len(box.hub.sent) <= 3
    box.hub.listeners[0]({"type": "hub.app.started", "data": {"app": "kafka"}})
    assert box.call(res={"ok": True, "status": 200}) is None and box.facet.status()["count"] == 0


def test_no_notice_when_the_person_closed_it(box):
    box.hub.closed_by_person = True
    for _ in range(9):
        box.call()
    assert box.hub.sent == [] and box.facet.status()["count"] == 1


def test_the_same_failed_call_waits_longer_each_time_and_another_one_does_not(box):
    box.state.alive = True
    bad = {"ok": False, "status": 500, "error": "KeyError at 2026-12-21T10:00:00"}
    ran, start = [], box.state.now
    while box.state.now < start + 86400:
        box.state.now += 20
        if box.call(args={"id": 7, "since": box.state.now}, res=bad) is None:
            ran.append(box.state.now)
    gaps = [b - a for a, b in zip(ran, ran[1:])][AFTER - 1:]
    assert gaps == sorted(gaps) and gaps[-1] >= 7200 and len(ran) < 25
    assert box.call(args={"id": 7}, res=bad)["code"] == "repeated_failure"
    assert box.call(args={"id": 8}, res={"ok": True, "status": 200}) is None
    assert box.call(args={"id": 7}, caller="ui", res=bad) is None, "a person's own click always goes through"
    assert len(box.hub.sent) == 1
    held = box.facet.status()["held"][0]
    assert box.facet.handlers()["hub_stalled_retry"]({"id": held["id"]})["lifted"] == 1
    assert box.call(args={"id": 7}, res={"ok": True, "status": 200}) is None


def test_what_is_held_goes_through_again_when_the_app_is_updated_or_restarted_anywhere(box):
    box.state.alive = True
    facet, missing = box.facet, {"ok": False, "status": 404, "error": "unknown tool: proposal_list"}
    signs = {"tools": "old", "run": "c1|100"}
    facet._signs_of, facet._look = lambda app: signs, lambda app_id: None            # here it is looked at by hand

    def hold():
        for _ in range(AFTER):
            assert box.call(tool="proposal_list", caller="hub", res=missing) is None
        assert box.call(tool="proposal_list", caller="hub", res=missing)["code"] == "repeated_failure"
        assert not facet._look_now("kafka") and len(facet.attention()) == 1           # which one it failed against
    hold()
    assert not facet._look_now("kafka") and len(facet.attention()) == 1               # still the same one
    for now in (None, {"tools": "old"}, {}):                                          # not known, half known, away for a moment
        signs = now
        assert not facet._look_now("kafka") and len(facet.attention()) == 1
    signs = {"tools": "old", "run": "c1|100"}
    assert facet._look_now("kafka") and facet.attention() == []                       # it went away and is there again
    assert box.call(tool="proposal_list", caller="hub", res={"ok": True, "status": 200}) is None
    for other in ({"tools": "new", "run": "c1|100"}, {"tools": "new", "run": "c2|900"}):
        hold()
        signs = other
        assert facet._look_now("kafka") and facet.status()["count"] == 0
    assert box.hub.emitted[-1][0] == "hub.calls.resumed"


def test_what_counts_as_away_and_as_the_same_call():
    assert app_away(REFUSED) and app_away({"ok": False, "status": 409, "code": "not_running", "error": "x"})
    assert not app_away({"ok": False, "status": None, "transport": "timeout", "error": "timed out"})
    assert not app_away({"ok": False, "status": 404, "error": "no such note"})
    assert call_key("a", "b", "c", {"x": 1, "request_id": "q1"}) == call_key("a", "b", "c", {"request_id": "q2", "x": 1})
    assert call_key("a", "b", "c", {"x": 1}) != call_key("a", "b", "c", {"x": 2})


class Pong(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"ok": True, "tool": "ping", "result": {"pong": True}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_a_real_hub_holds_the_calls_of_a_closed_app_and_its_rules(tmp_path):
    port = free_port()
    write_manifest(tmp_path / "apps" / "kafka", "kafka", port, name="Kafka's Hoard")
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(tmp_path / "apps")], icon_dirs=[],
                        faustus_urls=[], jobs_enabled=False), gpu_fn=lambda: [])
    try:
        results = [hub.call_app("kafka", "ping", {"n": i}, caller="other") for i in range(6)]
        assert [bool(r.get("paused")) for r in results] == [False] * 3 + [True] * 3, results
        step = actions.run_one(hub, {"kind": "tool", "app": "kafka", "tool": "ping"}, {}, caller="rule:r1")
        assert step["skipped"] and "not running" in step["reason"]
        listed = hub_tools.call(hub, "hub_stalled_calls", {})
        assert listed["held"][0]["app_name"] == "Kafka's Hoard" and listed["held"][0]["callers"] == ["other"]
        server = HTTPServer(("127.0.0.1", port), Pong)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            hub.facet("stalled_calls")._alive_at.clear()
            assert hub.call_app("kafka", "ping", {"n": 9}, caller="other")["result"] == {"pong": True}
        finally:
            server.shutdown()
            server.server_close()
        assert hub_tools.call(hub, "hub_stalled_calls", {})["count"] == 0
    finally:
        hub.close()


class Versioned(Pong):
    """An app whose version of yesterday lacks a tool that the one of today has."""
    has = ["ping"]

    def _say(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._say(*((200, {"tools": [{"name": n, "inputSchema": {"type": "object", "properties": {}}} for n in self.has]}) if self.path == "/api/agent/tools" else (404, {"error": "Not found"})))

    def do_POST(self):
        tool = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}").get("tool")
        self._say(*((200, {"ok": True, "tool": tool, "result": {"proposals": []}}) if tool in self.has else (404, {"ok": False, "error": f"unknown tool: {tool}"})))


def test_a_real_hub_asks_again_by_itself_once_the_app_has_what_it_lacked(tmp_path):
    port = free_port()
    write_manifest(tmp_path / "apps" / "kafka", "kafka", port, name="Kafka's Hoard")
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(tmp_path / "apps")], icon_dirs=[],
                        faustus_urls=[], jobs_enabled=False), gpu_fn=lambda: [])
    now = type("Today", (Versioned,), {"has": ["ping"]})
    server = HTTPServer(("127.0.0.1", port), now)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    facet = hub.facet("stalled_calls")
    try:
        facet._look = lambda app_id: None                            # looked at by hand, not once a minute
        assert not any(hub.call_app("kafka", "proposal_list", {}, caller="hub")["ok"] for _ in range(AFTER))
        assert hub.call_app("kafka", "proposal_list", {}, caller="hub")["code"] == "repeated_failure"
        assert facet._look_now("kafka") is False and facet._look_now("kafka") is False and len(facet.attention()) == 1
        now.has = ["ping", "proposal_list"]                          # updated by somebody else: the Hub has not started it
        assert facet._look_now("kafka") is True and facet.attention() == []
        assert hub.call_app("kafka", "proposal_list", {}, caller="hub")["ok"]
    finally:
        hub.close()
        server.shutdown()
        server.server_close()


def test_what_is_held_is_one_line_of_what_is_wrong_now(box):
    for caller in ("tantalus", "ledger", "tantalus", "ledger"):
        box.call(caller=caller)
    (row,) = box.facet.attention()
    assert row["app"] == "kafka" and row["launchable"] and "act" not in row and row["text"]["es"].startswith("Está cerrada y ")
    box.hub.closed_by_person = True
    assert box.facet.attention() == []                      # the person closed it: nothing to say
    box.hub.closed_by_person = False
    box.facet.retry(app="kafka")
    assert box.facet.attention() == []
    broken = {"ok": False, "status": 500, "error": "no such column: due"}
    for _ in range(4):
        box.call(tool="deadlines_add", args={"title": "x"}, res=broken)
    (row,) = box.facet.attention()
    assert not row["launchable"] and row["act"]["path"] == "/api/stalled-calls/retry" and row["act"]["body"] == {"app": "kafka"}
    assert "no such column" in row["reason_text"]["es"]
    assert row["brief"]["es"].startswith("Kafka falla en lo que le pide ") and row["brief"]["es"].endswith(": volver a intentar")


def test_a_tool_an_app_does_not_have_asks_for_an_update_and_what_nobody_asks_for_is_no_fault(box):
    lacks = {"ok": False, "status": 404, "error": "Unknown tool: proposal_list"}
    for _ in range(3):
        box.call(tool="proposal_list", caller="hub", res=lacks)
    (row,) = box.facet.attention()
    assert row["brief"] == {"es": "Kafka no sabe hacer lo que le pide el Hub: actualízala", "en": "Kafka cannot do what the Hub asks of it: update it"} and "act" not in row
    box.state.now += 1700
    assert box.facet.attention()
    box.state.now += 200
    assert box.facet.attention() == [] and box.hub.emitted[-1][0] == "hub.calls.resumed"           # it has stopped asking
    for _ in range(3):
        box.call(caller="ledger")
    assert box.facet.attention()[0]["launchable"]
    box.state.now += 1900
    assert box.facet.attention() == []                                                            # closed, and nobody needs it now
