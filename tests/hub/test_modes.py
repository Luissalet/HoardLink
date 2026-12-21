"""Modes: entering prepares and lets sleep, leaving undoes only what the mode did; who may interrupt; hours and apps that
enter by themselves; model servers; editing, HTTP and tools. The apps are real processes started and stopped by a hub."""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timedelta

import pytest

from hoard_link.hub import procs
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.modes import ModesFacet, clean_mode, default_modes
from hoard_link.hub.server import make_server

from ._hub_fakes import ui_headers
from .conftest import free_port, write_manifest
from .test_hub_and_server import _http
from .test_summaries import Rec, lines

SERVE = """import sys, json
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = json.dumps({'service': sys.argv[2] + '-hoard'}).encode(); self.send_response(200)
        self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)
HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()
"""


@pytest.fixture
def hub(tmp_path):
    root, script = tmp_path / "apps", tmp_path / "serve.py"
    script.write_text(SERVE, encoding="utf-8")
    for app_id in ("writer", "vulcan", "kafka", "ledger", "cicero"):
        port = free_port()
        write_manifest(root / app_id, app_id, port, launch={
            "kind": "process", "executable": sys.executable, "argv": [str(script), str(port), app_id], "cwd": f"{{{app_id.upper()}_DIR}}",
            "readiness": {"url": "{APP_URL}/api/health", "timeout_s": 15}})
    h = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(root)], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"],
                      jobs_enabled=False, language="es", profiles={"taller": {"apps": ["vulcan"], "desktop": []}}))
    h.facet("keepalive")._apps = []
    m = h.facet("modes")
    m._servers = lambda: []
    yield h
    for app in h.apps:
        h.stop(app.id)
    h.close()


def state(hub, app_id):
    return "up" if procs.health(hub.get(app_id)).state == "healthy" else "down"


def wait_up(hub, *ids):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and any(state(hub, a) != "up" for a in ids):
        time.sleep(0.1)
    assert [state(hub, a) for a in ids] == ["up"] * len(ids)


def test_the_modes_it_brings(hub):
    view = hub.facet("modes").view()
    assert [m["id"] for m in view["modes"]] == ["todo", "escribir", "taller", "trabajo"] and view["active"] == "todo"
    write = next(m for m in view["modes"] if m["id"] == "escribir")
    assert write["home"]["focus"] == "writer" and write["interrupt"]["who"] == "apps" and write["missing"] == []
    assert next(m for m in view["modes"] if m["id"] == "taller")["missing"] == ["phidias", "nikias"]


def test_leaving_undoes_only_what_the_mode_did(hub):
    m = hub.facet("modes")
    assert m.save({"id": "foco", "name": "Foco", "apps": {"prepare": ["cicero", "kafka"], "sleep": ["*"]}})["ok"]
    assert hub.start("kafka")["ok"] and hub.start("ledger")["ok"]            # both were there before
    plan = m.plan("foco")
    assert plan["start"] == ["cicero"] and plan["sleep"] == ["ledger"]
    res = m.set("foco", wait=True)
    assert res["changed"] and res["active"] == "foco" and res["last"]["errors"] == []
    wait_up(hub, "cicero", "kafka")
    assert state(hub, "ledger") == "down" and res["did"]["slept"] == ["ledger"] and res["did"]["started"] == ["cicero"]
    # nothing automatic wakes what sleeps, and it carries no mark of a manual stop
    assert hub.automation_blocked("ledger") and hub.start("ledger", automatic=True)["ok"] is False
    assert hub.stopped_by("ledger") is None
    res = m.set("todo", wait=True)
    wait_up(hub, "kafka", "ledger")
    assert state(hub, "cicero") == "down" and hub.stopped_by("cicero") is None and not hub.automation_blocked("ledger")
    assert res["did"]["started"] == [] and res["did"]["slept"] == [] and res["last"]["stopped"] == ["cicero"]
    assert "cicero" not in hub.facet("keepalive").remembered()


def test_what_is_in_use_stays(hub, monkeypatch):
    m = hub.facet("modes")
    m.save({"id": "foco", "name": "Foco", "apps": {"prepare": ["cicero"], "sleep": ["ledger"]}})
    hub.start("ledger")
    monkeypatch.setattr(m, "_using", lambda app, row=None: "window")
    assert m.set("foco", wait=True)["last"]["stay"] == [{"app": "ledger", "why": "window"}]
    wait_up(hub, "cicero")
    res = m.set("todo", wait=True)
    assert {"app": "cicero", "why": "window"} in res["last"]["stay"] and state(hub, "cicero") == "up" and state(hub, "ledger") == "up"


