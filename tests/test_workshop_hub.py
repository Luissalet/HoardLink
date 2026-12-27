"""The workshop in the Hub: orders from the goal to the PC's branch, over a make-believe Spark and agents, and what the page and the tools read."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link import workshop as family
from hoard_link.hub import workshop_brief
from hoard_link.hub.facets import Request
from hoard_link.hub.workshop import TOOLS, WorkshopFacet
from hoard_link.hub.workshop_orders import AgoraLauncher, Orders, parts_of
from hoard_link.hub.workshop_shell import WorkshopError
from tests.test_workshop_shell import commit, git, pytestmark, shell  # noqa: F401 - the same make-believe Spark


def spark(name="Spark1", mode="workshop", agents=0, **more):
    return {"id": name.lower(), "name": name, "mode": mode, "agents": agents, "doing": [], "memory": {"available": 90e9, "total": 128e9}, **more}


class Agents:
    """Instead of the Agora: each agent works when the test says so."""

    def __init__(self):
        self.started, self.states, self.said = [], {}, []

    def problem(self, provider, model, effort, *, person=False):
        return "" if provider != "cursor" else "Cursor no puede lanzar agentes ahora"

    def providers(self):
        return [{"id": "claude", "name": "Claude", "ready": True, "left": 62, "models": []}]

    def start(self, **args):
        self.started.append(args)
        worker = f"w{len(self.started)}"
        self.states[worker] = {"active": True, "state": "running", "detail": "", "result": "", "session": "s"}
        return {"ok": True, "worker": worker}

    def state(self, worker):
        return self.states.get(worker)

    def stop(self, worker):
        self.states[worker]["active"] = False

    def say(self, worker, message):
        self.said.append((worker, message))
        self.states[worker]["active"] = True
        return {"ok": True}


@pytest.fixture
def orders(shell):  # noqa: F811
    status = {"sparks": [spark(agents=3), spark("Spark2", agents=1), spark("Spark3", "free")], "limits": {"agents": 16, "cores": 9, "cores_gpu": 4}, "returns": {"at": time.time() + 9000}}
    o = Orders(shell, Agents(), workshop=lambda: status, notify=lambda *a, **k: o.notices.append(a))
    o.status, o.notices = status, []
    return o


def until(what, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return
        time.sleep(0.05)
    raise AssertionError("it did not happen in time")


def states(orders, order):
    return [w["state"] for w in orders.get(order["id"])["workers"]]


def test_each_line_with_a_dash_is_an_agent():
    common, parts = parts_of("Pule Writer.\n\n- Las notas al margen\n  con teclado\n- La exportación\nTodo con pruebas")
    assert common == "Pule Writer.\n\nTodo con pruebas" and parts == ["Las notas al margen\ncon teclado", "La exportación"]
    assert parts_of("Una cosa\n- con un detalle") == ("Una cosa\n- con un detalle", [])


def test_an_order_from_the_goal_to_the_main_branch(orders, shell):  # noqa: F811
    order = orders.create({"goal": "Pule Writer.\n- Las notas\n- El índice", "repos": ["writer"], "provider": "claude", "tests": "grep -q nota n.txt || test -f i.txt"}, person=True)
    assert order["title"] == "Pule Writer" and [w["key"] for w in order["workers"]] == ["las-notas", "el-indice"]
    until(lambda: states(orders, order) == ["working", "working"])
    first, second = orders.get(order["id"])["workers"]
    assert first["node"] == "spark2"                                                       # where there are fewer agents
    sheet = next(a["task"] for a in orders.launcher.started if "**Tu parte**: Las notas" in a["task"])
    assert "Las notas" in sheet and "El índice. No lo hagas tú" in sheet and first["copies"][0] in sheet and "entrega" in sheet and "9 núcleos" in sheet and len(sheet) < 12000
    assert orders.progress(first["copies"][0], 40, "Leyendo")["ok"] and first["progress"] == 0.4
    there = shell.there / "work/src"
    commit(there / first["copies"][0], "n.txt", "nota\n", "Add notes")
    res = orders.deliver(first["copies"][0], "Hecho: notas.")
    assert res["commits"] == 1 and first["state"] == "delivered" and not orders.notices
    commit(there / second["copies"][0], "i.txt", "índice\n", "Add the index")
    orders.launcher.states[second["worker"]].update(active=False, state="completed", result="He terminado")
    orders.tick()
    assert second["state"] == "delivered" and second["delivery"] == "He terminado" and "2 de 2 entregados" in orders.notices[0][1]
    done = orders.decide(order["id"], "keep", wait=True)
    assert done["state"] == "kept" and [w["state"] for w in done["workers"]] == ["kept", "kept"], done
    assert git(shell.pc, "log", "--format=%s", "-3").split("\n") == ["Add the index", "Add notes", "First"]
    assert not (there / first["copies"][0]).exists() and git(shell.origin, "log", "-1", "--format=%s", "main") == "Add the index"


def test_tests_that_fail_and_clashes_stop_the_keeping(orders, shell):  # noqa: F811
    order = orders.create({"goal": "Cambia el fichero principal", "repos": ["writer"], "tests": "grep -q bien a.txt"})
    until(lambda: states(orders, order) == ["working"])
    w = orders.get(order["id"])["workers"][0]
    there = shell.there / "work/src" / w["copies"][0]
    commit(there, "a.txt", "uno\nmal\ntres\n", "Change it")
    orders.deliver(w["copies"][0], "Listo")
    assert orders.decide(order["id"], "keep", wait=True)["workers"][0]["state"] == "tests_failed"
    assert git(shell.pc, "log", "--format=%s") == "First"
    orders.decide(order["id"], "continue", message="Arregla las pruebas", wait=True)
    assert w["state"] == "working" and orders.launcher.said == [(w["worker"], "Arregla las pruebas")]
    commit(there, "a.txt", "uno\nbien\ntres\n", "Fix it")
    orders.deliver(w["copies"][0], "Ahora sí")
    commit(shell.pc, "a.txt", "uno\notra\ntres\n", "Meanwhile")
    kept = orders.decide(order["id"], "keep", wait=True)["workers"][0]
    assert kept["state"] == "conflict" and "a.txt" in kept["error"]
    assert orders.decide(order["id"], "discard", wait=True)["workers"][0]["state"] == "discarded" and not there.exists()
    assert orders.remove(order["id"])["ok"] and orders.list() == []


def test_an_order_opens_a_spark_without_a_model_by_itself(orders):
    orders.status["sparks"] = [spark("Spark1", "free", working=9), spark("Spark2", "free", working=1), spark("Spark3", "free", reserved={"es": "x", "en": "x"}), spark("Spark4", "model")]
    opened = []

    def opens(node):
        opened.append(node)
        next(s for s in orders.status["sparks"] if s["id"] == node)["mode"] = "preparing"
        return {"ok": True}

    orders.open = opens
    order = orders.create({"goal": "Algo que hacer", "repos": ["writer"]})
    until(lambda: opened)
    until(lambda: orders.get(order["id"])["workers"][0]["why"])
    orders.tick()
    assert opened == ["spark2"] and "prepara" in orders.get(order["id"])["workers"][0]["why"]["es"]           # the one with less going on, once
    orders.status.update(operation=None)
    orders.status["sparks"][1]["mode"] = "workshop"
    orders.tick()
    until(lambda: states(orders, order) == ["working"])
    assert orders.get(order["id"])["workers"][0]["node"] == "spark2"


def test_an_order_never_takes_a_spark_from_the_model(orders):
    orders.status["sparks"] = [spark("Spark1", "model"), spark("Spark2", "free")]
    orders.open = lambda node: pytest.fail("nothing to open there")
    order = orders.create({"goal": "Algo que hacer", "repos": ["writer"], "node": "1"})
    until(lambda: orders.get(order["id"])["workers"][0]["why"])
    assert "sin modelo" in orders.get(order["id"])["workers"][0]["why"]["es"]


def test_who_is_not_signed_in_comes_with_the_step():
    rows = [{"id": "claude", "name": "Claude", "catalog": [{"id": "opus"}], "auth_state": "expired", "detail": "refused"}, {"id": "codex", "name": "Codex", "catalog": [{"id": "gpt"}], "auth_state": "unknown"},
            {"id": "cursor", "name": "Cursor", "catalog": [], "detail": "exited with 1"}]
    console = SimpleNamespace(overview=lambda: {"leaders": rows, "quota_pools": []})
    out = {p["id"]: p for p in AgoraLauncher(SimpleNamespace(facet=lambda i: console)).providers()}
    assert not out["claude"]["ready"] and "/login" in out["claude"]["step"]["es"] and out["codex"]["ready"] and out["codex"]["step"] is None and not out["cursor"]["ready"]


def test_what_tools_leave_behind_does_not_stop_the_keeping_and_a_forgotten_file_does(orders, shell):  # noqa: F811
    order = orders.create({"goal": "Añade una nota al final", "repos": ["writer"]})
    until(lambda: states(orders, order) == ["working"])
    w = orders.get(order["id"])["workers"][0]
    there = shell.there / "work/src" / w["copies"][0]
    commit(there, "n.txt", "nota\n", "Add a note")
    for junk in ("__pycache__/a.pyc", "sub/__pycache__/b.pyc", ".pytest_cache/x"):
        (there / junk).parent.mkdir(parents=True, exist_ok=True)
        (there / junk).write_text("x")
    (there / "olvidado.txt").write_text("x")
    assert orders.deliver(w["copies"][0], "Listo")["dirty"] == 1
    said = orders.decide(order["id"], "keep", wait=True)["workers"][0]
    assert said["state"] == "conflict" and "sin commit: olvidado.txt" in said["error"] and git(shell.pc, "log", "--format=%s") == "First"
    (there / "olvidado.txt").unlink()
    assert orders.decide(order["id"], "keep", wait=True)["workers"][0]["state"] == "kept" and git(shell.pc, "log", "-1", "--format=%s") == "Add a note"


def test_the_sheet_says_where_work_goes_on_without_a_workshop():
    status = {"sparks": [spark("Spark1", agents=0, working=7), spark("Spark2", "free", working=1), spark("Spark3", "free")], "limits": {"agents": 16}}
    one, two, three = workshop_brief.machines(status, "es")
    assert "0 de 16 agentes" in one and "7 cosas en marcha" in one and "se está trabajando en ella (1 en marcha)" in two and "un encargo la abre solo" in three


def test_it_waits_for_room_and_says_why(orders):
    orders.status["sparks"] = [spark(agents=16), spark("Spark3", reserved={"es": "x", "en": "x"})]
    order = orders.create({"goal": "Algo que hacer", "repos": ["writer"]})
    until(lambda: orders.get(order["id"])["workers"][0]["why"])
    assert "16 agentes" in orders.get(order["id"])["workers"][0]["why"]["es"]
    orders.status["sparks"][0]["agents"] = 15
    orders.tick()
    until(lambda: states(orders, order) == ["working"])
    stopped = orders.decide(order["id"], "stop", wait=True)["workers"][0]
    assert stopped["state"] == "failed" or stopped["state"] == "delivered"


@pytest.mark.parametrize("args,why", [({"goal": "x"}, "Di qué"), ({"goal": "Algo que hacer"}, "repositorio"), ({"goal": "Algo que hacer", "repos": ["nada"]}, "no repository"),
                                      ({"goal": "Algo que hacer", "repos": ["writer"], "provider": "cursor"}, "no puede lanzar")])
def test_an_order_is_checked_before_anything_is_done(orders, args, why):
    with pytest.raises(WorkshopError, match=why):
        orders.create(args)
    assert not orders.orders and not orders.launcher.started


def test_the_sheet_is_written_with_what_there_is(orders):
    for lang, words in (("es", ("Spark1 es taller, 3 de 16 agentes", "no se usa: lleva la casa", "taller @writer-x corre", "puertos 23000-23099", "pesado")), ("en", ("Spark1 is a workshop, 3 of 16 agents", "GitHub"))):
        orders.status["sparks"][2]["reserved"] = {"es": "lleva la casa", "en": "carries the house"}
        text = workshop_brief.general(orders.status, copy={"copy": "writer-x", "repo": "writer", "spark": "spark1", "ports": [23000, 23099]}, lang=lang)
        assert all(w in text for w in words), text


class Prometheus(BaseHTTPRequestHandler):
    calls, uploads = [], []

    def log_message(self, *a):
        pass

    def _send(self, data, kind="application/json", code=200):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(b"GLB" * 1000, "model/gltf-binary") if self.path.startswith("/api/files/") else self._send(b"export function mount(){}", "text/javascript")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/workshop/files":
            self.uploads.append((self.headers["Content-Type"], body))
            return self._send({"files": [{"upload": f"up_{len(self.uploads)}", "name": "x", "size": len(body)}]})
        ask = json.loads(body)
        self.calls.append((ask["name"], ask["arguments"]))
        if ask["name"] == "workshop_status":
            return self._send({"ok": True, "mode": "workshop", "sparks": [spark()], "limits": {"agents": 16}, "tasks": {"active": []}})
        if ask["name"] == "workshop_task_get":
            n = sum(c[0] == "workshop_task_get" for c in self.calls)
            return self._send({"id": "wt_1", "state": "running", "progress": 0.5, "step": {"es": "Dando forma"}} if n < 2 else
                              {"id": "wt_1", "state": "done", "outputs": [{"name": "sub/a.glb", "url": "/api/files/download?node=spark1&path=/x/a b.glb", "size": 3000}]})
        if ask["name"] == "workshop_close" and ask["arguments"].get("load") is False:
            return self._send({"ok": True, "kind": "leave", "state": "running"})
        if ask["name"] == "workshop_close":
            return self._send({"error": "busy", "code": "busy"}, code=409)
        if ask["name"] == "workshop_plan" and ask["arguments"]["nodes"] == ["spark4"]:
            return self._send({"error": "Input should be 'open' or 'close'", "code": "invalid"}, code=400)
        self._send({"id": "wt_1", "state": "queued"})


@pytest.fixture
def prometheus():
    Prometheus.calls, Prometheus.uploads = [], []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Prometheus)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_an_app_sends_its_worker_and_gets_its_files(prometheus, tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_WORKSHOP_URL", prometheus)
    monkeypatch.setitem(family._known, "at", 0.0)
    assert family.available(memory_gb=30) and not family.available(memory_gb=500) and family.choices()[0]["value"] == "workshop"
    (tmp_path / "worker").mkdir()
    (tmp_path / "worker" / "w.py").write_text("print(1)")
    (tmp_path / "in.png").write_bytes(b"png")
    told = []
    res = family.run(["{python}", "{code}/worker/w.py"], code=[tmp_path / "worker"], files=[tmp_path / "in.png"], out=tmp_path / "out", needs={"gpu": True}, title="Malla", tell=lambda s, t: told.append((s, t)), poll_s=0.01)
    assert (tmp_path / "out" / "sub" / "a.glb").read_bytes() == b"GLB" * 1000 and res["files"] == [tmp_path / "out" / "sub" / "a.glb"]
    assert (0.5, "Dando forma") in told and len(Prometheus.uploads) == 2
    start = next(a for n, a in Prometheus.calls if n == "workshop_task_start")
    assert start["kind"] == "app" and start["inputs"] == ["up_1", "up_2"] and start["params"]["code"] == "code.tar.gz"
    Prometheus.calls, Prometheus.uploads = [], []
    family.run_kind("mesh", [tmp_path / "in.png"], {"resolution": 512}, out=tmp_path / "otra", title="Malla", app="vulcan", poll_s=0.01)
    start = next(a for n, a in Prometheus.calls if n == "workshop_task_start")
    assert start["kind"] == "mesh" and start["inputs"] == ["up_1"] and start["params"] == {"resolution": 512} and start["by"] == "vulcan" and (tmp_path / "otra" / "sub" / "a.glb").is_file()


def facet(shell, base):  # noqa: F811
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(shell.data), isolated=False, language="es", url="http://hub"), events=SimpleNamespace(emit=lambda *a: None), facet=lambda i: None,
                          get=lambda i: SimpleNamespace(url=base), reachable=lambda a: a)
    return WorkshopFacet(hub, shell=shell, launcher=Agents())


def ask(f, method, path, body=None, who="ui"):
    path, _, query = path.partition("?")
    req = Request(method=method, path=path, query={k: [v] for k, v in (p.split("=") for p in query.split("&") if p)}, body=body or {}, caller=lambda: who, agent=lambda: False)
    return (f.get if method == "GET" else f.post)(req)


def test_the_page_and_the_tools_of_the_hub(shell, prometheus):  # noqa: F811
    f = facet(shell, prometheus)
    page = ask(f, "GET", "/api/workshop")
    assert page["prometheus"]["mode"] == "workshop" and page["repos"] == ["writer"] and page["orders"] == []
    assert ask(f, "GET", "/api/workshop/status")["sparks"][0]["id"] == "spark1" and ask(facet(shell, ""), "GET", "/api/workshop/status")["code"] == "prometheus_unavailable"
    assert ask(f, "GET", "/api/workshop", who=None)["status"] == 401 and ask(f, "GET", "/api/otra") is None
    assert ask(f, "POST", "/api/workshop/call", {"name": "files_delete"})["status"] == 404
    assert ask(f, "POST", "/api/workshop/call", {"name": "workshop_close"})["code"] == "busy"
    assert "writer" in ask(f, "GET", "/api/workshop/brief").body.decode()
    tools = f.handlers()
    assert {t["name"] for t in TOOLS} == set(tools)
    assert tools["hub_workshop_status"]({})["sparks"][0]["free_gb"] == 90
    copy = tools["hub_workshop_copy"]({"repo": "writer", "copy": "writer-x", "node": "spark1", "who": "yo"})
    assert copy["ok"] and ("workshop_hold" in [c[0] for c in Prometheus.calls])
    assert tools["hub_workshop_run"]({"copy": "writer-x", "command": "echo $PUERTO"})["output"].strip() == str(copy["ports"][0])
    assert tools["hub_workshop_run"]({"copy": "writer-x", "command": "exit 3"})["rc"] == 3
    commit(shell.there / "work/src/writer-x", "z.txt", "z", "Add z")
    assert tools["hub_workshop_bring"]({"copy": "writer-x", "tests": "false"})["code"] == "tests_failed"
    assert tools["hub_workshop_bring"]({"copy": "writer-x", "tests": "test -f z.txt"})["commits"][0].endswith("Add z")
    assert tools["hub_workshop_copy"]({"copy": "writer-x", "action": "drop"})["ok"]
    assert tools["hub_workshop_run"]({"copy": "nada", "command": "x"})["code"] == "not_found"
    assert tools["hub_workshop_send"]({"providers": True})["providers"][0]["left"] == 62


def test_without_prometheus_it_says_so(shell):  # noqa: F811
    f = facet(shell, "http://127.0.0.1:9")
    assert ask(f, "GET", "/api/workshop")["prometheus"]["ok"] is False
    assert f.handlers()["hub_workshop_status"]({})["code"] == "prometheus_unavailable"
    assert "no contesta" in f.brief()


def test_the_page_says_everything_in_both_languages_and_stands_next_to_the_machines():
    ui = Path(__file__).resolve().parents[1] / "hoard_link" / "hub" / "ui"
    js = (ui / "workshop.js").read_text(encoding="utf-8")
    assert "H.register('workshop'" in js and WorkshopFacet.ui_scripts == ("workshop.js",)
    for state in ("waiting", "preparing", "working", "collecting", "delivered", "conflict", "tests_failed", "kept", "discarded", "stopped", "failed"):
        assert f"{state}: " in js, state
    menu = (ui / "navigation.js").read_text(encoding="utf-8")
    groups = dict(re.findall(r"id: '(\w+)', label:[^\n]*?facets: \[([^\]]*)\]", menu))
    assert "'resources'" in groups["system"] and not any("'workshop'" in g for name, g in groups.items() if name != "workshop")
    assert "group.id==='system'" in menu                    # what no group names stands in System: there it is without Sparks


def test_an_agent_reports_through_a_tool(shell, prometheus):  # noqa: F811
    f = facet(shell, prometheus)
    f.orders.workshop = lambda: {"sparks": [spark()], "limits": {"agents": 16}}
    order = f.orders.create({"goal": "Algo que hacer", "repos": ["writer"]})
    until(lambda: states(f.orders, order) == ["working"])
    copy = f.orders.get(order["id"])["workers"][0]["copies"][0]
    tools = f.handlers()
    assert tools["hub_workshop_report"]({"copy": copy, "percent": 30, "doing": "Leyendo"})["ok"] and f.orders.get(order["id"])["workers"][0]["doing"] == "Leyendo"
    assert tools["hub_workshop_report"]({"copy": copy, "delivery": "Hecho"})["ok"] and states(f.orders, order) == ["delivered"]
    assert tools["hub_workshop_report"]({"copy": "nada", "percent": 1})["code"] == "not_found"


def test_one_workshop_closes_and_nothing_is_loaded(shell, prometheus):  # noqa: F811
    close = facet(shell, prometheus).handlers()["hub_workshop_close"]
    assert close({"nodes": ["spark2"], "grace_s": 0})["kind"] == "leave"
    asked = [c for c in Prometheus.calls if c[0] in ("workshop_plan", "workshop_close")]
    assert asked == [("workshop_plan", {"action": "leave", "nodes": ["spark2"], "grace_s": 0}),
                     ("workshop_close", {"load": False, "nodes": ["spark2"], "grace_s": 0, "by": "hub", "wait": False})]
    Prometheus.calls.clear()
    assert close({"nodes": ["spark4"]})["ok"] is False and not any(c[0] == "workshop_close" for c in Prometheus.calls), "an older one would load the model"


def test_a_prometheus_from_before_the_workshop_is_said_so(shell, prometheus, monkeypatch):  # noqa: F811
    real = Prometheus.do_POST

    def old(self):
        if self.path == "/api/ui/call":
            self.rfile.read(int(self.headers["Content-Length"]))
            return self._send({"error": "Unknown tool: workshop_status", "code": "not_found"}, code=404)
        return real(self)

    monkeypatch.setattr(Prometheus, "do_POST", old)
    page = ask(facet(shell, prometheus), "GET", "/api/workshop")
    assert page["prometheus"]["code"] == "no_workshop" and page["ok"]
