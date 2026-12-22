"""Several calls in one, and what the hub checks around each: against a real app over HTTP that keeps a pantry."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from hoard_link.hub import call_check, call_many, mcp, tools
from hoard_link.hub.core import Hub

TOOLS = [
    {"name": "order_read", "description": "Read an order", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "pantry_set", "description": "Add to the pantry",
     "inputSchema": {"type": "object", "properties": {"item": {"type": "string"}, "qty": {"type": "number"}, "expires": {"type": "string"}}, "required": ["item"]}},
    {"name": "agenda_send", "description": "Send to the calendar", "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}}},
    {"name": "job_get", "description": "A job", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}},
    {"name": "free", "description": "Takes anything", "inputSchema": {"type": "object", "properties": {"a": {}}, "additionalProperties": True}},
]


class _Pantry(BaseHTTPRequestHandler):
    kept: dict[str, Any] = {}
    calls: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = TOOLS

    def log_message(self, *a: Any) -> None:
        pass

    def _send(self, code: int, out: Any) -> None:
        data = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200, {"tools": _Pantry.tools}) if self.path == "/api/agent/tools" else self._send(404, {"error": "no"})

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        tool, args = body.get("tool"), body.get("arguments") or {}
        _Pantry.calls.append({"tool": tool, "arguments": args, "reason": body.get("reason"), "agent": self.headers.get("X-Agent-Id")})
        if tool == "order_read":
            return self._send(200, {"ok": True, "result": {"id": 7, "empty": "", "nothing": None, "lines": [{"item": "eggs", "qty": 12}, {"item": "rice", "qty": 2}]}})
        if tool == "pantry_set":
            if args.get("item") == "glass":
                return self._send(400, {"error": "glass is not food", "code": "not_food"})
            _Pantry.kept[args["item"]] = args.get("qty", 1)
            return self._send(200, {"ok": True, "result": {"item": args["item"], "qty": args.get("qty", 1), "note": "x" * 5000}})
        if tool in ("agenda_send", "job_get"):
            return self._send(200, {"ok": True, "result": {"status": "failed", "code": "missing_project", "error": "Choose a project first"}})
        if tool not in {t["name"] for t in _Pantry.tools}:
            return self._send(404, {"error": f"Unknown tool: {tool}"})
        return self._send(200, {"ok": True, "result": args})


@pytest.fixture
def hub(tmp_path, monkeypatch):
    _Pantry.kept, _Pantry.calls, _Pantry.tools = {}, [], TOOLS
    call_check._kept.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Pantry)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    token = tmp_path / "tok"
    token.write_text("t", encoding="utf-8")
    app = SimpleNamespace(id="cook", url=f"http://127.0.0.1:{srv.server_address[1]}", token_file=str(token), port=srv.server_address[1], family={}, name="Cook")
    hub = Hub.__new__(Hub)
    monkeypatch.setattr(hub, "get", lambda app_id: app if app_id == "cook" else None)
    monkeypatch.setattr(hub, "facet", lambda _name: None)
    monkeypatch.setattr(hub, "_safe_emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(hub, "app_tools", lambda app_id: __import__("hoard_link.hub.contract", fromlist=["x"]).app_tools(app))
    monkeypatch.setattr(hub, "facets", [], raising=False)
    monkeypatch.setattr(hub, "config", SimpleNamespace(isolated=False), raising=False)
    yield hub
    srv.shutdown()
    srv.server_close()


def many(hub, *calls, **kw):
    return tools.call(hub, "hub_call_many", {"calls": list(calls), "reason": "Put the order away", **kw}, agent="tester", session="s1")


def test_an_order_goes_to_the_pantry_in_one_call(hub):
    out = many(hub, {"app": "cook", "tool": "order_read", "id": "order", "arguments": {"text": "12 eggs"}},
               {"app": "cook", "tool": "pantry_set", "each": "$order.lines"},
               {"app": "cook", "tool": "pantry_set", "arguments": {"item": "Order ${1.id}, ${order.lines.0.item}", "qty": "$1.lines.1.qty"}})
    assert _Pantry.kept == {"eggs": 12, "rice": 2, "Order 7, eggs": 2}
    assert out["ok"] is True and out["done"] == 4 and "failed" not in out and "note" not in out
    assert out["calls"][0] == {"n": 1, "id": "order", "tool": "cook.order_read", "ok": True, "result": {"id": 7, "lines": [{"item": "eggs", "qty": 12}, {"item": "rice", "qty": 2}]}}
    assert out["calls"][1]["times"] == 2 and "trimmed" not in out                                     # what fits is not cut
    assert {(c["reason"], c["agent"]) for c in _Pantry.calls} == {("Put the order away", "tester")}


def test_what_fails_does_not_stop_the_rest_and_says_what_was_left(hub):
    out = many(hub, {"app": "cook", "tool": "pantry_set", "id": "bad", "arguments": {"item": "glass"}},
               {"app": "cook", "tool": "pantry_set", "arguments": {"item": "$bad.item"}},
               {"app": "cook", "tool": "pantry_set", "arguments": {"item": "milk"}, "keep": ["item", "colour"]},
               {"app": "cook", "tool": "pantry_set", "each": [{"item": "tea"}, {"item": "glass"}, {"item": "salt"}]},
               {"app": "cook", "tool": "pantry_set", "arguments": {"item": "$3.colour"}})
    assert _Pantry.kept == {"milk": 1, "tea": 1, "salt": 1}
    first, second, third, fourth, fifth = out["calls"]
    assert first["ok"] is False and first["code"] == "not_food" and "result" not in first
    assert second["skipped"] == "it uses call bad, which was not done"
    assert third["result"] == {"item": "milk", "missing": ["colour: there is no colour; there is item, qty, note"]}
    assert fourth["ok"] is False and fourth["times"] == 3 and fourth["failed"][0]["element"] == 1 and len(fourth["result"]) == 2
    assert "there is no colour" in fifth["skipped"]
    assert (out["done"], out["failed"], out["skipped"]) == (3, 2, 2) and out["ok"] is True and "repeat only the rest" in out["note"]


def test_answers_are_short_and_a_wrong_field_is_not_worth_another_call():
    names = {"rows": [{"name": f"tool_{n}", "text": "x" * 400, "empty": None} for n in range(200)]}

    def send(tool, args):
        return {"ok": True, "small": 1} if tool == "hub_small" else {"ok": True, **names}
    out = call_many.run({"calls": [{"tool": "hub_small"}, {"tool": "hub_long"}, {"tool": "hub_long", "keep": ["rows.*.name"]}, {"tool": "hub_small", "keep": ["big"]}]}, send)
    small, long, kept, wrong = (c["result"] for c in out["calls"])
    assert small == {"ok": True, "small": 1} and len(kept["rows.*.name"]) == 200 and "trimmed" in out
    assert long["rows"][-1].startswith("… +") and "empty" not in long["rows"][0] and 5000 < len(json.dumps(out, ensure_ascii=False)) < 17_000
    assert wrong == {"missing": ["big: there is no big; there is ok, small"], "answer": {"ok": True, "small": 1}}
    whole = call_many.run({"calls": [{"tool": "hub_long"}], "full": True}, send)
    assert whole["calls"][0]["result"]["rows"][199] == names["rows"][199] and "trimmed" not in whole
    assert sum(call_many.shares([10, 5000, 90_000, 90_000], 16_000)) == 16_000 and call_many.shares([10, 20], 100) == [10, 20]


def test_stop_ends_there(hub):
    out = many(hub, {"app": "cook", "tool": "pantry_set", "arguments": {"item": "glass"}}, {"app": "cook", "tool": "pantry_set", "arguments": {"item": "milk"}}, stop=True)
    assert _Pantry.kept == {} and out["calls"][1]["skipped"] == "stopped at call 1"


def test_an_argument_that_does_not_exist_changes_nothing(hub):
    alone = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "pantry_set", "arguments": {"item": "eggs", "quantity": 12}}, agent="tester")
    assert alone["ok"] is False and alone["code"] == "unknown_arguments" and alone["did_you_mean"] == {"quantity": "qty"} and alone["takes"] == ["expires", "item", "qty"]
    assert _Pantry.calls == [] and _Pantry.kept == {}
    out = many(hub, {"app": "cook", "tool": "pantry_set", "arguments": {"item": "eggs", "quantity": 12}})
    assert out["calls"][0]["did_you_mean"] == {"quantity": "qty"} and _Pantry.kept == {}
    sent = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "pantry_set", "arguments": {"item": "eggs", "quantity": 12, "_as_is": True}}, agent="tester")
    assert sent["ok"] is True and _Pantry.calls[-1]["arguments"] == {"item": "eggs", "quantity": 12}
    read = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "order_read", "arguments": {"text": "x", "wait_seconds": 5}}, agent="tester")
    assert read["ok"] is True and "wait_seconds" in read["notes"][0]                                  # reading goes on, and says it
    assert tools.call(hub, "hub_call_app", {"app": "cook", "tool": "free", "arguments": {"a": 1, "b": 2}}, agent="tester")["result"] == {"a": 1, "b": 2}


def test_a_tool_that_does_not_exist_names_the_near_ones(hub):
    out = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "set_pantry", "arguments": {"item": "eggs"}}, agent="tester")
    assert out["ok"] is False and out["code"] == "unknown_tool" and out["did_you_mean"] == ["pantry_set"]
    assert many(hub, {"app": "cook", "tool": "orders_read"})["calls"][0]["did_you_mean"] == ["order_read"]
    assert call_check.nearest_tools("list_deadlines", ["deadlines_list", "deadline_add", "doc_list", "folder_scan"])[0] == "deadlines_list"
    assert call_check.nearest_tools("weather", ["deadlines_list", "folder_scan"]) == []


def test_an_app_that_learned_an_argument_is_not_refused_from_memory(hub):
    assert tools.call(hub, "hub_call_app", {"app": "cook", "tool": "pantry_set", "arguments": {"item": "eggs"}}, agent="tester")["ok"]
    _Pantry.tools = [{**t, "inputSchema": {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "place": {"type": "string"}}}} if t["name"] == "pantry_set" else t for t in TOOLS]
    assert tools.call(hub, "hub_call_app", {"app": "cook", "tool": "pantry_set", "arguments": {"item": "eggs", "place": "fridge"}}, agent="tester")["ok"]


def test_ok_outside_means_done_inside(hub):
    sent = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "agenda_send", "arguments": {"title": "x"}}, agent="tester")
    assert sent["ok"] is False and sent["code"] == "missing_project" and sent["error"] == "Choose a project first" and sent["result"]["status"] == "failed"
    asked = tools.call(hub, "hub_call_app", {"app": "cook", "tool": "job_get", "arguments": {"id": "1"}}, agent="tester")
    assert asked["ok"] is True and asked["result"]["status"] == "failed"                             # the job failed; asking for it did not


def test_references_and_prices():
    sent: list[Any] = []

    def send(tool, args):
        sent.append((tool, args))
        return {"ok": True, "id": 3, "rows": [{"id": 1}, {"id": 2}], "price": "$each.secret"}
    out = call_many.run({"calls": [
        {"tool": "hub_a"}, {"tool": "hub_b", "arguments": {"ids": "$1.rows.*.id", "text": "It costs $5.99 or $1.50, not ${last.id}", "deep": [{"x": "$last.rows.1.id"}]}},
        {"tool": "hub_c", "arguments": {"id": "$each.id"}, "each": "$1.rows"}, {"tool": "hub_d", "arguments": {"p": "$1.price"}},
        {"tool": "hub_e", "each": [1, 2]}, {"tool": "hub_lifecycle"}, {"tool": "hub_call_many", "arguments": {"calls": []}}, {"tool": "x", "arguments": {"a": "$nobody.id"}}]}, send)
    assert sent[1][1] == {"ids": [1, 2], "text": "It costs $5.99 or $1.50, not 3", "deep": [{"x": 2}]}
    assert [a for t, a in sent if t == "hub_c"] == [{"id": 1}, {"id": 2}]
    assert ("hub_d", {"p": "$each.secret"}) in sent                                                   # what an app answered is never read as a reference
    assert "$each" in out["calls"][4]["failed"][0]["error"] and [t for t, _ in sent] == ["hub_a", "hub_b", "hub_c", "hub_c", "hub_d"]
    assert "cannot go inside" in out["calls"][5]["error"] and "cannot go inside" in out["calls"][6]["error"] and "no earlier call is called nobody" in out["calls"][7]["skipped"]
    assert call_many.run({"calls": []}, send)["code"] == "bad_calls" and call_many.run({"calls": [{"app": "cook"}]}, send)["code"] == "bad_calls"


def test_the_common_time_and_the_mode_reach_every_call():
    clock = iter([0.0, 1.0, 50.0, 400.0, 400.0])
    sent: list[Any] = []
    out = call_many.run({"calls": [{"app": "a", "tool": "t"}] * 3, "timeout_s": 100, "_mode": "propose", "proposal": "p1"},
                        lambda tool, args: sent.append(args) or {"ok": True, "result": {"id": 1}}, clock=lambda: next(clock))
    assert [a["timeout_s"] for a in sent] == [99.0, 50.0] and all(a["mode"] == "propose" and a["proposal"] == "p1" for a in sent)
    assert out["calls"][2]["skipped"] == "there was no time left" and out["skipped"] == 1


def test_the_bridge_waits_for_the_whole_batch(monkeypatch):
    waits = []
    monkeypatch.setattr(mcp, "_ensure_hub", lambda: True)
    monkeypatch.setattr(mcp, "_request", lambda method, path, body=None, timeout=0, **kw: waits.append(timeout) or (200, {"ok": True, "result": {"ok": True}}))
    for args in ({"calls": [{"tool": "x"}], "timeout_s": 600}, {"calls": [{"tool": "x"}]}):
        mcp.handle({"id": 1, "method": "tools/call", "params": {"name": "hub_call_many", "arguments": args}})
    assert waits == [620.0, 320.0]
    assert any(t["name"] == "hub_call_many" for t in tools.catalogue())


@pytest.mark.parametrize("given,known,meant", [
    ("quantity", {"item", "qty"}, "qty"), ("doc", {"doc_id", "title"}, "doc_id"), ("Title", {"title"}, "title"), ("expiry", {"expires"}, "expires"),
    ("categry", {"category"}, "category"), ("colour", {"item", "qty"}, "")])
def test_the_nearest_name(given, known, meant):
    assert call_check.nearest(given, known) == meant