def test_an_agent_calling_an_app_is_using_it(hub):
    m, app = hub.facet("modes"), hub.get("ledger")
    assert m._using(app, {}) == ""
    hub.events.emit("hub.call", {"app": "ledger", "caller": "hub"})
    assert m._using(app, {}) == ""                    # the Hub's own polling is not someone
    hub.events.emit("agent.call", {"tool": "x", "ok": True}, source="ledger")
    assert m._using(app, {}) == "calls" and m._using(app, {"windows": [{}]}) == "window"


def test_from_one_mode_to_another_nothing_bounces(hub):
    m = hub.facet("modes")
    m.save({"id": "a", "name": "A", "apps": {"prepare": ["cicero", "kafka"], "sleep": ["ledger"]}})
    m.save({"id": "b", "name": "B", "apps": {"prepare": ["cicero"], "sleep": ["ledger"]}})
    hub.start("ledger")
    m.set("a", wait=True)
    wait_up(hub, "cicero", "kafka")
    pid = hub._running_pid(hub.get("cicero"))
    res = m.set("b", wait=True)
    assert hub._running_pid(hub.get("cicero")) == pid and state(hub, "kafka") == "down" and state(hub, "ledger") == "down"
    assert res["did"]["started"] == ["cicero"] and res["did"]["slept"] == ["ledger"]
    hub.start("ledger")                              # someone wants it: the mode has nothing to undo about it
    assert m.view()["did"]["slept"] == []
    m.set("todo", wait=True)
    assert state(hub, "cicero") == "down" and state(hub, "ledger") == "up"


def test_a_hub_that_restarts_in_a_mode_still_undoes_it(hub):
    m = hub.facet("modes")
    m.save({"id": "foco", "name": "Foco", "apps": {"groups": ["taller"]}})
    m.set("foco", wait=True)
    wait_up(hub, "vulcan")
    again = ModesFacet(hub)
    again._servers = lambda: []
    hub._facets_by_id["modes"] = again
    assert again.view()["active"] == "foco" and again.view()["did"]["started"] == ["vulcan"]
    again.set("todo", wait=True)
    assert state(hub, "vulcan") == "down"


def test_the_sphere_comes_back_unless_the_person_chose_another(hub):
    m, sp = hub.facet("modes"), hub.facet("spheres")
    m.save({"id": "w", "name": "W", "sphere": "work"})
    m.set("w", wait=True)
    assert sp.active() == "work"
    m.set("todo", wait=True)
    assert sp.active() == "personal"
    assert m.save({"id": "w", "sphere": "luna"})["ok"] is False


def test_model_servers(hub, monkeypatch):
    m, calls = hub.facet("modes"), []
    items = [{"id": "comfyui@8188", "kind": "comfyui", "state": "running", "url": "http://127.0.0.1:1", "stoppable": True},
             {"id": "cmd:llama", "kind": "command", "state": "down", "url": "http://127.0.0.1:2", "stoppable": False}]
    m._servers = lambda: [dict(i) for i in items]
    m._server_busy = lambda item: False

    def start(service_id, gpu=None, **kw):
        calls.append(("start", service_id, gpu))
        next(i for i in items if i["id"] == service_id or i["kind"] == service_id)["state"] = "running"
        return {"ok": True, "service": service_id}

    def stop(service_id, **kw):
        calls.append(("stop", service_id))
        next(i for i in items if i["id"] == service_id)["state"] = "down"
        return {"ok": True}

    monkeypatch.setattr(hub, "service_start", start)
    monkeypatch.setattr(hub, "service_stop", stop)
    loaded = {"base:1b"}
    monkeypatch.setattr(procs, "fetch_json", lambda url, timeout=3.0: (200, {"models": [{"name": n} for n in loaded]}) if url.endswith("/api/ps") else (None, None))
    m._ollama = lambda model, keep: calls.append(("ollama", model, keep)) or (loaded.add(model) if keep else loaded.discard(model)) or {"ok": True}
    m.save({"id": "g", "name": "G", "models": {"services": [{"id": "cmd:llama", "gpu": 1}], "free": ["comfyui"], "ollama": ["base:1b", "otro:7b"]}})
    m.set("g", wait=True)
    assert calls == [("start", "cmd:llama", 1), ("stop", "comfyui@8188"), ("ollama", "otro:7b", -1)]
    calls.clear()
    m.set("todo", wait=True)
    assert calls == [("stop", "cmd:llama"), ("start", "comfyui@8188", None), ("ollama", "otro:7b", 0)]
    # one that is rendering is not touched
    calls.clear()
    m._server_busy = lambda item: True
    res = m.set("g", wait=True)
    assert ("stop", "comfyui@8188") not in calls and {"app": "comfyui@8188", "why": "working"} in res["last"]["stay"]


