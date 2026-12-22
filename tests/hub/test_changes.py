"""What agents did across apps and undoing it from the Hub: real apps over HTTP, stopped, changed meanwhile and cut half way."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta

import pytest

from hoard_link.hub import tools
from hoard_link.hub.changes import when

from ._hub_fakes import http, make_hub, serve, ui_headers
from .conftest import free_port

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")

from hoard_link.hub.changes import only_asks  # noqa: E402
from hoard_link.agentkit import call_tool, make_agent_router, tool_catalog  # noqa: E402
from tests.commons.test_fam_undo import D1, NOTES, Cut, World  # noqa: E402


class Real:
    """The deck app of the common tests, served for real; it can be closed and opened again on the same data."""

    def __init__(self, app_id, folder):
        self.app_id, self.token, self.port, self.folder = app_id, f"token-{app_id}".ljust(32, "x"), free_port(), folder
        folder.mkdir(parents=True, exist_ok=True)
        self.w = World(folder)
        self.uri = f"hoard://{app_id}/deck/{D1}"
        self._name()
        self.server = None
        self.open()

    def _name(self):
        w = self.w
        w.p.app = w.e.app = w.e.journal.app = self.app_id
        w.p._things = lambda name, a, result: [f"hoard://{self.app_id}/deck/{x}" for x in ((result or {}).get("deck_id"), a.get("deck_id"), D1 if "slide_id" in a else None) if x]

    def open(self):
        import uvicorn
        from fastapi import FastAPI

        api, w = FastAPI(), self.w
        api.include_router(make_agent_router(tools_fn=lambda: tool_catalog(w.listed), instructions="", app_name=self.app_id, token_fn=lambda: self.token, tools=w.listed,
                                             proposals=lambda: w.p, ctx_fn=lambda: w.app, call_fn=lambda name, args: call_tool(w.listed, w.app, name, args)))

        @api.middleware("http")
        async def power(request, call_next):
            try:
                return await call_next(request)
            except BaseException:                                  # the computer went off: no answer at all
                self.server.should_exit = self.server.force_exit = True
                raise

        self.server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=self.port, log_level="critical", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)

    def close(self):
        self.server.should_exit = True
        self.thread.join(5)

    def again(self):
        """Opened again after dying: nothing is remembered but what is on disk."""
        self.w.reopen()
        self._name()
        self.w.e.clock = self.w.p.clock = time.time
        self.open()

    def call(self, tool, agent="cursor", session="run-1", reason="Porque sí", **args):
        status, body = http(f"http://127.0.0.1:{self.port}/api/agent/call", {"name": tool, "arguments": args, "reason": reason},
                            headers={"Authorization": f"Bearer {self.token}", "X-Agent-Id": agent, "X-Agent-Session": session})
        assert status == 200, body
        return body


@pytest.fixture
def two(tmp_path, monkeypatch):
    apps = [Real(i, tmp_path / "apps" / f"{i.title()}'s Hoard") for i in ("demo", "otra")]
    for app in apps:
        app.w.e.clock = app.w.p.clock = time.time
    hub = make_hub(tmp_path, apps, extra_apps=["muda"])
    for app in apps:                                               # make_hub writes the manifests; the data was there before
        assert hub.get(app.app_id)
    by_id = {a.app_id: a for a in apps}
    hub.started = []

    def start(app_id, wait=True, **_more):
        hub.started.append(app_id)
        by_id[app_id].again()
        return {"ok": True}

    monkeypatch.setattr(hub, "start", start)
    monkeypatch.setattr(hub, "_listening", lambda app: by_id[app.id].thread.is_alive() if app.id in by_id else False)
    server = serve(hub)
    yield hub, *apps
    server.shutdown()
    hub.facet("changes").close()
    for app in apps:
        app.close()


def ask(hub, path, body=None, headers=None):
    return http(hub.config.url + path, body, headers=headers or ui_headers(hub))


def test_the_record_of_an_app_may_be_beside_what_it_declares_as_its_data(two):
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    app = hub.get("demo")
    folder = Path(app.data_dir)
    (folder / "backups").mkdir()
    app.data_dir = str(folder / "backups")
    assert ask(hub, "/api/changes")[1]["changes"] == []
    app.family = {**(app.family or {}), "record_dir": ".."}
    [line] = ask(hub, "/api/changes")[1]["changes"]
    assert (line["app"], line["tool"], line["undo"]) == ("demo", "slide_update", "yes")
    assert ask(hub, "/api/changes/one?id=" + line["id"])[1]["change"]["steps"][0]["after"] == "Uno"


def test_what_was_done_today_in_every_app_and_undoing_one_thing(two):
    hub, demo, otra = two
    demo.call("slide_update", slide_id="b", title="Uno", reason="Más corto")
    otra.call("slide_update", agent="codex", session="run-2", slide_id="c", title="Dos")
    status, found = ask(hub, "/api/changes?since=hoy")
    assert status == 200 and [(c["app"], c["agent"], c["steps"][0]["before"], c["steps"][0]["after"]) for c in found["changes"]] == [
        ("otra", "codex", "Margen", "Dos"), ("demo", "cursor", "Ventas", "Uno")]
    assert found["totals"] == {"changes": 2, "things": 2, "agents": 2, "undoable": 2, "fixed": 0, "undone": 0}
    assert ask(hub, "/api/changes/count")[1]["changes"] == 2 and ask(hub, "/api/changes?q=mas+corto")[1]["total"] == 1
    for by, keys in (("thing", {demo.uri, otra.uri}), ("job", {"run-1", "run-2"}), ("agent", {"cursor", "codex"})):
        groups = ask(hub, f"/api/changes/groups?by={by}")[1]["groups"]
        assert {g["key"] for g in groups} == keys and all(g["undoable"] == 1 for g in groups)
    [span] = ask(hub, "/api/changes/groups?by=time")[1]["groups"]
    assert span["changes"] == 2 and len(span["select"]["ids"]) == 2
    status, plan = ask(hub, "/api/changes/plan", {"uri": demo.uri, "since": "hoy"})
    assert plan["counts"]["back"] == 1 and plan["things"][0]["result"][0]["then"] == "Ventas" and demo.w.slide("b")["title"] == "Uno"
    status, done = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "op": "uno"})
    assert (status, done["state"], done["redo"]) == (200, "done", True), done
    assert demo.w.slide("b")["title"] == "Ventas" and otra.w.slide("c")["title"] == "Dos"
    again = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "op": "uno"})[1]
    assert again["undone"] == done["undone"] and demo.w.slide("b")["title"] == "Ventas"
    back = ask(hub, "/api/changes/op", {"id": "uno", "action": "redo"})[1]
    assert back["state"] == "done" and demo.w.slide("b")["title"] == "Uno"
    assert not ask(hub, "/api/changes/op", {"id": "uno", "action": "redo"})[1]["ok"]                    # only once
    assert [c["what"] for c in ask(hub, "/api/changes?app=demo")[1]["changes"]] == ["undo", "undo", "write"]


def test_ctrl_z_twice_takes_the_last_one_and_then_the_one_before(two):
    hub, demo, otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    otra.call("slide_update", slide_id="c", title="Dos")
    otra.call("deck_send", deck_id=D1, to="gestoria")
    for expected, app, sid, was in (("otra", otra, "c", "Margen"), ("demo", demo, "b", "Ventas")):
        last = ask(hub, "/api/changes/last")[1]
        assert last["change"]["app"] == expected and [p["why"] for p in last["passed"]] == ["sent"]      # what cannot come back is said
        assert ask(hub, "/api/changes/undo", {"ids": [last["change"]["id"]]})[1]["state"] == "done"
        assert app.w.slide(sid)["title"] == was
    assert ask(hub, "/api/changes/last")[1]["change"] is None


def test_a_stopped_app_is_listed_and_started_only_to_undo(two):
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    demo.close()
    found = ask(hub, "/api/changes")[1]
    assert found["changes"][0]["steps"][0]["after"] == "Uno" and ask(hub, "/api/changes/one?id=" + found["changes"][0]["id"])[1]["change"]["steps"]
    assert hub.started == []
    done = ask(hub, "/api/changes/undo", {"ids": [found["changes"][0]["id"]]})[1]
    assert done["state"] == "done" and hub.started == ["demo"] and demo.w.slide("b")["title"] == "Ventas"


def test_nothing_is_touched_anywhere_when_one_app_changed_since_the_preview(two):
    hub, demo, otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    otra.call("slide_update", slide_id="b", title="Uno")
    plan = ask(hub, "/api/changes/plan", {"session": "run-1"})[1]
    assert plan["counts"]["back"] == 2
    otra.w.app.patch("b", title="Mío")
    status, no = ask(hub, "/api/changes/undo", {"plan": plan["plan"]})
    assert status == 409 and no["code"] == "changed" and demo.w.slide("b")["title"] == "Uno"
    [clash] = [c for t in no["plan"]["things"] for c in t["conflicts"]]
    assert clash["now"] == "Mío" and clash["id"].startswith("otra:")
    done = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "choices": {clash["id"]: "force"}})[1]
    assert done["state"] == "done" and otra.w.slide("b")["title"] == demo.w.slide("b")["title"] == "Ventas"


def test_leaving_an_app_as_it_was(two):
    hub, demo, otra = two
    demo.call("slide_update", slide_id="b", title="Antes")
    time.sleep(0.02)
    hour = time.time()
    demo.call("slide_update", slide_id="b", title="Después")
    demo.call("slide_delete", slide_id="c")
    otra.call("slide_update", slide_id="b", title="Otra app")
    assert ask(hub, "/api/changes/plan", {"to": hour})[1]["ok"] is False                                  # of what?
    plan = ask(hub, "/api/changes/plan", {"app": "demo", "to": hour})[1]
    assert plan["to"] == hour and plan["counts"]["back"] == 2 and {t["app"] for t in plan["things"]} == {"demo"} and plan["yours"] == []
    assert ask(hub, "/api/changes/undo", {"plan": plan["plan"]})[1]["state"] == "done"
    assert demo.w.slide("b")["title"] == "Antes" and [s["id"] for s in demo.w.doc(demo.uri)["slides"]] == list("abcd") and otra.w.slide("b")["title"] == "Otra app"


def test_an_app_that_dies_half_way_is_finished_later_without_repeating(two):
    hub, demo, otra = two
    demo.call("slide_update", slide_id="b", title="Uno", notes=NOTES.replace("12 %", "9 %"))
    demo.call("slide_update", slide_id="c", title="Dos")
    otra.call("slide_update", slide_id="b", title="Uno")
    plan = ask(hub, "/api/changes/plan", {"session": "run-1"})[1]
    real, calls, hub.start = demo.w.app.apply, [0], lambda *a, **k: {"ok": False, "error": "no arranca"}

    def apply(ref, value):
        calls[0] += 1
        if calls[0] > 1:
            raise Cut()
        return real(ref, value)

    demo.w.app.apply = apply
    cut = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "op": "x"})[1]
    assert cut["state"] == "cut" and otra.w.slide("b")["title"] == "Uno"                                  # the second app was not reached
    demo.w.app.apply = real
    assert [c["op"] for c in ask(hub, "/api/changes")[1]["cut"]] == ["x"]
    demo.thread.join(5)
    hub.start = lambda app_id, **_k: (demo.again(), {"ok": True})[1]
    done = ask(hub, "/api/changes/op", {"id": "x", "action": "resume"})[1]
    assert done["state"] == "done", done
    assert demo.w.slide("b") == {"id": "b", "title": "Ventas", "notes": NOTES} and demo.w.slide("c")["title"] == "Margen" and otra.w.slide("b")["title"] == "Ventas"
    back = ask(hub, "/api/changes/op", {"id": "x", "action": "redo"})[1]
    assert back["state"] == "done" and demo.w.slide("c")["title"] == "Dos" and "9 %" in demo.w.slide("b")["notes"] and otra.w.slide("b")["title"] == "Uno"


def test_a_hub_that_stops_goes_on_when_it_starts(two, tmp_path):
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    facet = hub.facet("changes")
    plan = facet.plan({"session": "run-1"})
    facet._go = lambda op: None                                    # the Hub stops right after writing down what it was asked
    facet.undo({"plan": plan["plan"], "op": "y"}, wait_s=0)
    assert facet.op("y")["state"] == "running" and demo.w.slide("b")["title"] == "Uno"
    del facet._go
    facet._pick_up()
    assert facet.op("y")["state"] == "done" and demo.w.slide("b")["title"] == "Ventas"


def test_an_agent_undoes_its_own_and_leaves_the_rest_to_the_person(two):
    hub, demo, _otra = two
    demo.call("slide_update", agent="codex", session="c1", slide_id="b", title="De codex")
    demo.call("slide_update", agent="cursor", session="c2", slide_id="c", title="De cursor")

    def call(tool, **args):
        return tools.call(hub, tool, args, agent="codex", session="c1")

    theirs = call("hub_undo", plan=call("hub_undo_plan", agent="cursor")["plan"])
    assert theirs["code"] == "person_confirms" and "#hub/changes?plan=" in theirs["open"] and demo.w.slide("c")["title"] == "De cursor"
    assert call("hub_changes", by="agent")["totals"]["agents"] == 2 and call("hub_changes")["changes"][0]["agent"] == "cursor"
    done = call("hub_undo", plan=call("hub_undo_plan", agent="codex")["plan"])
    assert done["state"] == "done" and demo.w.slide("b")["title"] == "Ventas"
    assert call("hub_undo_status", id=done["op"], action="redo")["state"] == "done" and demo.w.slide("b")["title"] == "De codex"
    key = theirs["plan"]                                           # and the person, with that same preview
    assert ask(hub, "/api/changes/undo", {"plan": key})[1]["state"] == "done" and demo.w.slide("c")["title"] == "Margen"


def test_who_may_do_what(two):
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    app = {"Authorization": "Bearer " + demo.token}
    assert http(hub.config.url + "/api/changes")[0] == 401
    assert ask(hub, "/api/changes", headers=app)[0] == 200 and ask(hub, "/api/changes/plan", {"app": "demo"}, headers=app)[0] == 200
    assert ask(hub, "/api/changes/undo", {"app": "demo"}, headers=app)[0] == 403
    assert ask(hub, "/api/changes/undo", {"app": "demo"}, headers={"Authorization": f"Bearer {hub.token}"})[1]["state"] == "done"


def test_an_app_with_an_older_copy_is_said_to_be_unable(two, monkeypatch):
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno")
    monkeypatch.setattr(hub.facet("changes"), "_send", lambda *a: (404, {"detail": "Not Found"}))
    plan = ask(hub, "/api/changes/plan", {"app": "demo"})[1]
    assert [c["why"] for c in plan["cannot"]] == ["old_app"] and ask(hub, "/api/changes/undo", {"plan": plan["plan"]})[0] == 409


def test_a_journal_is_read_again_only_where_it_grew(two):
    hub, demo, _otra = two
    facet = hub.facet("changes")
    demo.call("slide_update", slide_id="b", title="Uno")
    assert len(facet.lines()) == 1
    tail = next(t for t in facet._tails.values() if t.lines)
    before = tail.files[demo.w.e.journal.path.name][3]
    demo.call("slide_update", slide_id="b", title="Dos")
    with open(demo.w.e.journal.path, "ab") as fh:
        fh.write(b'{"kind": "write", "a line that is')                                                 # being written now
    assert [r["steps"][0]["after"] for r in facet.lines()] == ["Uno", "Dos"]
    assert tail.files[demo.w.e.journal.path.name][3][: len(before)] == before
    demo.w.e.journal.path.write_text(json.dumps({"kind": "write", "id": "z", "ts": 5, "tool": "t", "ok": True}) + "\n")   # rotated
    assert [r["id"] for r in facet.lines()] == ["demo:z"]


def test_a_step_of_an_errand_names_the_thing_when_its_app_did_not(two):
    hub, demo, _otra = two
    facet, store, session = hub.facet("changes"), hub.facet("flows"), "mat-20261222-abcdefgh"
    with open(demo.w.e.journal.path, "a", encoding="utf-8") as fh:                                          # an app with an older copy
        for n, (of, title) in enumerate(((session, "Impuesto"), ("mat-20261222-unknownn", "Otro"))):
            fh.write(json.dumps({"v": 1, "kind": "write", "id": f"w{n}", "ts": time.time() + n / 10, "app": "demo", "tool": "file_add", "agent": "hub", "session": of,
                                 "reason": f"Archiva el papel: {title}", "ids": [], "objects": [], "ok": True, "undoable": True, "before": {"last": 1}}) + "\n")
    step = {"id": "s1", "app": "demo", "tool": "file_add", "arguments": {}, "status": "running"}
    store._save({"flow_id": session, "title": "Impuesto", "steps": [step]})
    assert [r["things"] for r in facet.lines()] == [[], []]
    store._save({"flow_id": session, "title": "Impuesto", "steps": [{**step, "status": "done", "result": {"uri": "hoard://demo/paper/7", "title": "Impuesto de bienes"}}]})
    groups = {g["key"]: g for g in ask(hub, "/api/changes/groups?by=thing")[1]["groups"]}
    assert groups["hoard://demo/paper/7"]["title"] == "Impuesto de bienes" and groups["app:demo"]["reasons"] == ["Archiva el papel: Otro"]
    assert [c["id"] for c in ask(hub, "/api/changes?uri=hoard://demo/paper/7")[1]["changes"]] == ["demo:w0"]


def test_a_write_known_by_the_parameter_that_named_its_thing(two, monkeypatch):
    hub, demo, _otra = two
    facet = hub.facet("changes")
    with open(demo.w.e.journal.path, "a", encoding="utf-8") as fh:
        for n, of in enumerate(("game:play_abc12345", "sheet:7", "entry:both_12345678")):
            fh.write(json.dumps({"v": 1, "kind": "write", "id": f"w{n}", "ts": time.time() + n / 10, "app": "demo", "tool": "play_act", "agent": "x", "session": "",
                                 "reason": "", "ids": [], "objects": [of], "ok": True, "undoable": False}) + "\n")
    monkeypatch.setattr(facet, "_titles", lambda: {"hoard://demo/play/play_abc12345": "Falta una en la lista", "hoard://demo/deck/7": "Otra cosa",
                                                   "hoard://demo/place/both_12345678": "Uno", "hoard://demo/person/both_12345678": "Dos"})
    rows = ask(hub, "/api/changes")[1]["changes"]
    assert [r["things"][0] for r in reversed(rows)] == [{"uri": "hoard://demo/play/play_abc12345", "title": "Falta una en la lista"}, {"uri": "hoard://demo/sheet/7", "title": ""},
                                                        {"uri": "hoard://demo/entry/both_12345678", "title": ""}]


def test_a_question_is_no_change_and_a_write_without_a_record_is():
    row = {"what": "write", "things": [], "steps": [], "undo": "no", "why": "no_record", "tool": "memory_known"}
    assert only_asks(row) and only_asks({**row, "tool": "library_search"}) and only_asks({**row, "tool": "get-status"})
    for kept in ({"tool": "chapter_delete"}, {"tool": "search_save"}, {"tool": "scan"}, {"why": "sent", "tool": "get_paid"}, {"things": [{"uri": "hoard://a/b/1"}]}, {"steps": [{"n": 1}]}, {"undo": "yes"}, {"what": "undo"}):
        assert not only_asks({**row, **kept}), kept


def test_moments_as_a_person_writes_them():
    noon = datetime(2026, 12, 22, 12, 0).timestamp()
    at = lambda *a: datetime(*a).timestamp()  # noqa: E731
    assert when("10:30", noon) == at(2026, 12, 22, 10, 30) and when("18:00", noon) == at(2026, 12, 21, 18, 0)
    assert when("ayer 18:00", noon) == when("yesterday 18:00", noon) == at(2026, 12, 21, 18, 0)
    assert when("hoy", noon) == at(2026, 12, 22) and when("hoy", at(2026, 12, 22, 1)) == at(2026, 12, 21) and when("2h", noon) == noon - 7200 and when("2026-12-20 09:05", noon) == at(2026, 12, 20, 9, 5)
    assert when(noon) == noon and when(str(noon)) == noon and when("") is None
    assert when((datetime(2026, 12, 20) + timedelta(hours=1)).isoformat(), noon) == at(2026, 12, 20, 1)
    for bad in ("25:00", "mañana quizá", "18:99"):
        with pytest.raises(ValueError):
            when(bad, noon)
