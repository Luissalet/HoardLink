"""Resumable errands (facet flows): steps in order through the Hub, results carried with {"$result": id}, the state
on disk, a cut-short errand resumed without sending twice, and a lost answer asked back from the receiver."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from hoard_link.hub import tools
from hoard_link.hub.flows import FlowsFacet, validate

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers

RO = {"type": "object"}


def _tool(name):
    return {"name": name, "inputSchema": RO}


class Receiver:
    """A receiver on the family delivery contract: same request_id, same answer; family_delivery_get says what it got."""

    def __init__(self, app_id, tool, kind, delivery=True):
        self.got: dict[str, dict] = {}
        self.fail = False
        handlers = {tool: self.deliver}
        catalogue = [_tool(tool)]
        if delivery:
            handlers["family_delivery_get"] = self.delivery_get
            catalogue.append(_tool("family_delivery_get"))
        self.kind, self.app_id = kind, app_id
        self.app = FakeApp(app_id, catalogue, handlers)

    def deliver(self, args):
        if self.fail:
            raise ValueError("not ready")
        rid = args["request_id"]
        if rid not in self.got:
            self.got[rid] = {"status": "done", "request_id": rid,
                             "result": {"uri": f"hoard://{self.app_id}/{self.kind}/{len(self.got) + 1}", "revision": "1"},
                             "seen": args}
        return {k: v for k, v in self.got[rid].items() if k != "seen"}

    def delivery_get(self, args):
        got = self.got.get(args["request_id"])
        return {k: v for k, v in got.items() if k != "seen"} if got else {"status": "missing", "request_id": args["request_id"]}

    def sends(self, tool):
        return [c for c in self.app.calls if c["name"] == tool]


def _steps():
    return [
        {"id": "minutes", "app": "talos", "tool": "minutes_from_segments", "arguments": {"language": "es"}},
        {"id": "deadline", "app": "kafka", "tool": "deadline_from_agreement",
         "arguments": {"payload": {"key": "acuerdo-a", "agreement": {"source": {"$result": "minutes"}}}}},
        {"id": "milestone", "app": "people", "tool": "agenda_put_milestone", "arguments": {"key": "acuerdo-a"}},
        {"id": "attach", "app": "kafka2", "tool": "archive_revision",
         "arguments": {"previous": {"$result": "deadline"}, "milestone": {"$result": "milestone"}}},
    ]


def test_an_errand_cut_after_the_second_step_goes_on_without_sending_twice(tmp_path):
    talos = Receiver("talos", "minutes_from_segments", "digest", delivery=False)
    kafka = Receiver("kafka", "deadline_from_agreement", "deadline")
    people = Receiver("people", "agenda_put_milestone", "reminder")
    kafka2 = Receiver("kafka2", "archive_revision", "document")
    hub = make_hub(tmp_path, [r.app for r in (talos, kafka, people, kafka2)])
    people.fail = True                                                     # the third step's app is not ready
    origin = {"view": "search", "hash": "#hub/search?q=acta&sel=hoard%3A%2F%2Ftalos%2Fdigest%2F1", "label": "acta"}
    try:
        first = tools.call(hub, "hub_flow_begin", {"flow_id": "ensayo-reunion", "steps": _steps(), "origin": origin,
                                                   "scope": {"sphere": "work", "project": "demo"}})
        states = {s["id"]: s["status"] for s in first["steps"]}
        assert states == {"minutes": "done", "deadline": "done", "milestone": "failed", "attach": "blocked"}
        assert first["next"] == "milestone" and first["last_done"] == "deadline" and first["state"] == "failed"
        assert first["return_url"].endswith("/" + origin["hash"]) and first["origin"]["label"] == "acta"
        sent = kafka.got["ensayo-reunion.deadline"]["seen"]
        assert sent["payload"]["agreement"]["source"] == {"uri": "hoard://talos/digest/1", "revision": "1"}
        assert sent["v"] == 1 and sent["flow_id"] == "ensayo-reunion" and sent["request_id"] == "ensayo-reunion.deadline"
        assert sent["scope"] == {"sphere": "work", "project": "demo"}

        # The state is on disk: another facet (a restarted Hub) sees the same errand.
        again = FlowsFacet(hub).get_flow("ensayo-reunion")
        assert [s["status"] for s in again["steps"]] == ["done", "done", "failed", "blocked"]

        people.fail = False
        done = tools.call(hub, "hub_flow_resume", {"flow_id": "ensayo-reunion"})
        assert done["state"] == "done" and "next" not in done
        assert len(talos.sends("minutes_from_segments")) == 1 and len(kafka.sends("deadline_from_agreement")) == 1
        attached = kafka2.got["ensayo-reunion.attach"]["seen"]
        assert attached["previous"] == {"uri": "hoard://kafka/deadline/1", "revision": "1"}
        assert attached["milestone"] == {"uri": "hoard://people/reminder/1", "revision": "1"}
        # resuming a finished errand sends nothing
        tools.call(hub, "hub_flow_resume", {"flow_id": "ensayo-reunion"})
        assert len(kafka2.sends("archive_revision")) == 1
    finally:
        hub.close()
        for r in (talos, kafka, people, kafka2):
            r.app.stop()


def test_a_lost_answer_is_asked_back_and_never_guessed(tmp_path):
    talos = Receiver("talos", "minutes_from_segments", "digest", delivery=False)
    kafka = Receiver("kafka", "deadline_from_agreement", "deadline")
    hub = make_hub(tmp_path, [talos.app, kafka.app])
    facet = hub.facet("flows")
    steps = [{"id": "deadline", "app": "kafka", "tool": "deadline_from_agreement", "arguments": {}},
             {"id": "minutes", "app": "talos", "tool": "minutes_from_segments", "arguments": {}}]
    try:
        kept = tools.call(hub, "hub_flow_begin", {"flow_id": "perdida", "steps": steps, "run": False})
        assert [s["status"] for s in kept["steps"]] == ["waiting", "waiting"] and kept["state"] == "paused"
        # The Hub sent both and died before writing the answers: Kafka did get its delivery, Talos cannot say.
        kafka.deliver({"request_id": "perdida.deadline"})
        data = json.loads((tmp_path / "hubdata" / "flows.json").read_text(encoding="utf-8"))
        for step in data["flows"]["perdida"]["steps"]:
            step["status"] = "running"
        (tmp_path / "hubdata" / "flows.json").write_text(json.dumps(data), encoding="utf-8")

        res = tools.call(hub, "hub_flow_resume", {"flow_id": "perdida"})
        by = {s["id"]: s for s in res["steps"]}
        assert by["deadline"]["status"] == "done" and by["deadline"]["result"]["uri"] == "hoard://kafka/deadline/1"
        assert kafka.sends("deadline_from_agreement") == [] and len(kafka.sends("family_delivery_get")) == 1
        assert by["minutes"]["status"] == "needs_confirm" and talos.sends("minutes_from_segments") == []
        assert res["state"] == "needs_confirm"
        # the person says yes: sent again
        res = tools.call(hub, "hub_flow_resume", {"flow_id": "perdida", "confirm": ["minutes"]})
        assert res["state"] == "done" and len(talos.sends("minutes_from_segments")) == 1
        # the list of errands
        listed = tools.call(hub, "hub_flow_get", {})
        assert listed["flows"][0]["flow_id"] == "perdida" and "steps" not in listed["flows"][0]
        assert facet.get_flow("nadie")["code"] == "unknown_flow"
    finally:
        hub.close()
        talos.app.stop()
        kafka.app.stop()


def test_an_answer_that_refuses_is_not_a_lost_one():
    from hoard_link.hub.flows import never_arrived
    assert all(never_arrived(f"HTTP {n}: the drawing has letters in it") for n in (400, 409, 413, 415, 422, 429))
    assert not any(never_arrived(e) for e in ("HTTP 408: took too long", "HTTP 500: delivery outcome unknown", "delivery outcome unknown", "timed out after 422 seconds"))


def test_bad_errands_are_refused():
    assert validate({"flow_id": "x", "steps": [{"id": "a", "app": "k", "tool": "t", "arguments": {"r": {"$result": "b"}}}]})[1]
    assert validate({"flow_id": "x", "steps": [{"id": "a", "app": "k", "tool": "t"}, {"id": "a", "app": "k", "tool": "t"}]})[1]
    assert validate({"flow_id": "bad id!", "steps": [{"id": "a", "app": "k", "tool": "t"}]})[1]
    flow, error = validate({"flow_id": "x", "steps": [{"id": "a", "app": "k", "tool": "t"},
                                                      {"id": "b", "app": "k", "tool": "t", "arguments": {"r": {"$result": "a"}}}]})
    assert error is None and flow["steps"][1]["needs"] == ["a"] and flow["steps"][1]["request_id"] == "x.b"


def test_the_same_flow_id_with_other_steps_is_a_conflict(tmp_path):
    hub = make_hub(tmp_path)
    try:
        steps = [{"id": "a", "app": "kafka", "tool": "t"}]
        assert tools.call(hub, "hub_flow_begin", {"flow_id": "f1", "steps": steps, "run": False})["ok"]
        other = tools.call(hub, "hub_flow_begin", {"flow_id": "f1", "steps": [{"id": "b", "app": "kafka", "tool": "t"}], "run": False})
        assert other["ok"] is False and other["code"] == "flow_mismatch"
        assert tools.call(hub, "hub_flow_begin", {"flow_id": "f1", "steps": steps, "run": False})["ok"]
    finally:
        hub.close()


def test_custom_receipt_survives_restart_and_old_store(tmp_path):
    receiver = Receiver("hermes", "track", "shipment")
    hub = make_hub(tmp_path, [receiver.app])
    try:
        step = {"id": "order", "app": "hermes", "tool": "track", "arguments": {"request_id": "custom"}}
        receiver.app.handlers["track"] = lambda args: (500, {"error": "invalid after write"})
        result = tools.call(hub, "hub_flow_begin", {"flow_id": "f", "steps": [step]})
        assert result["steps"][0]["request_id"] == "custom"
        assert result["state"] == "paused" and not result.get("busy")
        receiver.deliver({"request_id": "custom"})
        path = tmp_path / "hubdata" / "flows.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["flows"]["f"]["steps"][0]["request_id"] = "f.order"
        path.write_text(json.dumps(data), encoding="utf-8")
        restored = FlowsFacet(hub).run("f")
        assert restored["state"] == "done" and restored["completed"] == 1
        assert len(receiver.sends("track")) == 1
        assert receiver.sends("family_delivery_get")[0]["arguments"] == {"request_id": "custom"}
    finally:
        hub.close()
        receiver.app.stop()


def test_concurrent_begin_and_stale_confirm_do_not_reset_or_repeat_a_step(tmp_path):
    entered, finish = threading.Event(), threading.Event()
    receiver = Receiver("hermes", "track", "shipment")
    hub = make_hub(tmp_path, [receiver.app])
    facet = hub.facet("flows")
    args = {"flow_id": "f", "scope": {"sphere": "demo"}, "steps": [
        {"id": "a", "app": "hermes", "tool": "track"},
        {"id": "b", "app": "hermes", "tool": "track", "needs": ["a"]}]}

    def deliver(req):
        entered.set()
        finish.wait(5)
        return receiver.deliver(req)

    receiver.app.handlers["track"] = deliver
    try:
        with ThreadPoolExecutor() as pool:
            job = pool.submit(facet.begin, args)
            assert entered.wait(5)
            try:
                assert facet.begin(args)["busy"]
                assert facet.begin({**args, "scope": {}})["code"] == "flow_mismatch"
                assert facet.begin({**args, "project": {"uri": "hoard://atlas/project/z"}})["code"] == "flow_mismatch"
                changed = [args["steps"][0], {**args["steps"][1], "needs": []}]
                assert facet.begin({**args, "steps": changed})["code"] == "flow_mismatch"
                current = facet.get_flow("f")
                assert current["busy"] and current["state"] == "running"
            finally:
                finish.set()
            assert job.result()["state"] == "done"
        assert facet.run("f", ["a"], current["updated"])["changed"]
        assert len(receiver.sends("track")) == 2
    finally:
        hub.close()
        receiver.app.stop()


def test_wrong_receipt_and_stale_confirmation_never_trigger_resend(tmp_path):
    receiver = Receiver("hermes", "track", "shipment")
    hub = make_hub(tmp_path, [receiver.app])
    server = serve(hub)
    try:
        receiver.app.handlers["track"] = lambda _: {"status": "done", "request_id": "other"}
        receiver.app.handlers["family_delivery_get"] = lambda _: {"status": "missing", "request_id": "other"}
        args = {"flow_id": "f", "steps": [{"id": "a", "app": "hermes", "tool": "track"}]}
        before = tools.call(hub, "hub_flow_begin", args)
        url = hub.config.url + "/api/flows/resume"
        assert http(url, {"flow_id": "f"})[0] == 401
        assert http(url, {"flow_id": "f"}, {"Authorization": "Bearer " + receiver.app.token})[0] == 403
        headers = ui_headers(hub)
        assert http(url, {"flow_id": "f", "confirm": "a"}, headers)[0] == 400
        status, after = http(url, {"flow_id": "f"}, headers)
        assert status == 200 and after["state"] == "needs_confirm"
        stale = {"flow_id": "f", "confirm": ["a"], "expected_updated": before["updated"]}
        assert http(url, stale, headers)[1]["changed"]
        assert len(receiver.sends("track")) == 1
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        receiver.app.stop()


def test_recent_completions_do_not_bury_or_evict_unfinished_work(tmp_path, monkeypatch):
    monkeypatch.setattr("hoard_link.hub.flows.KEEP", 2)
    receiver = Receiver("hermes", "track", "shipment")
    hub = make_hub(tmp_path, [receiver.app])
    try:
        for flow_id in ("waiting", "older", "new"):
            tools.call(hub, "hub_flow_begin", {"flow_id": flow_id, "run": flow_id != "waiting",
                                               "steps": [{"id": "a", "app": "hermes", "tool": "track"}]})
        assert [f["flow_id"] for f in tools.call(hub, "hub_flow_get", {})["flows"]] == ["new", "waiting"]
        pending = tools.call(hub, "hub_flow_get", {"limit": 1, "unfinished": True})
        assert pending["total"] == 1 and pending["flows"][0]["flow_id"] == "waiting"
        assert pending["flows"][0]["apps"] == ["hermes"]
        assert pending["flows"][0]["completed"] == 0 and pending["flows"][0]["total"] == 1
    finally:
        hub.close()
        receiver.app.stop()


def test_missing_receipt_cannot_disprove_a_write_sent_without_a_key(tmp_path):
    receiver = Receiver("writers", "draft", "chapter")
    hub = make_hub(tmp_path, [receiver.app])
    try:
        receiver.app.handlers["draft"] = lambda _: (500, {"error": "lost"})
        receiver.app.tools[0]["inputSchema"] = {"type": "object", "additionalProperties": False}
        tools.call(hub, "hub_flow_begin", {"flow_id": "f", "steps": [{"id": "a", "app": "writers", "tool": "draft"}]})
        result = tools.call(hub, "hub_flow_resume", {"flow_id": "f"})
        assert result["state"] == "needs_confirm"
        assert len(receiver.sends("draft")) == 1 and not receiver.sends("family_delivery_get")
    finally:
        hub.close()
        receiver.app.stop()


@pytest.mark.parametrize("case", ["outcome_unknown", "submission_unknown", "no_receipt_id", "legacy", "confirmed_missing"])
def test_only_a_matching_missing_receipt_for_a_sent_key_can_authorize_replay(tmp_path, case):
    receiver = Receiver("writers", "draft", "chapter")
    hub = make_hub(tmp_path, [receiver.app])
    try:
        if case in ("outcome_unknown", "submission_unknown"):
            receiver.app.handlers["draft"] = lambda _: {"ok": False, case: True, "error": "answer lost"}
            receiver.app.handlers["family_delivery_get"] = lambda _: (500, {"error": "offline"})
        else:
            receiver.app.handlers["draft"] = lambda _: (500, {"error": "lost"})
        if case == "no_receipt_id":
            receiver.app.handlers["family_delivery_get"] = lambda _: {"status": "missing"}
        if case == "legacy":
            receiver.app.tools[0]["inputSchema"] = {"type": "object", "additionalProperties": False}
        tools.call(hub, "hub_flow_begin", {"flow_id": "f", "steps": [{"id": "a", "app": "writers", "tool": "draft"}]})
        if case == "legacy":
            path = tmp_path / "hubdata" / "flows.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            del data["flows"]["f"]["steps"][0]["sent_request_id"]
            path.write_text(json.dumps(data), encoding="utf-8")
        receiver.app.handlers["draft"] = receiver.deliver
        result = tools.call(hub, "hub_flow_resume", {"flow_id": "f"})
        assert result["state"] == ("done" if case == "confirmed_missing" else "needs_confirm")
        assert len(receiver.sends("draft")) == (2 if case == "confirmed_missing" else 1)
    finally:
        hub.close()
        receiver.app.stop()