# -- who may interrupt ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def notes(hub):
    f = hub.facet("notify")
    hub.facet("today_home")._ops.close()
    f.senders = {"windows": Rec()}
    f.update_config({"channels": {"windows": {"enabled": True}}})
    hub.facet("spheres").upsert({"id": "personal", "quiet_hours": {"start": "", "end": "", "days": "daily"}})
    return f


def test_writing_keeps_everyone_else_quiet_and_tells_it_once_on_leaving(hub, notes):
    m = hub.facet("modes")
    m.save({"id": "escribir", "apps": {"open": [], "sleep": []}})
    m.set("escribir", wait=True)
    now = datetime.now()
    held = notes.send("Restock: consola", app="tantalus", group="restock", url="https://shop.test/1")
    assert held["held"] == "mode"
    assert notes.send("Restock: otra", "caduca hoy a las 00:00", app="tantalus", group="restock", url="https://shop.test/2")["held"] in ("mode", "digest")
    assert notes.send("Exportación lista", app="lumiere", group="render")["held"] == "digest"
    assert notes.send("Escena guardada fuera", app="writer", group="reminder")["held"] is None
    assert notes.send("App con problemas: writer", group="incident", priority="high", dedupe_key="b:1")["held"] is None     # about writer, in use by the mode
    assert notes.send("Fuego", priority="urgent")["held"] is None
    seen = len(notes.senders["windows"].titles)
    m.set("todo", wait=True)
    assert len(notes.senders["windows"].titles) == seen + 1 and "consola" in notes.senders["windows"].notes[-1]["title"] + notes.senders["windows"].notes[-1]["body"]
    assert any(line["title"] == "Restock: consola" for line in lines(hub.facet("summaries").compose("personal", since=(now - timedelta(minutes=1)).timestamp())))


def test_nobody_and_topics(hub):
    m = hub.facet("modes")
    m.save({"id": "n", "name": "N", "interrupt": {"who": "none"}})
    m.set("n", wait=True)
    assert m.holds({"app": "writer", "priority": "high"}, {"topic": "deadline"}) and not m.holds({"app": "x", "priority": "urgent"}, {})
    m.save({"id": "n", "interrupt": {"urgent": False}})
    assert m.holds({"app": "x", "priority": "urgent"}, {})
    m.save({"id": "n", "interrupt": {"who": "apps", "topics": ["deadline"], "apps": ["prospero"]}})
    assert not m.holds({"app": "kafka", "priority": "high"}, {"topic": "deadline"})
    assert not m.holds({"app": "hub"}, {"topic": "job_failed", "thing": "hub/prospero:generation"})
    assert m.holds({"app": "tantalus"}, {"topic": "restock", "thing": "tantalus/x"})


# -- entering by itself -----------------------------------------------------------------------------------------------------------------

def test_hours_enter_once_and_leave_at_the_end(hub):
    m = hub.facet("modes")
    m.save({"id": "tarde", "name": "Tarde", "enter": {"hours": [{"start": "16:00", "end": "18:00", "days": "daily"}]}})
    at = {"now": datetime(2026, 12, 16, 15, 59)}
    m.clock = lambda: at["now"].timestamp()
    m.tick()
    assert m.active()["id"] == "todo"
    at["now"] = datetime(2026, 12, 16, 16, 1)
    m.tick()
    assert m.active()["id"] == "tarde" and m.view()["by"] == "hours" and datetime.fromtimestamp(m.view()["until"]).hour == 18
    m.set("todo")                                    # leaving by hand is respected until the next window
    m.tick()
    assert m.active()["id"] == "todo"
    at["now"] = datetime(2026, 12, 17, 17, 0)        # a Hub that starts late still enters
    m.tick()
    assert m.active()["id"] == "tarde"
    at["now"] = datetime(2026, 12, 17, 18, 1)
    m.tick()
    assert m.active()["id"] == "todo"


def test_a_mode_chosen_by_hand_is_not_left_by_the_clock(hub):
    m = hub.facet("modes")
    m.save({"id": "tarde", "name": "Tarde", "enter": {"hours": [{"start": "16:00", "end": "18:00"}]}})
    at = {"now": datetime(2026, 12, 16, 16, 1)}
    m.clock = lambda: at["now"].timestamp()
    m.tick()
    m.set("tarde")                                   # «stay»
    at["now"] = datetime(2026, 12, 16, 18, 1)
    m.tick()
    assert m.active()["id"] == "tarde"


