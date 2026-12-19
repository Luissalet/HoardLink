import io
import json
from types import SimpleNamespace

from hoard_link.hub import agent_routes, dojo, tools


def test_bridge_picks_active_placement_and_forwards_verified_transport_identity(monkeypatch):
    remote = "https://spark.example.test"
    state = {"location": "sparks", "urls": {"faustus": remote}}
    hub = SimpleNamespace(
        token="test-service-token", placement=SimpleNamespace(state=lambda: state),
        config=SimpleNamespace(person_profile={"id": "operator"}, faustus_urls=["http://127.0.0.1:7000"]),
    )
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def read(self):
            return '{"record":{"teacher_id":"teacher-one"},"undo":"token"}'

    class Opener:
        def open(self, request, timeout):
            requests.append((request.full_url, request.get_header("X-agent-id"),
                             request.get_header("Authorization"), request.get_method(), request.data))
            return Response()

    monkeypatch.setattr(dojo, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(dojo.where, "reachable", lambda urls: urls[0])
    tool = next(tool for tool in tools.all_tools() if tool["name"] == "hub_dojo")
    assert {"compare", "exam_key"} <= set(tool["inputSchema"]["properties"]["operation"]["enum"])
    arguments = {"operation": "mark", "arguments": {"teacher_id": "forged"}}
    assert dojo.call(hub, arguments, "teacher-one")["undo"] == "token"
    auth = ("teacher-one", "Bearer test-service-token")
    assert requests[0][:4] == (remote + "/api/dojo/marks", *auth, "POST")
    exam_id = "e" * 32
    pair = {"exam_id": exam_id, "attempt_ids": ["a" * 32, "b" * 32]}
    dojo.call(hub, {"operation": "compare", "arguments": pair}, "teacher-one")
    assert requests[1][:4] == (remote + "/api/dojo/compare", *auth, "POST")
    assert json.loads(requests[1][4]) == pair
    dojo.call(hub, {"operation": "exam_key", "arguments": {"exam_id": exam_id}}, "teacher-one")
    assert requests[2] == (f"{remote}/api/dojo/exams/{exam_id}/key", *auth, "GET", None)
    for invalid in ({}, {"exam_id": "../key"}, {"exam_id": 1}):
        assert dojo.call(hub, {"operation": "exam_key", "arguments": invalid}, "teacher-one")["ok"] is False
    assert dojo.call(hub, {"operation": "apply"}, "teacher-one")["ok"] is False
    assert dojo.call(hub, {"operation": "list"}, "operator")["ok"] is False
    assert dojo.call(hub, {"operation": "attempt", "arguments": {"attempt_id": "../marks"}}, "teacher-one")["ok"] is False
    state["location"] = "pc"
    assert dojo.call(hub, {"operation": "list"}, "teacher-one")["undo"] == "token"
    assert requests[-1][0] == "http://127.0.0.1:7000/api/dojo"
    state["job"] = {"running": True}
    assert dojo.call(hub, {"operation": "list"}, "teacher-one")["ok"] is False
    assert len(requests) == 4



def test_read_only_catalogue_and_agent_route(monkeypatch):
    hub = SimpleNamespace(
        token="fixture-token", config=SimpleNamespace(person_profile={"id": "operator"}),
        placement=SimpleNamespace(state=lambda: {
            "location": "sparks", "urls": {"faustus": "https://fixture.invalid"},
        }),
    )
    read_only = {
        tool["name"]: tool for tool in tools.all_tools()
        if tool.get("annotations", {}).get("readOnlyHint") is True
    }
    spec = read_only["hub_dojo_read"]
    assert "hub_dojo" not in read_only
    operations = set(spec["inputSchema"]["properties"]["operation"]["enum"])
    assert operations == {"list", "attempt", "compare", "exam_key", "summary"}
    assert agent_routes.describe("/api/agent/tools/hub_dojo_read") == spec

    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append((request.get_method(), request.full_url, request.data))
            assert request.get_header("X-agent-id") == "fixture-reader"
            assert request.get_header("Authorization") == "Bearer fixture-token"
            return io.StringIO('{"exams": 2}')

    monkeypatch.setattr(dojo, "build_opener", lambda *_: Opener())

    exam = "e" * 32
    attempt = "a" * 32
    pair = {"exam_id": exam, "attempt_ids": [attempt, "b" * 32]}
    for operation, arguments in (
        ("list", {}), ("attempt", {"attempt_id": attempt}),
        ("compare", pair), ("exam_key", {"exam_id": exam}), ("summary", {}),
    ):
        reply, status = agent_routes.invoke(
            hub, spec["name"], {"operation": operation, "arguments": arguments}, agent="fixture-reader",
        )
        assert status == 200
        assert reply["result"] == {"exams": 2}

    base = "https://fixture.invalid/api/dojo"
    assert calls == [
        ("GET", base, None), ("GET", f"{base}/attempts/{attempt}", None),
        ("POST", base + "/compare", json.dumps(pair).encode()),
        ("GET", f"{base}/exams/{exam}/key", None), ("GET", base + "/summary", None),
    ]

    def no_lookup(_hub):
        raise AssertionError("A rejected operation resolved the Dojo endpoint")

    monkeypatch.setattr(dojo, "_url", no_lookup)
    for operation in [*(dojo.OPERATIONS.keys() - operations), "apply", None, []]:
        reply, status = agent_routes.invoke(hub, spec["name"], {"operation": operation}, agent="fixture-reader")
        assert status == 400
        assert reply["result"]["code"] == "dojo_read_only"
    reply, status = agent_routes.invoke(hub, spec["name"], {"operation": "summary"}, agent="operator")
    assert status == 400 and not reply["ok"]
    assert len(calls) == len(operations)