def test_opening_an_app_enters_and_closing_it_leaves(hub):
    m, is_open = hub.facet("modes"), {"writer": False}
    m.save({"id": "escribir", "apps": {"open": [], "sleep": []}, "enter": {"apps": ["writer"]}})
    m._app_open = lambda app_id: is_open[app_id]

    def settle():
        deadline = time.monotonic() + 10
        while m._applying and time.monotonic() < deadline:
            time.sleep(0.02)

    m.tick()
    is_open["writer"] = True
    m.tick(); settle()
    assert m.active()["id"] == "escribir" and m.view()["by"] == "app:writer"
    is_open["writer"] = False
    m.tick()
    assert m.active()["id"] == "escribir"            # a window that reloads is not closed
    m.tick(); settle()
    assert m.active()["id"] == "todo"


# -- editing, HTTP and tools --------------------------------------------------------------------------------------------------------------------

def test_editing(hub):
    m = hub.facet("modes")
    res = m.save({"name": "Leer por la noche", "home": {"blocks": ["resume"]}})
    assert res["ok"] and res["created"] and res["mode"]["id"] == "leer-por-la-noche"
    assert m.mode("Leer por la NOCHE")["id"] == "leer-por-la-noche"
    assert m.save({"id": "taller", "name": {"es": "Garaje", "en": "Garage"}})["mode"]["apps"]["prepare"] == ["vulcan", "phidias", "nikias"]
    for bad in ({"id": "¡!"}, {"id": "x", "interrupt": {"who": "me"}}, {"id": "x", "interrupt": {"topics": ["nope"]}}, {"id": "x", "apps": {"groups": ["nope"]}},
                {"id": "x", "enter": {"hours": [{"start": "9"}]}}, {"id": "x", "color": "red"}, {"id": "x", "models": {"services": [3]}}, []):
        assert m.save(bad)["ok"] is False, bad
    assert m.save({"id": "todo", "home": {"blocks": ["resume"]}, "apps": {"sleep": ["*"]}})["mode"]["apps"]["sleep"] == []    # having no mode asks nothing
    assert m.remove("trabajo")["ok"] and m.remove("todo")["ok"] is False
    assert ModesFacet(hub).mode("trabajo") is None and ModesFacet(hub).mode("leer-por-la-noche")
    assert [x["id"] for x in m.restore()["modes"]] == ["todo", "escribir", "taller", "trabajo", "leer-por-la-noche"]
    assert all(clean_mode(x)[1] == [] for x in default_modes())


def test_editing_the_active_mode_applies_at_once(hub):
    m = hub.facet("modes")
    m.save({"id": "foco", "name": "Foco"})
    m.set("foco", wait=True)
    m.save({"id": "foco", "apps": {"prepare": ["kafka"]}})
    wait_up(hub, "kafka")
    m.set("todo", wait=True)
    assert state(hub, "kafka") == "down"


def test_http_and_tools(hub):
    server = make_server(hub, "127.0.0.1", hub.config.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{hub.config.port}"
    try:
        h = ui_headers(hub)
        assert _http(f"{base}/api/modes")[0] == 401
        status, body = _http(f"{base}/api/modes", headers=h)
        assert status == 200 and body["active"] == "todo" and body["home"] == {"blocks": [], "focus": "", "apps": [], "types": [], "projects": []}
        assert _http(f"{base}/api/modes/save", {"mode": {"name": "Foco", "home": {"blocks": ["resume"]}}}, headers=h)[1]["mode"]["id"] == "foco"
        status, body = _http(f"{base}/api/modes/set", {"id": "foco", "wait": True}, headers=h)
        assert status == 200 and body["active"] == "foco" and body["home"]["blocks"] == ["resume"]
        assert _http(f"{base}/api/modes/plan?id=todo", headers=h)[1]["mode"] == "todo"
        assert _http(f"{base}/api/modes/set", {"id": "nada"}, headers=h)[0] == 404
        assert [e["data"]["to"] for e in hub.events.query(type="hub.mode.changed")] == ["foco"]
        assert _http(f"{base}/api/modes/remove", {"id": "foco"}, headers=h)[1]["ok"]
    finally:
        server.shutdown()
        server.server_close()
    t = hub.facet("modes").handlers()
    assert t["hub_mode_get"]({})["active"] == "todo" and [x["id"] for x in t["hub_mode_list"]({})["modes"]][:2] == ["todo", "escribir"]
    assert t["hub_mode_set"]({"mode": "Taller", "dry_run": True})["start"] == ["vulcan"]
    assert t["hub_mode_save"]({"mode": {"name": "Zen", "interrupt": {"who": "none"}}})["ok"]
    assert t["hub_mode_set"]({"mode": "Zen", "wait": True})["active"] == "zen" and t["hub_mode_get"]({"mode": "zen"})["mode"]["interrupt"]["who"] == "none"
    assert t["hub_mode_save"]({"remove": "zen"})["ok"] and hub.facet("modes").active()["id"] == "todo"
